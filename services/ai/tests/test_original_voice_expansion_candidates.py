from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[3]
EXPANSION_CONFIG = PROJECT_ROOT / "services" / "ai" / "config" / "original-voices-expansion-v1.json"
PRESERVED_VOICE_HASHES = {
    "nari": "4fe94c8d6c04aca9f7ee8e6d32e9d6251c1b096baee8d2c5b804bf9cee90717b",
    "nyuna": "9254127a738326473ffd2f9910d8a4b69277f56f721315e254200b0742869520",
}
REDESIGNED_CANDIDATES = {
    "njia": {"calm-trust", "low-elegance", "refined-review"},
    "nminjun": {
        "clean-review",
        "warm-explainer",
        "quick-product",
        "natural-talk",
        "bright-male",
    },
    "ndoyoon": {"playful-react", "casual-stream", "friendly-fast", "sharp-reaction"},
    "nharam": {"warm-low", "round-narrator", "gentle-book", "calm-healing", "soft-gravity"},
    "nbomi": {
        "tiny-bright",
        "curious-pop",
        "clear-mascot",
        "animated-learn",
        "soft-childlike",
        "sparkle-short",
    },
}


def load_script() -> ModuleType:
    path = PROJECT_ROOT / "scripts" / "generate-original-voice-pilot-candidates.py"
    spec = importlib.util.spec_from_file_location("original_voice_expansion", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


pilot = load_script()


def test_expansion_config_defines_seven_unique_six_candidate_voices() -> None:
    config = pilot.load_config(EXPANSION_CONFIG)
    voice_ids = [voice["id"] for voice in config["voices"]]

    assert voice_ids == [
        "nari",
        "nyuna",
        "njia",
        "nminjun",
        "ndoyoon",
        "nharam",
        "nbomi",
    ]
    assert len(voice_ids) == len(set(voice_ids))
    assert all(len(voice["candidates"]) == 6 for voice in config["voices"])
    assert config["generator"]["seed"] == 20260827
    assert config["similarity"]["baseline_speaker_threshold"] == 0.95
    assert config["similarity"]["candidate_speaker_threshold"] == 0.95
    assert config["similarity"]["candidate_acoustic_threshold"] == 0.992
    assert config["generator"]["external_accepted_run"].endswith("pilot-3voices-v4-20260827")
    for voice in config["voices"]:
        for candidate in voice["candidates"]:
            assert 2 <= len(candidate["ttl_weights"]) <= 4
            assert 2 <= len(candidate["dp_weights"]) <= 4
            assert candidate["processing"]["formant_ratio"] != 0
            assert candidate["rhythm"]["pause_seconds"] > 0


def test_passing_voice_recipes_remain_unchanged() -> None:
    config = pilot.load_config(EXPANSION_CONFIG)
    voices = {voice["id"]: voice for voice in config["voices"]}

    for voice_id, expected_hash in PRESERVED_VOICE_HASHES.items():
        canonical = json.dumps(
            voices[voice_id], sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode()
        assert hashlib.sha256(canonical).hexdigest() == expected_hash


def test_failed_recipes_use_distant_safe_multistyle_axes() -> None:
    config = pilot.load_config(EXPANSION_CONFIG)
    voices = {voice["id"]: voice for voice in config["voices"]}

    for voice_id, candidate_ids in REDESIGNED_CANDIDATES.items():
        candidates = {
            candidate["id"]: candidate for candidate in voices[voice_id]["candidates"]
        }
        assert candidate_ids <= candidates.keys()
        signatures: set[tuple[float, float, float, float]] = set()
        for candidate_id in candidate_ids:
            candidate = candidates[candidate_id]
            assert max(candidate["ttl_weights"].values()) <= 0.35
            assert max(candidate["dp_weights"].values()) <= 0.35
            signatures.add(
                (
                    candidate["rhythm"]["speed"],
                    candidate["rhythm"]["pause_seconds"],
                    candidate["rhythm"]["cadence"],
                    candidate["processing"]["formant_ratio"],
                )
            )
        assert len(signatures) == len(candidate_ids)

    nbomi = {candidate["id"]: candidate for candidate in voices["nbomi"]["candidates"]}
    for candidate in nbomi.values():
        male_weight = sum(
            weight
            for preset, weight in candidate["ttl_weights"].items()
            if preset.startswith("M")
        )
        assert male_weight >= 0.55
        assert candidate["processing"]["formant_ratio"] >= 1.08


def test_config_rejects_duplicate_or_unknown_voice_subset(tmp_path: Path) -> None:
    config = json.loads(EXPANSION_CONFIG.read_text(encoding="utf-8"))
    config["voices"][1]["id"] = config["voices"][0]["id"]
    duplicate = tmp_path / "duplicate.json"
    duplicate.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(pilot.PilotConfigError, match="고유한"):
        pilot.load_config(duplicate)

    config["voices"][1]["id"] = "unknown-voice"
    unknown = tmp_path / "unknown.json"
    unknown.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(pilot.PilotConfigError, match="명세에 없는"):
        pilot.load_config(unknown)


def test_external_run_loads_only_manifest_accepted_artifacts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    allowed_root = tmp_path / "pilot-candidates"
    monkeypatch.setattr(pilot, "DEFAULT_OUTPUT_ROOT", allowed_root)
    run_dir = allowed_root / "approved-run"
    wav_path = run_dir / "nseoa" / "warm" / "audition.wav"
    wav_path.parent.mkdir(parents=True)
    wav_path.write_bytes(b"approved-wave")
    digest = hashlib.sha256(wav_path.read_bytes()).hexdigest()
    (run_dir / "baselines").mkdir()
    (run_dir / "baselines" / "F1.wav").write_bytes(b"not-an-artifact")
    (run_dir / "manifest.json").write_text(
        json.dumps(
            {
                "passed": True,
                "input_policy": {
                    "external_voice_audio_used": False,
                    "personal_voice_used": False,
                },
                "artifacts": [
                    {
                        "voice_id": "nseoa",
                        "candidate_id": "warm",
                        "relative_path": "nseoa/warm/audition.wav",
                        "sha256": digest,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    references = pilot.load_external_accepted_references(run_dir)

    assert len(references) == 1
    assert references[0]["key"] == "external:nseoa/warm"
    assert references[0]["path"] == wav_path.resolve()


def test_external_run_rejects_outside_path_failed_manifest_and_tampering(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    allowed_root = tmp_path / "pilot-candidates"
    monkeypatch.setattr(pilot, "DEFAULT_OUTPUT_ROOT", allowed_root)
    with pytest.raises(ValueError, match="pilot-candidates"):
        pilot.load_external_accepted_references(tmp_path / "outside")

    run_dir = allowed_root / "failed-run"
    run_dir.mkdir(parents=True)
    manifest_path = run_dir / "manifest.json"
    manifest_path.write_text('{"passed": false, "artifacts": []}', encoding="utf-8")
    with pytest.raises(ValueError, match="통과한"):
        pilot.load_external_accepted_references(run_dir)

    wav_path = run_dir / "nseoa" / "candidate" / "audition.wav"
    wav_path.parent.mkdir(parents=True)
    wav_path.write_bytes(b"changed")
    manifest_path.write_text(
        json.dumps(
            {
                "passed": True,
                "input_policy": {
                    "external_voice_audio_used": False,
                    "personal_voice_used": False,
                },
                "artifacts": [
                    {
                        "voice_id": "nseoa",
                        "candidate_id": "candidate",
                        "relative_path": "nseoa/candidate/audition.wav",
                        "sha256": "0" * 64,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="checksum"):
        pilot.load_external_accepted_references(run_dir)
