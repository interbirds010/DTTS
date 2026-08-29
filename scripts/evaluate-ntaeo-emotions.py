# ruff: noqa: E501
from __future__ import annotations

import argparse
import html
import json
import runpy
import subprocess
from datetime import datetime, timezone
from difflib import SequenceMatcher
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
OUTPUT_ROOT = (
    PROJECT_ROOT
    / "storage"
    / "original-voices"
    / "chatterbox-builtin-style-poc"
)
EMOTIONS = ("normal", "happy", "sad", "angry")
EXPECTED_TEXT = "오늘 준비한 중요한 소식을 지금부터 또렷하게 전해드리겠습니다."


def normalize(text: str) -> str:
    return "".join(character.lower() for character in text if character.isalnum())


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("run_id")
    args = parser.parse_args()
    run_dir = (OUTPUT_ROOT / args.run_id).resolve()
    if run_dir.parent != OUTPUT_ROOT.resolve() or not run_dir.is_dir():
        raise ValueError("태오 감정 검증 run 경계가 올바르지 않습니다.")

    helpers = runpy.run_path(
        str(PROJECT_ROOT / "scripts" / "evaluate-personal-reference-cross-engine-poc.py")
    )
    paths = [run_dir / f"{emotion}.wav" for emotion in EMOTIONS]
    if not all(path.is_file() for path in paths):
        raise FileNotFoundError("태오 4감정 WAV가 모두 필요합니다.")
    transcripts = helpers["transcribe_many"](paths)
    inspect_wav = helpers["inspect_wav"]

    from services.ai.app.tts.speaker_identity import SpeakerIdentityVerifier

    verifier = SpeakerIdentityVerifier(PROJECT_ROOT / "vendor" / "GPT-SoVITS", device="cpu")
    embeddings = {emotion: verifier.embedding(path) for emotion, path in zip(EMOTIONS, paths, strict=True)}
    normal_embedding = embeddings["normal"]
    outputs = []
    for emotion, path in zip(EMOTIONS, paths, strict=True):
        wav = inspect_wav(path)
        recognized = transcripts[str(path)]
        asr_score = SequenceMatcher(None, normalize(EXPECTED_TEXT), normalize(recognized)).ratio()
        outputs.append(
            {
                "emotion": emotion,
                "audio": path.name,
                "wav": wav,
                "asr": {
                    "expected": EXPECTED_TEXT,
                    "recognized": recognized,
                    "character_similarity": round(asr_score, 6),
                    "passed": asr_score >= 0.9,
                },
                "speaker_similarity_to_normal": round(
                    float(verifier.similarity(normal_embedding, embeddings[emotion])), 6
                ),
                "characters_per_second": round(
                    len(normalize(EXPECTED_TEXT)) / wav["duration_seconds"], 4
                ),
            }
        )

    normal = outputs[0]
    for item in outputs:
        item["acoustic_delta_from_normal"] = {
            "duration_percent": round(
                (item["wav"]["duration_seconds"] / normal["wav"]["duration_seconds"] - 1)
                * 100,
                3,
            ),
            "rms_percent": round(
                (item["wav"]["rms"] / normal["wav"]["rms"] - 1) * 100,
                3,
            ),
            "speaking_rate_percent": round(
                (item["characters_per_second"] / normal["characters_per_second"] - 1)
                * 100,
                3,
            ),
        }

    manifest = {
        "schema_version": 1,
        "run_id": args.run_id,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "voice_id": "ntaeo",
        "display_name": "태오",
        "engine": "chatterbox-multilingual-v3",
        "identity_source": "bundled conds.pt",
        "reference_audio_used": False,
        "expected_text": EXPECTED_TEXT,
        "outputs": outputs,
        "summary": {
            "wav_all_passed": all(item["wav"]["quality_passed"] for item in outputs),
            "asr_all_passed": all(item["asr"]["passed"] for item in outputs),
            "minimum_speaker_similarity_to_normal": min(
                item["speaker_similarity_to_normal"] for item in outputs
            ),
            "manual_emotion_listening_required": True,
        },
    }
    (run_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    cards = []
    for item in outputs:
        delta = item["acoustic_delta_from_normal"]
        wav_name = item["audio"]
        mp3_name = f"{Path(wav_name).stem}.mp3"
        subprocess.run(
            [
                "ffmpeg",
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-i",
                str(run_dir / wav_name),
                "-codec:a",
                "libmp3lame",
                "-b:a",
                "192k",
                str(run_dir / mp3_name),
            ],
            check=True,
        )
        cards.append(
            f"<article><h2>{html.escape(item['emotion'])}</h2>"
            f"<audio controls preload='metadata'>"
            f"<source src='{html.escape(mp3_name)}' type='audio/mpeg'>"
            f"<source src='{html.escape(wav_name)}' type='audio/wav'>"
            "이 브라우저에서는 오디오를 재생할 수 없습니다.</audio>"
            f"<p><a href='{html.escape(mp3_name)}' download>MP3 직접 열기/다운로드</a></p>"
            f"<p>ASR {item['asr']['character_similarity']:.3f} · 화자 유사도 "
            f"{item['speaker_similarity_to_normal']:.3f}</p>"
            f"<small>길이 Δ {delta['duration_percent']:+.1f}% · RMS Δ "
            f"{delta['rms_percent']:+.1f}% · 발화율 Δ {delta['speaking_rate_percent']:+.1f}%</small>"
            "</article>"
        )
    (run_dir / "listen.html").write_text(
        """<!doctype html><html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>태오 감정 검증</title>
<style>:root{color-scheme:dark;font-family:system-ui;background:#0f172a;color:#f8fafc}
body{max-width:960px;margin:auto;padding:24px}.grid{display:grid;grid-template-columns:1fr 1fr;gap:14px}
article{padding:16px;border:1px solid #475569;border-radius:14px;background:#1e293b}audio{width:100%}
small{color:#fbbf24}@media(max-width:700px){.grid{grid-template-columns:1fr}}</style></head><body>
<h1>태오 · bundled voice 4감정 청취</h1><p>동일 문장과 동일 bundled conds.pt 화자입니다. 자동 지표와 별도로 감정 구분은 직접 청취가 필요합니다.</p><main class="grid">"""
        + "".join(cards)
        + """</main><script>document.querySelectorAll('audio').forEach(a=>a.onplay=()=>
document.querySelectorAll('audio').forEach(b=>{if(a!==b)b.pause()}))</script></body></html>""",
        encoding="utf-8",
    )
    print(json.dumps(manifest["summary"], ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
