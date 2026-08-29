# ruff: noqa: E501
from __future__ import annotations

import argparse
import asyncio
import csv
import hashlib
import html
import json
import math
import os
import random
import subprocess
import sys
import time
import wave
from array import array
from datetime import datetime, timezone
from difflib import SequenceMatcher
from pathlib import Path
from sys import byteorder
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

OUTPUT_ROOT = PROJECT_ROOT / "storage" / "original-voices" / "chatterbox-builtin-style-poc"
PROMPTS_ROOT = PROJECT_ROOT / "services" / "ai" / "prompts"
PUBLIC_VOICE_ROOT = PROJECT_ROOT / "apps" / "web" / "public" / "dtts-original-voices"
NEUTRAL_TEXT = "오늘의 핵심 내용을 차분하고 또렷하게 전해드리겠습니다."
HIGH_TENSION_TEXT = "잠깐만요! 이건 정말 놓치면 안 됩니다. 핵심만 빠르게 확인해 보세요!"
DELIVERIES = (
    {
        "id": "balanced",
        "seed": 246_813,
        "exaggeration": 0.65,
        "cfg_weight": 0.50,
        "temperature": 0.80,
    },
    {
        "id": "bright",
        "seed": 246_814,
        "exaggeration": 0.90,
        "cfg_weight": 0.45,
        "temperature": 0.85,
    },
    {
        "id": "punchy",
        "seed": 246_815,
        "exaggeration": 1.15,
        "cfg_weight": 0.35,
        "temperature": 0.90,
    },
)
SCRIPTS = (("neutral", NEUTRAL_TEXT), ("high-tension", HIGH_TENSION_TEXT))
EXISTING_VOICES = (
    ("nari", "아리"),
    ("nseoa", "서아"),
    ("nyuna", "유나"),
    ("njia", "지아"),
    ("nminjun", "민준"),
    ("njihoon", "지훈"),
    ("ndoyoon", "도윤"),
    ("nharam", "하람"),
)


class BuiltinStylePocError(RuntimeError):
    pass


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def tree_fingerprint(root: Path) -> dict[str, Any]:
    digest = hashlib.sha256()
    files = sorted(path for path in root.rglob("*") if path.is_file())
    for path in files:
        digest.update(path.relative_to(root).as_posix().encode())
        digest.update(sha256(path).encode())
    return {"file_count": len(files), "sha256": digest.hexdigest()}


def prepare_run_directory(output_root: Path, run_id: str) -> Path:
    output_root = output_root.resolve()
    run_dir = (output_root / run_id).resolve()
    if run_dir.parent != output_root:
        raise BuiltinStylePocError("run-id가 Chatterbox built-in PoC 경계를 벗어났습니다.")
    for protected in (PROMPTS_ROOT.resolve(), PUBLIC_VOICE_ROOT.resolve()):
        if run_dir == protected or protected in run_dir.parents:
            raise BuiltinStylePocError("제품 Registry 또는 정적 음성 자산에 쓸 수 없습니다.")
    if run_dir.exists() and any(run_dir.iterdir()):
        raise FileExistsError(f"기존 PoC run을 덮어쓸 수 없습니다: {run_dir}")
    run_dir.mkdir(parents=True, exist_ok=True)
    return run_dir


def inspect_wav(path: Path) -> dict[str, Any]:
    with wave.open(str(path), "rb") as source:
        channels, width, rate, count = (
            source.getnchannels(),
            source.getsampwidth(),
            source.getframerate(),
            source.getnframes(),
        )
        frames = source.readframes(count)
    if width != 2:
        raise BuiltinStylePocError(f"PCM16 WAV가 아닙니다: {path}")
    samples = array("h", frames)
    if byteorder == "big":
        samples.byteswap()
    peak_value = max((abs(value) for value in samples), default=0)
    rms = math.sqrt(sum(value * value for value in samples) / max(1, len(samples))) / 32768
    clipped = sum(abs(value) >= 32760 for value in samples)
    duration = count / rate
    return {
        "bytes": path.stat().st_size,
        "duration_seconds": round(duration, 6),
        "sample_rate_hz": rate,
        "channels": channels,
        "sample_width_bytes": width,
        "peak": round(peak_value / 32768, 8),
        "rms": round(rms, 8),
        "clipped_samples": clipped,
        "quality_passed": channels == 1
        and 16000 <= rate <= 48000
        and 0.5 <= duration <= 30
        and peak_value / 32768 >= 0.01
        and rms >= 0.003
        and clipped / max(1, len(samples)) <= 0.01,
        "sha256": sha256(path),
    }


def normalize_transcript(text: str) -> str:
    return "".join(character.lower() for character in text if character.isalnum())


