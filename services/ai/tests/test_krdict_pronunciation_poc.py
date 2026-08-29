from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType
from xml.etree import ElementTree as ET


def load_poc_module() -> ModuleType:
    script_path = Path(__file__).resolve().parents[3] / "scripts" / "krdict-pronunciation-poc.py"
    spec = importlib.util.spec_from_file_location("krdict_pronunciation_poc", script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_parse_search_preserves_optional_and_repeated_pronunciations() -> None:
    module = load_poc_module()
    root = ET.fromstring(
        """
        <channel>
          <total>2</total><start>1</start><num>2</num>
          <item>
            <target_code>62405</target_code><word>효과</word><sup_no>0</sup_no>
            <pronunciation>효ː과</pronunciation><pronunciation>효ː꽈</pronunciation>
            <pos>명사</pos><link>https://example.test/62405</link>
          </item>
          <item>
            <target_code>23362</target_code><word>자장면</word><sup_no>0</sup_no>
            <pos>명사</pos><link>https://example.test/23362</link>
          </item>
        </channel>
        """
    )

    parsed = module.parse_search(root)

    assert parsed["items"][0]["pronunciations"] == ["효ː과", "효ː꽈"]
    assert parsed["items"][1]["pronunciations"] == []


def test_parse_detail_keeps_headword_conjugation_and_abbreviation_fields() -> None:
    module = load_poc_module()
    root = ET.fromstring(
        """
        <channel><item>
          <target_code>1</target_code>
          <word_info>
            <word>시험</word><sup_no>0</sup_no>
            <pronunciation_info><pronunciation>시험</pronunciation></pronunciation_info>
            <conju_info><conjugation_info>
              <conjugation>시험이</conjugation>
              <pronunciation_info><pronunciation>시허미</pronunciation></pronunciation_info>
            </conjugation_info></conju_info>
            <abbreviation_info>
              <abbreviation>시</abbreviation>
              <pronunciation_info><pronunciation>시</pronunciation></pronunciation_info>
            </abbreviation_info>
          </word_info>
        </item></channel>
        """
    )

    parsed = module.parse_detail(root)

    assert parsed["pronunciations"] == ["시험"]
    assert parsed["conjugations"] == [{"form": "시험이", "pronunciations": ["시허미"]}]
    assert parsed["abbreviations"] == [{"form": "시", "pronunciations": ["시"]}]
