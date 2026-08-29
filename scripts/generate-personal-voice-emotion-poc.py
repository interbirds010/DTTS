"""등록된 병천 목소리로 레지스트리와 분리된 4감정 PoC를 생성합니다."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import html
import json
import math
import re
import sys
import wave
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from typing import Protocol

import httpx
import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from services.ai.app.config import get_settings  # noqa: E402
from services.ai.app.tts.chatterbox_engine import (  # noqa: E402
    ChatterboxWorkerController,
    GptSovitsProcessController,
)
from services.ai.app.tts.gpu_lock import GpuInferenceFileLock  # noqa: E402

VOICE_ID = "custom-zero-shot-9446fe89e9f1"
DISPLAY_NAME = "병천"
REFERENCE_RELATIVE_PATH = Path(
    "services/ai/prompts/voices/custom-zero-shot-9446fe89e9f1/normal/reference.wav"
)
REFERENCE_SHA256 = "4d18b15ddb5b9d6969af453c62b1fcc9943aa60450ccf08d5bbe635015f4e5ce"
OUTPUT_ROOT = PROJECT_ROOT / "storage" / "personal-voice-emotion-pocs"
GPU_LOCK_PATH = PROJECT_ROOT / "storage" / "run" / "gpu-inference.lock"
CHATTERBOX_URL = "http://127.0.0.1:9881"
RUN_ID_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{2,80}")


class PocError(RuntimeError):
    pass


@dataclass(frozen=True)
class EmotionProfile:
    script: str
    exaggeration: float
    speed: float
    pitch_contour_semitones: tuple[float, ...]
    energy_curve: tuple[float, ...]


PROFILES = {
    "normal": EmotionProfile(
        "오늘 준비한 이야기를 차분하게 들려드릴게요, 마지막까지 편안하게 들어 주세요.",
        0.50,
        0.93,
        (-0.04, 0.02, 0.00, -0.08),
        (0.96, 1.00, 0.99, 0.93),
    ),
    "happy": EmotionProfile(
        "기다리던 좋은 소식이 도착했어요, 정말 기쁜 마음으로 함께 나누고 싶어요!",
        0.82,
        0.90,
        (-0.18, 0.18, 0.40, 0.28),
        (1.00, 1.09, 1.12, 1.04),
    ),
    "sad": EmotionProfile(
        "소중한 마음이 멀어진 것 같아 아쉽지만, 천천히 숨을 고르며 다시 이야기해 볼게요.",
        0.36,
        0.86,
        (-0.02, -0.10, -0.20, -0.28),
        (0.94, 0.91, 0.86, 0.78),
    ),
    "angry": EmotionProfile(
        "지금처럼 약속을 가볍게 넘기면 안 됩니다, 잘못된 부분은 분명하게 바로잡아 주세요.",
        0.92,
        0.91,
        (0.25, 0.40, 0.12, -0.38),
        (1.05, 1.12, 1.10, 0.98),
    ),
}
SEED = 137_541
PROFILE_VERSION = 2


class ServiceController(Protocol):
    async def start(self) -> None: ...

    async def stop_if_running(self) -> bool: ...


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def validate_profiles() -> None:
    if tuple(PROFILES) != ("normal", "happy", "sad", "angry"):
        raise PocError("normal/happy/sad/angry 설정이 모두 필요합니다.")
    for emotion, profile in PROFILES.items():
        if not profile.script.strip() or profile.script[-1] not in ".!?":
            raise PocError(f"{emotion} 대사는 완결된 한 문장이어야 합니다.")
        if not 0.0 <= profile.exaggeration <= 1.0:
            raise PocError(f"{emotion} exaggeration이 안전 범위를 벗어났습니다.")
        if not 0.80 <= profile.speed <= 1.0:
            raise PocError(f"{emotion} speed가 보수적 범위를 벗어났습니다.")
        if max(abs(value) for value in profile.pitch_contour_semitones) > 0.4:
            raise PocError(f"{emotion} 피치 곡선이 ±0.4 semitone을 넘었습니다.")
        if any(not 0.7 <= value <= 1.15 for value in profile.energy_curve):
            raise PocError(f"{emotion} 에너지 곡선이 안전 범위를 벗어났습니다.")


def resolve_reference(project_root: Path = PROJECT_ROOT) -> Path:
    reference = (project_root / REFERENCE_RELATIVE_PATH).resolve()
    expected_parent = (project_root / REFERENCE_RELATIVE_PATH.parent).resolve()
    if reference.parent != expected_parent or not reference.is_file():
        raise PocError(f"승인된 병천 normal 참고음을 찾지 못했습니다: {reference}")
    actual_hash = sha256_file(reference)
    if actual_hash != REFERENCE_SHA256:
        raise PocError(
            "병천 normal 참고음 해시가 달라 생성을 중단했습니다: "
            f"expected={REFERENCE_SHA256}, actual={actual_hash}"
        )
    return reference


def create_output_directory(output_root: Path, run_id: str) -> Path:
    if not RUN_ID_PATTERN.fullmatch(run_id):
        raise PocError("run-id는 영문·숫자로 시작하는 3~81자의 안전한 이름이어야 합니다.")
    root = output_root.resolve()
    target = (root / run_id).resolve()
    if target.parent != root:
        raise PocError("출력 경로는 personal-voice-emotion-pocs 바로 아래여야 합니다.")
    root.mkdir(parents=True, exist_ok=True)
    try:
        target.mkdir(exist_ok=False)
    except FileExistsError as exc:
        raise PocError(f"기존 PoC run은 덮어쓰지 않습니다: {target}") from exc
    (target / "raw").mkdir()
    return target


def decode_pcm16_wav(audio: bytes) -> tuple[np.ndarray, int]:
    try:
        with wave.open(BytesIO(audio), "rb") as source:
            if (
                source.getcomptype() != "NONE"
                or source.getnchannels() != 1
                or source.getsampwidth() != 2
            ):
                raise PocError("Chatterbox 출력은 mono PCM16 WAV여야 합니다.")
            sample_rate = source.getframerate()
            samples = np.frombuffer(source.readframes(source.getnframes()), dtype="<i2")
    except (EOFError, wave.Error) as exc:
        raise PocError("Chatterbox가 손상된 WAV를 반환했습니다.") from exc
    if sample_rate <= 0 or len(samples) < sample_rate // 2:
        raise PocError("Chatterbox 출력이 너무 짧습니다.")
    return samples.astype(np.float32) / 32768.0, sample_rate


def encode_pcm16_wav(waveform: np.ndarray, sample_rate: int) -> bytes:
    source = np.asarray(waveform, dtype=np.float64).reshape(-1)
    if not len(source) or not np.all(np.isfinite(source)):
        raise PocError("후처리 결과에 유효한 음성이 없습니다.")
    peak = float(np.max(np.abs(source)))
    if peak > 0.94:
        source *= 0.94 / peak
    pcm = np.rint(np.clip(source, -1.0, 1.0) * 32767).astype("<i2")
    output = BytesIO()
    with wave.open(output, "wb") as destination:
        destination.setnchannels(1)
        destination.setsampwidth(2)
        destination.setframerate(sample_rate)
        destination.writeframes(pcm.tobytes())
    return output.getvalue()


def continuous_pitch_contour(
    waveform: np.ndarray, semitones: tuple[float, ...]
) -> np.ndarray:
    """불연속 pitch-shift 없이 작은 연속 곡선으로 억양 방향만 보조합니다."""
    source = np.asarray(waveform, dtype=np.float64).reshape(-1)
    if len(source) < 2:
        return source.astype(np.float32)
    curve = np.interp(
        np.linspace(0.0, 1.0, len(source)),
        np.linspace(0.0, 1.0, len(semitones)),
        semitones,
    )
    smoothing = min(1201, max(3, len(source) // 20 * 2 + 1))
    curve = np.convolve(curve, np.ones(smoothing) / smoothing, mode="same")
    positions = np.cumsum(np.power(2.0, curve / 12.0))
    positions -= positions[0]
    positions *= (len(source) - 1) / max(positions[-1], 1e-12)
    return np.interp(positions, np.arange(len(source)), source).astype(np.float32)


def apply_identity_safe_postprocessing(
    waveform: np.ndarray, sample_rate: int, profile: EmotionProfile
) -> np.ndarray:
    processed = continuous_pitch_contour(waveform, profile.pitch_contour_semitones)
    envelope = np.interp(
        np.linspace(0.0, 1.0, len(processed)),
        np.linspace(0.0, 1.0, len(profile.energy_curve)),
        profile.energy_curve,
    )
    processed = processed.astype(np.float64) * envelope

    # 모든 감정에 같은 완만한 compressor를 적용해 음색 차이를 새로 만들지 않습니다.
    threshold, ratio = 0.34, 2.4
    magnitude = np.abs(processed)
    compressed = np.where(
        magnitude <= threshold,
        magnitude,
        threshold + (magnitude - threshold) / ratio,
    )
    processed = np.sign(processed) * compressed

    fade_samples = min(round(sample_rate * 0.018), len(processed) // 4)
    if fade_samples:
        phase = np.linspace(0.0, math.pi / 2.0, fade_samples)
        processed[:fade_samples] *= np.sin(phase) ** 2
        processed[-fade_samples:] *= np.cos(phase) ** 2
    return processed.astype(np.float32)


def inspect_wav(audio: bytes) -> dict[str, float | int | str]:
    waveform, sample_rate = decode_pcm16_wav(audio)
    peak = float(np.max(np.abs(waveform)))
    rms = float(np.sqrt(np.mean(waveform.astype(np.float64) ** 2)))
    if peak >= 0.999:
        raise PocError("후처리 WAV에 clipping 위험이 있습니다.")
    if rms < 0.001:
        raise PocError("후처리 WAV의 음량이 너무 작습니다.")
    return {
        "encoding": "PCM16",
        "channels": 1,
        "sample_rate": sample_rate,
        "duration_seconds": round(len(waveform) / sample_rate, 4),
        "peak": round(peak, 6),
        "rms": round(rms, 6),
    }


async def endpoint_healthy(url: str, expected_model: str | None = None) -> bool:
    try:
        async with httpx.AsyncClient(timeout=2.0) as client:
            response = await client.get(url)
    except httpx.HTTPError:
        return False
    if response.status_code != 200:
        return False
    if expected_model is None:
        return True
    try:
        return response.json().get("model") == expected_model
    except ValueError:
        return False


@asynccontextmanager
async def safe_chatterbox_session(
    *,
    gpt_controller: ServiceController,
    chatterbox_controller: ServiceController,
    gpt_was_running: bool,
    chatterbox_was_running: bool,
) -> AsyncIterator[None]:
    if gpt_was_running and chatterbox_was_running:
        raise PocError("두 GPU 엔진이 동시에 실행 중이라 안전하게 PoC를 시작할 수 없습니다.")
    gpt_stopped = False
    chatterbox_started = False
    try:
        if gpt_was_running:
            gpt_stopped = await gpt_controller.stop_if_running()
            if not gpt_stopped:
                raise PocError("실행 중인 GPT-SoVITS를 안전하게 중지하지 못했습니다.")
        if not chatterbox_was_running:
            await chatterbox_controller.start()
            chatterbox_started = True
        yield
    finally:
        stop_error: Exception | None = None
        if chatterbox_started:
            try:
                await chatterbox_controller.stop_if_running()
            except Exception as exc:  # 복구 실패를 숨기지 않습니다.
                stop_error = exc
        if gpt_stopped and stop_error is None:
            await gpt_controller.start()
        if stop_error is not None:
            raise PocError(
                "Chatterbox를 안전 종료하지 못해 GPT-SoVITS 재시작을 보류했습니다. "
                "두 GPU 엔진을 동시에 실행하지 말고 로그를 확인해 주세요."
            ) from stop_error


async def request_synthesis(
    *, reference: Path, profile: EmotionProfile, seed: int
) -> bytes:
    payload = {
        "text": profile.script,
        "reference_path": str(reference),
        "seed": seed,
        "exaggeration": profile.exaggeration,
        "speed": profile.speed,
        "phrase_pauses": False,
    }
    try:
        async with httpx.AsyncClient(timeout=360.0) as client:
            response = await client.post(f"{CHATTERBOX_URL}/synthesize", json=payload)
    except httpx.HTTPError as exc:
        raise PocError("Chatterbox worker 합성 요청에 실패했습니다.") from exc
    if response.status_code != 200:
        raise PocError(f"Chatterbox worker 오류: {response.text[:500]}")
    decode_pcm16_wav(response.content)
    return response.content


def write_listen_page(output_dir: Path, manifest: dict[str, object]) -> None:
    cards = []
    for item in manifest["outputs"]:  # type: ignore[index]
        cards.append(
            f"""<article><h2>{html.escape(str(item['emotion']))}</h2>
