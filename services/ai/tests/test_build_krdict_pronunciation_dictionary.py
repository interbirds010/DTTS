from __future__ import annotations

import importlib.util
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = PROJECT_ROOT / "scripts" / "build-krdict-pronunciation-dictionary.py"


def load_module():
    spec = importlib.util.spec_from_file_location("build_krdict_dictionary", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def item(
    word: str,
    pronunciations: list[str],
    *,
    target_code: str,
    pos: str = "명사",
    sup_no: str = "0",
) -> dict[str, object]:
    return {
        "word": word,
        "pronunciations": pronunciations,
        "target_code": target_code,
        "pos": pos,
        "sup_no": sup_no,
    }


def test_only_single_changed_low_risk_noun_is_automatically_approved() -> None:
    module = load_module()

    generated, review, reasons = module.classify_entries(
        [
            item("국립", ["궁닙"], target_code="42224"),
            item("사과", ["사과"], target_code="1"),
            item("걷다", ["걷따"], target_code="2", pos="동사"),
        ]
    )

    assert [(entry["word"], entry["selected_reading"]) for entry in generated] == [("국립", "궁닙")]
    assert review[0]["reason_codes"] == ["context_or_inflection_risk"]
    assert reasons["same_as_word"] == 1


def test_multiple_and_long_mark_readings_preserve_raw_and_require_review() -> None:
    module = load_module()

    generated, review, _ = module.classify_entries(
        [item("효과", ["효ː과/효ː꽈"], target_code="62405")]
    )

    assert generated == []
    assert review == [
        {
            "word": "효과",
            "target_code": "62405",
            "sup_no": "0",
            "pos": "명사",
            "raw_pronunciations": ["효ː과", "효ː꽈"],
            "selected_reading": None,
            "normalization_flags": ["preserve_raw_long_mark"],
            "review_status": "required",
            "reason_codes": ["multiple_pronunciations", "long_mark"],
        }
    ]


def test_homographs_are_not_automatically_approved() -> None:
    module = load_module()
    source = [
        item("눈", ["눈"], target_code="1"),
        item("눈", ["눈ː"], target_code="2", sup_no="2"),
    ]

    generated, review, _ = module.classify_entries(source)

    assert generated == []
    assert len(review) == 2
    assert all("homograph" in entry["reason_codes"] for entry in review)


def test_approved_reading_normalizes_long_mark_if_policy_is_relaxed_later() -> None:
    module = load_module()

    assert module.expanded_pronunciations(["효ː과/효ː꽈"]) == ["효ː과", "효ː꽈"]
    assert "ː" not in "효ː과".replace(module.LONG_MARK, "")


def test_search_start_parameter_is_page_number() -> None:
    module = load_module()

    class FakePoc:
        SEARCH_ENDPOINT = "search"

        def __init__(self) -> None:
            self.pages: list[int] = []

        def request_xml(self, endpoint, params, timeout):
            assert endpoint == self.SEARCH_ENDPOINT
            assert timeout == 1.0
            page = int(params["start"])
            self.pages.append(page)
            return page

        @staticmethod
        def parse_search(page):
            count = 100 if page <= 6 else 18
            return {
                "total": 618,
                "items": [
                    {"target_code": f"{page}-{index}", "word": "가"} for index in range(count)
                ],
            }

    poc = FakePoc()
    result = module.fetch_prefix(
        poc,
        "unused-test-key",
        "가",
        1.0,
        module.RequestBudget(7),
        0,
    )

    assert poc.pages == [1, 2, 3, 4, 5, 6, 7]
    assert len(result["items"]) == 618


def test_contextual_stability_word_is_never_automatically_approved() -> None:
    module = load_module()

    generated, review, _ = module.classify_entries([item("물기", ["물끼"], target_code="1")])

    assert generated == []
    assert review[0]["reason_codes"] == ["contextual_stability_rule"]


def test_single_syllable_word_requires_review() -> None:
    module = load_module()

    generated, review, _ = module.classify_entries([item("값", ["갑"], target_code="1")])

    assert generated == []
    assert review[0]["reason_codes"] == ["short_token_ambiguity"]
