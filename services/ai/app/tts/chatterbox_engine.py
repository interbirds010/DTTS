from __future__ import annotations

import asyncio
import json
import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol

import httpx

from .errors import EngineConnectionError, EngineResponseError
from .models import EmotionId, PromptReference, TtsRequest
from .pronunciation import apply_pronunciation_dictionary
from .wav import ensure_leading_silence, normalize_wav_peak, validate_wav


class GptSovitsController(Protocol):
    async def stop_if_running(self) -> bool: ...

    async def start(self) -> None: ...


class GptSovitsProcessController:
    """Chatterbox 실행 전후에 관리 중인 GPT-SoVITS 프로세스를 안전하게 전환합니다."""

    def __init__(
        self,
        *,
        base_url: str,
        engine_python: Path,
        engine_root: Path,
        inference_config: Path,
        runtime_dir: Path,
        log_dir: Path,
        ready_timeout_seconds: float = 180.0,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._engine_python = engine_python.resolve()
        self._engine_root = engine_root.resolve()
        self._inference_config = inference_config.resolve()
        self._runtime_dir = runtime_dir.resolve()
        self._log_dir = log_dir.resolve()
        self._ready_timeout = ready_timeout_seconds
        self._process: subprocess.Popen[bytes] | None = None

    async def stop_if_running(self) -> bool:
        if not await self._healthy():
            return False
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                response = await client.get(
                    f"{self._base_url}/control", params={"command": "exit"}
                )
                if response.status_code >= 400:
                    raise EngineConnectionError(
                        "GPT-SoVITS가 안전 종료 요청을 거부했습니다."
                    )
        except httpx.RequestError:
            # api_v2는 응답을 마치기 전에 자기 프로세스에 SIGTERM을 보내므로
            # 정상 종료에서도 연결이 먼저 끊길 수 있습니다. 아래 상태 확인으로 판정합니다.
            pass
        deadline = asyncio.get_running_loop().time() + 30.0
        while asyncio.get_running_loop().time() < deadline:
            if not await self._healthy():
                self._remove_runtime_state()
                return True
            await asyncio.sleep(0.25)
        raise EngineConnectionError(
            "GPT-SoVITS가 사용 중이어서 Chatterbox로 전환하지 못했습니다. "
            "잠시 후 다시 시도해 주세요."
        )

    async def start(self) -> None:
        if await self._healthy():
            return
        if not self._engine_python.is_file():
            raise EngineConnectionError(
                "Chatterbox 사용 후 GPT-SoVITS를 다시 시작할 Python 환경을 찾지 못했습니다."
            )
        if not (self._engine_root / "api_v2.py").is_file():
            raise EngineConnectionError("GPT-SoVITS 실행 파일을 찾지 못했습니다.")
        self._process = await asyncio.to_thread(self._spawn)
        deadline = asyncio.get_running_loop().time() + self._ready_timeout
        while asyncio.get_running_loop().time() < deadline:
            if await self._healthy():
                return
            if self._process.poll() is not None:
                self._remove_runtime_state()
                raise EngineConnectionError(
                    "Chatterbox 사용 후 GPT-SoVITS를 다시 시작하지 못했습니다. "
                    "storage/logs 로그를 확인해 주세요."
                )
            await asyncio.sleep(0.5)
        await asyncio.to_thread(self._stop_spawned_process)
        self._remove_runtime_state()
        raise EngineConnectionError(
            "Chatterbox 사용 후 GPT-SoVITS 준비 시간이 초과되었습니다."
        )

    async def _healthy(self) -> bool:
        try:
            async with httpx.AsyncClient(timeout=2.0) as client:
                response = await client.get(f"{self._base_url}/openapi.json")
        except httpx.HTTPError:
            return False
        return response.status_code == 200

    def _spawn(self) -> subprocess.Popen[bytes]:
        self._log_dir.mkdir(parents=True, exist_ok=True)
        stdout_path = self._log_dir / "gpt-sovits-engine-switch.out.log"
        stderr_path = self._log_dir / "gpt-sovits-engine-switch.err.log"
        environment = os.environ.copy()
        environment.update(is_half="False", PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
        with stdout_path.open("ab") as stdout, stderr_path.open("ab") as stderr:
            process = subprocess.Popen(
                [
                    str(self._engine_python),
                    "api_v2.py",
                    "-a",
                    "127.0.0.1",
                    "-p",
                    "9880",
                    "-c",
                    str(self._inference_config),
                ],
                cwd=self._engine_root,
                env=environment,
                stdin=subprocess.DEVNULL,
                stdout=stdout,
                stderr=stderr,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                shell=False,
            )
        self._update_runtime_state(process.pid)
        return process

    def _stop_spawned_process(self) -> None:
        process = self._process
        if process is None or process.poll() is not None:
            return
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)

    def _remove_runtime_state(self) -> None:
        state_path = self._runtime_dir / "dtts-processes.json"
        try:
            state = json.loads(state_path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return
        services = state.get("services")
        if not isinstance(services, list):
            return
        state["services"] = [item for item in services if item.get("name") != "GPT-SoVITS"]
        temporary = state_path.with_suffix(".tmp")
        temporary.write_text(
            json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        os.replace(temporary, state_path)

    def _update_runtime_state(self, pid: int) -> None:
        state_path = self._runtime_dir / "dtts-processes.json"
        try:
            state = json.loads(state_path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            state = {"services": []}
        services = state.get("services")
        if not isinstance(services, list):
            services = []
        replacement = {
            "name": "GPT-SoVITS",
            "pid": pid,
            "executable": str(self._engine_python),
            "marker": "api_v2.py",
            "started_at": datetime.now(timezone.utc).isoformat(),
        }
        services = [item for item in services if item.get("name") != "GPT-SoVITS"]
        services.append(replacement)
        state["services"] = services
        self._runtime_dir.mkdir(parents=True, exist_ok=True)
        temporary = state_path.with_suffix(".tmp")
        temporary.write_text(
            json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        os.replace(temporary, state_path)


class ChatterboxWorkerController:
    """독립 Conda 환경에서 9881 Chatterbox 상주 worker를 시작하고 종료합니다."""

    def __init__(
        self,
        *,
        base_url: str,
        project_root: Path,
        python_path: Path,
        runtime_dir: Path,
        log_dir: Path,
        ready_timeout_seconds: float = 240.0,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._project_root = project_root.resolve()
        self._python_path = python_path.resolve()
        self._script_path = (
            self._project_root / "services" / "ai" / "scripts" / "chatterbox_worker.py"
        )
        self._model_cache = (
            self._project_root / "storage" / "models" / "chatterbox" / "huggingface"
        )
        self._runtime_dir = runtime_dir.resolve()
        self._log_dir = log_dir.resolve()
        self._ready_timeout = ready_timeout_seconds
        self._process: subprocess.Popen[bytes] | None = None

    async def stop_if_running(self) -> bool:
        if not await self.healthy():
            return False
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                response = await client.get(
                    f"{self._base_url}/control", params={"command": "exit"}
                )
                response.raise_for_status()
        except httpx.HTTPError as exc:
            raise EngineConnectionError(
                "GPT-SoVITS 전환을 위해 Chatterbox worker를 안전하게 종료하지 못했습니다."
            ) from exc
        deadline = asyncio.get_running_loop().time() + 30.0
        while asyncio.get_running_loop().time() < deadline:
            if not await self.healthy():
                self._remove_runtime_state()
                return True
            await asyncio.sleep(0.25)
        raise EngineConnectionError(
            "Chatterbox가 사용 중이어서 GPT-SoVITS로 전환하지 못했습니다."
        )

    async def start(self) -> None:
        if await self.healthy():
            return
        if not self._python_path.is_file():
            raise EngineConnectionError(
                "Chatterbox Multilingual V3가 설치되지 않았습니다. 선택 설치를 먼저 완료해 주세요."
            )
        if not self._script_path.is_file():
            raise EngineConnectionError("Chatterbox worker 실행 파일을 찾지 못했습니다.")
        self._process = await asyncio.to_thread(self._spawn)
        deadline = asyncio.get_running_loop().time() + self._ready_timeout
        while asyncio.get_running_loop().time() < deadline:
            if await self.healthy():
                return
            if self._process.poll() is not None:
                self._remove_runtime_state()
                raise EngineConnectionError(
                    "Chatterbox worker가 모델을 준비하지 못했습니다. "
                    "storage/logs 로그를 확인해 주세요."
                )
            await asyncio.sleep(0.5)
        await asyncio.to_thread(self._stop_spawned_process)
        self._remove_runtime_state()
        raise EngineConnectionError("Chatterbox V3 모델 준비 시간이 초과되었습니다.")

    async def healthy(self) -> bool:
        try:
            async with httpx.AsyncClient(timeout=2.0) as client:
                response = await client.get(f"{self._base_url}/health")
        except httpx.HTTPError:
            return False
        try:
            payload = response.json()
        except ValueError:
            return False
        return response.status_code == 200 and payload.get("model") == "v3"

    def _spawn(self) -> subprocess.Popen[bytes]:
        self._log_dir.mkdir(parents=True, exist_ok=True)
        environment = os.environ.copy()
        environment.update(
            HF_HOME=str(self._model_cache),
            PYTHONUTF8="1",
            PYTHONIOENCODING="utf-8",
        )
        stdout_path = self._log_dir / "chatterbox-worker.out.log"
        stderr_path = self._log_dir / "chatterbox-worker.err.log"
        with stdout_path.open("ab") as stdout, stderr_path.open("ab") as stderr:
            process = subprocess.Popen(
                [
                    str(self._python_path),
                    "-s",
                    str(self._script_path),
                    "--host",
                    "127.0.0.1",
                    "--port",
                    "9881",
                ],
                cwd=self._project_root,
                env=environment,
                stdin=subprocess.DEVNULL,
                stdout=stdout,
                stderr=stderr,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                shell=False,
            )
        self._update_runtime_state(process.pid)
        return process

    def _stop_spawned_process(self) -> None:
        process = self._process
        if process is None or process.poll() is not None:
            return
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)

    def _update_runtime_state(self, pid: int) -> None:
        self._mutate_runtime_state(
            {
                "name": "Chatterbox",
                "pid": pid,
                "executable": str(self._python_path),
                "marker": "chatterbox_worker.py",
                "started_at": datetime.now(timezone.utc).isoformat(),
            }
        )

    def _remove_runtime_state(self) -> None:
        self._mutate_runtime_state(None)

    def _mutate_runtime_state(self, replacement: dict[str, object] | None) -> None:
        state_path = self._runtime_dir / "dtts-processes.json"
        try:
            state = json.loads(state_path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            state = {"services": []}
        services = state.get("services")
        if not isinstance(services, list):
            services = []
        services = [item for item in services if item.get("name") != "Chatterbox"]
        if replacement is not None:
            services.append(replacement)
        state["services"] = services
        self._runtime_dir.mkdir(parents=True, exist_ok=True)
        temporary = state_path.with_suffix(".tmp")
        temporary.write_text(
            json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        os.replace(temporary, state_path)


class ChatterboxWorkerEngine:
    """9881의 상주 Chatterbox Multilingual V3 worker에 합성을 요청합니다."""

    def __init__(
        self,
        base_url: str,
        timeout_seconds: float = 300.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout_seconds
        self._transport = transport

    async def synthesize(self, request: TtsRequest, prompt: PromptReference) -> bytes:
        payload = {
            "text": apply_pronunciation_dictionary(request.text),
            "conditioning_mode": prompt.conditioning_mode,
            "seed": prompt.inference_seed or 246_813,
            "exaggeration": (
                prompt.chatterbox_exaggeration
                if prompt.chatterbox_exaggeration is not None
                else _chatterbox_exaggeration(
                    request.emotion_id, request.emotion_strength
                )
            ),
            "cfg_weight": (
                prompt.chatterbox_cfg_weight
                if prompt.chatterbox_cfg_weight is not None
                else 0.5
            ),
            "temperature": (
                prompt.chatterbox_temperature
                if prompt.chatterbox_temperature is not None
                else 0.8
            ),
            "speed": min(
                2.0,
                max(0.5, request.speed * prompt.chatterbox_speed_multiplier),
            ),
            "phrase_pauses": prompt.is_custom or prompt.voice_id.startswith("custom-"),
        }
        if prompt.conditioning_mode == "reference":
            if not prompt.audio_path:
                raise EngineResponseError("Chatterbox 기준 음성 경로가 없습니다.")
            payload["reference_path"] = prompt.audio_path
        try:
            async with httpx.AsyncClient(
                timeout=self._timeout, transport=self._transport
            ) as client:
                response = await client.post(f"{self._base_url}/synthesize", json=payload)
        except httpx.TimeoutException as exc:
            raise EngineResponseError(
                "Chatterbox 음성 생성 시간이 초과되었습니다. 문장을 짧게 나눠 다시 시도해 주세요."
            ) from exc
        except httpx.RequestError as exc:
            raise EngineConnectionError("Chatterbox worker에 연결하지 못했습니다.") from exc
        if response.status_code != 200:
            raise EngineResponseError(
                f"Chatterbox V3 음성 생성에 실패했습니다: {response.text[:600]}"
            )
        try:
            validate_wav(response.content)
        except ValueError as exc:
            raise EngineResponseError(
                "Chatterbox가 올바른 WAV 음성을 생성하지 못했습니다."
            ) from exc
        return ensure_leading_silence(normalize_wav_peak(response.content))

    async def healthcheck(self) -> bool:
        try:
            async with httpx.AsyncClient(timeout=2.0) as client:
                response = await client.get(f"{self._base_url}/health")
        except httpx.HTTPError:
            return False
        try:
            payload = response.json()
        except ValueError:
            return False
        return response.status_code == 200 and payload.get("model") == "v3"


def _chatterbox_exaggeration(emotion: EmotionId, strength: float) -> float:
    targets = {
        EmotionId.NORMAL: 0.5,
        EmotionId.HAPPY: 0.75,
        EmotionId.SAD: 0.35,
        EmotionId.ANGRY: 0.85,
    }
    return round(0.5 + (targets[emotion] - 0.5) * strength, 3)
