from __future__ import annotations

import runpy
from pathlib import Path


def load_benchmark() -> dict[str, object]:
    script = (
        Path(__file__).resolve().parents[3]
        / "scripts"
        / "benchmark-pronunciation-preprocessing.py"
    )
    return runpy.run_path(str(script), run_name="pronunciation_preprocessing_benchmark")


def test_token_and_trie_lookup_preserve_particle_and_non_word_context() -> None:
    module = load_benchmark()
    readings = {"국립": "궁닙", "효과": "효과"}
    build_trie = module["build_trie"]
    token_replace = module["token_dict_replace"]
    trie_replace = module["trie_replace"]
    trie = build_trie(readings)
    source = "국립을 국립으로부터 읽고 국립대와 외국립은 유지합니다."
    expected = "궁닙을 궁닙으로부터 읽고 국립대와 외국립은 유지합니다."

    assert token_replace(source, readings) == expected
    assert trie_replace(source, trie) == expected


def test_synthetic_dictionary_has_requested_unique_size() -> None:
    module = load_benchmark()
    readings = module["build_readings"](10_000)

    assert len(readings) == 10_000
    assert all(source != reading for source, reading in readings.items())
