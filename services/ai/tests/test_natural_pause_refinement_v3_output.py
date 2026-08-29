from __future__ import annotations

import hashlib
import json
import re
import wave
from pathlib import Path
from urllib.parse import unquote

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parents[3]
RUN = PROJECT_ROOT / (
    "storage/original-voices/emotion-pilots/"
    "nari-nseoa-natural-pause-refinement-v3-20260828"
)


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def stems(path: Path, boundaries: list[dict[str, object]]) -> tuple[bytes, int]:
    with wave.open(str(path), "rb") as wav_file:
        assert wav_file.getnchannels() == 1
        assert wav_file.getsampwidth() == 2
        rate = wav_file.getframerate()
        assert wav_file.getnframes() > rate
        pcm = np.frombuffer(wav_file.readframes(wav_file.getnframes()), dtype="<i2")
    parts = []
    cursor = 0
    for row in boundaries:
        start = int(row["silence_start_sample"])
        end = int(row["silence_end_sample"])
        parts.append(pcm[cursor:start])
        cursor = end
    parts.append(pcm[cursor:])
    assert np.max(np.abs(pcm.astype(np.int32))) < 32767
    return np.concatenate(parts).astype("<i2").tobytes(), rate


def test_v3_reuses_all_v2_sentence_stems_and_exact_two_thirds_pause() -> None:
    manifest = json.loads((RUN / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["passed"] is True
    assert manifest["registry_connected"] is False
    assert manifest["product_code_modified"] is False
    assert len(manifest["artifacts"]) == 8
    assert manifest["protected_hashes_before"] == manifest["protected_hashes_after"]
    source_manifest_path = PROJECT_ROOT / manifest["source_manifest"]["path"]
    source_manifest = json.loads(source_manifest_path.read_text(encoding="utf-8"))
    source_slots = {
        (item["voice_id"], item["emotion"]): item
        for item in source_manifest["artifacts"]
    }
    for path, expected in manifest["protected_hashes_before"].items():
        assert digest(Path(path)) == expected

    for item in manifest["artifacts"]:
        assert item["synthesis_mode"] == "lossless_sentence_stem_pause_ratio_rejoin"
        assert digest(Path(item["current_path"])) == item["current_sha256"]
        assert digest(Path(item["refined_path"])) == item["refined_sha256"]
        source_item = source_slots[(item["voice_id"], item["emotion"])]
        current_stems, current_rate = stems(
            Path(item["current_path"]), source_item["join"]["sentence_boundaries"]
        )
        refined_stems, refined_rate = stems(
            Path(item["refined_path"]), item["join"]["sentence_boundaries"]
        )
        assert current_rate == refined_rate == 44100
        assert current_stems == refined_stems
        assert hashlib.sha256(refined_stems).hexdigest() == item["lossless_stem_sha256"]
        for row in item["boundary_validation"]:
            assert row["target_pause_samples"] == round(
                row["source_pause_samples"] * 2 / 3
            )
            assert abs(row["sample_ratio"] - 2 / 3) <= 1 / row["source_pause_samples"]
            assert row["sample_tolerance_passed"] is True
            assert row["passed"] is True

    pronunciation = json.loads(
        (RUN / "pronunciation-validation.json").read_text(encoding="utf-8")
    )
    assert pronunciation["passed"] is True


def test_v3_page_has_exact_scripts_pauses_and_sixteen_audio_sources() -> None:
    page = RUN / "listen-v2-vs-v3.html"
    source = page.read_text(encoding="utf-8")
    manifest = json.loads((RUN / "manifest.json").read_text(encoding="utf-8"))
    assert source.count("<article data-slot=") == 8
    assert source.count("<p class='script'>") == 8
    assert source.count("<p class='pause'>") == 8
    audio_sources = re.findall(r"<audio[^>]+src='([^']+)'", source)
    assert len(audio_sources) == 16
    for item in manifest["artifacts"]:
        assert item["text"] in source
        for row in item["boundary_validation"]:
            assert f"{row['source_pause_ms']:.3f} ms" in source
            assert f"{row['actual_pause_ms']:.3f} ms" in source
    for value in audio_sources:
        audio = (page.parent / unquote(value)).resolve()
        assert audio.is_file()
        assert audio.read_bytes()[:4] == b"RIFF"