<p>{html.escape(str(item['script']))}</p>
<p class=meta>exaggeration {item['exaggeration']} · speed {item['speed']} · seed {item['seed']}</p>
<audio controls preload=metadata
 src=\"{html.escape(str(item['audio_file']))}\"></audio></article>"""
        )
    document = f"""<!doctype html><html lang=ko><meta charset=utf-8>
<meta name=viewport content=\"width=device-width,initial-scale=1\">
<title>{DISPLAY_NAME} 4감정 PoC</title>
<style>
body{{font-family:system-ui,sans-serif;max-width:920px;margin:32px auto;padding:0 18px;
background:#f6f7fb;color:#172033}}h1{{margin-bottom:8px}}.note,.meta{{color:#60708c}}
main{{display:grid;grid-template-columns:repeat(auto-fit,minmax(360px,1fr));gap:16px}}
article{{background:white;border:1px solid #dfe5ef;border-radius:16px;padding:18px}}
h2{{text-transform:capitalize;margin-top:0}}audio{{width:100%}}
</style>
<h1>{DISPLAY_NAME} 개인 음성 4감정 PoC</h1>
<p class=note>레지스트리에 연결되지 않은 독립 청취본입니다.
네 감정 모두 동일한 승인 normal 참고음과 seed를 사용했습니다.</p>
<main>{''.join(cards)}</main></html>"""
    (output_dir / "listen.html").write_text(document, encoding="utf-8")


