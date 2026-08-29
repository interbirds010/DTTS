import base64
import json
from pathlib import Path

import pytest

from services.ai.app.tts.custom_voices import CustomVoiceError, CustomVoiceManager
from services.ai.app.tts.errors import PromptNotReadyError
from services.ai.app.tts.models import CustomVoiceCreate, EmotionId
from services.ai.app.tts.prompts import PromptRegistry
from services.ai.tests.wav_factory import make_wav


def write_normal_anchor(voice_dir: Path) -> Path:
    normal_dir = voice_dir / "normal"
    normal_dir.mkdir(parents=True, exist_ok=True)
    anchor = normal_dir / "reference.wav"
    anchor.write_bytes(make_wav())
    (normal_dir / "prompt.json").write_text(
        json.dumps({"prompt_text": "평소 목소리입니다.", "prompt_lang": "ko"}),
        encoding="utf-8",
    )
    return anchor


def test_registry_resolves_prompt_inside_emotion_directory(tmp_path: Path) -> None:
    emotion_dir = tmp_path / "voices" / "sample-voice" / "normal"
    emotion_dir.mkdir(parents=True)
    (emotion_dir / "reference.wav").write_bytes(make_wav())
    (emotion_dir / "prompt.json").write_text(
        json.dumps({"prompt_text": "안녕하세요.", "prompt_lang": "ko"}), encoding="utf-8"
    )

    prompt = PromptRegistry(tmp_path).resolve("sample-voice", EmotionId.NORMAL)

    assert prompt.voice_id == "sample-voice"
    assert prompt.prompt_text == "안녕하세요."
    assert Path(prompt.audio_path) == (emotion_dir / "reference.wav").resolve()


def test_registry_rejects_missing_audio(tmp_path: Path) -> None:
    emotion_dir = tmp_path / "voices" / "sample-voice" / "happy"
    emotion_dir.mkdir(parents=True)
    (emotion_dir / "prompt.json").write_text("{}", encoding="utf-8")

    with pytest.raises(PromptNotReadyError, match="Missing prompt audio"):
        PromptRegistry(tmp_path).resolve("sample-voice", EmotionId.HAPPY)


def test_registry_rejects_path_escape(tmp_path: Path) -> None:
    voice_dir = tmp_path / "voices" / "sample-voice"
    emotion_dir = voice_dir / "sad"
    emotion_dir.mkdir(parents=True)
    (voice_dir / "outside.wav").write_bytes(make_wav())
    (emotion_dir / "prompt.json").write_text(
        json.dumps({"reference_file": "../outside.wav"}), encoding="utf-8"
    )

    with pytest.raises(PromptNotReadyError, match="inside its emotion directory"):
        PromptRegistry(tmp_path).resolve("sample-voice", EmotionId.SAD)


def test_registry_resolves_auxiliary_references(tmp_path: Path) -> None:
    voice_dir = tmp_path / "voices" / "sample-voice"
    identity_anchor = write_normal_anchor(voice_dir)
    emotion_dir = voice_dir / "happy"
    emotion_dir.mkdir(parents=True)
    (emotion_dir / "reference.wav").write_bytes(make_wav())
    (emotion_dir / "auxiliary.wav").write_bytes(make_wav())
    (emotion_dir / "prompt.json").write_text(
        json.dumps({"prompt_text": "반가워요.", "auxiliary_files": ["auxiliary.wav"]}),
        encoding="utf-8",
    )

    prompt = PromptRegistry(tmp_path).resolve("sample-voice", EmotionId.HAPPY)

    assert prompt.identity_audio_path == str(identity_anchor.resolve())
    assert prompt.auxiliary_audio_paths == [str((emotion_dir / "auxiliary.wav").resolve())]


