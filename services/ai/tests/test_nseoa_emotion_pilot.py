from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import numpy as np
import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[3]


def load_script() -> ModuleType:
    path = PROJECT_ROOT / "scripts" / "generate-nseoa-emotion-pilot.py"
    spec = importlib.util.spec_from_file_location("nseoa_emotion_pilot", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


pilot = load_script()


def test_production_config_keeps_strong_identity_anchor_and_provenance() -> None:
    config = pilot.load_config(pilot.DEFAULT_CONFIG)
    assert tuple(config["emotions"]) == pilot.GENERATED_EMOTIONS
    assert all(profile["anchor_ratio"] >= 0.85 for profile in config["emotions"].values())
    assert (
        pilot.sha256_file(pilot.resolve_project_path(config["provenance"]["approved_normal_wav"]))
        == config["provenance"]["approved_normal_sha256"]
    )


@pytest.mark.parametrize(
    ("score", "expected"),
    [(0.819999, "failed"), (0.82, "manual_review"), (0.859999, "manual_review"), (0.86, "passed")],
)
def test_identity_boundaries(score: float, expected: str) -> None:
    assert (
        pilot.classify_identity(score, {"fail_below": 0.82, "manual_review_below": 0.86})
        == expected
    )


def test_pairwise_gate_requires_three_changed_features() -> None:
    left = {
        "f0_median_hz": 200.0,
        "f0_range_hz": 80.0,
        "duration_seconds": 10.0,
        "rms_dbfs": -22.0,
        "pause_ratio": 0.1,
        "spectral_centroid_hz": 1800.0,
        "terminal_f0_slope_hz_per_second": 5.0,
    }
    right = {**left, "f0_median_hz": 220.0, "duration_seconds": 12.0, "rms_dbfs": -19.0}
    minimums = {
        "minimum_changed_features": 3,
        "f0_median_relative": 0.025,
        "f0_range_relative": 0.08,
        "duration_relative": 0.05,
        "rms_db": 0.8,
        "pause_ratio": 0.012,
        "spectral_centroid_relative": 0.035,
        "terminal_slope_hz_per_second": 4.0,
    }
    result = pilot.pairwise_features(left, right, minimums)
    assert result["passed"] is True
    assert result["changed_features"] == 3


def test_gain_envelope_is_not_uniform_volume_change() -> None:
    waveform = np.ones(1000, dtype=np.float32)
    result = pilot.apply_gain_envelope(waveform, 2.0)
    assert result[100] != pytest.approx(result[500])
    assert result[-1] != pytest.approx(result[500])


def test_v2_overlay_adds_compression_without_changing_provenance() -> None:
    config = pilot.load_config(
        PROJECT_ROOT / "services" / "ai" / "config" / "nseoa-emotion-pilot-v2.json"
    )
    assert config["emotions"]["happy"]["compression_drive"] == 1.45
    assert config["emotions"]["angry"]["compression_drive"] == 2.2
    assert config["provenance"]["approved_normal_sha256"].startswith("9aa9")
    assert config["config_lineage"]["base_path"].endswith("nseoa-emotion-pilot-v1.json")


def test_run_directory_refuses_overwrite(tmp_path: Path) -> None:
    run_dir = pilot.prepare_run_directory(tmp_path, "keep")
    (run_dir / "keep.txt").write_text("보존", encoding="utf-8")
    with pytest.raises(FileExistsError):
        pilot.prepare_run_directory(tmp_path, "keep")
