from __future__ import annotations

import base64
import binascii
import json
import os
import shutil
import wave
from array import array
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from sys import byteorder
from uuid import uuid4

from .models import CustomVoiceCreate, CustomVoiceUpdate, EmotionId, VoiceConfig, VoiceSummary
from .prompts import PromptRegistry

MIN_DURATION_SECONDS = 3.0
MAX_DURATION_SECONDS = 10.0
MAX_AUDIO_BYTES = 10 * 1024 * 1024


class CustomVoiceError(ValueError):
    pass


def decode_audio(value: str) -> bytes:
    try:
        audio = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise CustomVoiceError("음성 파일 인코딩이 올바르지 않습니다.") from exc
    if len(audio) > MAX_AUDIO_BYTES:
        raise CustomVoiceError("음성 파일은 10MB 이하여야 합니다.")
    return audio


def inspect_reference_wav(audio: bytes) -> float:
    try:
        with wave.open(BytesIO(audio), "rb") as source:
            channels = source.getnchannels()
            sample_width = source.getsampwidth()
            sample_rate = source.getframerate()
            frame_count = source.getnframes()
            compression = source.getcomptype()
            frames = source.readframes(frame_count)
    except (EOFError, wave.Error) as exc:
        raise CustomVoiceError("16-bit PCM WAV 파일만 등록할 수 있습니다.") from exc

    if compression != "NONE" or sample_width != 2:
        raise CustomVoiceError("16-bit PCM WAV 파일만 등록할 수 있습니다.")
    if channels != 1:
        raise CustomVoiceError("모노 WAV 파일을 사용해 주세요.")
    if sample_rate < 16_000 or sample_rate > 48_000:
        raise CustomVoiceError("샘플레이트는 16kHz에서 48kHz 사이여야 합니다.")
    duration = frame_count / sample_rate if sample_rate else 0
    if duration < MIN_DURATION_SECONDS or duration > MAX_DURATION_SECONDS:
        raise CustomVoiceError("음성 길이는 3초에서 10초 사이여야 합니다.")

    samples = array("h")
    samples.frombytes(frames)
    if byteorder == "big":
        samples.byteswap()
    if not samples or max(abs(sample) for sample in samples) < 64:
        raise CustomVoiceError("음성이 없거나 녹음 음량이 너무 작습니다.")
    clipped = sum(abs(sample) >= 32_760 for sample in samples)
    if clipped / len(samples) > 0.01:
        raise CustomVoiceError("소리가 심하게 찌그러진 녹음입니다. 입력 음량을 낮춰 주세요.")
    return round(duration, 3)


class CustomVoiceManager:
    def __init__(self, registry: PromptRegistry) -> None:
        self._registry = registry
        self._voices_dir = registry.voices_dir.resolve()

    def create(self, request: CustomVoiceCreate) -> tuple[VoiceSummary, float]:
        if not request.consent_confirmed:
            raise CustomVoiceError("본인 음성 또는 사용 허가를 받은 음성인지 확인해 주세요.")
        audio = decode_audio(request.audio_base64)
        duration = inspect_reference_wav(audio)
        self._voices_dir.mkdir(parents=True, exist_ok=True)

        voice_id = f"custom-{uuid4().hex[:12]}"
        target = self._voices_dir / voice_id
        temporary = self._voices_dir / f".{voice_id}.tmp"
        created_at = datetime.now(timezone.utc).isoformat()
        prompt_config = {
            "prompt_text": request.prompt_text,
            "prompt_lang": "ko",
            "reference_file": "reference.wav",
            "auxiliary_files": [],
            "source_ids": ["custom-shared-recording"],
        }
        voice_config = VoiceConfig(
            display_name=request.display_name,
            description="이 PC에 저장된 사용자 등록 목소리",
            language="ko",
            gender=None,
            tags=["내 목소리", "로컬"],
            is_custom=True,
            created_at=created_at,
            model_family="v2pro",
        )

        try:
            temporary.mkdir()
            (temporary / "voice.json").write_text(
                voice_config.model_dump_json(indent=2), encoding="utf-8"
            )
            for emotion_id in EmotionId:
                emotion_dir = temporary / emotion_id.value
                emotion_dir.mkdir()
                (emotion_dir / "reference.wav").write_bytes(audio)
                (emotion_dir / "prompt.json").write_text(
                    json.dumps(prompt_config, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8",
                )
            os.replace(temporary, target)
        except Exception:
            if temporary.is_dir():
                shutil.rmtree(temporary)
            raise

        voice = next(
            item for item in self._registry.list_voices() if item.voice_id == voice_id
        )
        return voice, duration

    def update_display_name(self, voice_id: str, request: CustomVoiceUpdate) -> VoiceSummary:
        target = (self._voices_dir / voice_id).resolve()
        if self._voices_dir not in target.parents:
            raise CustomVoiceError("목소리 경로가 올바르지 않습니다.")
        metadata_path = target / "voice.json"
        if not metadata_path.is_file():
            raise CustomVoiceError("등록된 목소리를 찾을 수 없습니다.")
        try:
            metadata = json.loads(metadata_path.read_text(encoding="utf-8-sig"))
            config = VoiceConfig.model_validate(metadata)
        except (OSError, ValueError) as exc:
            raise CustomVoiceError("목소리 정보를 읽을 수 없습니다.") from exc
        if not config.is_custom:
            raise CustomVoiceError("기본 제공 목소리의 이름은 변경할 수 없습니다.")

        metadata["display_name"] = request.display_name
        temporary = metadata_path.with_name(f".{metadata_path.name}.{uuid4().hex}.tmp")
        try:
            temporary.write_text(
                json.dumps(metadata, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            os.replace(temporary, metadata_path)
        finally:
            if temporary.is_file():
                temporary.unlink()

        try:
            return next(
                item for item in self._registry.list_voices() if item.voice_id == voice_id
            )
        except StopIteration as exc:
            raise CustomVoiceError("변경한 목소리를 목록에서 확인할 수 없습니다.") from exc

    def delete(self, voice_id: str) -> None:
        target = (self._voices_dir / voice_id).resolve()
        if self._voices_dir not in target.parents:
            raise CustomVoiceError("목소리 경로가 올바르지 않습니다.")
        metadata_path = target / "voice.json"
        if not metadata_path.is_file():
            raise CustomVoiceError("등록된 목소리를 찾을 수 없습니다.")
        try:
            config = VoiceConfig.model_validate_json(
                metadata_path.read_text(encoding="utf-8-sig")
            )
        except (OSError, ValueError) as exc:
            raise CustomVoiceError("목소리 정보를 읽을 수 없습니다.") from exc
        if not config.is_custom:
            raise CustomVoiceError("기본 제공 목소리는 삭제할 수 없습니다.")
        shutil.rmtree(target)
        if config.training_kind == "fine_tuned_v4" and config.gpt_weights_path:
            models_dir = Path(config.gpt_weights_path).resolve().parent
            session_dir = models_dir.parent
            if (
                models_dir.name == "models"
                and session_dir.name.startswith("training-")
                and session_dir.parent.name == "voice-training"
                and (session_dir / "session.json").is_file()
            ):
                shutil.rmtree(session_dir)
