from __future__ import annotations

import importlib.util
import math
import sys
import wave
from array import array
from pathlib import Path
from types import ModuleType

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[3]


def load_script(filename: str) -> ModuleType:
    path = PROJECT_ROOT / "scripts" / filename
    module_name = filename.removesuffix(".py").replace("-", "_")
    spec = importlib.util.spec_from_file_location(module_name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


generator = load_script("generate-original-voice-candidates.py")
verifier = load_script("verify-original-voice-candidates.py")


def write_tone(
    path: Path,
    *,
    sample_rate: int = 24_000,
    channels: int = 1,
    amplitude: int = 10_000,
    leading_seconds: float = 0.1,
    tone_seconds: float = 1.0,
    trailing_seconds: float = 0.1,
) -> None:
    samples = array("h")
    for _ in range(round(leading_seconds * sample_rate)):
        samples.extend([0] * channels)
    for index in range(round(tone_seconds * sample_rate)):
        value = round(amplitude * math.sin(2 * math.pi * 440 * index / sample_rate))
        samples.extend([value] * channels)
    for _ in range(round(trailing_seconds * sample_rate)):
        samples.extend([0] * channels)
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as destination:
        destination.setnchannels(channels)
        destination.setsampwidth(2)
        destination.setframerate(sample_rate)
        destination.writeframes(samples.tobytes())


def test_original_voice_config_has_expected_one_to_one_presets() -> None:
    config = generator.load_config(generator.DEFAULT_CONFIG)
    mapping = {voice["id"]: voice["preset"] for voice in config["voices"]}

    assert mapping == {
        "nari": "F1",
        "nseoa": "F3",
        "nyuna": "F4",
        "njia": "F5",
        "nminjun": "M3",
        "njihoon": "M2",
        "ndoyoon": "M4",
        "nharam": "M5",
        "nbomi": "F2",
        "ntori": "M1",
    }
    assert config["generator"]["model_revision"] == generator.PINNED_MODEL_REVISION
    assert tuple(config["audition_tests"]) == generator.AUDITION_TESTS
    for voice in config["voices"]:
        assert tuple(voice["emotions"]) == generator.EMOTIONS
        assert all(
            item["text"] and item["speed"] and item["steps"]
            for item in voice["emotions"].values()
        )


def test_run_directory_rejects_traversal_prompts_and_nonempty_run(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="run-id"):
        generator.prepare_run_directory(tmp_path, "../escape")
    with pytest.raises(ValueError, match="prompts"):
        generator.prepare_run_directory(generator.PROMPTS_ROOT / "candidates", "safe-run")

    run_dir = generator.prepare_run_directory(tmp_path, "existing-run")
    (run_dir / "marker.txt").write_text("보존", encoding="utf-8")
    with pytest.raises(FileExistsError, match="덮어쓸 수 없습니다"):
        generator.prepare_run_directory(tmp_path, "existing-run")


def test_review_lists_relative_wav_links(tmp_path: Path) -> None:
    config = generator.load_config(generator.DEFAULT_CONFIG)
    review_path = generator.write_review(tmp_path, "review-run", config["voices"][:1])
    review = review_path.read_text(encoding="utf-8")

    assert "## 아리 (`nari`)" in review
    assert "Supertonic preset: `F1`" in review
    for emotion_id in generator.EMOTIONS:
        assert f"(nari/{emotion_id}/reference.wav)" in review
    assert "(nari/auditions/mixed.wav)" in review
    assert "(nari/auditions/long.wav)" in review


def test_wav_inspection_accepts_clean_pcm_and_reports_metrics(tmp_path: Path) -> None:
    wav_path = tmp_path / "nari" / "normal" / "reference.wav"
    write_tone(wav_path)

    result = verifier.inspect_wav(wav_path)

    assert result["passed"] is True
    assert result["issues"] == []
    assert result["wav"]["channels"] == 1
    assert result["wav"]["sample_width_bytes"] == 2
    assert result["wav"]["sample_rate_hz"] == 24_000
    assert result["wav"]["leading_silence_seconds"] == pytest.approx(0.1, abs=0.001)
    assert result["wav"]["trailing_silence_seconds"] == pytest.approx(0.1, abs=0.001)


def test_generator_postprocess_trims_edges_and_normalizes_peak(tmp_path: Path) -> None:
    wav_path = tmp_path / "reference.wav"
    write_tone(
        wav_path,
        amplitude=8_000,
        leading_seconds=0.9,
        trailing_seconds=0.9,
    )

    generator.postprocess_wav(wav_path)
    result = verifier.inspect_wav(wav_path)

    assert result["passed"] is True
    assert result["wav"]["leading_silence_seconds"] <= 0.081
    assert result["wav"]["trailing_silence_seconds"] <= 0.081
    assert result["wav"]["peak"] == pytest.approx(0.8, abs=0.001)


def test_wav_inspection_rejects_clipping_and_excessive_edge_silence(tmp_path: Path) -> None:
    wav_path = tmp_path / "nbomi" / "happy" / "reference.wav"
    write_tone(wav_path, amplitude=32_767, leading_seconds=0.8, trailing_seconds=0.8)

    result = verifier.inspect_wav(wav_path)

    assert result["passed"] is False
    assert result["wav"]["clipped_samples"] > 0
    assert any("앞 무음" in issue for issue in result["issues"])
    assert any("뒤 무음" in issue for issue in result["issues"])
    assert any("클리핑" in issue for issue in result["issues"])


def test_verify_run_fails_when_no_candidates_exist(tmp_path: Path) -> None:
    report = verifier.verify_run(tmp_path)

    assert report["passed"] is False
    assert report["summary"] == {"total": 1, "passed": 0, "failed": 1}
