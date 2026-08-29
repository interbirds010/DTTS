from __future__ import annotations

import importlib.util
import sys
import wave
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote

PROJECT_ROOT = Path(__file__).resolve().parents[3]


def load_script():
    path = PROJECT_ROOT / "scripts" / "write-emotion-continuity-comparison.py"
    spec = importlib.util.spec_from_file_location("emotion_continuity_page", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


comparison = load_script()


class Parser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.cards = []
        self.audio = []
        self.scripts = []
        self._script = False

    def handle_starttag(self, tag, attrs) -> None:
        values = dict(attrs)
        if tag == "article":
            self.cards.append(values)
        if tag == "audio":
            self.audio.append(values["src"])
        if tag == "p" and values.get("class") == "script":
            self._script = True

    def handle_endtag(self, tag) -> None:
        if tag == "p":
            self._script = False

    def handle_data(self, data) -> None:
        if self._script and data.strip():
            self.scripts.append(data.strip())


def test_comparison_page_has_exact_three_before_after_pairs() -> None:
    output = comparison.write_page(comparison.R5_RUN, comparison.R8_RUN)
    parser = Parser()
    parser.feed(output.read_text(encoding="utf-8"))
    assert len(parser.cards) == 6
    assert len(parser.audio) == 6
    assert len(parser.scripts) == 6
    assert {card["data-version"] for card in parser.cards} == {"r5 이전", "r8 보완"}
    assert len({(card["data-voice"], card["data-emotion"]) for card in parser.cards}) == 3
    for source in parser.audio:
        path = (output.parent / unquote(source)).resolve()
        assert path.is_file()
        with wave.open(str(path), "rb") as wav:
            assert wav.getcomptype() == "NONE"
            assert wav.getsampwidth() == 2


def test_r9_page_marks_sentence_boundary_not_applicable() -> None:
    r9 = (
        PROJECT_ROOT
        / "storage"
        / "original-voices"
        / "emotion-pilots"
        / "final-8voices-emotion-v4-r9-final2-20260828"
    )
    output = comparison.write_page(comparison.R5_RUN, r9)
    source = output.read_text(encoding="utf-8")
    assert source.count("r9 보완") == 6
    assert source.count("N/A · 단일 문장") == 6


def test_r10_displayed_scripts_equal_each_wav_actual_synthesis_text() -> None:
    r10 = (
        PROJECT_ROOT
        / "storage"
        / "original-voices"
        / "emotion-pilots"
        / "final-8voices-emotion-v4-r10-final4-20260828"
    )
    output = comparison.write_page(comparison.R5_RUN, r10)
    parser = Parser()
    parser.feed(output.read_text(encoding="utf-8"))
    assert len(parser.cards) == len(parser.audio) == len(parser.scripts) == 6
    for card, source, displayed in zip(parser.cards, parser.audio, parser.scripts, strict=True):
        audio_path = (output.parent / unquote(source)).resolve()
        actual = comparison.SCRIPTS.text_from_owner_manifest(
            audio_path,
            card["data-voice"],
            "custom",
            card["data-emotion"],
        )
        assert displayed == actual

    after_scripts = {
        (card["data-voice"], card["data-emotion"]): displayed
        for card, displayed in zip(parser.cards, parser.scripts, strict=True)
        if card["data-version"] == "r10 보완"
    }
    for key in (("nyuna", "happy"), ("ndoyoon", "happy")):
        assert "도착했어요" in after_scripts[key]
        assert "도착해서" not in after_scripts[key]
