from __future__ import annotations

import asyncio
import re
import zlib
from pathlib import Path
from typing import Protocol

import httpx

from .chatterbox_engine import (
    ChatterboxWorkerController,
    ChatterboxWorkerEngine,
    GptSovitsController,
)
from .errors import EngineConnectionError, EngineResponseError
from .gpu_lock import GpuInferenceFileLock
from .models import PromptReference, TtsRequest
from .prosody import (
    auxiliary_reference_count,
    choose_split_method,
    get_inference_preset,
    normalize_korean_text,
    punctuation_pause_seconds,
    split_synthesis_text,
)
from .wav import (
    ensure_leading_silence,
    has_excessive_silence,
    has_waveform_artifacts,
    merge_wav_chunks,
    normalize_wav_loudness,
    normalize_wav_peak,
    trim_excessive_leading_silence,
    validate_wav,
    wav_duration_seconds,
)

_MODEL_WEIGHTS = {
    "v2": (
        "GPT_SoVITS/pretrained_models/gsv-v2final-pretrained/"
        "s1bert25hz-5kh-longer-epoch=12-step=369668.ckpt",
        "GPT_SoVITS/pretrained_models/gsv-v2final-pretrained/s2G2333k.pth",
    ),
    "v2pro": (
        "GPT_SoVITS/pretrained_models/s1v3.ckpt",
        "GPT_SoVITS/pretrained_models/v2Pro/s2Gv2Pro.pth",
    ),
    "v2pro_plus": (
        "GPT_SoVITS/pretrained_models/s1v3.ckpt",
        "GPT_SoVITS/pretrained_models/v2Pro/s2Gv2ProPlus.pth",
    ),
    "v4": (
        "GPT_SoVITS/pretrained_models/s1v3.ckpt",
        "GPT_SoVITS/pretrained_models/gsv-v4-pretrained/s2Gv4.pth",
    ),
}


def build_gpt_sovits_payload(
    request: TtsRequest,
    prompt: PromptReference,
    *,
    seed: int | None = None,
    text_is_normalized: bool = False,
) -> dict[str, object]:
    text = request.text if text_is_normalized else normalize_korean_text(request.text)
    preset = get_inference_preset(
        request.emotion_id, request.voice_id, request.emotion_strength
    )
    auxiliary_count = auxiliary_reference_count(
        request.emotion_id, request.emotion_strength
    )
    auxiliary_paths: list[str] = []
    if request.emotion_id.value != "normal" and prompt.identity_audio_path:
        # 감정 참고음이 달라져도 캐릭터의 일반 음색은 항상 정체성 앵커로 유지합니다.
        auxiliary_paths.append(prompt.identity_audio_path)
    auxiliary_paths.extend(prompt.auxiliary_audio_paths[:auxiliary_count])
    auxiliary_paths = list(dict.fromkeys(auxiliary_paths))
    return {
        "text": text,
        "text_lang": "ko",
        "ref_audio_path": prompt.audio_path,
        "aux_ref_audio_paths": auxiliary_paths,
        "prompt_lang": prompt.prompt_lang,
        "prompt_text": prompt.prompt_text,
        "speed_factor": request.speed,
        "top_k": preset.top_k,
        "top_p": preset.top_p,
        "temperature": preset.temperature,
        "repetition_penalty": preset.repetition_penalty,
        "text_split_method": choose_split_method(text),
        "fragment_interval": 0.15,
        "batch_size": 1,
        "split_bucket": False,
        "media_type": "wav",
        "streaming_mode": False,
        "parallel_infer": False,
        # 같은 캐릭터의 여러 조각이 같은 발성 성향을 유지하도록 고정합니다.
        "seed": (
            seed
            if seed is not None
            else _base_seed(request, prompt, text_is_normalized=text_is_normalized)
        ),
    }


def _base_seed(
    request: TtsRequest,
    prompt: PromptReference | None = None,
    *,
    text_is_normalized: bool = False,
) -> int:
    if prompt is not None and prompt.inference_seed is not None:
        return prompt.inference_seed
    strength_bucket = round(request.emotion_strength * 100)
    normalized_text = (
        request.text if text_is_normalized else normalize_korean_text(request.text)
    )
    return zlib.crc32(
        (
            f"{request.voice_id}:{request.emotion_id.value}:"
            f"{strength_bucket}:{normalized_text}"
        ).encode()
    )


def _retry_seed(
    request: TtsRequest, prompt: PromptReference, text: str, attempt: int
) -> int:
    material = f"{_base_seed(request, prompt)}:{attempt}:{text}".encode()
    return zlib.crc32(material)


