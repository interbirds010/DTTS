from __future__ import annotations

import argparse
import asyncio
import csv
import hashlib
import html
import json
import math
import os
import shutil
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

OUTPUT_ROOT = (
    PROJECT_ROOT / "storage" / "original-voices" / "personal-reference-poc"
)
PROMPTS_ROOT = PROJECT_ROOT / "services" / "ai" / "prompts"
PUBLIC_VOICE_ROOT = PROJECT_ROOT / "apps" / "web" / "public" / "dtts-original-voices"
DEFAULT_SOURCE = Path.home() / "Downloads" / "extracted_voice_verified.wav"
DEFAULT_PROMPT_TEXT = (
    "다이소에서 삼천 원짜리 이건 무조건 사야 되는겨. "
    "맨날 락스로 빡빡 문질러도 안 지워지던 찌든 때가."
)
NEUTRAL_TEXT = "오늘은 새로운 이야기와 중요한 정보를 차분하고 또렷하게 전해드리겠습니다."
STYLE_TEXT = "잠깐만요. 이건 시작부터 결과가 다릅니다. 핵심만 빠르게 확인해 보세요."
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
SEED = 137_541


class PersonalReferencePocError(RuntimeError):
    pass


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def tree_fingerprint(root: Path) -> dict[str, Any]:
    files = sorted(path for path in root.rglob("*") if path.is_file())
    digest = hashlib.sha256()
    for path in files:
        relative = path.relative_to(root).as_posix()
        digest.update(relative.encode("utf-8"))
        digest.update(b"\0")
        digest.update(sha256(path).encode("ascii"))
        digest.update(b"\n")
    return {
        "root": str(root),
        "file_count": len(files),
        "sha256": digest.hexdigest(),
    }


def prepare_run_directory(output_root: Path, run_id: str) -> Path:
    output_root = output_root.resolve()
    run_dir = (output_root / run_id).resolve()
    if run_dir.parent != output_root:
        raise PersonalReferencePocError("run-id가 개인 음성 PoC 출력 경계를 벗어났습니다.")
    for protected in (PROMPTS_ROOT.resolve(), PUBLIC_VOICE_ROOT.resolve()):
        if run_dir == protected or protected in run_dir.parents:
            raise PersonalReferencePocError("PoC 결과를 제품 Registry/정적 자산에 쓸 수 없습니다.")
    if run_dir.exists() and any(run_dir.iterdir()):
        raise FileExistsError(f"기존 PoC run을 덮어쓸 수 없습니다: {run_dir}")
    run_dir.mkdir(parents=True, exist_ok=True)
    return run_dir


def inspect_wav(path: Path) -> dict[str, Any]:
    try:
        with wave.open(str(path), "rb") as source:
            channels = source.getnchannels()
            sample_width = source.getsampwidth()
            sample_rate = source.getframerate()
            frames_count = source.getnframes()
            compression = source.getcomptype()
            frames = source.readframes(frames_count)
    except (OSError, EOFError, wave.Error) as exc:
        raise PersonalReferencePocError(f"유효한 PCM WAV가 아닙니다: {path}") from exc
    if sample_width != 2 or compression != "NONE":
        raise PersonalReferencePocError(f"16-bit PCM WAV가 아닙니다: {path}")
    samples = array("h")
    samples.frombytes(frames)
    if byteorder == "big":
        samples.byteswap()
    peak_sample = max((abs(value) for value in samples), default=0)
    rms = (
        math.sqrt(sum(value * value for value in samples) / len(samples)) / 32768.0
        if samples
        else 0.0
    )
    threshold = 64
    first_active = next(
        (
            frame
            for frame in range(frames_count)
            if any(
                abs(samples[frame * channels + channel]) >= threshold
                for channel in range(channels)
            )
        ),
        frames_count,
    )
    last_active = next(
        (
            frame
            for frame in range(frames_count - 1, -1, -1)
            if any(
                abs(samples[frame * channels + channel]) >= threshold
                for channel in range(channels)
            )
        ),
        -1,
    )
    duration = frames_count / sample_rate if sample_rate else 0.0
    leading = first_active / sample_rate if sample_rate else duration
    trailing = (
        (frames_count - 1 - last_active) / sample_rate
        if sample_rate and last_active >= 0
        else duration
    )
    clipped = sum(abs(value) >= 32_760 for value in samples)
    quality_passed = (
        channels == 1
        and 16_000 <= sample_rate <= 48_000
        and 0.5 <= duration <= 30.0
        and peak_sample / 32768.0 >= 0.01
        and rms >= 0.003
        and clipped / max(1, len(samples)) <= 0.01
        and leading <= 0.75
        and trailing <= 0.75
    )
    return {
        "path": str(path),
        "bytes": path.stat().st_size,
        "duration_seconds": round(duration, 6),
        "sample_rate_hz": sample_rate,
        "channels": channels,
        "sample_width_bytes": sample_width,
        "peak": round(peak_sample / 32768.0, 8),
        "rms": round(rms, 8),
        "clipped_samples": clipped,
        "leading_silence_seconds": round(leading, 6),
        "trailing_silence_seconds": round(trailing, 6),
        "quality_passed": quality_passed,
        "sha256": sha256(path),
    }


