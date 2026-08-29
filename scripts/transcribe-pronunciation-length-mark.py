#!/usr/bin/env python3
"""장음 기호 실험 WAV를 로컬 Whisper로 전사한다."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from faster_whisper import WhisperModel

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_INPUT = ROOT / "storage" / "krdict-analysis" / "long-vowel"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--model", default="small")
    args = parser.parse_args()
    input_dir = args.input.resolve()
    recognizer = WhisperModel(args.model, device="cpu", compute_type="int8")
    rows = []
    for path in sorted(input_dir.glob("*/*.wav")):
        segments, _ = recognizer.transcribe(
            str(path),
            language="ko",
            beam_size=5,
            vad_filter=False,
            condition_on_previous_text=False,
        )
        segment_list = list(segments)
        transcript = " ".join(segment.text.strip() for segment in segment_list).strip()
        rows.append(
            {
                "engine": path.parent.name,
                "variant": path.stem,
                "transcript": transcript,
            }
        )
    destination = input_dir / "transcripts.json"
    destination.write_text(
        json.dumps(rows, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(rows, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
