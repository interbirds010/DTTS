from __future__ import annotations

import hashlib
import json
import wave
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote

PROJECT_ROOT = Path(__file__).resolve().parents[3]
RUN = (
    PROJECT_ROOT
    / "storage/original-voices/emotion-pilots/"
    "final-8voices-emotion-v4-r11-pause-balanced-final5-20260828"
)
AUDIT = (
    PROJECT_ROOT
    / "storage/original-voices/emotion-validations/"
    "punctuation-pause-audit-r10-final4-20260828/audit.json"
)


class ListenParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.cards: list[dict[str, str]] = []
        self.audio_sources: list[str] = []
        self.scripts: list[str] = []
        self._inside_script = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {key: value or "" for key, value in attrs}
        if tag == "article":
            self.cards.append(values)
        elif tag == "audio":
            self.audio_sources.append(values["src"])
        elif tag == "p" and values.get("class") == "script":
            self._inside_script = True

    def handle_endtag(self, tag: str) -> None:
        if tag == "p":
            self._inside_script = False

    def handle_data(self, data: str) -> None:
        if self._inside_script and data.strip():
            self.scripts.append(data.strip())


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_r11_manifest_preserves_text_sources_and_original_hashes() -> None:
    manifest = json.loads((RUN / "manifest.json").read_text(encoding="utf-8"))
    audit = json.loads(AUDIT.read_text(encoding="utf-8"))
    source_texts = {
        (slot["voice_id"], slot["emotion"]): slot["exact_synthesis_text"]
        for slot in audit["slots"]
    }
    assert manifest["passed"] is True
    assert manifest["counts"] == {
        "slots": 32,
        "changed_slots": 27,
        "untouched_slots": 5,
        "adjusted_boundaries": 46,
    }
    assert manifest["validation"]["all_adjusted_boundaries_in_range"] is True
    assert manifest["validation"]["word_dropout_no_regression"] is True
    assert manifest["validation"]["original_hashes_unchanged"] is True
    for slot in manifest["slots"]:
        key = (slot["voice_id"], slot["emotion"])
        assert slot["text"] == source_texts[key]
        before = Path(slot["before_path"])
        after = Path(slot["after_path"])
        assert file_sha256(before) == slot["before_sha256"]
        assert file_sha256(after) == slot["after_sha256"]
        if not slot["changed"]:
            assert before.resolve() == after.resolve()
            assert slot["before_sha256"] == slot["after_sha256"]


def test_r11_listen_page_has_exact_scripts_and_64_valid_audio_sources() -> None:
    manifest = json.loads((RUN / "manifest.json").read_text(encoding="utf-8"))
    page = RUN / "listen-before-after.html"
    parser = ListenParser()
    parser.feed(page.read_text(encoding="utf-8"))
    assert len(parser.cards) == 32
    assert len(parser.scripts) == 32
    assert len(parser.audio_sources) == 64
    expected = {
        (slot["voice_id"], slot["emotion"]): slot["text"]
        for slot in manifest["slots"]
    }
    for card, script in zip(parser.cards, parser.scripts, strict=True):
        assert script == expected[(card["data-voice"], card["data-emotion"])]
    for source in parser.audio_sources:
        path = (page.parent / unquote(source)).resolve()
        assert path.is_file()
        with wave.open(str(path), "rb") as wav_file:
            assert wav_file.getcomptype() == "NONE"
            assert wav_file.getnchannels() == 1
            assert wav_file.getsampwidth() == 2
