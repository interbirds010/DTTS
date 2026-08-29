from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[3]


def load_script():
    path = PROJECT_ROOT / "scripts" / "generate-final-8voices-emotion-v4.py"
    spec = importlib.util.spec_from_file_location("final_8voices_emotion_v4", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


expansion = load_script()


def test_config_has_exactly_8_voices_and_protected_sources() -> None:
    config = expansion.load_config(expansion.DEFAULT_CONFIG)
    assert len(config["voices"]) == 8
    assert config["voices"]["nseoa"]["reuse_v4"] is True
    assert set(expansion.approved_voices(config)) == set(config["voices"])


def test_recipe_keeps_95_percent_identity_anchor() -> None:
    base = {
        "ttl_weights": {"F1": 0.6, "F3": 0.4},
        "dp_weights": {"F1": 0.7, "F3": 0.3},
        "processing": {
            "formant_ratio": 1.0,
            "resonance_db": 0.0,
            "low_db": 0.0,
            "presence_db": 0.0,
            "high_db": 0.0,
        },
        "speed": 1.0,
    }
    profile = expansion.load_config(expansion.DEFAULT_CONFIG)["emotion_profiles"]["happy"]
    recipe = expansion.emotion_recipe(base, profile, "female")
    assert recipe["ttl_weights"]["F1"] == pytest.approx(0.57)
    assert recipe["ttl_weights"]["F2"] == pytest.approx(0.05)
    assert recipe["sentence_speeds"] == pytest.approx([0.98, 0.96])


def test_r2_only_regenerates_failed_character_slots() -> None:
    config = expansion.load_config(
        PROJECT_ROOT / "services" / "ai" / "config" / "final-8voices-emotion-v4-r2.json"
    )
    regenerate = config["correction"]["regenerate"]
    assert "nseoa" not in regenerate
    assert regenerate["nari"]["custom"] == ["angry"]
    assert sum(len(items) for groups in regenerate.values() for items in groups.values()) == 14


def test_r7_only_regenerates_three_user_reported_custom_slots() -> None:
    config = expansion.load_config(
        PROJECT_ROOT / "services" / "ai" / "config" / "final-8voices-emotion-v4-r7-continuity.json"
    )
    regenerate = config["correction"]["regenerate"]
    assert regenerate == {
        "nyuna": {"custom": ["happy"]},
        "ndoyoon": {"custom": ["happy", "angry"]},
    }


def test_single_sentence_dropout_gate_excludes_only_100_to_250_ms(
    tmp_path: Path,
) -> None:
    import numpy as np

    rate = 1000
    audio = np.ones(1400, dtype=np.float32) * 0.1
    audio[200:280] = 0
    audio[500:650] = 0
    audio[800:1100] = 0
    path = tmp_path / "dropout.wav"
    expansion.LEGACY.write_wav(path, audio, rate)
    result = expansion.single_sentence_dropout_metrics(
        path,
        {
            "allowed_unvoiced_ms_min": 100,
            "allowed_unvoiced_ms_max": 250,
            "word_like_dropout_ms_min": 40,
        },
    )
    assert result["passed"] is False
    assert result["word_like_internal_dropout_count"] == 1


@pytest.mark.parametrize(
    ("score", "expected"),
    [(0.8599, "passed"), (0.86, "warning"), (0.8999, "warning"), (0.90, "excluded")],
)
def test_collision_boundaries(score: float, expected: str) -> None:
    thresholds = {"warning_at": 0.86, "exclude_at": 0.90}
    assert expansion.classify_collision(score, thresholds) == expected
