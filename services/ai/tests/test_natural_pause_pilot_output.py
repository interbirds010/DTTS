from __future__ import annotations

import hashlib
import json
import re
import wave
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[3]
RUN = PROJECT_ROOT / (
    "storage/original-voices/emotion-pilots/"
    "nari-nseoa-natural-pause-pilot-final-review-20260828"
)


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_final_review_has_exact_two_by_four_before_after_slots() -> None:
    manifest = json.loads((RUN / "manifest.json").read_text(encoding="utf-8"))
    artifacts = manifest["artifacts"]
    assert len(artifacts) == 8
    assert {(item["voice_id"], item["emotion"]) for item in artifacts} == {
        (voice, emotion)
        for voice in ("nari", "nseoa")
        for emotion in ("normal", "happy", "sad", "angry")
    }
    assert manifest["passed"] is True
    assert manifest["r11_adopted"] is False
    assert manifest["registry_connected"] is False
    assert manifest["product_code_modified"] is False

    for item in artifacts:
        assert item["text"].strip()
        assert item["join"]["complete_sentence_units"] is True
        assert item["join"]["word_internal_splice"] is False
        assert item["join"]["crossfade_ms"] == 0
        assert item["rate_validation"]["passed"] is True
        assert item["speaker_identity_status"] != "failed"
        assert all(row["passed"] for row in item["boundary_validation"])
        for field, hash_field in (
            ("before_path", "before_sha256"),
            ("after_path", "after_sha256"),
        ):
            path = Path(item[field])
            assert digest(path) == item[hash_field]
            with wave.open(str(path), "rb") as wav:
                assert wav.getnchannels() == 1
                assert wav.getsampwidth() == 2
                assert wav.getnframes() > wav.getframerate()


def test_review_page_has_scripts_and_sixteen_valid_audio_sources() -> None:
    page = RUN / "listen-before-after.html"
    source = page.read_text(encoding="utf-8")
    manifest = json.loads((RUN / "manifest.json").read_text(encoding="utf-8"))
    assert source.count("<article data-slot=") == 8
    assert source.count("<p class='script'>") == 8
    assert source.count("<p class='pause'>") == 8
    audio_sources = re.findall(r"<audio[^>]+src='([^']+)'", source)
    assert len(audio_sources) == 16
    for item in manifest["artifacts"]:
        assert item["text"] in source
        targets = item["join"]["sentence_boundaries"]
        actuals = item["boundary_validation"]
        if not targets:
            expected_pause = "문장 경계 휴지: 해당 없음 (단일 문장)"
        else:
            values = [
                f"#{target['sentence_index'] + 1} "
                f"{target['target_pause_ms']:.1f}→{actual['actual_pause_ms']:.1f} ms"
                for target, actual in zip(targets, actuals, strict=True)
            ]
            expected_pause = "문장 경계 휴지: " + " · ".join(values)
        assert expected_pause in source
    for value in audio_sources:
        path = (page.parent / value).resolve()
        assert path.is_file()
        assert path.read_bytes()[:4] == b"RIFF"