def is_suspiciously_short(audio: bytes, text: str, speed: float) -> bool:
    """입력 분량 대비 명백히 짧은 WAV를 조기 EOS 결과로 판별합니다."""
    spoken_units = len(re.findall(r"[가-힣A-Za-z0-9]", text))
    if spoken_units < 10:
        return False
    # 초당 14자보다 빠른 낭독도 정상으로 인정하는 보수적인 하한입니다.
    minimum_seconds = spoken_units / (14.0 * speed)
    return wav_duration_seconds(audio) + 0.05 < minimum_seconds


def is_suspiciously_long(audio: bytes, text: str, speed: float) -> bool:
    """짧은 문장 뒤에 긴 잡음성 꼬리가 붙은 비정상 합성을 판별합니다."""
    spoken_units = len(re.findall(r"[가-힣A-Za-z0-9]", text))
    if spoken_units < 1:
        return False
    # 초당 두 글자보다 느린 낭독과 문장 앞뒤 여백까지 허용하는 보수적인 상한입니다.
    maximum_seconds = spoken_units / (2.0 * speed) + 3.0
    return wav_duration_seconds(audio) > maximum_seconds


def split_recovery_text(text: str) -> list[str]:
    """조기 종료된 한 문장을 가운데에 가까운 쉼표/어절 경계에서 둘로 나눕니다."""
    if len(text) < 16:
        return [text]

    midpoint = len(text) / 2
    boundaries = [match.end() for match in re.finditer(r"[,;:，；:]\s*|\s+", text)]
    valid = [index for index in boundaries if index >= 4 and len(text) - index >= 4]
    split_at = min(valid, key=lambda index: abs(index - midpoint)) if valid else len(text) // 2
    left = text[:split_at].strip()
    right = text[split_at:].strip()
    return [left, right] if left and right else [text]


class TtsEngine(Protocol):
    async def synthesize(self, request: TtsRequest, prompt: PromptReference) -> bytes: ...

    async def healthcheck(self) -> bool: ...