def test_registry_hides_trained_voice_until_quality_is_verified(tmp_path: Path) -> None:
    voice_dir = tmp_path / "voices" / "custom-trained-pending"
    write_normal_anchor(voice_dir)
    metadata = {
        "display_name": "검사 중인 목소리",
        "training_kind": "fine_tuned_v4",
        "quality_verified": False,
    }
    metadata_path = voice_dir / "voice.json"
    metadata_path.write_text(json.dumps(metadata), encoding="utf-8")

    registry = PromptRegistry(tmp_path)
    assert registry.list_voices() == []

    metadata["quality_verified"] = True
    metadata["quality_score"] = 0.91
    metadata["pronunciation_score"] = 0.94
    metadata["speaker_similarity"] = 0.82
    metadata["inference_seed"] = 137_541
    metadata_path.write_text(json.dumps(metadata), encoding="utf-8")
    voices = registry.list_voices()

    assert len(voices) == 1
    assert voices[0].quality_verified is True
    assert voices[0].quality_score == 0.91
    assert voices[0].pronunciation_score == 0.94
    assert voices[0].speaker_similarity == 0.82
    assert registry.resolve("custom-trained-pending", EmotionId.NORMAL).inference_seed == 137_541


def test_registry_hides_zero_shot_voice_until_user_approval(tmp_path: Path) -> None:
    voice_dir = tmp_path / "voices" / "custom-zero-shot-pending"
    write_normal_anchor(voice_dir)
    metadata = {
        "display_name": "확인 대기 목소리",
        "training_kind": "zero_shot_v2pro",
        "model_family": "v2pro",
        "quality_verified": True,
        "quality_score": 0.96,
        "user_approved": False,
    }
    metadata_path = voice_dir / "voice.json"
    metadata_path.write_text(json.dumps(metadata), encoding="utf-8")

    registry = PromptRegistry(tmp_path)
    assert registry.list_voices() == []

    metadata["user_approved"] = True
    metadata_path.write_text(json.dumps(metadata), encoding="utf-8")
    voices = registry.list_voices()

    assert [voice.voice_id for voice in voices] == ["custom-zero-shot-pending"]
    assert (
        registry.resolve("custom-zero-shot-pending", EmotionId.NORMAL).model_family
        == "v2pro"
    )


def test_registry_exposes_manually_reviewed_boundary_voice_only_after_approval(
    tmp_path: Path,
) -> None:
    voice_dir = tmp_path / "voices" / "custom-zero-shot-boundary"
    write_normal_anchor(voice_dir)
    metadata = {
        "display_name": "직접 검토한 목소리",
        "training_kind": "zero_shot_v2pro",
        "quality_verified": False,
        "manual_review_eligible": True,
        "user_approved": False,
    }
    metadata_path = voice_dir / "voice.json"
    metadata_path.write_text(json.dumps(metadata), encoding="utf-8")
    registry = PromptRegistry(tmp_path)

    assert registry.list_voices() == []

    metadata["user_approved"] = True
    metadata["manual_review_approved_at"] = "2026-08-27T00:00:00+00:00"
    metadata_path.write_text(json.dumps(metadata), encoding="utf-8")

    voices = registry.list_voices()
    assert [voice.voice_id for voice in voices] == ["custom-zero-shot-boundary"]
    assert voices[0].quality_verified is False


def test_registry_preserves_legacy_zero_shot_v4_family(tmp_path: Path) -> None:
    voice_dir = tmp_path / "voices" / "custom-zero-shot-v4"
    write_normal_anchor(voice_dir)
    (voice_dir / "voice.json").write_text(
        json.dumps(
            {
                "display_name": "기존 V4 목소리",
                "training_kind": "zero_shot_v4",
                "quality_verified": True,
                "user_approved": True,
            }
        ),
        encoding="utf-8",
    )

    prompt = PromptRegistry(tmp_path).resolve("custom-zero-shot-v4", EmotionId.NORMAL)

    assert prompt.model_family == "v4"


def test_registry_routes_approved_chatterbox_profile_to_v3_worker(tmp_path: Path) -> None:
    voice_dir = tmp_path / "voices" / "custom-chatterbox-v3"
    write_normal_anchor(voice_dir)
    (voice_dir / "voice.json").write_text(
        json.dumps(
            {
                "display_name": "Chatterbox 내 목소리",
                "training_kind": "chatterbox_zero_shot_v3",
                "engine": "chatterbox-multilingual-v3",
                "quality_verified": True,
                "user_approved": True,
            }
        ),
        encoding="utf-8",
    )
    registry = PromptRegistry(tmp_path)

    resolved = registry.resolve("custom-chatterbox-v3", EmotionId.NORMAL)
    listed = registry.list_voices()

    assert resolved.engine == "chatterbox-multilingual-v3"
    assert resolved.model_family is None
    assert [voice.voice_id for voice in listed] == ["custom-chatterbox-v3"]
    assert listed[0].engine == "chatterbox-multilingual-v3"
    assert listed[0].training_kind == "chatterbox_zero_shot_v3"


