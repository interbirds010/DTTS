from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType


def load_module() -> ModuleType:
    script_path = Path(__file__).resolve().parents[3] / "scripts" / "krdict-sample-analysis.py"
    spec = importlib.util.spec_from_file_location("krdict_sample_analysis", script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def item(
    word: str,
    pronunciations: list[str],
    *,
    pos: str = "명사",
    sup_no: str = "0",
) -> dict[str, object]:
    return {
        "word": word,
        "pronunciations": pronunciations,
        "pos": pos,
        "sup_no": sup_no,
    }


def test_classify_only_accepts_single_changed_low_risk_noun() -> None:
    module = load_module()

    assert module.classify(item("국립", ["궁닙"]), 1) == (
        "A",
        "single_changed_low_risk",
    )
    assert module.classify(item("효과", ["효ː과/효ː꽈"]), 1) == (
        "B",
        "multiple_pronunciations",
    )
    assert module.classify(item("자장면", []), 1) == ("C", "no_pronunciation")
    assert module.classify(item("사과", ["사과"]), 1) == ("C", "same_as_word")


def test_classify_keeps_homographs_and_inflected_words_out_of_auto_set() -> None:
    module = load_module()

    assert module.classify(item("값", ["갑"], sup_no="1"), 1) == ("B", "homograph")
    assert module.classify(item("읽다", ["익따"], pos="동사"), 1) == (
        "B",
        "context_or_inflection_risk",
    )
    assert module.classify(item("국립", ["궁닙"]), 2) == ("B", "homograph")


def test_summarize_reports_minimal_dictionary_sizes_without_secret_fields() -> None:
    module = load_module()
    result = module.summarize(
        [item("국립", ["궁닙"]), item("사과", ["사과"]), item("자장면", [])],
        request_count=1,
    )

    assert result["categories"] == {"A": 1, "C": 2}
    assert result["with_pronunciation"] == 2
    assert result["changed_pronunciation"] == 1
    assert result["automatic_minimal_json_bytes"] > 0
    assert "key" not in result
