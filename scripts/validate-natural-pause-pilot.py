from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from difflib import SequenceMatcher
from pathlib import Path
from types import ModuleType
from typing import Any

from faster_whisper import WhisperModel

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_RUN = (
    PROJECT_ROOT
    / "storage/original-voices/emotion-pilots/"
    "nari-nseoa-natural-pause-pilot-v3-20260828"
)
AUDIT_SCRIPT = (
    PROJECT_ROOT
    / "storage/original-voices/emotion-validations/"
    "punctuation-pause-audit-r10-final4-20260828/audit.py"
)


def load_module(path: Path, name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"모듈을 불러올 수 없습니다: {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


AUDIT = load_module(AUDIT_SCRIPT, "natural_pause_validation_audit")


def normalize(text: str) -> str:
    return "".join(char.lower() for char in text if char.isalnum())


def transcribe(model: WhisperModel, path: Path) -> tuple[str, list[dict[str, Any]]]:
    segments, _ = model.transcribe(
        str(path),
        language="ko",
        beam_size=1,
        vad_filter=False,
        word_timestamps=True,
        condition_on_previous_text=False,
    )
    words = [
        {
            "word": word.word.strip(),
            "start": round(float(word.start), 3),
            "end": round(float(word.end), 3),
            "probability": round(float(word.probability), 4),
        }
        for segment in segments
        for word in (segment.words or [])
        if word.word.strip()
    ]
    return " ".join(word["word"] for word in words), words


def punctuation_word_pairs(text: str, words: list[dict[str, Any]]) -> set[tuple[int, int]]:
    source = AUDIT.normalized_units(text)
    recognized = AUDIT.asr_units(words)
    mapping = AUDIT.char_mapping(source, recognized)
    pairs = set()
    for offset, _ in AUDIT.internal_punctuation(text):
        left = AUDIT.nearest_mapped(source, mapping, offset, before=True)
        right = AUDIT.nearest_mapped(source, mapping, offset, before=False)
        if left is None or right is None:
            continue
        left_word = recognized[mapping[left[0]]][1]
        right_word = recognized[mapping[right[0]]][1]
        pairs.add((left_word, right_word))
    return pairs


def validate(run_dir: Path) -> Path:
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    model = WhisperModel(
        str(AUDIT.MODEL), device="cpu", compute_type="int8", cpu_threads=4
    )
    rows = []
    for artifact in manifest["artifacts"]:
        text = artifact["text"]
        audio_path = artifact.get("after_path", artifact.get("refined_path"))
        if not audio_path:
            raise ValueError("검증할 after/refined WAV 경로가 없습니다.")
        transcript, words = transcribe(model, Path(audio_path))
        expected = normalize(text)
        actual = normalize(transcript)
        similarity = SequenceMatcher(None, expected, actual, autojunk=False).ratio()
        punctuation_pairs = punctuation_word_pairs(text, words)
        unexpected_gaps = []
        for index, (left, right) in enumerate(zip(words[:-1], words[1:], strict=True)):
            gap_ms = round(max(0.0, right["start"] - left["end"]) * 1000, 1)
            if gap_ms > 800 and (index, index + 1) not in punctuation_pairs:
                unexpected_gaps.append(
                    {"left": left["word"], "right": right["word"], "gap_ms": gap_ms}
                )
        first_last_passed = (
            bool(actual) and actual[0] == expected[0] and actual[-1] == expected[-1]
        )
        boundary_passed = all(row["passed"] for row in artifact["boundary_validation"])
        passed = (
            similarity >= 0.90
            and first_last_passed
            and not unexpected_gaps
            and boundary_passed
        )
        rows.append(
            {
                "voice_id": artifact["voice_id"],
                "emotion": artifact["emotion"],
                "expected_text": text,
                "recognized_text": transcript,
                "normalized_character_similarity": round(similarity, 6),
                "first_last_syllable_present": first_last_passed,
                "unexpected_non_punctuation_gaps": unexpected_gaps,
                "sentence_boundary_proxy_passed": boundary_passed,
                "passed": passed,
            }
        )
    result = {
        "schema_version": 1,
        "run_id": manifest["run_id"],
        "method": {
            "asr": "faster-whisper-small Korean CPU int8",
            "character_similarity_min": 0.90,
            "unexpected_non_punctuation_gap_ms": 800,
            "phoneme_truncation_proxy": [
                "normalized ASR character similarity",
                "first/last syllable presence",
                "non-punctuation word gap",
                "sentence boundary silence/jump validation",
            ],
        },
        "passed": all(row["passed"] for row in rows),
        "minimum_character_similarity": min(
            row["normalized_character_similarity"] for row in rows
        ),
        "rows": rows,
    }
    output = run_dir / "pronunciation-validation.json"
    output.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return output


def main() -> int:
    parser = argparse.ArgumentParser(description="자연 휴지 파일럿 발음 보존을 검증합니다.")
    parser.add_argument("--run-dir", type=Path, default=DEFAULT_RUN)
    args = parser.parse_args()
    output = validate(args.run_dir.resolve())
    print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