def test_registry_routes_builtin_chatterbox_profile_without_reference(tmp_path: Path) -> None:
    voice_dir = tmp_path / "voices" / "ntaeo"
    voice_dir.mkdir(parents=True)
    (voice_dir / "voice.json").write_text(
        json.dumps(
            {
                "display_name": "태오",
                "training_kind": "chatterbox_builtin_v3",
                "engine": "chatterbox-multilingual-v3",
                "conditioning_mode": "builtin",
                "supported_emotions": ["normal"],
                "inference_seed": 246814,
                "chatterbox_exaggeration": 0.9,
                "chatterbox_cfg_weight": 0.45,
                "chatterbox_temperature": 0.85,
                "quality_verified": True,
                "user_approved": True,
            }
        ),
        encoding="utf-8",
    )
    registry = PromptRegistry(tmp_path)

    resolved = registry.resolve("ntaeo", EmotionId.NORMAL)
    configured, missing = registry.readiness("ntaeo")

    assert resolved.audio_path is None
    assert resolved.conditioning_mode == "builtin"
    assert resolved.engine == "chatterbox-multilingual-v3"
    assert resolved.inference_seed == 246814
    assert resolved.chatterbox_exaggeration == 0.9
    assert resolved.chatterbox_cfg_weight == 0.45
    assert resolved.chatterbox_temperature == 0.85
    assert configured == [EmotionId.NORMAL]
    assert missing == [EmotionId.HAPPY, EmotionId.SAD, EmotionId.ANGRY]


def test_custom_voice_is_registered_for_every_emotion_and_can_be_deleted(
    tmp_path: Path,
) -> None:
    registry = PromptRegistry(tmp_path)
    manager = CustomVoiceManager(registry)
    request = CustomVoiceCreate(
        display_name="내 목소리",
        prompt_text="안녕하세요. 제 목소리를 등록합니다.",
        audio_base64=base64.b64encode(make_wav(frame_count=72_000)).decode("ascii"),
        consent_confirmed=True,
    )

    voice, duration = manager.create(request)

    assert voice.display_name == "내 목소리"
    assert voice.is_custom is True
    assert voice.configured_emotions == list(EmotionId)
    assert duration == 3.0
    resolved = registry.resolve(voice.voice_id, EmotionId.HAPPY)
    assert resolved.identity_audio_path is None
    assert resolved.model_family == "v2pro"

    manager.delete(voice.voice_id)

    assert all(item.voice_id != voice.voice_id for item in registry.list_voices())


def test_custom_voice_rejects_short_audio_and_builtin_deletion(tmp_path: Path) -> None:
    registry = PromptRegistry(tmp_path)
    manager = CustomVoiceManager(registry)
    request = CustomVoiceCreate(
        display_name="너무 짧음",
        prompt_text="짧은 녹음입니다.",
        audio_base64=base64.b64encode(make_wav()).decode("ascii"),
        consent_confirmed=True,
    )

    with pytest.raises(CustomVoiceError, match="3초에서 10초"):
        manager.create(request)

    too_long = request.model_copy(
        update={
            "display_name": "너무 긺",
            "audio_base64": base64.b64encode(make_wav(frame_count=240_024)).decode(
                "ascii"
            ),
        }
    )
    with pytest.raises(CustomVoiceError, match="3초에서 10초"):
        manager.create(too_long)

    builtin = tmp_path / "voices" / "sample-voice"
    builtin.mkdir(parents=True)
    (builtin / "voice.json").write_text(
        json.dumps({"display_name": "기본 음성"}), encoding="utf-8"
    )
    with pytest.raises(CustomVoiceError, match="기본 제공"):
        manager.delete("sample-voice")
