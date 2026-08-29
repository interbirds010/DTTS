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
from itertools import combinations
from pathlib import Path
from sys import byteorder
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

OUTPUT_ROOT = PROJECT_ROOT / "storage" / "original-voices" / "chatterbox-female-style-poc"
PROMPTS_ROOT = PROJECT_ROOT / "services" / "ai" / "prompts"
PUBLIC_VOICE_ROOT = PROJECT_ROOT / "apps" / "web" / "public" / "dtts-original-voices"
ANCHOR_TEXT = (
    "안녕하세요. 오늘은 새로운 소식과 유용한 정보를 또렷하고 자연스럽게 "
    "전해드리겠습니다. 작은 변화가 만드는 즐거운 순간을 함께 확인해 보세요."
)
SCRIPTS = (
    ("neutral", "오늘의 핵심 내용을 편안하고 또렷하게 전해드릴게요. 작은 변화만으로도 훨씬 산뜻한 하루를 만들 수 있어요."),
    ("high-tension", "잠깐만요! 이건 정말 놓치면 안 돼요. 딱 세 가지만 확인하면 바로 달라집니다!"),
    ("stability", "설거지 후 남은 물기를 쓱 밀고, 작은 행주로 물기를 쫙 닦아 주세요."),
)
CANDIDATES = (
    {"id": "f02", "semitones": 2.0},
    {"id": "f03", "semitones": 3.0},
    {"id": "f04", "semitones": 4.0},
    {"id": "f05", "semitones": 5.0},
)
SCRIPT_SETTINGS = {
    "neutral": {"seed": 731_001, "exaggeration": 0.55, "cfg_weight": 0.50, "temperature": 0.80},
    "high-tension": {"seed": 731_002, "exaggeration": 0.85, "cfg_weight": 0.45, "temperature": 0.85},
    "stability": {"seed": 731_003, "exaggeration": 0.65, "cfg_weight": 0.50, "temperature": 0.80},
}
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


class FemaleStylePocError(RuntimeError):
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
        raise FemaleStylePocError("run-id가 여성 synthetic style PoC 경계를 벗어났습니다.")
    for protected in (PROMPTS_ROOT.resolve(), PUBLIC_VOICE_ROOT.resolve()):
        if run_dir == protected or protected in run_dir.parents:
            raise FemaleStylePocError("제품 Registry 또는 정적 음성 자산에 쓸 수 없습니다.")
    if run_dir.exists() and any(run_dir.iterdir()):
        raise FileExistsError(f"기존 PoC run을 덮어쓸 수 없습니다: {run_dir}")
    run_dir.mkdir(parents=True, exist_ok=True)
    return run_dir


def pitch_factor(semitones: float) -> float:
    return 2 ** (semitones / 12)


def rubberband_filter(semitones: float) -> str:
    return (
        f"rubberband=tempo=1.0:pitch={pitch_factor(semitones):.9f}:"
        "formant=shifted:transients=mixed:detector=soft:pitchq=quality"
    )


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
        raise FemaleStylePocError(f"PCM16 WAV가 아닙니다: {path}")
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
        "sample_count": len(samples),
        "clipped_samples": clipped,
        "clipped_ratio": round(clipped / max(1, len(samples)), 10),
        "quality_passed": channels == 1
        and rate == 24000
        and 0.5 <= duration <= 30
        and peak_value / 32768 >= 0.01
        and rms >= 0.003
        and clipped / max(1, len(samples)) <= 0.00001,
        "sha256": sha256(path),
    }


def linear_peak_gain(peak: float, target_dbfs: float = -1.0) -> float:
    target = 10 ** (target_dbfs / 20)
    return min(1.0, target / peak) if peak > 0 else 1.0