class GptSovitsHttpEngine:
    """Adapter for the official GPT-SoVITS api_v2.py HTTP API."""

    def __init__(
        self,
        base_url: str,
        timeout_seconds: float,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._timeout = httpx.Timeout(timeout_seconds)
        self._transport = transport
        # 시작 설정이 달라도 첫 요청에서 실제 대상 가중치와 반드시 동기화합니다.
        # 새 사용자 등록 음성은 화자 임베딩을 생성에 반영하는 V2Pro를 사용하고,
        # 기본 캐릭터는 기존 음질을 보존하기 위해 V2를 유지합니다.
        self._model_family: str | None = None
        # GTX 1660 SUPER 6GB에서는 여러 추론을 동시에 GPU에 올리지 않습니다.
        self._inference_lock = asyncio.Lock()

    async def synthesize(self, request: TtsRequest, prompt: PromptReference) -> bytes:
        normalized_text = normalize_korean_text(request.text)
        text_chunks = split_synthesis_text(normalized_text)
        audio_chunks: list[bytes] = []
        pauses: list[float] = []

        try:
            async with (
                self._inference_lock,
                httpx.AsyncClient(timeout=self._timeout, transport=self._transport) as client,
            ):
                await self._ensure_voice_model(client, request.voice_id, prompt)
                for chunk_index, text_chunk in enumerate(text_chunks):
                    recovered = await self._synthesize_checked(
                        client, request, prompt, text_chunk, depth=0
                    )
                    for recovery_index, audio in enumerate(recovered):
                        if audio_chunks:
                            if recovery_index > 0:
                                pauses.append(0.08)
                            else:
                                previous_text = text_chunks[chunk_index - 1]
                                pauses.append(
                                    punctuation_pause_seconds(
                                        previous_text,
                                        request.emotion_id,
                                        request.emotion_strength,
                                    )
                                )
                        audio_chunks.append(audio)
        except httpx.RequestError as exc:
            raise EngineConnectionError(
                "GPT-SoVITS is not reachable. Start its api_v2.py process first."
            ) from exc

        normalizer = normalize_wav_loudness if len(audio_chunks) > 1 else normalize_wav_peak
        merged = merge_wav_chunks(
            [normalizer(audio) for audio in audio_chunks], silence_seconds=pauses
        )
        # 조각별 무음 정리 이후 최종 파일에만 보호 여백을 붙여 문장 간 쉼은 바꾸지 않습니다.
        return ensure_leading_silence(merged)

    async def _ensure_voice_model(
        self, client: httpx.AsyncClient, voice_id: str, prompt: PromptReference
    ) -> None:
        if prompt.gpt_weights_path and prompt.sovits_weights_path:
            target = f"trained:{prompt.gpt_weights_path}:{prompt.sovits_weights_path}"
            gpt_weights = prompt.gpt_weights_path
            sovits_weights = prompt.sovits_weights_path
        else:
            family = prompt.model_family or (
                "v2pro" if voice_id.startswith("custom-") else "v2"
            )
            target = family
            gpt_weights, sovits_weights = _MODEL_WEIGHTS[family]
        if self._model_family == target:
            return

        self._model_family = None
        for endpoint, weights_path in (
            ("set_gpt_weights", gpt_weights),
            ("set_sovits_weights", sovits_weights),
        ):
            response = await client.get(
                f"{self._base_url}/{endpoint}", params={"weights_path": weights_path}
            )
            if response.status_code != 200:
                raise EngineResponseError(
                    f"GPT-SoVITS model switch failed with HTTP {response.status_code}: "
                    f"{response.text[:300]}"
                )
        self._model_family = target

    async def _request_chunk(
        self,
        client: httpx.AsyncClient,
        request: TtsRequest,
        prompt: PromptReference,
        text: str,
        attempt: int,
    ) -> bytes:
        chunk_request = request.model_copy(update={"text": text})
        seed = (
            _base_seed(request, prompt)
            if attempt == 0
            else _retry_seed(request, prompt, text, attempt)
        )
        payload = build_gpt_sovits_payload(
            chunk_request, prompt, seed=seed, text_is_normalized=True
        )
        response = await client.post(f"{self._base_url}/tts", json=payload)
        if response.status_code != 200:
            detail = response.text[:500]
            raise EngineResponseError(
                f"GPT-SoVITS failed with HTTP {response.status_code}: {detail}"
            )
        audio = response.content
        validate_wav(audio)
        return audio

    async def _synthesize_checked(
        self,
        client: httpx.AsyncClient,
        request: TtsRequest,
        prompt: PromptReference,
        text: str,
        depth: int,
    ) -> list[bytes]:
        for attempt in range(2):
            audio = await self._request_chunk(client, request, prompt, text, attempt)
            if (
                not is_suspiciously_short(audio, text, request.speed)
                and not is_suspiciously_long(audio, text, request.speed)
                and not has_excessive_silence(audio)
                and not has_waveform_artifacts(audio)
            ):
                return [trim_excessive_leading_silence(audio)]

        recovery_parts = split_recovery_text(text)
        if depth < 2 and recovery_parts != [text]:
            recovered: list[bytes] = []
            for part in recovery_parts:
                recovered.extend(
                    await self._synthesize_checked(client, request, prompt, part, depth + 1)
                )
            return recovered

        raise EngineResponseError(
            "GPT-SoVITS ended the sentence too early after automatic retries."
        )

    async def healthcheck(self) -> bool:
        try:
            async with httpx.AsyncClient(timeout=2.0) as client:
                response = await client.get(f"{self._base_url}/openapi.json")
        except httpx.RequestError:
            return False
        return response.status_code == 200

    def invalidate_model_cache(self) -> None:
        self._model_family = None


class HybridTtsEngine:
    """프로필 엔진에 따라 TTS를 라우팅하고 단일 GPU 사용을 보장합니다."""

    def __init__(
        self,
        *,
        gpt_sovits: GptSovitsHttpEngine,
        chatterbox: ChatterboxWorkerEngine,
        gpt_controller: GptSovitsController,
        chatterbox_controller: ChatterboxWorkerController,
        gpu_lock_path: Path,
    ) -> None:
        self._gpt_sovits = gpt_sovits
        self._chatterbox = chatterbox
        self._gpt_controller = gpt_controller
        self._chatterbox_controller = chatterbox_controller
        self._gpu_lock_path = gpu_lock_path

    async def synthesize(self, request: TtsRequest, prompt: PromptReference) -> bytes:
        lock = GpuInferenceFileLock(self._gpu_lock_path)
        acquire_task = asyncio.create_task(asyncio.to_thread(lock.acquire))
        try:
            await asyncio.shield(acquire_task)
        except asyncio.CancelledError:
            try:
                await acquire_task
            except Exception:
                pass
            else:
                await asyncio.to_thread(lock.release)
            raise
        try:
            if prompt.engine == "chatterbox-multilingual-v3":
                gpt_was_running = await self._gpt_controller.stop_if_running()
                try:
                    await self._chatterbox_controller.start()
                except Exception:
                    if gpt_was_running:
                        await self._gpt_controller.start()
                        self._gpt_sovits.invalidate_model_cache()
                    raise
                return await self._chatterbox.synthesize(request, prompt)

            chatterbox_was_running = await self._chatterbox_controller.stop_if_running()
            await self._gpt_controller.start()
            if chatterbox_was_running:
                self._gpt_sovits.invalidate_model_cache()
            return await self._gpt_sovits.synthesize(request, prompt)
        finally:
            await asyncio.to_thread(lock.release)

    async def healthcheck(self) -> bool:
        if await self._gpt_sovits.healthcheck():
            return True
        return await self._chatterbox.healthcheck()
