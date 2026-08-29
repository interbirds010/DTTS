from __future__ import annotations

import importlib.util
import json
import re
import sys
import wave
from pathlib import Path
from types import ModuleType
from urllib.parse import unquote

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[3]


def load_script() -> ModuleType:
    path = PROJECT_ROOT / "scripts" / "validate-original-voice-emotions.py"
    spec = importlib.util.spec_from_file_location("original_voice_emotions", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


validator = load_script()


def write_wav(path: Path, marker: int) -> None:
    with wave.open(str(path), "wb") as target:
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(16_000)
        target.writeframes(marker.to_bytes(2, "little", signed=True) * 160)


def write_mapping(tmp_path: Path) -> tuple[Path, list[Path]]:
    paths: list[Path] = []
    voices = []
    marker = 1
    for voice_id in validator.VOICE_IDS:
        emotions = {}
        for emotion in validator.EMOTIONS:
            wav_path = tmp_path / f"{voice_id}-{emotion}.wav"
            write_wav(wav_path, marker)
            marker += 1
            paths.append(wav_path)
            emotions[emotion] = wav_path.name
        voices.append(
            {"voice_id": voice_id, "display_name": voice_id, "emotions": emotions}
        )
    mapping = tmp_path / "mapping.json"
    mapping.write_text(json.dumps({"voices": voices}), encoding="utf-8")
    return mapping, paths


@pytest.mark.parametrize(
    ("score", "expected"),
    [
        (0.749999, "failed"),
        (0.75, "manual_review"),
        (0.819999, "manual_review"),
        (0.82, "passed"),
    ],
)
def test_identity_threshold_boundaries(score: float, expected: str) -> None:
    assert validator.classify_identity(score, 0.75, 0.82) == expected


@pytest.mark.parametrize(
    ("score", "expected"),
    [
        (0.859999, "passed"),
        (0.86, "manual_review"),
        (0.899999, "manual_review"),
        (0.90, "excluded"),
    ],
)
def test_collision_threshold_boundaries(score: float, expected: str) -> None:
    assert validator.classify_collision(score, 0.86, 0.90) == expected


def test_mapping_requires_exactly_32_distinct_wavs(tmp_path: Path) -> None:
    mapping_path, _ = write_mapping(tmp_path)
    raw = json.loads(mapping_path.read_text(encoding="utf-8"))
    raw["voices"][1]["emotions"]["happy"] = raw["voices"][0]["emotions"]["normal"]
    mapping_path.write_text(json.dumps(raw), encoding="utf-8")

    with pytest.raises(validator.EmotionValidationError, match="32개"):
        validator.load_emotion_mapping(mapping_path)


def test_validation_writes_48_identity_and_112_collision_pairs_read_only(
    tmp_path: Path,
) -> None:
    mapping_path, paths = write_mapping(tmp_path)
    before = {path: path.read_bytes() for path in paths}

    class FakeVerifier:
        @staticmethod
        def embedding(wav_path: Path) -> str:
            return wav_path.stem

        @staticmethod
        def similarity(left: str, right: str) -> float:
            left_voice, left_emotion = left.rsplit("-", 1)
            right_voice, right_emotion = right.rsplit("-", 1)
            if left_voice == right_voice:
                pair = {left_emotion, right_emotion}
                if pair == {"normal", "angry"} and left_voice == "nari":
                    return 0.74
                if pair == {"normal", "sad"} and left_voice == "nseoa":
                    return 0.80
                return 0.88
            if left_emotion == right_emotion and {left_voice, right_voice} == {
                "nari",
                "nseoa",
            }:
                return 0.90
            return 0.40

    manifest_path = validator.validate_emotion_set(
        mapping_path, tmp_path / "results", "emotion-run", FakeVerifier()
    )
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    assert manifest["passed"] is False
    assert manifest["summary"]["identity_total"] == 48
    assert manifest["summary"]["identity_normal_anchor_total"] == 24
    assert manifest["summary"]["identity_failed"] == 1
    assert manifest["summary"]["identity_manual_review"] == 1
    assert manifest["summary"]["collision_total"] == 112
    assert manifest["summary"]["collision_excluded"] == 4
    assert (manifest_path.parent / "comparison.md").is_file()
    listening_path = manifest_path.parent / "listen.html"
    assert listening_path.is_file()
    audio_sources = re.findall(
        r'<audio controls preload="none" src="([^"]+)"',
        listening_path.read_text(encoding="utf-8"),
    )
    assert len(audio_sources) == 32
    assert all(
        (listening_path.parent / Path(unquote(source))).resolve().is_file()
        for source in audio_sources
    )
    assert all(path.read_bytes() == content for path, content in before.items())
    assert manifest["input"]["read_only_verified"] is True


def test_invalid_threshold_order_is_rejected() -> None:
    with pytest.raises(validator.EmotionValidationError, match="경고 기준"):
        validator.validate_thresholds(0.82, 0.75, 0.86, 0.90)
