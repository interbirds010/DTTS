from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
from pathlib import Path

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parents[3]
EXPORT_SCRIPT = PROJECT_ROOT / "scripts/export-dtts-original-voice-assets.py"
ASSET_ROOT = PROJECT_ROOT / "apps/web/public/dtts-original-voices/v1"


def load_exporter():
    spec = importlib.util.spec_from_file_location("canonical_asset_export_test", EXPORT_SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


EXPORTER = load_exporter()


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_canonical_manifest_has_8_by_4_json_only_contract() -> None:
    manifest_path = ASSET_ROOT / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["schema_version"] == "dtts.original_voices.v1"
    assert manifest["asset_version"] == "v1"
    assert manifest["model"] == {
        "repo": "Supertone/supertonic-3",
        "id": "supertonic-3",
        "revision": "724fb5abbf5502583fb520898d45929e62f02c0b",
    }
    assert manifest["sample_rate"] == 44100
    assert len(manifest["voices"]) == 8
    assert manifest["emotions"] == ["normal", "happy", "sad", "angry"]
    assert len(manifest["styles"]) == 32
    assert manifest["contains_audio"] is False
    assert manifest["contains_external_voice_data"] is False
    assert all(path.suffix == ".json" for path in ASSET_ROOT.rglob("*.*"))
    serialized = manifest_path.read_text(encoding="utf-8")
    assert "C:\\Users" not in serialized
    assert ".wav" not in serialized.lower()
    for entry in manifest["styles"]:
        path = ASSET_ROOT / entry["path"]
        assert path.is_file()
        assert digest(path) == entry["sha256"]
        assert path.stat().st_size == entry["bytes"]


def test_32_styles_exactly_match_final_owner_recipes_and_vectors() -> None:
    from supertonic import TTS, Style

    final = json.loads(EXPORTER.FINAL_MANIFEST.read_text(encoding="utf-8"))
    final_slots = {
        (row["voice_id"], row["emotion"]): row for row in final["artifacts"]
    }
    tts = TTS(model=EXPORTER.MODEL_ID)
    presets = {
        name: tts.get_voice_style(name) for name in sorted(EXPORTER.GEN.PILOT.PRESETS)
    }
    manifest = json.loads((ASSET_ROOT / "manifest.json").read_text(encoding="utf-8"))
    for entry in manifest["styles"]:
        voice_id = entry["voice_id"]
        emotion = entry["emotion"]
        document = json.loads((ASSET_ROOT / entry["path"]).read_text(encoding="utf-8"))
        final_slot = final_slots[(voice_id, emotion)]
        recipe, speeds, provenance = EXPORTER.resolve_recipe(
            Path(final_slot["after_path"]), voice_id, emotion
        )
        recipe, style_stability = EXPORTER.apply_style_stability_override(
            recipe, voice_id
        )
        exported = document["recipe"]
        assert exported["ttl_weights"] == recipe["ttl_weights"]
        assert exported["dp_weights"] == recipe["dp_weights"]
        assert exported["processing"] == recipe["processing"]
        assert exported["speed"]["base_sentence_speeds"] == recipe["sentence_speeds"]
        assert exported["speed"]["final_sentence_speeds"] == speeds
        assert exported["prosody"]["pitch_contour_semitones"] == recipe[
            "pitch_contour_semitones"
        ]
        assert exported["prosody"]["energy_curve_db"] == recipe["energy_curve_db"]
        assert document["provenance"]["owner_chain"] == provenance
        assert document["provenance"].get("style_stability") == style_stability
        assert document["provenance"]["final_wav_sha256"] == final_slot[
            "after_sha256"
        ]
        style = EXPORTER.GEN.PILOT.blend_style(
            presets, recipe["ttl_weights"], recipe["dp_weights"], Style
        )
        assert document["style_ttl"]["dims"] == [1, 50, 256]
        assert document["style_dp"]["dims"] == [1, 8, 16]
        np.testing.assert_allclose(
            np.asarray(document["style_ttl"]["data"], dtype=np.float32),
            style.ttl.astype(np.float32),
            rtol=0,
            atol=0,
        )
        np.testing.assert_allclose(
            np.asarray(document["style_dp"]["data"], dtype=np.float32),
            style.dp.astype(np.float32),
            rtol=0,
            atol=0,
        )
        boundaries = final_slot["boundary_validation"]
        expected_samples = (
            boundaries[0]["silence_end_sample"] - boundaries[0]["silence_start_sample"]
            if boundaries
            else {"normal": 8996, "happy": 6350, "sad": 13759, "angry": 6880}[
                emotion
            ]
        )
        assert exported["sentence_pause"]["samples"] == expected_samples
        assert exported["synthesis"] == {
            "steps": 10,
            "language": "ko",
            "internal_silence_duration": 0.0,
            "complete_sentence_units": True,
            "word_internal_splice": False,
            "crossfade_samples": 0,
            "dsp_order": "per_sentence_before_pure_silence_join",
        }
