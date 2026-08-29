from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import numpy as np
import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[3]


def load_script() -> ModuleType:
    path = PROJECT_ROOT / "scripts" / "generate-original-voice-pilot-candidates.py"
    spec = importlib.util.spec_from_file_location("original_voice_pilot", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


pilot = load_script()


def test_pilot_config_contains_only_approved_voices_and_multi_style_candidates() -> None:
    config = pilot.load_config(pilot.DEFAULT_CONFIG)

    assert tuple(voice["id"] for voice in config["voices"]) == pilot.APPROVED_VOICES
    assert config["generator"]["model_revision"] == pilot.PINNED_REVISION
    assert config["generator"]["seed"] == 20260827
    for voice in config["voices"]:
        assert 4 <= len(voice["candidates"]) <= 6
        for candidate in voice["candidates"]:
            assert len(candidate["ttl_weights"]) >= 2
            assert len(candidate["dp_weights"]) >= 2
            assert sum(candidate["ttl_weights"].values()) == pytest.approx(1.0)
            assert sum(candidate["dp_weights"].values()) == pytest.approx(1.0)
            assert candidate["rhythm"]["pause_seconds"] > 0
            assert candidate["processing"]["formant_ratio"] != 0


@pytest.mark.parametrize("invalid_seed", [None, True, -1, 2**32, 1.5, "20260827"])
def test_config_rejects_missing_or_invalid_seed(tmp_path: Path, invalid_seed: object) -> None:
    config = json.loads(pilot.DEFAULT_CONFIG.read_text(encoding="utf-8"))
    if invalid_seed is None:
        config["generator"].pop("seed")
    else:
        config["generator"]["seed"] = invalid_seed
    path = tmp_path / "invalid-seed.json"
    path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")

    with pytest.raises(pilot.PilotConfigError, match="seed"):
        pilot.load_config(path)


def write_config(tmp_path: Path, config: dict[str, object], name: str = "config.json") -> Path:
    path = tmp_path / name
    path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    return path


def test_default_config_keeps_standard_weight_policy() -> None:
    config = pilot.load_config(pilot.DEFAULT_CONFIG)

    assert "allow_style_extrapolation" not in config["generator"]
    assert pilot.style_weight_policy(config["generator"]) == {
        "enabled": False,
        "minimum_weight": 0.05,
        "maximum_weight": 0.8,
        "maximum_absolute_weight": 0.8,
        "sum_target": 1.0,
        "minimum_presets": 2,
        "maximum_presets": 4,
    }


def test_config_allows_bounded_style_extrapolation_only_when_opted_in(
    tmp_path: Path,
) -> None:
    config = json.loads(pilot.DEFAULT_CONFIG.read_text(encoding="utf-8"))
    candidate = config["voices"][0]["candidates"][0]
    candidate["ttl_weights"] = {"F1": 1.35, "F2": -0.35}
    candidate["dp_weights"] = {"F3": -0.2, "F4": 1.2}

    with pytest.raises(pilot.PilotConfigError, match="0.05~0.8"):
        pilot.load_config(write_config(tmp_path, config, "missing.json"))

    config["generator"]["allow_style_extrapolation"] = False
    with pytest.raises(pilot.PilotConfigError, match="0.05~0.8"):
        pilot.load_config(write_config(tmp_path, config, "disabled.json"))

    config["generator"]["allow_style_extrapolation"] = True
    loaded = pilot.load_config(write_config(tmp_path, config, "enabled.json"))

    assert pilot.style_weight_policy(loaded["generator"]) == {
        "enabled": True,
        "minimum_weight": -0.35,
        "maximum_weight": 1.35,
        "maximum_absolute_weight": 1.35,
        "sum_target": 1.0,
        "minimum_presets": 2,
        "maximum_presets": 4,
    }


@pytest.mark.parametrize(
    ("weights", "message"),
    [
        ({"F1": 1.36, "F2": -0.36}, "-0.35~1.35"),
        ({"F1": 1.2, "F2": -0.1}, "합은 1"),
        ({"F1": True, "F2": 0.0}, "-0.35~1.35"),
    ],
)
def test_extrapolation_rejects_out_of_range_invalid_type_and_wrong_sum(
    tmp_path: Path, weights: dict[str, object], message: str
) -> None:
    config = json.loads(pilot.DEFAULT_CONFIG.read_text(encoding="utf-8"))
    config["generator"]["allow_style_extrapolation"] = True
    config["voices"][0]["candidates"][0]["ttl_weights"] = weights

    with pytest.raises(pilot.PilotConfigError, match=message):
        pilot.load_config(write_config(tmp_path, config))


@pytest.mark.parametrize("invalid", [None, 1, "true", [], {}])
def test_config_rejects_non_boolean_extrapolation_flag(
    tmp_path: Path, invalid: object
) -> None:
    config = json.loads(pilot.DEFAULT_CONFIG.read_text(encoding="utf-8"))
    config["generator"]["allow_style_extrapolation"] = invalid

    with pytest.raises(pilot.PilotConfigError, match="boolean"):
        pilot.load_config(write_config(tmp_path, config))


def test_synthesis_seed_is_repeatable_and_namespaced(tmp_path: Path) -> None:
    class RandomLatentTTS:
        sample_rate = 100

        @staticmethod
        def synthesize(*_args: object, **_kwargs: object) -> tuple[np.ndarray, int]:
            return np.random.randn(12).astype(np.float32), RandomLatentTTS.sample_rate

    args = (
        RandomLatentTTS(),
        object(),
        ["첫 문장", "둘째 문장"],
        {"speed": 1.0, "pause_seconds": 0.1, "cadence": 1.0},
        10,
        "ko",
        20260827,
    )
    first = pilot.synthesize_with_rhythm(*args, "candidate:nari:clear-bubble")
    repeated = pilot.synthesize_with_rhythm(*args, "candidate:nari:clear-bubble")
    different = pilot.synthesize_with_rhythm(*args, "candidate:nari:friendly-spark")

    np.testing.assert_array_equal(first, repeated)
    assert not np.array_equal(first, different)
    first_path = tmp_path / "first.wav"
    repeated_path = tmp_path / "repeated.wav"
    pilot._write_wav(first_path, first, RandomLatentTTS.sample_rate)
    pilot._write_wav(repeated_path, repeated, RandomLatentTTS.sample_rate)
    assert first_path.read_bytes() == repeated_path.read_bytes()
    assert (
        pilot.stable_numpy_seed(
            20260827, "candidate:nari:clear-bubble", "segment:0"
        )
        == 2514319376
    )
    assert pilot.stable_numpy_seed(20260827, "baseline:F1", "segment:0") != (
        pilot.stable_numpy_seed(20260827, "candidate:nari:clear-bubble", "segment:0")
    )


def test_run_directory_cannot_escape_or_write_to_prompts(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="run-id"):
        pilot.prepare_run_directory(tmp_path, "../escape")
    with pytest.raises(ValueError, match="prompts"):
        pilot.prepare_run_directory(pilot.PROMPTS_ROOT / "pilot", "safe-run")

    run_dir = pilot.prepare_run_directory(tmp_path, "pilot-run")
    (run_dir / "keep.txt").write_text("기존 결과", encoding="utf-8")
    with pytest.raises(FileExistsError, match="덮어쓸 수 없습니다"):
        pilot.prepare_run_directory(tmp_path, "pilot-run")


def test_blend_style_combines_ttl_and_dp_independently() -> None:
    styles = {
        "F1": SimpleNamespace(ttl=np.array([[1.0, 3.0]]), dp=np.array([[2.0, 4.0]])),
        "F3": SimpleNamespace(ttl=np.array([[5.0, 7.0]]), dp=np.array([[6.0, 8.0]])),
    }

    blended = pilot.blend_style(
        styles,
        {"F1": 0.75, "F3": 0.25},
        {"F1": 0.25, "F3": 0.75},
        lambda ttl, dp: SimpleNamespace(ttl=ttl, dp=dp),
    )

    np.testing.assert_allclose(blended.ttl, [[2.0, 4.0]])
    np.testing.assert_allclose(blended.dp, [[5.0, 7.0]])
    assert blended.ttl.dtype == np.float32
    assert blended.dp.dtype == np.float32


def test_character_processing_changes_resonance_and_keeps_safe_peak() -> None:
    sample_rate = 24_000
    time = np.arange(sample_rate, dtype=np.float32) / sample_rate
    waveform = 0.3 * np.sin(2 * np.pi * 220 * time) + 0.1 * np.sin(2 * np.pi * 1500 * time)
    settings = {
        "formant_ratio": 1.04,
        "resonance_db": 2.0,
        "low_db": -1.0,
        "presence_db": 1.5,
        "high_db": 0.5,
    }

    processed = pilot.apply_character_processing(waveform, sample_rate, settings)

    assert processed.dtype == np.float32
    assert len(processed) == len(waveform)
    assert np.max(np.abs(processed)) == pytest.approx(0.8, abs=1e-5)
    assert not np.allclose(processed, waveform)
    assert np.isfinite(pilot.acoustic_fingerprint(processed, sample_rate)).all()


def test_character_processing_trims_long_edges_with_first_sound_padding() -> None:
    sample_rate = 24_000
    silence = np.zeros(sample_rate, dtype=np.float32)
    time = np.arange(sample_rate, dtype=np.float32) / sample_rate
    tone = 0.3 * np.sin(2 * np.pi * 220 * time)
    waveform = np.concatenate((silence, tone, silence))
    settings = {
        "formant_ratio": 1.0,
        "resonance_db": 0.0,
        "low_db": 0.0,
        "presence_db": 0.0,
        "high_db": 0.0,
    }

    processed = pilot.apply_character_processing(waveform, sample_rate, settings)

    assert len(processed) < len(waveform)
    assert len(processed) >= sample_rate
    first_active = int(np.flatnonzero(np.abs(processed) >= pilot.EDGE_SILENCE_THRESHOLD)[0])
    assert first_active / sample_rate == pytest.approx(pilot.EDGE_PADDING_SECONDS, abs=0.01)


def estimate_fundamental(waveform: np.ndarray, sample_rate: int) -> float:
    centered = waveform - np.mean(waveform)
    correlation = np.correlate(centered, centered, mode="full")[len(centered) - 1 :]
    minimum_lag = sample_rate // 400
    maximum_lag = sample_rate // 80
    lag = minimum_lag + int(np.argmax(correlation[minimum_lag:maximum_lag]))
    return sample_rate / lag


def test_formant_warp_preserves_fundamental_and_duration() -> None:
    sample_rate = 8_000
    time = np.arange(sample_rate // 2, dtype=np.float32) / sample_rate
    waveform = sum(
        (1 / harmonic) * np.sin(2 * np.pi * 200 * harmonic * time) for harmonic in range(1, 16)
    ).astype(np.float32)
    settings = {
        "formant_ratio": 1.08,
        "resonance_db": 0.0,
        "low_db": 0.0,
        "presence_db": 0.0,
        "high_db": 0.0,
    }

    processed = pilot.apply_character_processing(waveform, sample_rate, settings)

    assert len(processed) == len(waveform)
    assert estimate_fundamental(processed, sample_rate) == pytest.approx(
        estimate_fundamental(waveform, sample_rate), abs=1.0
    )


def test_spectral_envelope_warp_moves_broad_resonance_upward() -> None:
    sample_rate = 16_000
    sample_count = 8192
    frequencies = np.fft.rfftfreq(sample_count, 1 / sample_rate)
    magnitude = np.exp(-0.5 * ((frequencies - 1200) / 300) ** 2) + 0.01

    warped = pilot.warp_spectral_envelope(magnitude.astype(np.complex128), frequencies, ratio=1.08)

    original_peak = frequencies[int(np.argmax(magnitude))]
    warped_peak = frequencies[int(np.argmax(np.abs(warped)))]
    assert warped_peak > original_peak + 50


def test_similarity_gate_rejects_preset_speaker_match_and_candidate_duplicate() -> None:
    thresholds = {
        "baseline_speaker_threshold": 0.99,
        "baseline_acoustic_threshold": 0.98,
        "candidate_speaker_threshold": 0.97,
        "candidate_acoustic_threshold": 0.96,
    }
    preset_speaker_duplicate = {
        "baseline_speaker_similarity": 0.999,
        "baseline_acoustic_similarity": 0.8,
        "candidate_speaker_similarity": 0.5,
        "candidate_acoustic_similarity": 0.5,
    }
    distinct_audio = {
        **preset_speaker_duplicate,
        "baseline_speaker_similarity": 0.8,
    }
    duplicate_candidate = {
        **distinct_audio,
        "candidate_speaker_similarity": 0.98,
        "candidate_acoustic_similarity": 0.97,
    }

    assert "preset" in pilot.rejection_reason(preset_speaker_duplicate, thresholds)
    assert pilot.rejection_reason(distinct_audio, thresholds) is None
    assert "채택된 후보" in pilot.rejection_reason(duplicate_candidate, thresholds)


def test_closest_speaker_similarity_uses_verifier_embeddings() -> None:
    class FakeVerifier:
        @staticmethod
        def similarity(first: np.ndarray, second: np.ndarray) -> float:
            return float(np.dot(first, second))

    name, score = pilot.closest_speaker_similarity(
        FakeVerifier(),
        np.array([1.0, 0.0]),
        {"F1": np.array([0.4, 0.6]), "F3": np.array([0.9, 0.1])},
    )

    assert name == "F3"
    assert score == pytest.approx(0.9)


def test_comparison_outputs_markdown_and_csv_without_touching_registry(tmp_path: Path) -> None:
    rows = [
        {
            "voice_id": "nseoa",
            "candidate_id": "warm-balanced",
            "status": "채택",
            "reason": "",
            "closest_baseline": "F3/F3",
            "baseline_style_similarity": 0.9,
            "baseline_speaker_similarity": 0.85,
            "baseline_acoustic_similarity": 0.8,
            "closest_candidate": "",
            "candidate_style_similarity": 0.0,
            "candidate_speaker_similarity": 0.0,
            "candidate_acoustic_similarity": 0.0,
            "wav": "nseoa/warm-balanced/audition.wav",
        }
    ]

    pilot.write_comparison(tmp_path, rows)

    assert "nseoa/warm-balanced/audition.wav" in (tmp_path / "review.md").read_text(
        encoding="utf-8"
    )
    assert "warm-balanced" in (tmp_path / "comparison.csv").read_text(encoding="utf-8-sig")
