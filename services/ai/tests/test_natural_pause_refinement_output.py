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
    "nari-nseoa-natural-pause-refinement-v2-20260828"
)


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def pcm_and_stems(
    path: Path, boundaries: list[dict[str, object]]
) -> tuple[np.ndarray, bytes]:
    with wave.open(str(path), "rb") as wav_file:
        assert wav_file.getnchannels() == 1
        assert wav_file.getsampwidth() == 2
        assert wav_file.getnframes() > wav_file.getframerate()
        pcm = np.frombuffer(wav_file.readframes(wav_file.getnframes()), dtype="<i2")
    parts = []
    cursor = 0
    for boundary in boundaries:
        start = int(boundary["silence_start_sample"])
        end = int(boundary["silence_end_sample"])
        parts.append(pcm[cursor:start])
        cursor = end
    parts.append(pcm[cursor:])
    return pcm, np.concatenate(parts).astype("<i2").tobytes()


def test_refinement_preserves_sources_and_meets_quality_gates() -> None:
    manifest = json.loads((RUN / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["passed"] is True
    assert manifest["registry_connected"] is False
    assert manifest["product_code_modified"] is False
    assert len(manifest["artifacts"]) == 8
    assert manifest["protected_hashes_before"] == manifest["protected_hashes_after"]
    for path, expected in manifest["protected_hashes_before"].items():
        assert digest(Path(path)) == expected

    target_pauses = {"normal": 340.0, "happy": 240.0, "sad": 520.0, "angry": 260.0}
    for item in manifest["artifacts"]:
        assert digest(Path(item["current_path"])) == item["current_sha256"]
        assert digest(Path(item["refined_path"])) == item["refined_sha256"]
        assert item["speaker_identity_status"] == "passed"
        assert all(row["passed"] for row in item["boundary_validation"])
        assert all(
            row["actual_pause_ms"] == target_pauses[item["emotion"]]
            for row in item["boundary_validation"]
        )
        refined_pcm, refined_stems = pcm_and_stems(
            Path(item["refined_path"]), item["join"]["sentence_boundaries"]
        )
        assert np.max(np.abs(refined_pcm.astype(np.int32))) < 32767
        if item["emotion"] == "happy":
            assert item["happy_rate_target_passed"] is True
            assert 0.08 <= item["additional_slowdown_ratio"] <= 0.12
            assert 0.16 <= item["total_slowdown_vs_r10_ratio"] <= 0.22
        else:
            _, current_stems = pcm_and_stems(
                Path(item["current_path"]),
                [
                    {
                        "silence_start_sample": row["silence_start_sample"],
                        "silence_end_sample": row["silence_end_sample"],
                    }
                    for row in item["current_boundaries"]
                ],
            )
            assert current_stems == refined_stems
            assert hashlib.sha256(refined_stems).hexdigest() == item["lossless_stem_sha256"]

    pronunciation = json.loads(
        (RUN / "pronunciation-validation.json").read_text(encoding="utf-8")
    )
    assert pronunciation["passed"] is True


def test_refinement_page_has_exact_text_pause_and_sixteen_audio_sources() -> None:
    page = RUN / "listen-current-vs-refined.html"
    source = page.read_text(encoding="utf-8")
    manifest = json.loads((RUN / "manifest.json").read_text(encoding="utf-8"))
    assert source.count("<article data-slot=") == 8
    assert source.count("<p class='script'>") == 8
    assert source.count("<p class='pause current'>") == 8
    assert source.count("<p class='pause refined'>") == 8
    audio_sources = re.findall(r"<audio[^>]+src='([^']+)'", source)
    assert len(audio_sources) == 16
    for item in manifest["artifacts"]:
        assert item["text"] in source
        for row in item["boundary_validation"]:
            assert f"{row['actual_pause_ms']:.1f} ms" in source
    for value in audio_sources:
        audio = (page.parent / unquote(value)).resolve()
        assert audio.is_file()
        assert audio.read_bytes()[:4] == b"RIFF"
