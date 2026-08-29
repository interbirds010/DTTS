from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

import httpx
from faster_whisper import WhisperModel

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from services.ai.app.tts.engine import (  # noqa: E402
    _base_seed,
    _retry_seed,
    build_gpt_sovits_payload,
)
from services.ai.app.tts.models import EmotionId, TtsRequest  # noqa: E402
from services.ai.app.tts.prompts import PromptRegistry  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("text")
    parser.add_argument("--voice", default="nminjun")
    parser.add_argument("--emotion", choices=[item.value for item in EmotionId], default="angry")
    parser.add_argument("--speed", type=float, default=1.15)
    parser.add_argument("--attempts", type=int, default=5)
    parser.add_argument("--whisper-model", default="small")
    args = parser.parse_args()

    request = TtsRequest(
        text=args.text,
        voice_id=args.voice,
        emotion_id=EmotionId(args.emotion),
        emotion_strength=0.7,
        speed=args.speed,
    )
    prompt = PromptRegistry(Path("services/ai/prompts")).resolve(
        request.voice_id, request.emotion_id
    )
    base_seed = _base_seed(request)
    seeds = [base_seed] + [
        _retry_seed(request, request.text, attempt) for attempt in range(1, args.attempts)
    ]
    recognizer = WhisperModel(args.whisper_model, device="cpu", compute_type="int8")

    with tempfile.TemporaryDirectory(prefix="dtts-first-syllable-") as temporary_dir:
        temporary_root = Path(temporary_dir)
        with httpx.Client(timeout=180) as client:
            for index, seed in enumerate(seeds):
                payload = build_gpt_sovits_payload(request, prompt, seed=seed)
                response = client.post("http://127.0.0.1:9880/tts", json=payload)
                response.raise_for_status()
                audio_path = temporary_root / f"attempt-{index}.wav"
                audio_path.write_bytes(response.content)
                segments, _ = recognizer.transcribe(
                    str(audio_path),
                    language="ko",
                    beam_size=5,
                    vad_filter=False,
                    word_timestamps=True,
                )
                segment_list = list(segments)
                transcript = " ".join(
                    segment.text.strip() for segment in segment_list
                ).strip()
                first_words = [
                    word
                    for segment in segment_list
                    for word in (segment.words or [])
                ][:3]
                timing = ",".join(
                    f"{word.word.strip()}:{word.start:.2f}-{word.end:.2f}"
                    for word in first_words
                )
                escaped = transcript.encode("unicode_escape").decode("ascii")
                escaped_timing = timing.encode("unicode_escape").decode("ascii")
                print(f"{index}\t{seed}\t{escaped}\t{escaped_timing}")


if __name__ == "__main__":
    main()
