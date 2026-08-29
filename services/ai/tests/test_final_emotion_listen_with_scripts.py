from __future__ import annotations

import importlib.util
import sys
import wave
from html.parser import HTMLParser
from pathlib import Path
from types import ModuleType
from urllib.parse import unquote

PROJECT_ROOT = Path(__file__).resolve().parents[3]
RUN_DIR = (
    PROJECT_ROOT
    / "storage"
    / "original-voices"
    / "emotion-pilots"
    / "final-8voices-emotion-v4-r5-20260828"
)


def load_script() -> ModuleType:
    path = PROJECT_ROOT / "scripts" / "write-final-emotion-listen-with-scripts.py"
    spec = importlib.util.spec_from_file_location("emotion_listen_with_scripts", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


page = load_script()


class ListenParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.cards: list[dict[str, str]] = []
        self.audio_sources: list[str] = []
        self.scripts: list[str] = []
        self._in_script_text = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {key: value or "" for key, value in attrs}
        if tag == "article":
            self.cards.append(values)
        if tag == "audio":
            self.audio_sources.append(values["src"])
        if tag == "p" and values.get("class") == "script":
            self._in_script_text = True

    def handle_endtag(self, tag: str) -> None:
        if tag == "p" and self._in_script_text:
            self._in_script_text = False

    def handle_data(self, data: str) -> None:
        if self._in_script_text:
            self.scripts.append(data.strip())


def test_r5_listen_page_has_64_exact_slots_scripts_and_valid_wavs() -> None:
    output = page.write_page(RUN_DIR)
    parser = ListenParser()
    parser.feed(output.read_text(encoding="utf-8"))
    slots = {
        (card["data-voice"], card["data-comparison"], card["data-emotion"]) for card in parser.cards
    }
    assert len(slots) == 64
    assert len(parser.audio_sources) == 64
    assert len(parser.scripts) == 64
    assert all(text for text in parser.scripts)
    for source in parser.audio_sources:
        wav_path = (output.parent / unquote(source)).resolve()
        assert wav_path.is_file()
        with wave.open(str(wav_path), "rb") as wav:
            assert wav.getcomptype() == "NONE"
            assert wav.getnchannels() == 1
            assert wav.getsampwidth() == 2


def test_normal_slots_are_external_approved_references() -> None:
    output = page.write_page(RUN_DIR)
    parser = ListenParser()
    parser.feed(output.read_text(encoding="utf-8"))
    normal_sources = [
        source
        for card, source in zip(parser.cards, parser.audio_sources, strict=True)
        if card["data-emotion"] == "normal"
    ]
    assert len(normal_sources) == 16
    targets = {(output.parent / unquote(source)).resolve() for source in normal_sources}
    assert len(targets) == 8
    assert all(RUN_DIR.resolve() not in target.parents for target in targets)
    assert all("final-8voices-emotions-v1-20260828" in str(target) for target in targets)
