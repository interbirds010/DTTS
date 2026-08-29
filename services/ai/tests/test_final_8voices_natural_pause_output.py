from __future__ import annotations

import hashlib
import json
import re
import wave
from collections import Counter
from pathlib import Path
from urllib.parse import unquote

PROJECT_ROOT = Path(__file__).resolve().parents[3]
RUN = PROJECT_ROOT / (
    "storage/original-voices/emotion-pilots/final-8voices-natural-pause-v2-20260828"
)
VOICES = ("nari", "nseoa", "nyuna", "njia", "nminjun", "njihoon", "ndoyoon", "nharam")
EMOTIONS = ("normal", "happy", "sad", "angry")
PAUSE_SAMPLES = {"normal": 8996, "happy": 6350, "sad": 13759, "angry": 6880}


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_final_manifest_has_32_provenanced_slots_and_quality_results() -> None:
    manifest = json.loads((RUN / "manifest.json").read_text(encoding="utf-8"))
    artifacts = manifest["artifacts"]
    assert manifest["passed"] is True
    assert manifest["rate_gate_all_passed"] is False
    assert manifest["registry_connected"] is False
    assert manifest["product_code_modified"] is False
    assert len(artifacts) == 32
    assert {(row["voice_id"], row["emotion"]) for row in artifacts} == {
        (voice, emotion) for voice in VOICES for emotion in EMOTIONS
    }
    assert manifest["protected_hashes_before"] == manifest["protected_hashes_after"]
    for path, expected in manifest["protected_hashes_before"].items():
        assert digest(Path(path)) == expected

    rate_warnings = []
    for row in artifacts:
        assert row["text"].strip()
        assert digest(Path(row["r10_path"])) == row["r10_sha256"]
        assert digest(Path(row["after_path"])) == row["after_sha256"]
        assert row["speaker_identity_status"] == "passed"
        if not row["rate_validation"]["passed"]:
            rate_warnings.append((row["voice_id"], row["emotion"]))
        if row["voice_id"] in ("nari", "nseoa"):
            assert row["source_revision"] == "nari_nseoa_v4"
        else:
            assert row["source_revision"] == "expansion_pure_silence"
        with wave.open(row["after_path"], "rb") as wav_file:
            assert wav_file.getnchannels() == 1
            assert wav_file.getsampwidth() == 2
            assert wav_file.getframerate() == 44100
            assert wav_file.getnframes() > wav_file.getframerate()
        for boundary in row["boundary_validation"]:
            samples = boundary["silence_end_sample"] - boundary["silence_start_sample"]
            assert samples == PAUSE_SAMPLES[row["emotion"]]
            assert boundary["passed"] is True
    assert set(rate_warnings) == {
        ("njia", "sad"),
        ("njia", "angry"),
        ("nminjun", "normal"),
        ("njihoon", "sad"),
        ("nharam", "sad"),
    }

    assert len(manifest["emotion_separation"]) == 48
    assert all(row["same_speaker_floor_passed"] for row in manifest["emotion_separation"])
    assert len(manifest["collisions"]) == 112
    assert Counter(row["emotion"] for row in manifest["collisions"]) == {
        emotion: 28 for emotion in EMOTIONS
    }
    assert not any(row["status"] == "exclude" for row in manifest["collisions"])

    pronunciation = json.loads(
        (RUN / "pronunciation-validation.json").read_text(encoding="utf-8")
    )
    assert pronunciation["passed"] is True
    assert len(pronunciation["rows"]) == 32


def test_final_page_has_32_exact_scripts_and_audio_sources() -> None:
    page = RUN / "listen.html"
    source = page.read_text(encoding="utf-8")
    manifest = json.loads((RUN / "manifest.json").read_text(encoding="utf-8"))
    assert source.count("<article data-slot=") == 32
    assert source.count("<p class='script'>") == 32
    assert source.count("<p class='pause'>") == 32
    rate_warnings = [
        row for row in manifest["artifacts"] if not row["rate_validation"]["passed"]
    ]
    assert source.count("class='warning rate-warning'") == len(rate_warnings) == 5
    for row in rate_warnings:
        rate = row["rate_validation"]
        assert (
            f"data-warning-slot='{row['voice_id']}:{row['emotion']}'"
            in source
        )
        assert f"실제 감속 {rate['slowdown_ratio'] * 100:.2f}%" in source
        assert (
            f"목표 {rate['minimum'] * 100:.2f}~{rate['maximum'] * 100:.2f}%"
            in source
        )
    collision_warnings = [
        row for row in manifest["collisions"] if row["status"] == "warning"
    ]
    assert source.count("data-collision-warning=") == len(collision_warnings) == 2
    for row in collision_warnings:
        assert (
            f"data-collision-warning='{row['emotion']}:{row['left']}:{row['right']}'"
            in source
        )
        assert f"유사도 {row['similarity']:.6f}" in source
    audio_sources = re.findall(r"<audio[^>]+src='([^']+)'", source)
    assert len(audio_sources) == 32
    for row in manifest["artifacts"]:
        assert row["text"] in source
        assert f"identity {row['speaker_similarity_r10']:.3f}" in source
    for value in audio_sources:
        audio = (page.parent / unquote(value)).resolve()
        assert audio.is_file()
        assert audio.read_bytes()[:4] == b"RIFF"