def extract_reference(source: Path, destination: Path, start: float, end: float) -> None:
    with wave.open(str(source), "rb") as input_wav:
        rate = input_wav.getframerate()
        total_frames = input_wav.getnframes()
        start_frame = max(0, round(start * rate))
        end_frame = min(total_frames, round(end * rate))
        if end_frame <= start_frame:
            raise PersonalReferencePocError("reference 구간이 비어 있습니다.")
        input_wav.setpos(start_frame)
        frames = input_wav.readframes(end_frame - start_frame)
        parameters = input_wav.getparams()
    destination.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(destination), "wb") as output_wav:
        output_wav.setparams(parameters)
        output_wav.writeframes(frames)
    duration = inspect_wav(destination)["duration_seconds"]
    if not 3.0 <= duration <= 10.0:
        raise PersonalReferencePocError(
            f"reference는 3~10초여야 합니다: {duration:.3f}초"
        )


def normalize_transcript(text: str) -> str:
    return "".join(character.lower() for character in text if character.isalnum())


def transcribe_many(paths: list[Path]) -> dict[str, str]:
    python = Path.home() / "miniforge3" / "envs" / "dtts-gpt-sovits" / "python.exe"
    if not python.is_file():
        raise PersonalReferencePocError("faster-whisper 실행 환경을 찾지 못했습니다.")
    code = """
import json, sys
from faster_whisper import WhisperModel
paths=json.loads(sys.argv[1])
model=WhisperModel('small', device='cpu', compute_type='int8')
result={}
for path in paths:
    segments,_=model.transcribe(path, language='ko', beam_size=5, vad_filter=True)
    result[path]=' '.join(segment.text.strip() for segment in segments).strip()
print(json.dumps(result, ensure_ascii=False))
"""
    environment = os.environ.copy()
    environment.update(PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    completed = subprocess.run(
        [str(python), "-c", code, json.dumps([str(path) for path in paths])],
        cwd=PROJECT_ROOT,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=300,
        check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if completed.returncode != 0:
        raise PersonalReferencePocError(
            f"ASR 검증 실패: {completed.stderr.strip()[:600]}"
        )
    return json.loads(completed.stdout.strip().splitlines()[-1])


def relative(run_dir: Path, path: Path) -> str:
    return path.resolve().relative_to(run_dir.resolve()).as_posix()


async def synthesize_engines(
    run_dir: Path, reference: Path, prompt_text: str
) -> tuple[list[dict[str, Any]], dict[str, bool]]:
    from services.ai.app.config import get_settings
    from services.ai.app.tts.chatterbox_engine import (
        ChatterboxWorkerController,
        ChatterboxWorkerEngine,
        GptSovitsProcessController,
    )
    from services.ai.app.tts.engine import GptSovitsHttpEngine
    from services.ai.app.tts.gpu_lock import GpuInferenceFileLock
    from services.ai.app.tts.models import (
        EmotionId,
        PromptReference,
        TtsRequest,
    )

    settings = get_settings()
    runtime_dir = PROJECT_ROOT / "storage" / "run"
    log_dir = PROJECT_ROOT / "storage" / "logs"
    chatterbox_url = "http://127.0.0.1:9881"
    gpt = GptSovitsHttpEngine(
        base_url=settings.gpt_sovits_api_url,
        timeout_seconds=settings.gpt_sovits_timeout_seconds,
    )
    chatterbox = ChatterboxWorkerEngine(chatterbox_url)
    gpt_controller = GptSovitsProcessController(
        base_url=settings.gpt_sovits_api_url,
        engine_python=settings.gpt_sovits_python,
        engine_root=PROJECT_ROOT / "vendor" / "GPT-SoVITS",
        inference_config=(
            PROJECT_ROOT / "services" / "ai" / "config" / "gpt-sovits-v2pro.yaml"
        ),
        runtime_dir=runtime_dir,
        log_dir=log_dir,
    )
    chatterbox_controller = ChatterboxWorkerController(
        base_url=chatterbox_url,
        project_root=PROJECT_ROOT,
        python_path=(Path.home() / "miniforge3" / "envs" / "dtts-chatterbox" / "python.exe"),
        runtime_dir=runtime_dir,
        log_dir=log_dir,
    )
    prompts = {
        "gpt-sovits": PromptReference(
            voice_id="personal-reference-poc",
            emotion_id=EmotionId.NORMAL,
            audio_path=str(reference),
            prompt_text=prompt_text,
            prompt_lang="ko",
            is_custom=False,
            engine="gpt-sovits",
            model_family="v2",
            inference_seed=SEED,
        ),
        "chatterbox": PromptReference(
            voice_id="personal-reference-poc",
            emotion_id=EmotionId.NORMAL,
            audio_path=str(reference),
            prompt_text=prompt_text,
            prompt_lang="ko",
            is_custom=False,
            engine="chatterbox-multilingual-v3",
            inference_seed=SEED,
        ),
    }
    scripts = {"neutral": NEUTRAL_TEXT, "style": STYLE_TEXT}
    records: list[dict[str, Any]] = []
    lock = GpuInferenceFileLock(runtime_dir / "gpu-inference.lock")
    await asyncio.to_thread(lock.acquire)
    gpt_initially_running = await gpt.healthcheck()
    chatterbox_initially_running = await chatterbox.healthcheck()
    restored = False
    try:
        await chatterbox_controller.stop_if_running()
        await gpt_controller.start()
        for script_id, text in scripts.items():
            request = TtsRequest(
                text=text,
                voice_id="personal-reference-poc",
                emotion_id=EmotionId.NORMAL,
                emotion_strength=0.7,
                speed=1.0,
            )
            destination = run_dir / "audio" / "gpt-sovits" / f"{script_id}.wav"
            destination.parent.mkdir(parents=True, exist_ok=True)
            started = time.perf_counter()
            destination.write_bytes(await gpt.synthesize(request, prompts["gpt-sovits"]))
            records.append(
                {
                    "engine": "gpt-sovits",
                    "script_id": script_id,
                    "text": text,
                    "audio": relative(run_dir, destination),
                    "generation_seconds": round(time.perf_counter() - started, 3),
                }
            )

        await gpt_controller.stop_if_running()
        await chatterbox_controller.start()
        for script_id, text in scripts.items():
            request = TtsRequest(
                text=text,
                voice_id="personal-reference-poc",
                emotion_id=EmotionId.NORMAL,
                emotion_strength=0.7,
                speed=1.0,
            )
            destination = run_dir / "audio" / "chatterbox" / f"{script_id}.wav"
            destination.parent.mkdir(parents=True, exist_ok=True)
            started = time.perf_counter()
            destination.write_bytes(
                await chatterbox.synthesize(request, prompts["chatterbox"])
            )
            records.append(
                {
                    "engine": "chatterbox-multilingual-v3",
                    "script_id": script_id,
                    "text": text,
                    "audio": relative(run_dir, destination),
                    "generation_seconds": round(time.perf_counter() - started, 3),
                }
            )
    finally:
        try:
            await chatterbox_controller.stop_if_running()
            if gpt_initially_running:
                await gpt_controller.start()
                restored = await gpt.healthcheck()
            elif chatterbox_initially_running:
                await chatterbox_controller.start()
                restored = await chatterbox.healthcheck()
            else:
                restored = True
        finally:
            await asyncio.to_thread(lock.release)
    return records, {
        "gpt_initially_running": gpt_initially_running,
        "chatterbox_initially_running": chatterbox_initially_running,
        "initial_engine_state_restored": restored,
    }


def analyze_identity(
    run_dir: Path, reference: Path, outputs: list[dict[str, Any]]
) -> dict[str, Any]:
    from services.ai.app.tts.speaker_identity import SpeakerIdentityVerifier

    verifier = SpeakerIdentityVerifier(PROJECT_ROOT / "vendor" / "GPT-SoVITS", device="cpu")
    reference_embedding = verifier.embedding(reference)
    output_embeddings = {
        (item["engine"], item["script_id"]): verifier.embedding(run_dir / item["audio"])
        for item in outputs
    }
    source_rows = []
    existing_rows = []
    existing_embeddings = {}
    for voice_id, display_name in EXISTING_VOICES:
        path = PROMPTS_ROOT / "voices" / voice_id / "normal" / "reference.wav"
        existing_embeddings[voice_id] = verifier.embedding(path)
        existing_rows.append(
            {
                "target": "source-reference",
                "voice_id": voice_id,
                "display_name": display_name,
                "speaker_similarity": round(
                    float(verifier.similarity(reference_embedding, existing_embeddings[voice_id])),
                    6,
                ),
            }
        )
    for item in outputs:
        key = (item["engine"], item["script_id"])
        embedding = output_embeddings[key]
        source_rows.append(
            {
                "engine": item["engine"],
                "script_id": item["script_id"],
                "speaker_similarity_to_source": round(
                    float(verifier.similarity(reference_embedding, embedding)), 6
                ),
            }
        )
        for voice_id, display_name in EXISTING_VOICES:
            existing_rows.append(
                {
                    "target": f"{item['engine']}:{item['script_id']}",
                    "voice_id": voice_id,
                    "display_name": display_name,
                    "speaker_similarity": round(
                        float(verifier.similarity(embedding, existing_embeddings[voice_id])),
                        6,
                    ),
                }
            )
    cross_rows = []
    for script_id in ("neutral", "style"):
        left = output_embeddings[("gpt-sovits", script_id)]
        right = output_embeddings[("chatterbox-multilingual-v3", script_id)]
        cross_rows.append(
            {
                "script_id": script_id,
                "gpt_sovits_vs_chatterbox": round(
                    float(verifier.similarity(left, right)), 6
                ),
            }
        )
    return {
        "model": "ERes2NetV2",
        "device": "cpu",
        "source_identity": source_rows,
        "cross_engine": cross_rows,
        "existing_voice_comparisons": existing_rows,
        "thresholds": {
            "minimum_source_similarity": 0.75,
            "manual_review_collision_at_or_above": 0.86,
            "exclude_collision_at_or_above": 0.90,
        },
    }


def write_listen_page(run_dir: Path, manifest: dict[str, Any]) -> Path:
    cards = []
    reference = manifest["reference"]
    cards.append(
        "<article><h2>원본 reference</h2>"
        f"<p>{html.escape(reference['prompt_text'])}</p>"
        f"<audio controls preload='metadata' src='{html.escape(reference['audio'])}'></audio>"
        f"<small>{reference['wav']['duration_seconds']:.3f}초 · "
        "원본에서 무손실 구간 추출</small></article>"
    )
    identity = {
        (row["engine"], row["script_id"]): row["speaker_similarity_to_source"]
        for row in manifest["speaker_identity"]["source_identity"]
    }
    for item in manifest["outputs"]:
        cards.append(
            f"<article><h2>{html.escape(item['engine'])} · {html.escape(item['script_id'])}</h2>"
            f"<p>{html.escape(item['text'])}</p>"
            f"<audio controls preload='metadata' src='{html.escape(item['audio'])}'></audio>"
            f"<small>ASR {item['asr']['character_similarity']:.3f} · 원본 화자 유사도 "
            f"{identity[(item['engine'], item['script_id'])]:.3f}</small></article>"
        )
    page = run_dir / "listen.html"
    page.write_text(
        """<!doctype html><html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>DTTS 개인 음성 교차 엔진 PoC</title><style>
:root{color-scheme:dark;font-family:system-ui;background:#0f172a;color:#f8fafc}
body{max-width:1100px;margin:auto;padding:24px}.notice{padding:14px;border:1px solid #f59e0b;
background:#78350f;border-radius:12px}.grid{display:grid;grid-template-columns:1fr 1fr;gap:14px;
margin-top:18px}article{background:#1e293b;border:1px solid #475569;border-radius:14px;padding:16px}
p{line-height:1.65;color:#dbeafe}audio{width:100%}small{display:block;color:#fbbf24;margin-top:8px}
@media(max-width:760px){.grid{grid-template-columns:1fr}}</style></head><body>
<h1>개인 음성 reference · GPT-SoVITS / Chatterbox PoC</h1>
<p class="notice"><strong>제품 Voice Registry에 연결되지 않은 사용자 본인 음성
실험입니다.</strong><br>
원본과 결과는 이 storage run에만 보관됩니다.</p><main class="grid">"""
        + "".join(cards)
        + """</main><script>
document.querySelectorAll('audio').forEach(a=>a.addEventListener('play',()=>
document.querySelectorAll('audio').forEach(b=>{if(a!==b)b.pause()})))</script></body></html>""",
        encoding="utf-8",
    )
    return page


def write_evaluation_artifacts(run_dir: Path, manifest: dict[str, Any]) -> None:
    wav_quality = {
        "source": manifest["source"]["wav"],
        "reference": manifest["reference"]["wav"],
        "outputs": [
            {
                "engine": item["engine"],
                "script_id": item["script_id"],
                "wav": item["wav"],
            }
            for item in manifest["outputs"]
        ],
    }
    (run_dir / "wav-quality.json").write_text(
        json.dumps(wav_quality, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    asr_results = {
        "reference": {
            "expected": manifest["reference"]["prompt_text"],
            "recognized": manifest["reference"]["asr_text"],
            "character_similarity": manifest["reference"]["prompt_asr_similarity"],
        },
        "outputs": [
            {
                "engine": item["engine"],
                "script_id": item["script_id"],
                **item["asr"],
            }
            for item in manifest["outputs"]
        ],
    }
    (run_dir / "asr-results.json").write_text(
        json.dumps(asr_results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    similarity_path = run_dir / "speaker-similarity.csv"
    rows = manifest["speaker_identity"]["existing_voice_comparisons"]
    with similarity_path.open("w", encoding="utf-8-sig", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=tuple(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    summary = manifest["summary"]
    lines = [
        "# 개인 음성 GPT-SoVITS / Chatterbox 교차 검증",
        "",
        "- Registry 연결: **아니오**",
        f"- WAV 전체 통과: **{'예' if summary['wav_all_passed'] else '아니오'}**",
        f"- ASR 전체 통과: **{'예' if summary['asr_all_passed'] else '아니오'}**",
        f"- 최저 원본 화자 유사도: **{summary['minimum_source_similarity']:.6f}**",
        "- 최종 판정: **직접 청취 필요**",
        "",
        "| 엔진 | 대사 | WAV | ASR | 원본 화자 유사도 |",
        "| --- | --- | --- | ---: | ---: |",
    ]
    identity = {
        (row["engine"], row["script_id"]): row["speaker_similarity_to_source"]
        for row in manifest["speaker_identity"]["source_identity"]
    }
    for item in manifest["outputs"]:
        lines.append(
            f"| {item['engine']} | {item['script_id']} | "
            f"{'통과' if item['wav']['quality_passed'] else '실패'} | "
            f"{item['asr']['character_similarity']:.6f} | "
            f"{identity[(item['engine'], item['script_id'])]:.6f} |"
        )
    (run_dir / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


async def run(args: argparse.Namespace) -> Path:
    source = args.source.resolve()
    if not source.is_file():
        raise PersonalReferencePocError(f"원본 음성을 찾을 수 없습니다: {source}")
    source_metrics = inspect_wav(source)
    run_dir = prepare_run_directory(args.output_root, args.run_id)
    protected_before = {
        "prompts": tree_fingerprint(PROMPTS_ROOT),
        "public_voices": tree_fingerprint(PUBLIC_VOICE_ROOT),
    }
    original_copy = run_dir / "source" / "original.wav"
    original_copy.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, original_copy)
    if sha256(source) != sha256(original_copy):
        raise PersonalReferencePocError("격리 저장한 원본 사본의 해시가 다릅니다.")
    reference = run_dir / "reference" / "reference.wav"
    extract_reference(source, reference, args.reference_start, args.reference_end)
    reference_metrics = inspect_wav(reference)
    if not reference_metrics["quality_passed"]:
        raise PersonalReferencePocError("추출한 reference가 WAV 품질 검사를 통과하지 못했습니다.")

    reference_asr = transcribe_many([reference])[str(reference)]
    prompt_similarity = SequenceMatcher(
        None,
        normalize_transcript(args.prompt_text),
        normalize_transcript(reference_asr),
        autojunk=False,
    ).ratio()
    if prompt_similarity < 0.90:
        raise PersonalReferencePocError(
            f"reference 대사와 ASR이 일치하지 않습니다: {prompt_similarity:.3f}"
        )

    outputs, engine_state = await synthesize_engines(
        run_dir, reference, args.prompt_text
    )
    output_paths = [run_dir / item["audio"] for item in outputs]
    transcriptions = transcribe_many(output_paths)
    for item, path in zip(outputs, output_paths, strict=True):
        metrics = inspect_wav(path)
        recognized = transcriptions[str(path)]
        similarity = SequenceMatcher(
            None,
            normalize_transcript(item["text"]),
            normalize_transcript(recognized),
            autojunk=False,
        ).ratio()
        item["wav"] = metrics
        item["asr"] = {
            "expected": item["text"],
            "recognized": recognized,
            "character_similarity": round(similarity, 6),
            "passed": similarity >= 0.90,
        }
    identity = analyze_identity(run_dir, reference, outputs)
    protected_after = {
        "prompts": tree_fingerprint(PROMPTS_ROOT),
        "public_voices": tree_fingerprint(PUBLIC_VOICE_ROOT),
    }
    protected_unchanged = protected_before == protected_after
    if not protected_unchanged:
        raise PersonalReferencePocError("제품 Registry 또는 정적 음성 자산이 변경되었습니다.")
    minimum_identity = min(
        row["speaker_similarity_to_source"] for row in identity["source_identity"]
    )
    manifest = {
        "schema_version": 1,
        "run_id": args.run_id,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "registry_connected": False,
        "personal_voice_authorization": "user_confirmed_own_voice",
        "source": {
            "external_path": str(source),
            "preserved_copy": relative(run_dir, original_copy),
            "original_sha256": sha256(source),
            "copy_sha256": sha256(original_copy),
            "wav": source_metrics,
        },
        "reference": {
            "audio": relative(run_dir, reference),
            "start_seconds": args.reference_start,
            "end_seconds": args.reference_end,
            "prompt_text": args.prompt_text,
            "asr_text": reference_asr,
            "prompt_asr_similarity": round(prompt_similarity, 6),
            "wav": reference_metrics,
        },
        "scripts": {"neutral": NEUTRAL_TEXT, "style": STYLE_TEXT},
        "outputs": outputs,
        "speaker_identity": identity,
        "engine_state": engine_state,
        "protected_assets": {
            "before": protected_before,
            "after": protected_after,
            "unchanged": protected_unchanged,
        },
        "summary": {
            "wav_all_passed": all(item["wav"]["quality_passed"] for item in outputs),
            "asr_all_passed": all(item["asr"]["passed"] for item in outputs),
            "minimum_source_similarity": minimum_identity,
            "source_similarity_passed": minimum_identity >= 0.75,
            "manual_listening_required": True,
            "registered": False,
        },
    }
    manifest_path = run_dir / "manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    write_listen_page(run_dir, manifest)
    write_evaluation_artifacts(run_dir, manifest)
    return manifest_path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="사용자 본인 음성을 Registry 없이 GPT-SoVITS/Chatterbox에서 교차 검증합니다."
    )
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--output-root", type=Path, default=OUTPUT_ROOT)
    parser.add_argument(
        "--run-id",
        default=datetime.now(timezone.utc).strftime("personal-reference-%Y%m%d-%H%M%S"),
    )
    parser.add_argument("--reference-start", type=float, default=0.0)
    parser.add_argument("--reference-end", type=float, default=6.42)
    parser.add_argument("--prompt-text", default=DEFAULT_PROMPT_TEXT)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        manifest = asyncio.run(run(args))
    except (
        FileExistsError,
        OSError,
        PersonalReferencePocError,
        RuntimeError,
        ValueError,
    ) as exc:
        print(f"개인 음성 교차 엔진 PoC 실패: {exc}", file=sys.stderr)
        return 1
    print(f"개인 음성 교차 엔진 PoC 완료: {manifest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
