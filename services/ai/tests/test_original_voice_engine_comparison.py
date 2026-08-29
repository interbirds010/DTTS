from __future__ import annotations

import importlib.util
import sys
import wave
from pathlib import Path
from types import ModuleType

import numpy as np
import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[3]


def load_script() -> ModuleType:
    path = PROJECT_ROOT / "scripts" / "compare-original-voice-engines.py"
    spec = importlib.util.spec_from_file_location("original_voice_engine_comparison", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


comparison = load_script()


def write_tone(path: Path, *, silence_seconds: float = 0.05) -> None:
    rate = 16_000
    silence = np.zeros(round(rate * silence_seconds), dtype=np.int16)
    tone = (np.sin(np.arange(rate) * 2 * np.pi * 220 / rate) * 8000).astype(np.int16)
    samples = np.concatenate((silence, tone, silence))
    with wave.open(str(path), "wb") as target:
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(rate)
        target.writeframes(samples.astype("<i2").tobytes())


def test_production_plan_has_exactly_32_comparison_keys() -> None:
    generator = comparison.load_script(
        PROJECT_ROOT / "scripts" / "generate-original-voice-emotions.py", "generator_test_ab"
    )
    _, _, plan = generator.build_generation_plan(comparison.DEFAULT_CONFIG)
    assert len(plan) == 32
    assert {(item["voice_id"], item["emotion_id"]) for item in plan} == {
        (voice_id, emotion) for voice_id in comparison.VOICE_IDS for emotion in comparison.EMOTIONS
    }


def test_wav_quality_checks_riff_pcm_duration_peak_and_silence(tmp_path: Path) -> None:
    path = tmp_path / "good.wav"
    write_tone(path)
    result = comparison.inspect_wav(path)
    assert result["riff_wave"] is True
    assert result["pcm"] is True
    assert result["passed"] is True
    assert result["duration_seconds"] > 1
    assert result["peak"] > 0.01
    assert result["leading_silence_seconds"] < 0.75


def test_excessive_edge_silence_fails_quality(tmp_path: Path) -> None:
    path = tmp_path / "silent-edge.wav"
    write_tone(path, silence_seconds=0.8)
    result = comparison.inspect_wav(path)
    assert result["passed"] is False
    assert any("무음" in issue for issue in result["issues"])


def test_run_directory_never_overwrites(tmp_path: Path) -> None:
    run_dir = comparison.prepare_run_directory(tmp_path, "keep")
    (run_dir / "keep.txt").write_text("보존", encoding="utf-8")
    with pytest.raises(FileExistsError, match="덮어쓸 수 없습니다"):
        comparison.prepare_run_directory(tmp_path, "keep")
