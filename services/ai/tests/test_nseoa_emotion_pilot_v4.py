from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import numpy as np
import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[3]


def load_script():
    path = PROJECT_ROOT / "scripts" / "generate-nseoa-emotion-pilot-v4.py"
    spec = importlib.util.spec_from_file_location("nseoa_emotion_pilot_v4", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


pilot = load_script()


def test_config_uses_natural_sentence_boundaries_and_protects_normal() -> None:
    config = pilot.load_config(
        PROJECT_ROOT / "services" / "ai" / "config" / "nseoa-emotion-pilot-v4-final.json"
    )
    assert config["provenance"]["approved_normal_sha256"].startswith("9aa9")
    assert all(
        len(phrases) == 2 for group in config["comparisons"].values() for phrases in group.values()
    )
    assert config["config_lineage"]["base_sha256"] == pilot.sha256_file(pilot.DEFAULT_CONFIG)
    assert all(
        max(abs(value) for value in profile["pitch_contour_semitones"]) <= 0.4
        for profile in config["emotions"].values()
    )


def test_continuous_pitch_contour_preserves_length_and_has_no_splice() -> None:
    source = np.sin(np.linspace(0, 80 * np.pi, 24000)).astype(np.float32)
    result = pilot.continuous_pitch_contour(source, [-0.2, 0.0, 0.2])
    assert len(result) == len(source)
    assert np.max(np.abs(np.diff(result))) < 0.1


def test_equal_power_join_is_continuous_and_20_to_40_ms() -> None:
    rate = 24000
    left = np.sin(np.linspace(0, 40 * np.pi, rate)).astype(np.float32) * 0.2
    right = np.sin(np.linspace(0, 35 * np.pi, rate)).astype(np.float32) * 0.2
    result, info = pilot.equal_power_join(left, right, rate, 30, 12)
    assert 20 <= info["crossfade_ms"] <= 40
    boundary = info["boundary_sample"]
    assert abs(float(result[boundary]) - float(result[boundary - 1])) < 0.1


def test_trim_edge_silence_keeps_small_boundary_margin() -> None:
    rate = 24000
    waveform = np.concatenate(
        (np.zeros(rate), np.ones(rate, dtype=np.float32) * 0.1, np.zeros(rate))
    )
    trimmed = pilot.trim_edge_silence(waveform, rate, keep_ms=2)
    assert 1.0 < len(trimmed) / rate < 1.01


def test_complete_sentence_alignment_limits_rms_adjustment() -> None:
    rate = 24000
    left = np.sin(np.linspace(0, 100 * np.pi, rate)).astype(np.float32) * 0.2
    right = np.sin(np.linspace(0, 100 * np.pi, rate)).astype(np.float32) * 0.05
    aligned, metrics = pilot.align_complete_sentences(
        [left, right], rate, {"match_sentence_rms_max_db": 3.0}
    )
    assert metrics["sentence_rms_adjustment_db"] == pytest.approx(3.0)
    assert len(aligned[1]) == len(right)


def test_locate_sentence_pause_finds_expected_energy_valley() -> None:
    rate = 24000
    waveform = np.ones(rate, dtype=np.float32) * 0.1
    waveform[9000:10000] = 0
    boundary = pilot.locate_sentence_pause(waveform, rate, "첫 문장입니다.", "둘째 문장입니다.")
    assert 9000 <= boundary <= 10000


@pytest.mark.parametrize(
    ("score", "expected"), [(0.8199, "failed"), (0.82, "manual_review"), (0.86, "passed")]
)
def test_identity_boundaries(score: float, expected: str) -> None:
    assert (
        pilot.LEGACY.classify_identity(score, {"fail_below": 0.82, "manual_review_below": 0.86})
        == expected
    )
