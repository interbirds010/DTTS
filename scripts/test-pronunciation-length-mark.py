#!/usr/bin/env python3
"""장음 기호 입력을 세 TTS 엔진에 소량 합성해 비교한다.

결과는 Git 비추적 영역인 storage/krdict-analysis/에만 저장한다.
"""

from __future__ import annotations

import argparse
import json
import math
import struct
import urllib.request
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT = ROOT / "storage" / "krdict-analysis" / "long-vowel"
TEXTS = {
    "surface": "이 제품은 효과가 좋습니다.",
    "length_mark": "이 제품은 효ː과가 좋습니다.",
    "fortis": "이 제품은 효꽈가 좋습니다.",
}


def wav_metadata(path: Path) -> dict[str, float | int]:
    with wave.open(str(path), "rb") as wav:
        frames = wav.readframes(wav.getnframes())
        sample_width = wav.getsampwidth()
        channels = wav.getnchannels()
        frame_rate = wav.getframerate()
        frame_count = wav.getnframes()
    peak = 0
    rms = 0.0
    if sample_width == 2 and frames:
        samples = struct.unpack(f"<{len(frames) // 2}h", frames)
        peak = max(abs(sample) for sample in samples)
        rms = math.sqrt(sum(sample * sample for sample in samples) / len(samples))
    return {
        "channels": channels,
        "sample_rate": frame_rate,
        "duration_seconds": round(frame_count / frame_rate, 4),
        "peak": round(peak / 32767, 5),
        "rms": round(rms / 32767, 5),
        "bytes": path.stat().st_size,
    }


def synthesize_supertonic(output: Path) -> list[dict[str, object]]:
    from supertonic import TTS

    tts = TTS(model="supertonic-3")
    style = tts.get_voice_style("F1")
    results = []
    for label, text in TEXTS.items():
        destination = output / "supertonic" / f"{label}.wav"
        destination.parent.mkdir(parents=True, exist_ok=True)
        waveform, _ = tts.synthesize(
            text,
            voice_style=style,
            total_steps=5,
            speed=1.0,
            silence_duration=0.3,
            lang="ko",
        )
        tts.save_audio(waveform, str(destination))
        results.append(
            {"engine": "supertonic", "variant": label, "text": text, **wav_metadata(destination)}
        )
    return results


def synthesize_api(output: Path, engine: str, voice_id: str) -> list[dict[str, object]]:
    results = []
    for label, text in TEXTS.items():
        destination = output / engine / f"{label}.wav"
        destination.parent.mkdir(parents=True, exist_ok=True)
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
            destination.write_bytes(response.read())
        results.append(
            {
                "engine": engine,
                "variant": label,
                "text": text,
                **wav_metadata(destination),
            }
        )
    return results


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--skip-supertonic", action="store_true")
    parser.add_argument("--skip-api", action="store_true")
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)

    results: list[dict[str, object]] = []
    if not args.skip_supertonic:
        results.extend(synthesize_supertonic(output))
    if not args.skip_api:
        results.extend(synthesize_api(output, "gpt-sovits", "nari"))
        results.extend(
            synthesize_api(output, "chatterbox", "custom-zero-shot-9446fe89e9f1")
        )
    report = {"texts": TEXTS, "results": results}
    (output / "metrics.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