def transcribe_many(paths: list[Path]) -> dict[str, str]:
    python = Path.home() / "miniforge3" / "envs" / "dtts-gpt-sovits" / "python.exe"
    code = """
import json,sys
from faster_whisper import WhisperModel
model=WhisperModel('small',device='cpu',compute_type='int8')
result={}
for path in json.loads(sys.argv[1]):
 segments,_=model.transcribe(path,language='ko',beam_size=5,vad_filter=True)
 result[path]=' '.join(segment.text.strip() for segment in segments).strip()
print(json.dumps(result,ensure_ascii=False))
"""
    completed = subprocess.run(
        [str(python), "-c", code, json.dumps([str(path) for path in paths])],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=300,
        env={**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"},
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        check=False,
    )
    if completed.returncode:
        raise BuiltinStylePocError(f"ASR 검증 실패: {completed.stderr[-600:]}")
    return json.loads(completed.stdout.strip().splitlines()[-1])


def generate_only(run_dir: Path) -> None:
    import torch
    import torchaudio
    from chatterbox.mtl_tts import ChatterboxMultilingualTTS

    from services.ai.scripts.chatterbox_worker import model_snapshot

    if not torch.cuda.is_available():
        raise BuiltinStylePocError("CUDA를 사용할 수 없습니다.")
    snapshot = model_snapshot()
    conds = snapshot / "conds.pt"
    if not conds.is_file():
        raise BuiltinStylePocError("Chatterbox bundled conds.pt를 찾지 못했습니다.")
    model = ChatterboxMultilingualTTS.from_local(snapshot, device="cuda", t3_model="v3")
    if model.conds is None:
        raise BuiltinStylePocError("bundled voice condition이 로드되지 않았습니다.")
    records = []
    for delivery in DELIVERIES:
        for script_id, text in SCRIPTS:
            seed = int(delivery["seed"]) + (1 if script_id == "high-tension" else 0)
            random.seed(seed)
            torch.manual_seed(seed)
            torch.cuda.manual_seed_all(seed)
            started = time.perf_counter()
            wav = model.generate(
                text,
                language_id="ko",
                exaggeration=delivery["exaggeration"],
                cfg_weight=delivery["cfg_weight"],
                temperature=delivery["temperature"],
            )
            destination = run_dir / "audio" / str(delivery["id"]) / f"{script_id}.wav"
            destination.parent.mkdir(parents=True, exist_ok=True)
            torchaudio.save(str(destination), wav, model.sr, encoding="PCM_S", bits_per_sample=16)
            records.append(
                {
                    "delivery_id": delivery["id"],
                    "script_id": script_id,
                    "text": text,
                    "audio": destination.relative_to(run_dir).as_posix(),
                    "seed": seed,
                    "exaggeration": delivery["exaggeration"],
                    "cfg_weight": delivery["cfg_weight"],
                    "temperature": delivery["temperature"],
                    "generation_seconds": round(time.perf_counter() - started, 3),
                }
            )
    (run_dir / "generation.json").write_text(
        json.dumps(
            {
                "model": "Chatterbox Multilingual V3",
                "identity_source": "bundled conds.pt",
                "reference_audio_used": False,
                "conds_sha256": sha256(conds),
                "outputs": records,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )


async def run_gpu_generation(run_dir: Path) -> dict[str, bool]:
    from services.ai.app.config import get_settings
    from services.ai.app.tts.chatterbox_engine import (
        ChatterboxWorkerController,
        ChatterboxWorkerEngine,
        GptSovitsProcessController,
    )
    from services.ai.app.tts.engine import GptSovitsHttpEngine
    from services.ai.app.tts.gpu_lock import GpuInferenceFileLock

    settings = get_settings()
    runtime = PROJECT_ROOT / "storage" / "run"
    logs = PROJECT_ROOT / "storage" / "logs"
    gpt = GptSovitsHttpEngine(settings.gpt_sovits_api_url, settings.gpt_sovits_timeout_seconds)
    chatter = ChatterboxWorkerEngine("http://127.0.0.1:9881")
    gpt_ctl = GptSovitsProcessController(
        base_url=settings.gpt_sovits_api_url,
        engine_python=settings.gpt_sovits_python,
        engine_root=PROJECT_ROOT / "vendor" / "GPT-SoVITS",
        inference_config=(
            PROJECT_ROOT / "services" / "ai" / "config" / "gpt-sovits-v2pro.yaml"
        ),
        runtime_dir=runtime,
        log_dir=logs,
    )
    chatter_ctl = ChatterboxWorkerController(
        base_url="http://127.0.0.1:9881",
        project_root=PROJECT_ROOT,
        python_path=(
            Path.home() / "miniforge3" / "envs" / "dtts-chatterbox" / "python.exe"
        ),
        runtime_dir=runtime,
        log_dir=logs,
    )
    lock = GpuInferenceFileLock(runtime / "gpu-inference.lock")
    await asyncio.to_thread(lock.acquire)
    gpt_running, chatter_running = await gpt.healthcheck(), await chatter.healthcheck()
    restored = False
    try:
        await gpt_ctl.stop_if_running()
        await chatter_ctl.stop_if_running()
        python = Path.home() / "miniforge3" / "envs" / "dtts-chatterbox" / "python.exe"
        completed = await asyncio.to_thread(
            subprocess.run,
            [
                str(python),
                str(Path(__file__).resolve()),
                "--generate-only",
                "--run-dir",
                str(run_dir),
            ],
            cwd=PROJECT_ROOT,
            env={
                **os.environ,
                "PYTHONUTF8": "1",
                "PYTHONIOENCODING": "utf-8",
                "HF_HOME": str(
                    PROJECT_ROOT
                    / "storage"
                    / "models"
                    / "chatterbox"
                    / "huggingface"
                ),
                "HF_HUB_OFFLINE": "1",
                "TRANSFORMERS_OFFLINE": "1",
            },
            timeout=900,
            check=False,
        )
        if completed.returncode:
            raise BuiltinStylePocError(
                f"Chatterbox built-in 합성 실패: exit {completed.returncode}"
            )
    finally:
        try:
            await chatter_ctl.stop_if_running()
            if gpt_running:
                await gpt_ctl.start()
                restored = await gpt.healthcheck()
            elif chatter_running:
                await chatter_ctl.start()
                restored = await chatter.healthcheck()
            else:
                restored = True
        finally:
            await asyncio.to_thread(lock.release)
    return {
        "gpt_initially_running": gpt_running,
        "chatterbox_initially_running": chatter_running,
        "initial_engine_state_restored": restored,
    }


def analyze_identity(run_dir: Path, outputs: list[dict[str, Any]]) -> dict[str, Any]:
    from services.ai.app.tts.speaker_identity import SpeakerIdentityVerifier

    verifier = SpeakerIdentityVerifier(PROJECT_ROOT / "vendor" / "GPT-SoVITS", device="cpu")
    embeddings = {item["audio"]: verifier.embedding(run_dir / item["audio"]) for item in outputs}
    existing = {
        voice_id: verifier.embedding(
            PROMPTS_ROOT / "voices" / voice_id / "normal" / "reference.wav"
        )
        for voice_id, _ in EXISTING_VOICES
    }
    anchor = embeddings[outputs[0]["audio"]]
    identity = [
        {
            "delivery_id": item["delivery_id"],
            "script_id": item["script_id"],
            "similarity_to_balanced_neutral": round(
                float(verifier.similarity(anchor, embeddings[item["audio"]])), 6
            ),
        }
        for item in outputs
    ]
    comparisons = []
    for item in outputs:
        for voice_id, display_name in EXISTING_VOICES:
            comparisons.append(
                {
                    "delivery_id": item["delivery_id"],
                    "script_id": item["script_id"],
                    "voice_id": voice_id,
                    "display_name": display_name,
                    "speaker_similarity": round(
                        float(verifier.similarity(embeddings[item["audio"]], existing[voice_id])), 6
                    ),
                }
            )
    return {
        "model": "ERes2NetV2",
        "identity_consistency": identity,
        "existing_voice_comparisons": comparisons,
        "collision_review_threshold": 0.86,
    }


def write_listen_page(run_dir: Path, manifest: dict[str, Any]) -> None:
    cards = []
    for item in manifest["outputs"]:
        cards.append(
            f"<article><h2>{html.escape(item['delivery_id'])} · {html.escape(item['script_id'])}</h2>"
            f"<p>{html.escape(item['text'])}</p><audio controls preload='metadata' src='{html.escape(item['audio'])}'></audio>"
            f"<small>ASR {item['asr']['character_similarity']:.3f} · identity {item['identity_similarity']:.3f}</small></article>"
        )
    (run_dir / "listen.html").write_text(
        """<!doctype html><html lang='ko'><head><meta charset='utf-8'>
<meta name='viewport' content='width=device-width,initial-scale=1'><title>Chatterbox built-in style PoC</title><style>
:root{color-scheme:dark;font-family:system-ui;background:#0f172a;color:#f8fafc}body{max-width:1100px;margin:auto;padding:24px}
.notice{padding:14px;border:1px solid #38bdf8;background:#082f49;border-radius:12px}.grid{display:grid;grid-template-columns:1fr 1fr;gap:14px}
article{background:#1e293b;border:1px solid #475569;border-radius:14px;padding:16px}audio{width:100%}small{color:#fbbf24}@media(max-width:760px){.grid{grid-template-columns:1fr}}</style></head><body>
<h1>Chatterbox V3 built-in voice · 숏폼 전달 스타일 PoC</h1><p class='notice'>외부·TikTok·개인·Supertonic reference를 사용하지 않았습니다. bundled conds.pt의 한 화자만 사용했으며 Registry와 분리된 청취 검토용입니다.</p><main class='grid'>"""
        + "".join(cards)
        + "</main><script>document.querySelectorAll('audio').forEach(a=>a.onplay=()=>document.querySelectorAll('audio').forEach(b=>{if(a!==b)b.pause()}))</script></body></html>",
        encoding="utf-8",
    )


async def main_async(args: argparse.Namespace) -> int:
    run_dir = prepare_run_directory(OUTPUT_ROOT, args.run_id)
    before = {
        "prompts": tree_fingerprint(PROMPTS_ROOT),
        "public": tree_fingerprint(PUBLIC_VOICE_ROOT),
    }
    engine_state = await run_gpu_generation(run_dir)
    generation = json.loads((run_dir / "generation.json").read_text(encoding="utf-8"))
    outputs = generation["outputs"]
    paths = [run_dir / item["audio"] for item in outputs]
    transcripts = transcribe_many(paths)
    identity = analyze_identity(run_dir, outputs)
    identity_lookup = {
        (row["delivery_id"], row["script_id"]): row["similarity_to_balanced_neutral"]
        for row in identity["identity_consistency"]
    }
    for item, path in zip(outputs, paths, strict=True):
        recognized = transcripts[str(path)]
        score = SequenceMatcher(
            None, normalize_transcript(item["text"]), normalize_transcript(recognized)
        ).ratio()
        item["wav"] = inspect_wav(path)
        item["asr"] = {
            "recognized": recognized,
            "character_similarity": round(score, 6),
            "passed": score >= 0.90,
        }
        item["identity_similarity"] = identity_lookup[(item["delivery_id"], item["script_id"])]
    after = {
        "prompts": tree_fingerprint(PROMPTS_ROOT),
        "public": tree_fingerprint(PUBLIC_VOICE_ROOT),
    }
    manifest = {
        "schema_version": 1,
        "run_id": args.run_id,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "model": "Chatterbox Multilingual V3",
        "identity_source": "bundled conds.pt",
        "reference_audio_used": False,
        "forbidden_reference_sources_used": [],
        "registered": False,
        "product_assets_unchanged": before == after,
        "engine_state": engine_state,
        "conds_sha256": generation["conds_sha256"],
        "outputs": outputs,
        "speaker_identity": identity,
        "summary": {
            "wav_all_passed": all(item["wav"]["quality_passed"] for item in outputs),
            "asr_all_passed": all(item["asr"]["passed"] for item in outputs),
            "minimum_identity_similarity": min(item["identity_similarity"] for item in outputs),
            "manual_listening_required": True,
        },
    }
    (run_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (run_dir / "wav-quality.json").write_text(
        json.dumps(
            [{"audio": item["audio"], **item["wav"]} for item in outputs],
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    (run_dir / "asr-results.json").write_text(
        json.dumps(
            [{"audio": item["audio"], **item["asr"]} for item in outputs],
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    with (run_dir / "speaker-similarity.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(
            stream,
            fieldnames=(
                "delivery_id",
                "script_id",
                "voice_id",
                "display_name",
                "speaker_similarity",
            ),
        )
        writer.writeheader()
        writer.writerows(identity["existing_voice_comparisons"])
    write_listen_page(run_dir, manifest)
    print(
        json.dumps({"run_dir": str(run_dir), **manifest["summary"]}, ensure_ascii=False, indent=2)
    )
    return 0


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Chatterbox bundled voice의 숏폼 전달 스타일을 격리 검증합니다."
    )
    parser.add_argument("--run-id", default=f"builtin-style-{datetime.now():%Y%m%d-%H%M%S}")
    parser.add_argument("--generate-only", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--run-dir", type=Path, help=argparse.SUPPRESS)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if args.generate_only:
        if args.run_dir is None or args.run_dir.resolve().parent != OUTPUT_ROOT.resolve():
            raise BuiltinStylePocError("generate-only 출력 경계가 올바르지 않습니다.")
        generate_only(args.run_dir.resolve())
        return 0
    return asyncio.run(main_async(args))


if __name__ == "__main__":
    raise SystemExit(main())