def normalize_peak(
    path: Path, target_dbfs: float = -1.0, *, force: bool = False
) -> dict[str, Any]:
    before = inspect_wav(path)
    if not force and (before["quality_passed"] or before["clipped_samples"] == 0):
        return {"applied": False, "target_dbfs": target_dbfs, "before": before}
    gain = linear_peak_gain(float(before["peak"]), target_dbfs)
    temporary = path.with_suffix(".peak-normalized.tmp.wav")
    command = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(path),
        "-af",
        f"volume={gain:.12f}",
        "-ac",
        "1",
        "-ar",
        "24000",
        "-c:a",
        "pcm_s16le",
        str(temporary),
    ]
    completed = subprocess.run(
        command,
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
        check=False,
    )
    if completed.returncode:
        temporary.unlink(missing_ok=True)
        raise FemaleStylePocError(f"FFmpeg peak 정규화 실패: {completed.stderr[-800:]}")
    temporary.replace(path)
    after = inspect_wav(path)
    return {
        "applied": True,
        "target_dbfs": target_dbfs,
        "linear_gain": round(gain, 12),
        "command": command,
        "before": before,
        "after": after,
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
        timeout=420,
        env={**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"},
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        check=False,
    )
    if completed.returncode:
        raise FemaleStylePocError(f"ASR 검증 실패: {completed.stderr[-800:]}")
    return json.loads(completed.stdout.strip().splitlines()[-1])


def _seed_all(seed: int, torch: Any) -> None:
    random.seed(seed)
    torch.manual_seed(seed)
    torch.cuda.manual_seed_all(seed)


def _transform_reference(source: Path, destination: Path, semitones: float) -> dict[str, Any]:
    destination.parent.mkdir(parents=True, exist_ok=True)
    command = [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(source),
        "-af", rubberband_filter(semitones), "-ac", "1", "-ar", "24000", "-c:a", "pcm_s16le", str(destination),
    ]
    completed = subprocess.run(command, cwd=PROJECT_ROOT, capture_output=True, text=True, encoding="utf-8", timeout=120, check=False)
    if completed.returncode:
        raise FemaleStylePocError(f"FFmpeg rubberband 변환 실패: {completed.stderr[-800:]}")
    return {"command": command, "filter": rubberband_filter(semitones), "pitch_factor": round(pitch_factor(semitones), 9)}


def generate_only(run_dir: Path) -> None:
    import torch
    import torchaudio
    from chatterbox.mtl_tts import ChatterboxMultilingualTTS

    from services.ai.scripts.chatterbox_worker import model_snapshot

    if not torch.cuda.is_available():
        raise FemaleStylePocError("CUDA를 사용할 수 없습니다.")
    snapshot = model_snapshot()
    conds_path = snapshot / "conds.pt"
    if not conds_path.is_file():
        raise FemaleStylePocError("Chatterbox bundled conds.pt를 찾지 못했습니다.")
    model = ChatterboxMultilingualTTS.from_local(snapshot, device="cuda", t3_model="v3")
    if model.conds is None:
        raise FemaleStylePocError("bundled voice condition이 로드되지 않았습니다.")

    anchor_path = run_dir / "references" / "taeo-builtin-anchor.wav"
    anchor_path.parent.mkdir(parents=True, exist_ok=True)
    _seed_all(730_900, torch)
    anchor_started = time.perf_counter()
    anchor_wav = model.generate(ANCHOR_TEXT, language_id="ko", exaggeration=0.55, cfg_weight=0.50, temperature=0.80)
    torchaudio.save(str(anchor_path), anchor_wav, model.sr, encoding="PCM_S", bits_per_sample=16)
    anchor_seconds = anchor_wav.shape[-1] / model.sr
    if not 7.5 <= anchor_seconds <= 10.5:
        raise FemaleStylePocError(f"synthetic anchor 길이가 8~10초 목표에서 벗어났습니다: {anchor_seconds:.3f}초")

    references = []
    outputs = []
    for candidate in CANDIDATES:
        reference_path = run_dir / "references" / f"{candidate['id']}-shifted.wav"
        transform = _transform_reference(anchor_path, reference_path, float(candidate["semitones"]))
        references.append({
            "candidate_id": candidate["id"],
            "semitones": candidate["semitones"],
            "audio": reference_path.relative_to(run_dir).as_posix(),
            "source_audio": anchor_path.relative_to(run_dir).as_posix(),
            "transform": transform,
        })
        model.prepare_conditionals(str(reference_path), exaggeration=0.55)
        for script_id, text in SCRIPTS:
            settings = SCRIPT_SETTINGS[script_id]
            _seed_all(int(settings["seed"]), torch)
            started = time.perf_counter()
            wav = model.generate(
                text,
                language_id="ko",
                exaggeration=float(settings["exaggeration"]),
                cfg_weight=float(settings["cfg_weight"]),
                temperature=float(settings["temperature"]),
            )
            destination = run_dir / "audio" / str(candidate["id"]) / f"{script_id}.wav"
            destination.parent.mkdir(parents=True, exist_ok=True)
            torchaudio.save(str(destination), wav, model.sr, encoding="PCM_S", bits_per_sample=16)
            peak_normalization = normalize_peak(
                destination,
                force=(candidate["id"] in {"f03", "f04"} and script_id == "high-tension"),
            )
            outputs.append({
                "candidate_id": candidate["id"],
                "semitones": candidate["semitones"],
                "script_id": script_id,
                "text": text,
                "audio": destination.relative_to(run_dir).as_posix(),
                **settings,
                "peak_normalization": peak_normalization,
                "generation_seconds": round(time.perf_counter() - started, 3),
            })

    (run_dir / "generation.json").write_text(
        json.dumps({
            "model": "Chatterbox Multilingual V3",
            "identity_source": "bundled conds.pt → synthetic anchor → FFmpeg rubberband shifted-formant reference",
            "reference_audio_used": True,
            "reference_origin": "chatterbox-bundled-synthetic-only",
            "external_reference_used": False,
            "forbidden_reference_sources_used": [],
            "conds_sha256": sha256(conds_path),
            "anchor": {
                "display_name": "태오 built-in synthetic anchor",
                "text": ANCHOR_TEXT,
                "audio": anchor_path.relative_to(run_dir).as_posix(),
                "seed": 730_900,
                "generation_seconds": round(time.perf_counter() - anchor_started, 3),
            },
            "references": references,
            "outputs": outputs,
        }, ensure_ascii=False, indent=2) + "\n",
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
        inference_config=PROJECT_ROOT / "services" / "ai" / "config" / "gpt-sovits-v2pro.yaml",
        runtime_dir=runtime,
        log_dir=logs,
    )
    chatter_ctl = ChatterboxWorkerController(
        base_url="http://127.0.0.1:9881",
        project_root=PROJECT_ROOT,
        python_path=Path.home() / "miniforge3" / "envs" / "dtts-chatterbox" / "python.exe",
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
            [str(python), str(Path(__file__).resolve()), "--generate-only", "--run-dir", str(run_dir)],
            cwd=PROJECT_ROOT,
            env={
                **os.environ,
                "PYTHONUTF8": "1",
                "PYTHONIOENCODING": "utf-8",
                "HF_HOME": str(PROJECT_ROOT / "storage" / "models" / "chatterbox" / "huggingface"),
                "HF_HUB_OFFLINE": "1",
                "TRANSFORMERS_OFFLINE": "1",
            },
            timeout=1200,
            check=False,
        )
        if completed.returncode:
            raise FemaleStylePocError(f"Chatterbox 여성 synthetic style 합성 실패: exit {completed.returncode}")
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


def analyze_identity(run_dir: Path, generation: dict[str, Any]) -> dict[str, Any]:
    from services.ai.app.tts.speaker_identity import SpeakerIdentityVerifier

    verifier = SpeakerIdentityVerifier(PROJECT_ROOT / "vendor" / "GPT-SoVITS", device="cpu")
    anchor_path = run_dir / generation["anchor"]["audio"]
    anchor_embedding = verifier.embedding(anchor_path)
    reference_embeddings = {
        item["candidate_id"]: verifier.embedding(run_dir / item["audio"])
        for item in generation["references"]
    }
    output_embeddings = {
        (item["candidate_id"], item["script_id"]): verifier.embedding(run_dir / item["audio"])
        for item in generation["outputs"]
    }
    existing = {
        voice_id: verifier.embedding(PROMPTS_ROOT / "voices" / voice_id / "normal" / "reference.wav")
        for voice_id, _ in EXISTING_VOICES
    }
    rows = []
    existing_rows = []
    for item in generation["outputs"]:
        key = (item["candidate_id"], item["script_id"])
        embedding = output_embeddings[key]
        rows.append({
            "candidate_id": item["candidate_id"],
            "script_id": item["script_id"],
            "similarity_to_taeo_builtin_anchor": round(float(verifier.similarity(embedding, anchor_embedding)), 6),
            "similarity_to_shifted_reference": round(float(verifier.similarity(embedding, reference_embeddings[item["candidate_id"]])), 6),
        })
        for voice_id, display_name in EXISTING_VOICES:
            existing_rows.append({
                "candidate_id": item["candidate_id"],
                "script_id": item["script_id"],
                "voice_id": voice_id,
                "display_name": display_name,
                "speaker_similarity": round(float(verifier.similarity(embedding, existing[voice_id])), 6),
            })
    consistency = []
    for candidate in CANDIDATES:
        candidate_id = str(candidate["id"])
        for left, right in combinations((item[0] for item in SCRIPTS), 2):
            consistency.append({
                "candidate_id": candidate_id,
                "left": left,
                "right": right,
                "speaker_similarity": round(float(verifier.similarity(output_embeddings[(candidate_id, left)], output_embeddings[(candidate_id, right)])), 6),
            })
    return {
        "model": "ERes2NetV2",
        "output_comparisons": rows,
        "within_candidate_consistency": consistency,
        "existing_voice_comparisons": existing_rows,
        "manual_feminine_presentation_review_required": True,
    }


def write_listen_page(run_dir: Path, manifest: dict[str, Any]) -> None:
    generation = manifest["generation"]
    reference_cards = [
        f"<article><h2>태오 built-in anchor</h2><p>{html.escape(generation['anchor']['text'])}</p><audio controls preload='metadata' src='{html.escape(generation['anchor']['audio'])}'></audio></article>"
    ]
    reference_cards.extend(
        f"<article><h2>{html.escape(item['candidate_id'])} · +{item['semitones']:g} semitone reference</h2><audio controls preload='metadata' src='{html.escape(item['audio'])}'></audio></article>"
        for item in generation["references"]
    )
    output_cards = []
    for item in manifest["outputs"]:
        output_cards.append(
            f"<article><h2>{html.escape(item['candidate_id'])} · {html.escape(item['script_id'])}</h2>"
            f"<p>{html.escape(item['text'])}</p><audio controls preload='metadata' src='{html.escape(item['audio'])}'></audio>"
            f"<small>ASR {item['asr']['character_similarity']:.3f} · 태오 {item['identity']['similarity_to_taeo_builtin_anchor']:.3f} · shifted ref {item['identity']['similarity_to_shifted_reference']:.3f}</small></article>"
        )
    (run_dir / "listen.html").write_text(
        """<!doctype html><html lang='ko'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>
<title>Chatterbox 여성 high-tension synthetic style PoC</title><style>:root{color-scheme:dark;font-family:system-ui;background:#0f172a;color:#f8fafc}body{max-width:1200px;margin:auto;padding:24px}.notice{padding:14px;border:1px solid #f59e0b;background:#451a03;border-radius:12px}.grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:14px}article{background:#1e293b;border:1px solid #475569;border-radius:14px;padding:16px}audio{width:100%}small{display:block;color:#fbbf24;margin-top:8px}@media(max-width:760px){.grid{grid-template-columns:1fr}}</style></head><body>
<h1>Chatterbox V3 · 여성 high-tension synthetic style PoC</h1><p class='notice'>외부·TikTok·개인·Supertonic reference를 사용하지 않았습니다. 여성적으로 들리는지는 자동 판정하지 않았으며 반드시 블라인드 청취가 필요합니다. Registry 미등록 격리 PoC입니다.</p><h2>Anchor와 변환 reference</h2><main class='grid'>"""
        + "".join(reference_cards)
        + "</main><h2>재조건화 출력</h2><main class='grid'>"
        + "".join(output_cards)
        + "</main><script>document.querySelectorAll('audio').forEach(a=>a.onplay=()=>document.querySelectorAll('audio').forEach(b=>{if(a!==b)b.pause()}))</script></body></html>",
        encoding="utf-8",
    )


async def main_async(args: argparse.Namespace) -> int:
    run_dir = prepare_run_directory(OUTPUT_ROOT, args.run_id)
    before = {"prompts": tree_fingerprint(PROMPTS_ROOT), "public": tree_fingerprint(PUBLIC_VOICE_ROOT)}
    engine_state = await run_gpu_generation(run_dir)
    generation = json.loads((run_dir / "generation.json").read_text(encoding="utf-8"))
    artifacts = [generation["anchor"], *generation["references"], *generation["outputs"]]
    paths = [run_dir / item["audio"] for item in artifacts]
    transcripts = transcribe_many(paths)
    identity = analyze_identity(run_dir, generation)
    identity_lookup = {(row["candidate_id"], row["script_id"]): row for row in identity["output_comparisons"]}
    output_lookup = {(item["candidate_id"], item["script_id"]): item for item in generation["outputs"]}
    for item in artifacts:
        path = run_dir / item["audio"]
        expected = item.get("text", ANCHOR_TEXT)
        recognized = transcripts[str(path)]
        score = SequenceMatcher(None, normalize_transcript(expected), normalize_transcript(recognized)).ratio()
        item["wav"] = inspect_wav(path)
        item["asr"] = {"recognized": recognized, "character_similarity": round(score, 6), "passed": score >= 0.90}
    outputs = []
    for key, item in output_lookup.items():
        item["identity"] = identity_lookup[key]
        outputs.append(item)
    after = {"prompts": tree_fingerprint(PROMPTS_ROOT), "public": tree_fingerprint(PUBLIC_VOICE_ROOT)}
    manifest = {
        "schema_version": 1,
        "run_id": args.run_id,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "model": "Chatterbox Multilingual V3",
        "identity_source": generation["identity_source"],
        "reference_origin": generation["reference_origin"],
        "external_reference_used": False,
        "forbidden_reference_sources_used": [],
        "registered": False,
        "product_assets_unchanged": before == after,
        "engine_state": engine_state,
        "conds_sha256": generation["conds_sha256"],
        "generation": {"anchor": generation["anchor"], "references": generation["references"]},
        "outputs": outputs,
        "speaker_identity": identity,
        "summary": {
            "candidate_count": len(CANDIDATES),
            "output_count": len(outputs),
            "wav_all_passed": all(item["wav"]["quality_passed"] for item in artifacts),
            "asr_all_passed": all(item["asr"]["passed"] for item in artifacts),
            "minimum_within_candidate_similarity": min(row["speaker_similarity"] for row in identity["within_candidate_consistency"]),
            "maximum_existing_voice_similarity": max(row["speaker_similarity"] for row in identity["existing_voice_comparisons"]),
            "manual_feminine_presentation_review_required": True,
        },
    }
    (run_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (run_dir / "asr-results.json").write_text(json.dumps([{"audio": item["audio"], **item["asr"]} for item in artifacts], ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (run_dir / "wav-quality.json").write_text(json.dumps([{"audio": item["audio"], **item["wav"]} for item in artifacts], ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    with (run_dir / "speaker-similarity.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=("candidate_id", "script_id", "voice_id", "display_name", "speaker_similarity"))
        writer.writeheader()
        writer.writerows(identity["existing_voice_comparisons"])
    write_listen_page(run_dir, manifest)
    print(json.dumps({"run_dir": str(run_dir), **manifest["summary"]}, ensure_ascii=False, indent=2))
    return 0


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Chatterbox bundled synthetic anchor 기반 여성 high-tension style을 격리 검증합니다.")
    parser.add_argument("--run-id", default=f"female-style-{datetime.now():%Y%m%d-%H%M%S}")
    parser.add_argument("--generate-only", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--run-dir", type=Path, help=argparse.SUPPRESS)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if args.generate_only:
        if args.run_dir is None or args.run_dir.resolve().parent != OUTPUT_ROOT.resolve():
            raise FemaleStylePocError("generate-only 출력 경계가 올바르지 않습니다.")
        generate_only(args.run_dir.resolve())
        return 0
    return asyncio.run(main_async(args))


if __name__ == "__main__":
    raise SystemExit(main())