async def generate(run_id: str, output_root: Path = OUTPUT_ROOT) -> Path:
    validate_profiles()
    reference = resolve_reference()
    output_dir = create_output_directory(output_root, run_id)
    settings = get_settings()
    gpt_controller = GptSovitsProcessController(
        base_url=settings.gpt_sovits_api_url,
        engine_python=settings.gpt_sovits_python,
        engine_root=PROJECT_ROOT / "vendor" / "GPT-SoVITS",
        inference_config=PROJECT_ROOT / "services" / "ai" / "config" / "gpt-sovits-v2pro.yaml",
        runtime_dir=PROJECT_ROOT / "storage" / "run",
        log_dir=PROJECT_ROOT / "storage" / "logs",
    )
    chatterbox_controller = ChatterboxWorkerController(
        base_url=CHATTERBOX_URL,
        project_root=PROJECT_ROOT,
        python_path=Path.home() / "miniforge3" / "envs" / "dtts-chatterbox" / "python.exe",
        runtime_dir=PROJECT_ROOT / "storage" / "run",
        log_dir=PROJECT_ROOT / "storage" / "logs",
    )
    outputs = []
    with GpuInferenceFileLock(GPU_LOCK_PATH):
        gpt_was_running = await endpoint_healthy(
            f"{settings.gpt_sovits_api_url.rstrip('/')}/openapi.json"
        )
        chatterbox_was_running = await endpoint_healthy(
            f"{CHATTERBOX_URL}/health", "v3"
        )
        async with safe_chatterbox_session(
            gpt_controller=gpt_controller,
            chatterbox_controller=chatterbox_controller,
            gpt_was_running=gpt_was_running,
            chatterbox_was_running=chatterbox_was_running,
        ):
            for emotion, profile in PROFILES.items():
                raw_audio = await request_synthesis(
                    reference=reference, profile=profile, seed=SEED
                )
                raw_path = output_dir / "raw" / f"{emotion}.wav"
                raw_path.write_bytes(raw_audio)
                waveform, sample_rate = decode_pcm16_wav(raw_audio)
                processed = apply_identity_safe_postprocessing(
                    waveform, sample_rate, profile
                )
                final_audio = encode_pcm16_wav(processed, sample_rate)
                final_path = output_dir / f"{emotion}.wav"
                final_path.write_bytes(final_audio)
                outputs.append(
                    {
                        "emotion": emotion,
                        "script": profile.script,
                        "seed": SEED,
                        "exaggeration": profile.exaggeration,
                        "speed": profile.speed,
                        "pitch_contour_semitones": list(
                            profile.pitch_contour_semitones
                        ),
                        "energy_curve": list(profile.energy_curve),
                        "raw_audio_file": raw_path.relative_to(output_dir).as_posix(),
                        "raw_sha256": sha256_file(raw_path),
                        "audio_file": final_path.relative_to(output_dir).as_posix(),
                        "sha256": sha256_file(final_path),
                        "wav": inspect_wav(final_audio),
                    }
                )

    manifest: dict[str, object] = {
        "schema_version": 1,
        "run_id": run_id,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "status": "candidate_only_not_registered",
        "voice": {
            "voice_id": VOICE_ID,
            "display_name": DISPLAY_NAME,
            "engine": "chatterbox-multilingual-v3",
            "reference_path": str(reference),
            "reference_sha256": REFERENCE_SHA256,
            "reference_policy": "normal/reference.wav only; no auxiliary or emotion reference",
        },
        "generation": {
            "profile_version": PROFILE_VERSION,
            "seed": SEED,
            "phrase_pauses": False,
            "postprocessing": {
                "continuous_pitch_limit_semitones": 0.4,
                "emotion_energy_envelope": True,
                "shared_compressor": {"threshold": 0.34, "ratio": 2.4},
                "edge_fade_ms": 18,
                "emotion_specific_formant_or_eq": False,
            },
            "profiles": {key: asdict(value) for key, value in PROFILES.items()},
        },
        "safety": {
            "gpu_lock_path": str(GPU_LOCK_PATH),
            "gpt_sovits_was_running": gpt_was_running,
            "chatterbox_was_running": chatterbox_was_running,
            "gpt_sovits_restored_in_finally": gpt_was_running,
            "output_refuses_overwrite": True,
            "registry_modified": False,
        },
        "outputs": outputs,
    }
    (output_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    write_listen_page(output_dir, manifest)
    return output_dir


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--run-id",
        default=datetime.now().strftime("byeongcheon-4emotion-%Y%m%d-%H%M%S"),
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    output = asyncio.run(generate(args.run_id))
    print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
