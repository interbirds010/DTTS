from __future__ import annotations

import importlib.util
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = PROJECT_ROOT / "scripts" / "generate-original-voice-new-character-poc.py"
CONFIG = (
    PROJECT_ROOT
    / "services"
    / "ai"
    / "config"
    / "original-voices-new-character-poc-v1.json"
)


def load_script():
    spec = importlib.util.spec_from_file_location("new_character_poc", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_new_character_poc_config_is_normal_only_and_reference_free() -> None:
    module = load_script()
    config = module.load_config(CONFIG)

    assert [item["id"] for item in config["characters"]] == [
        "male-shortform",
        "male-cinematic",
        "female-shortform",
        "female-cinematic",
    ]
    assert sum(len(item["candidates"]) for item in config["characters"]) == 20
    assert config["generator"]["allow_style_extrapolation"] is False
    assert (
        config["generator"]["reference_audio_policy"]
        == "no_external_or_personal_reference_audio"
    )
    assert "youtube" not in config["comparison"]["neutral_script"].lower()


def test_similarity_thresholds_match_audition_policy() -> None:
    module = load_script()
    comparison = module.load_config(CONFIG)["comparison"]

    assert module.classify_similarity(0.90, comparison) == "exclude"
    assert module.classify_similarity(0.899999, comparison) == "manual_review"
    assert module.classify_similarity(0.86, comparison) == "manual_review"
    assert module.classify_similarity(0.859999, comparison) == "distinct"
