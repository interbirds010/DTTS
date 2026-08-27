"""현재 V2Pro, 기본 화자, OpenVoice 변환본의 3-way 품질을 비교합니다."""

from __future__ import annotations

import argparse
import hashlib
import json
import statistics
from datetime import datetime, timezone
from pathlib import Path

from services.ai.app.tts.speaker_identity import (
    SpeakerIdentityVerifier,
    required_speaker_similarity,
)
from services.ai.scripts.train_personal_voice import (
    MODEL_SIMILARITY_THRESHOLD,
    VALIDATION_TEXTS,
    boundary_words_match,
    inspect_wav_quality,
    similarity,
)


def file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def transcribe(recognizer: object, path: Path) -> str:
    segments, _ = recognizer.transcribe(
        str(path), language="ko", beam_size=5, vad_filter=True
    )
    return " ".join(segment.text.strip() for segment in segments).strip()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project-root", type=Path, required=True)
    parser.add_argument("--session-dir", type=Path, required=True)
    parser.add_argument("--baseline", type=Path, action="append", required=True)
    parser.add_argument("--source", type=Path, action="append", required=True)
    parser.add_argument("--converted", type=Path, action="append", required=True)
    parser.add_argument("--reference", type=Path, action="append", required=True)
    parser.add_argument("--output", type=Path, required=True)
    return parser.parse_args()


def decide_openvoice(
    openvoice_rows: list[dict],
    baseline_rows: list[dict],
    source_rows: list[dict],
    speaker_threshold: float,
) -> tuple[dict, str]:
    """절대 품질과 현재 V2Pro 대비 개선을 모두 만족할 때만 청취 검토로 보냅니다."""
    versus_v2pro = [
        converted["speaker_similarity_mean"] - baseline["speaker_similarity_mean"]
        for converted, baseline in zip(openvoice_rows, baseline_rows, strict=True)
    ]
    converter_gain = [
        converted["speaker_similarity_mean"] - source["speaker_similarity_mean"]
        for converted, source in zip(openvoice_rows, source_rows, strict=True)
    ]
    hard_gates = [
        row["pronunciation_score"] >= MODEL_SIMILARITY_THRESHOLD
        and row["boundary_words_match"]
        and row["speaker_similarity_mean"] >= speaker_threshold
        for row in openvoice_rows
    ]
    identity_win = (
        statistics.median(versus_v2pro) >= 0.03 and min(versus_v2pro) >= -0.02
    )
    aggregate = {
        "openvoice_vs_v2pro_speaker_gain": [round(value, 4) for value in versus_v2pro],
        "openvoice_vs_v2pro_gain_median": round(statistics.median(versus_v2pro), 4),
        "openvoice_converter_gain": [round(value, 4) for value in converter_gain],
        "openvoice_converter_gain_median": round(statistics.median(converter_gain), 4),
        "openvoice_hard_gates": hard_gates,
        "identity_win": identity_win,
    }
    decision = "manual_review" if all(hard_gates) and identity_win else "openvoice_rejected"
    return aggregate, decision


def main() -> int:
    args = parse_args()
    variants = {
        "v2pro": [path.resolve() for path in args.baseline],
        "base": [path.resolve() for path in args.source],
        "openvoice": [path.resolve() for path in args.converted],
    }
    if any(len(paths) != len(VALIDATION_TEXTS) for paths in variants.values()):
        raise ValueError("각 비교 방식에는 시험 문장 수와 같은 WAV 파일이 필요합니다.")
    references = [path.resolve() for path in args.reference]
    required = [*references, *(path for paths in variants.values() for path in paths)]
    missing = [str(path) for path in required if not path.is_file()]
    if missing:
        raise FileNotFoundError("비교 파일을 찾지 못했습니다: " + ", ".join(missing))

    from faster_whisper import WhisperModel

    project_root = args.project_root.resolve()
    verifier = SpeakerIdentityVerifier(project_root / "vendor" / "GPT-SoVITS")
    reference_embeddings = [verifier.embedding(path) for path in references]
    consistency = verifier.consistency(reference_embeddings)
    speaker_threshold = required_speaker_similarity(consistency)
    recognizer = WhisperModel("small", device="cpu", compute_type="int8")

    results: dict[str, list[dict]] = {}
    for variant, paths in variants.items():
        rows = []
        for expected, path in zip(VALIDATION_TEXTS, paths, strict=True):
            recognized = transcribe(recognizer, path)
            embedding = verifier.embedding(path)
            similarities = [
                verifier.similarity(embedding, reference) for reference in reference_embeddings
            ]
            rows.append(
                {
                    "expected_text": expected,
                    "recognized_text": recognized,
                    "pronunciation_score": round(similarity(expected, recognized), 4),
                    "boundary_words_match": boundary_words_match(expected, recognized),
                    "speaker_similarity_mean": round(statistics.mean(similarities), 4),
                    "speaker_similarity_min": round(min(similarities), 4),
                    "speaker_similarity_per_reference": [
                        round(value, 4) for value in similarities
                    ],
                    "audio_file": str(path),
                    "sha256": file_hash(path),
                    "wav": {
                        key: round(value, 5)
                        for key, value in inspect_wav_quality(path).items()
                    },
                }
            )
        results[variant] = rows

    aggregate, decision = decide_openvoice(
        results["openvoice"], results["v2pro"], results["base"], speaker_threshold
    )

    report = {
        "schema_version": 1,
        "session_id": args.session_dir.resolve().name,
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "references": [str(path) for path in references],
        "recording_consistency": round(consistency, 4),
        "speaker_similarity_threshold": round(speaker_threshold, 4),
        "pronunciation_threshold": MODEL_SIMILARITY_THRESHOLD,
        "variants": results,
        "aggregate": aggregate,
        "decision": decision,
    }
    args.output.resolve().parent.mkdir(parents=True, exist_ok=True)
    args.output.resolve().write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
