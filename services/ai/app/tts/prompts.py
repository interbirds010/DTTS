from __future__ import annotations

import json
from pathlib import Path

from pydantic import ValidationError

from .errors import PromptNotReadyError
from .models import EmotionId, PromptConfig, PromptReference, VoiceConfig, VoiceSummary


class PromptRegistry:
    def __init__(self, prompts_dir: Path) -> None:
        self._prompts_dir = prompts_dir.resolve()

    @property
    def voices_dir(self) -> Path:
        return self._prompts_dir / "voices"

    def resolve(self, voice_id: str, emotion_id: EmotionId) -> PromptReference:
        voice_dir = (self.voices_dir / voice_id).resolve()
        if self.voices_dir.resolve() not in voice_dir.parents:
            raise PromptNotReadyError("Voice profile must stay inside the voices directory.")

        voice_metadata_path = voice_dir / "voice.json"
        if voice_metadata_path.is_file():
            try:
                voice_config = VoiceConfig.model_validate_json(
                    voice_metadata_path.read_text(encoding="utf-8-sig")
                )
            except (OSError, ValidationError, json.JSONDecodeError) as exc:
                raise PromptNotReadyError(f"Invalid voice metadata: {voice_metadata_path}") from exc
        else:
            # Prompt-only fixtures and legacy profiles predate voice-level model metadata.
            voice_config = VoiceConfig(display_name=voice_id)

        supported_emotions = voice_config.supported_emotions
        if supported_emotions is not None and emotion_id not in supported_emotions:
            raise PromptNotReadyError(
                f"Voice {voice_id} does not support the {emotion_id.value} emotion."
            )

        if voice_config.conditioning_mode == "builtin":
            if voice_config.engine != "chatterbox-multilingual-v3":
                raise PromptNotReadyError(
                    "Built-in conditioning is only available for Chatterbox V3."
                )
            emotion_profile = voice_config.chatterbox_emotion_profiles.get(emotion_id)
            return PromptReference(
                voice_id=voice_id,
                emotion_id=emotion_id,
                audio_path=None,
                prompt_text="",
                prompt_lang="ko",
                is_custom=voice_config.is_custom,
                engine="chatterbox-multilingual-v3",
                conditioning_mode="builtin",
                inference_seed=(
                    emotion_profile.inference_seed
                    if emotion_profile is not None
                    else voice_config.inference_seed
                ),
                chatterbox_exaggeration=(
                    emotion_profile.exaggeration
                    if emotion_profile is not None
                    else voice_config.chatterbox_exaggeration
                ),
                chatterbox_cfg_weight=(
                    emotion_profile.cfg_weight
                    if emotion_profile is not None
                    else voice_config.chatterbox_cfg_weight
                ),
                chatterbox_temperature=(
                    emotion_profile.temperature
                    if emotion_profile is not None
                    else voice_config.chatterbox_temperature
                ),
                chatterbox_speed_multiplier=(
                    emotion_profile.speed_multiplier
                    if emotion_profile is not None
                    else 1.0
                ),
            )

        emotion_dir = voice_dir / emotion_id.value
        metadata_path = emotion_dir / "prompt.json"
        if not metadata_path.is_file():
            raise PromptNotReadyError(f"Missing prompt metadata: {metadata_path}")

        try:
            config = PromptConfig.model_validate_json(metadata_path.read_text(encoding="utf-8"))
        except (OSError, ValidationError, json.JSONDecodeError) as exc:
            raise PromptNotReadyError(f"Invalid prompt metadata: {metadata_path}") from exc

        audio_path = (emotion_dir / config.reference_file).resolve()
        if emotion_dir.resolve() not in audio_path.parents:
            raise PromptNotReadyError("Prompt audio must stay inside its emotion directory.")
        if not audio_path.is_file():
            raise PromptNotReadyError(f"Missing prompt audio: {audio_path}")

        auxiliary_audio_paths: list[str] = []
        for auxiliary_file in config.auxiliary_files:
            auxiliary_path = (emotion_dir / auxiliary_file).resolve()
            if emotion_dir.resolve() not in auxiliary_path.parents:
                raise PromptNotReadyError(
                    "Auxiliary prompt audio must stay inside its emotion directory."
                )
            if not auxiliary_path.is_file():
                raise PromptNotReadyError(f"Missing auxiliary prompt audio: {auxiliary_path}")
            auxiliary_audio_paths.append(str(auxiliary_path))

        identity_audio_path: str | None = None
        if emotion_id is not EmotionId.NORMAL:
            normal_dir = voice_dir / EmotionId.NORMAL.value
            normal_metadata_path = normal_dir / "prompt.json"
            if not normal_metadata_path.is_file():
                raise PromptNotReadyError(
                    f"Missing identity prompt metadata: {normal_metadata_path}"
                )
            try:
                normal_config = PromptConfig.model_validate_json(
                    normal_metadata_path.read_text(encoding="utf-8")
                )
            except (OSError, ValidationError, json.JSONDecodeError) as exc:
                raise PromptNotReadyError(
                    f"Invalid identity prompt metadata: {normal_metadata_path}"
                ) from exc
            identity_path = (normal_dir / normal_config.reference_file).resolve()
            if normal_dir.resolve() not in identity_path.parents:
                raise PromptNotReadyError(
                    "Identity prompt audio must stay inside the normal emotion directory."
                )
            if not identity_path.is_file():
                raise PromptNotReadyError(f"Missing identity prompt audio: {identity_path}")
            # 사용자 등록 음성은 네 감정이 동일한 원본을 공유하므로 같은 음원을
            # 주 참고음과 보조 참고음으로 중복 전달하지 않습니다.
            if not (
                config.source_ids
                and normal_config.source_ids
                and config.source_ids[0] == normal_config.source_ids[0]
            ):
                identity_audio_path = str(identity_path)

        model_family = voice_config.model_family
        if model_family is None and voice_config.training_kind == "zero_shot_v4":
            # 기존 V4 프로필은 당시 통과한 품질 결과와 모델을 그대로 보존합니다.
            model_family = "v4"
        elif model_family is None and voice_config.training_kind == "zero_shot_v2pro":
            model_family = "v2pro"
        elif model_family is None and voice_config.training_kind == "zero_shot_v2pro_plus":
            model_family = "v2pro_plus"

        return PromptReference(
            voice_id=voice_id,
            emotion_id=emotion_id,
            audio_path=str(audio_path),
            identity_audio_path=identity_audio_path,
            auxiliary_audio_paths=auxiliary_audio_paths,
            prompt_text=config.prompt_text.strip(),
            prompt_lang=config.prompt_lang,
            is_custom=voice_config.is_custom,
            engine=voice_config.engine or "gpt-sovits",
            model_family=model_family,
            gpt_weights_path=voice_config.gpt_weights_path,
            sovits_weights_path=voice_config.sovits_weights_path,
            inference_seed=voice_config.inference_seed,
        )

    def readiness(self, voice_id: str) -> tuple[list[EmotionId], list[EmotionId]]:
        configured: list[EmotionId] = []
        missing: list[EmotionId] = []
        for emotion_id in EmotionId:
            try:
                self.resolve(voice_id, emotion_id)
            except PromptNotReadyError:
                missing.append(emotion_id)
            else:
                configured.append(emotion_id)
        return configured, missing

    def list_voices(self) -> list[VoiceSummary]:
        if not self.voices_dir.is_dir():
            return []

        voices: list[VoiceSummary] = []
        for voice_dir in sorted(path for path in self.voices_dir.iterdir() if path.is_dir()):
            metadata_path = voice_dir / "voice.json"
            if not metadata_path.is_file():
                continue
            try:
                config = VoiceConfig.model_validate_json(
                    metadata_path.read_text(encoding="utf-8-sig")
                )
            except (OSError, ValidationError, json.JSONDecodeError):
                continue
            # 자동 등록 프로필은 실제 시험 합성을 통과하기 전까지 편집기에 노출하지 않습니다.
            # quality_verified가 없는 기존 수동 프로필의 호환성은 그대로 유지합니다.
            manually_approved = (
                config.manual_review_eligible is True
                and config.user_approved is True
                and config.manual_review_approved_at is not None
            )
            if config.training_kind in {
                "fine_tuned_v4",
                "zero_shot_v4",
                "zero_shot_v2pro",
                "zero_shot_v2pro_plus",
                "chatterbox_zero_shot_v3",
                "chatterbox_builtin_v3",
            } and (
                config.quality_verified is False and not manually_approved
            ):
                continue
            if config.training_kind in {
                "zero_shot_v4",
                "zero_shot_v2pro",
                "zero_shot_v2pro_plus",
                "chatterbox_zero_shot_v3",
                "chatterbox_builtin_v3",
            } and config.user_approved is False:
                continue
            configured, missing = self.readiness(voice_dir.name)
            voices.append(
                VoiceSummary(
                    voice_id=voice_dir.name,
                    display_name=config.display_name,
                    description=config.description,
                    language=config.language,
                    gender=config.gender,
                    tags=config.tags,
                    configured_emotions=configured,
                    missing_emotions=missing,
                    is_custom=config.is_custom,
                    created_at=config.created_at,
                    training_kind=config.training_kind,
                    engine=config.engine or "gpt-sovits",
                    quality_verified=config.quality_verified,
                    quality_score=config.quality_score,
                    pronunciation_score=config.pronunciation_score,
                    speaker_similarity=config.speaker_similarity,
                )
            )
        return voices
