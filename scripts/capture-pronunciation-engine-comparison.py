#!/usr/bin/env python3
"""발음사전 적용 전후의 세 엔진 음성을 같은 조건으로 저장한다."""

from __future__ import annotations

import argparse
import json
import math
import struct
import sys
import urllib.request
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
DEFAULT_OUTPUT = ROOT / "storage" / "krdict-analysis" / "engine-comparison"
CASES = {
    "krdict": "국립이 국립도 국립을 발표했습니다.",
    "manual_review_unknown": (
        "자장면을 먹고 키친타올로 닦았습니다. 효과와 댕댕쏘를 확인합니다."
    ),
    "mixed": "DTTS API와 hello를 국립에서 함께 확인했습니다.",
}


def wav_metadata(path: Path) -> dict[str, float | int]:
    with wave.open(str(path), "rb") as wav:
        frames = wav.readframes(wav.getnframes())
        width = wav.getsampwidth()
        channels = wav.getnchannels()
        rate = wav.getframerate()
        count = wav.getnframes()
    peak = 0
    rms = 0.0
    if width == 2 and frames:
        samples = struct.unpack(f"<{len(frames) // 2}h", frames)
        peak = max(abs(value) for value in samples)
        rms = math.sqrt(sum(value * value for value in samples) / len(samples))
    return {
        "channels": channels,
        "sample_rate": rate,
        "duration_seconds": round(count / rate, 4),
        "peak": round(peak / 32767, 5),
        "rms": round(rms / 32767, 5),
        "bytes": path.stat().st_size,
    }


def synthesize_supertonic(
    root: Path,
    *,
    apply_dictionary: bool,
) -> list[dict[str, object]]:
    from supertonic import TTS

    if apply_dictionary:
        from services.ai.app.tts.pronunciation import apply_pronunciation_dictionary

    tts = TTS(model="supertonic-3")
    style = tts.get_voice_style("F1")
    rows = []
    for case_id, text in CASES.items():
        engine_text = apply_pronunciation_dictionary(text) if apply_dictionary else text
        output = root / "supertonic" / f"{case_id}.wav"
        output.parent.mkdir(parents=True, exist_ok=True)
        waveform, _ = tts.synthesize(
            engine_text,
            voice_style=style,
            total_steps=5,
            speed=1.0,
            silence_duration=0.3,
            lang="ko",
        )
        tts.save_audio(waveform, str(output))
        rows.append(
            {
                "engine": "supertonic",
                "case": case_id,
                "input_text": text,
                "engine_text": engine_text,
                **wav_metadata(output),
            }
        )
    return rows


def synthesize_api(root: Path, engine: str, voice_id: str) -> list[dict[str, object]]:
    rows = []
    for case_id, text in CASES.items():
        output = root / engine / f"{case_id}.wav"
        output.parent.mkdir(parents=True, exist_ok=True)
        body = json.dumps(
            {
                "text": text,
                "voice_id": voice_id,
                "emotion_id": "normal",
                "speed": 1.0,
            },
            ensure_ascii=False,
        ).encode("utf-8")
        request = urllib.request.Request(
            "http://127.0.0.1:8001/api/tts",
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=300) as response:
            output.write_bytes(response.read())
        rows.append(
            {
                "engine": engine,
                "case": case_id,
                "input_text": text,
                **wav_metadata(output),
            }
        )
    return rows


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("phase", choices=("before", "after"))
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    phase_root = args.output.resolve() / args.phase
    rows = synthesize_supertonic(
        phase_root,
        apply_dictionary=args.phase == "after",
    )
    rows.extend(synthesize_api(phase_root, "gpt-sovits", "nari"))
    rows.extend(
        synthesize_api(
            phase_root,
            "chatterbox",
            "custom-zero-shot-9446fe89e9f1",
        )
    )
    report = {"phase": args.phase, "cases": CASES, "results": rows}
    (phase_root / "metrics.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(report, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
