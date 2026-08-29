from __future__ import annotations

import hashlib
import importlib.util
import json
import wave
from pathlib import Path

import pytest

from services.ai.app.tts.models import EmotionId
from services.ai.app.tts.prompts import PromptRegistry

PROJECT_ROOT = Path(__file__).resolve().parents[3]
VOICE_IDS = {
    "nari",
    "nseoa",
    "nyuna",
    "njia",
    "nminjun",
    "njihoon",
    "ndoyoon",
    "nharam",
}
DISPLAY_NAMES = {
    "nari": "아리",
    "nseoa": "서아",
    "nyuna": "유나",
    "njia": "지아",
    "nminjun": "민준",
    "njihoon": "지훈",
    "ndoyoon": "도윤",
    "nharam": "하람",
}


def load_registration_script():
    path = PROJECT_ROOT / "scripts/register-approved-original-voices.py"
    spec = importlib.util.spec_from_file_location("original_voice_registration", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def wav_duration(path: Path) -> float:
    with wave.open(str(path), "rb") as audio:
        return audio.getnframes() / audio.getframerate()


def test_approved_original_voices_are_registered_with_all_emotions() -> None:
    prompts_dir = PROJECT_ROOT / "services/ai/prompts"
    registry = PromptRegistry(prompts_dir)
    voices = {voice.voice_id: voice for voice in registry.list_voices()}

    assert voices.keys() >= VOICE_IDS
    for voice_id in VOICE_IDS:
        summary = voices[voice_id]
        assert summary.display_name == DISPLAY_NAMES[voice_id]
        assert summary.is_custom is False
        assert summary.engine == "gpt-sovits"
        assert summary.configured_emotions == list(EmotionId)
        assert summary.missing_emotions == []

        normal = registry.resolve(voice_id, EmotionId.NORMAL)
        assert normal.model_family == "v2"
        assert normal.identity_audio_path is None
        for emotion_id in (EmotionId.HAPPY, EmotionId.SAD, EmotionId.ANGRY):
            prompt = registry.resolve(voice_id, emotion_id)
            assert prompt.engine == "gpt-sovits"
            assert prompt.model_family == "v2"
            assert prompt.identity_audio_path == normal.audio_path
            assert Path(prompt.audio_path).is_file()


def test_registered_wavs_match_preserved_provenance_hashes() -> None:
    voices_dir = PROJECT_ROOT / "services/ai/prompts/voices"
    transformed_count = 0
    for voice_id in VOICE_IDS:
        voice_dir = voices_dir / voice_id
        metadata = json.loads((voice_dir / "voice.json").read_text(encoding="utf-8"))
        provenance = json.loads((voice_dir / "provenance.json").read_text(encoding="utf-8"))
        assert {"dtts-original", "DTTS 오리지널"} <= set(metadata["tags"])
        assert "신규" not in metadata["tags"]
        assert metadata["quality_verified"] is True
        assert metadata["user_approved"] is True
        for emotion_id in EmotionId:
            record = provenance["emotions"][emotion_id.value]
            installed = voice_dir / emotion_id.value / "reference.wav"
            source = PROJECT_ROOT / record["source_path"]
            assert sha256_file(installed) == record["registered_sha256"]
            assert sha256_file(source) == record["source_sha256"]
            installed_duration = wav_duration(installed)
            source_duration = wav_duration(source)
            transformation = record["transformation"]
            assert 3.0 <= installed_duration <= 10.0
            assert transformation["source_duration_seconds"] == pytest.approx(
                source_duration, abs=1e-6
            )
            assert transformation["installed_duration_seconds"] == pytest.approx(
                installed_duration, abs=1e-6
            )
            if source_duration > 10.0:
                transformed_count += 1
                assert transformation["transformed"] is True
                assert transformation["method"] == "ffmpeg-atempo"
                assert transformation["target_seconds"] == 9.75
                assert record["registered_sha256"] != record["source_sha256"]
            else:
                assert transformation == {
                    "transformed": False,
                    "method": "copy",
                    "source_duration_seconds": pytest.approx(source_duration, abs=1e-6),
                    "installed_duration_seconds": pytest.approx(
                        installed_duration, abs=1e-6
                    ),
                }
                assert record["registered_sha256"] == record["source_sha256"]

    assert transformed_count == 14


def test_taeo_is_registered_as_pc_only_builtin_chatterbox_voice() -> None:
    registry = PromptRegistry(PROJECT_ROOT / "services/ai/prompts")
    voices = {voice.voice_id: voice for voice in registry.list_voices()}

    summary = voices["ntaeo"]
    prompt = registry.resolve("ntaeo", EmotionId.NORMAL)

    assert summary.display_name == "태오"
    assert summary.engine == "chatterbox-multilingual-v3"
    assert summary.configured_emotions == list(EmotionId)
    assert summary.missing_emotions == []
    assert "PC 고품질 전용" in summary.tags
    assert prompt.conditioning_mode == "builtin"
    assert prompt.audio_path is None
    assert prompt.inference_seed == 246814
    assert prompt.chatterbox_exaggeration == 0.9

    happy = registry.resolve("ntaeo", EmotionId.HAPPY)
    sad = registry.resolve("ntaeo", EmotionId.SAD)
    angry = registry.resolve("ntaeo", EmotionId.ANGRY)
    assert (happy.inference_seed, happy.chatterbox_exaggeration) == (246824, 1.15)
    assert (sad.inference_seed, sad.chatterbox_exaggeration) == (246834, 0.3)
    assert (angry.inference_seed, angry.chatterbox_exaggeration) == (246844, 1.35)
    assert happy.chatterbox_speed_multiplier == 1.05
    assert sad.chatterbox_speed_multiplier == 0.9
    assert angry.chatterbox_speed_multiplier == 1.03


def test_registration_plan_refuses_to_overwrite_existing_voice(tmp_path: Path) -> None:
    registration = load_registration_script()
    source = registration.DEFAULT_SOURCE
    validation = registration.DEFAULT_VALIDATION
    (tmp_path / "nari").mkdir()

    with pytest.raises(registration.RegistrationError, match="덮어쓸 수 없습니다"):
        registration.build_registration_plan(source, validation, tmp_path)
