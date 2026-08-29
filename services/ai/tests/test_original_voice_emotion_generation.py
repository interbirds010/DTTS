from __future__ import annotations

import importlib.util
import json
import sys
import wave
from pathlib import Path
from types import ModuleType

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[3]


def load_script() -> ModuleType:
    path = PROJECT_ROOT / "scripts" / "generate-original-voice-emotions.py"
    spec = importlib.util.spec_from_file_location("original_voice_emotions", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


generator = load_script()


def test_production_config_builds_exact_identity_preserving_32_item_plan() -> None:
    config, selection_path, plan = generator.build_generation_plan(generator.DEFAULT_CONFIG)

    assert selection_path.name == "final-8voices-selected-20260828.json"
    assert len(plan) == 32
    assert {item["voice_id"] for item in plan} == {
        "nari", "nseoa", "nyuna", "njia", "nminjun", "njihoon", "ndoyoon", "nharam"
    }
    assert {item["emotion_id"] for item in plan} == set(generator.EMOTIONS)
    for voice_id in {item["voice_id"] for item in plan}:
        variants = [item for item in plan if item["voice_id"] == voice_id]
        assert len(variants) == 4
        assert all(item["ttl_weights"] == variants[0]["ttl_weights"] for item in variants)
        assert all(item["dp_weights"] == variants[0]["dp_weights"] for item in variants)
        assert all(item["processing"] == variants[0]["processing"] for item in variants)
        assert all(
            item["source_wav_sha256"] == variants[0]["source_wav_sha256"]
            for item in variants
        )
    assert tuple(config["emotions"]) == generator.EMOTIONS


def test_config_rejects_identity_changing_emotion_range(tmp_path: Path) -> None:
    config = json.loads(generator.DEFAULT_CONFIG.read_text(encoding="utf-8"))
    config["emotions"]["happy"]["speed_multiplier"] = 1.20
    path = tmp_path / "unsafe.json"
    path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")

    with pytest.raises(generator.EmotionGenerationError, match="화자 보존 범위"):
        generator.load_config(path)


@pytest.mark.parametrize(
    ("score", "expected"),
    [(0.7999, "failed"), (0.80, "manual_review"), (0.8599, "manual_review"), (0.86, "passed")],
)
def test_identity_similarity_boundaries(score: float, expected: str) -> None:
    assert generator.classify_identity(score, 0.80, 0.86) == expected


def test_run_directory_refuses_overwrite_and_prompt_destination(tmp_path: Path) -> None:
    run_dir = generator.prepare_run_directory(tmp_path, "emotion-run")
    (run_dir / "keep.txt").write_text("보존", encoding="utf-8")
    with pytest.raises(FileExistsError, match="덮어쓸 수 없습니다"):
        generator.prepare_run_directory(tmp_path, "emotion-run")
    with pytest.raises(generator.EmotionGenerationError, match="prompt"):
        generator.prepare_run_directory(generator.PROMPTS_ROOT, "blocked")


def test_wav_metadata_requires_pcm_mono_and_minimum_duration(tmp_path: Path) -> None:
    path = tmp_path / "short.wav"
    with wave.open(str(path), "wb") as target:
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(16_000)
        target.writeframes(b"\0\0" * 100)
    with pytest.raises(generator.EmotionGenerationError, match="PCM WAV"):
        generator.wav_metadata(path)
