# ruff: noqa: E501
from __future__ import annotations

import argparse
import asyncio
import csv
import html
import importlib.util
import json
import os
import random
import statistics
import subprocess
import sys
import time
from datetime import datetime, timezone
from difflib import SequenceMatcher
from itertools import combinations
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def _load_base_module():
    path = PROJECT_ROOT / "scripts" / "evaluate-chatterbox-female-style-poc.py"
    spec = importlib.util.spec_from_file_location("chatterbox_female_style_base", path)
    if spec is None or spec.loader is None:
        raise RuntimeError("1차 Chatterbox 여성 style PoC 모듈을 읽을 수 없습니다.")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


BASE = _load_base_module()
OUTPUT_ROOT = PROJECT_ROOT / "storage" / "original-voices" / "chatterbox-female-style-poc-v2"
PROMPTS_ROOT = PROJECT_ROOT / "services" / "ai" / "prompts"
PUBLIC_VOICE_ROOT = PROJECT_ROOT / "apps" / "web" / "public" / "dtts-original-voices"
ANCHOR_TEXT = BASE.ANCHOR_TEXT
SCRIPTS = BASE.SCRIPTS
SCRIPT_SETTINGS = BASE.SCRIPT_SETTINGS
EXISTING_VOICES = BASE.EXISTING_VOICES
CANDIDATES = (
    {"id": "g18-p205-r105", "formant_ratio": 1.18, "pitch_median_hz": 205.0, "pitch_range_factor": 1.05},
    {"id": "g22-p220-r108", "formant_ratio": 1.22, "pitch_median_hz": 220.0, "pitch_range_factor": 1.08},
    {"id": "g26-p235-r112", "formant_ratio": 1.26, "pitch_median_hz": 235.0, "pitch_range_factor": 1.12},
    {"id": "g30-p245-r115", "formant_ratio": 1.30, "pitch_median_hz": 245.0, "pitch_range_factor": 1.15},
)


class FemaleStyleV2PocError(RuntimeError):
    pass


def prepare_run_directory(output_root: Path, run_id: str) -> Path:
    return BASE.prepare_run_directory(output_root, run_id)


def change_gender_parameters(candidate: dict[str, Any]) -> tuple[float, ...]:
    return (
        75.0,
        500.0,
        float(candidate["formant_ratio"]),
        float(candidate["pitch_median_hz"]),
        float(candidate["pitch_range_factor"]),
        1.0,
    )


def _pitch_metrics(sound: Any) -> dict[str, Any]:
    pitch = sound.to_pitch(time_step=None, pitch_floor=75.0, pitch_ceiling=500.0)
    frequencies = [float(value) for value in pitch.selected_array["frequency"] if value > 0]
    if not frequencies:
        return {"voiced_frames": 0, "median_hz": None, "p10_hz": None, "p90_hz": None}
    frequencies.sort()

    def percentile(fraction: float) -> float:
        index = min(len(frequencies) - 1, round((len(frequencies) - 1) * fraction))
        return frequencies[index]

    return {
        "voiced_frames": len(frequencies),
        "median_hz": round(statistics.median(frequencies), 3),
        "p10_hz": round(percentile(0.10), 3),
        "p90_hz": round(percentile(0.90), 3),
    }


def _seed_all(seed: int, torch: Any) -> None:
    random.seed(seed)
    torch.manual_seed(seed)
    torch.cuda.manual_seed_all(seed)


def _change_gender_reference(source: Path, destination: Path, candidate: dict[str, Any]) -> dict[str, Any]:
    import parselmouth
    from parselmouth.praat import call

    source_sound = parselmouth.Sound(str(source))
    parameters = change_gender_parameters(candidate)
    transformed = call(source_sound, "Change gender", *parameters)
    destination.parent.mkdir(parents=True, exist_ok=True)
    transformed.save(str(destination), parselmouth.SoundFileFormat.WAV)
    normalization = BASE.normalize_peak(destination)
    final_sound = parselmouth.Sound(str(destination))
    return {
        "engine": "Praat Change gender via Parselmouth",
        "parselmouth_version": parselmouth.__version__,
        "pitch_floor_hz": parameters[0],
        "pitch_ceiling_hz": parameters[1],
        "formant_ratio": parameters[2],
        "new_pitch_median_hz": parameters[3],
        "pitch_range_factor": parameters[4],
        "duration_factor": parameters[5],
        "source_duration_seconds": round(source_sound.duration, 6),
        "output_duration_seconds": round(final_sound.duration, 6),
        "measured_pitch": _pitch_metrics(final_sound),
        "peak_normalization": normalization,
    }


def generate_only(run_dir: Path) -> None:
    import parselmouth
    import torch
    import torchaudio
    from chatterbox.mtl_tts import ChatterboxMultilingualTTS

    from services.ai.scripts.chatterbox_worker import model_snapshot

    if not torch.cuda.is_available():
        raise FemaleStyleV2PocError("CUDA를 사용할 수 없습니다.")
    snapshot = model_snapshot()
    conds_path = snapshot / "conds.pt"
    if not conds_path.is_file():
        raise FemaleStyleV2PocError("Chatterbox bundled conds.pt를 찾지 못했습니다.")
    model = ChatterboxMultilingualTTS.from_local(snapshot, device="cuda", t3_model="v3")
    if model.conds is None:
        raise FemaleStyleV2PocError("bundled voice condition이 로드되지 않았습니다.")

    anchor_path = run_dir / "references" / "taeo-builtin-anchor.wav"
    anchor_path.parent.mkdir(parents=True, exist_ok=True)
    _seed_all(740_900, torch)
    anchor_started = time.perf_counter()
    anchor_wav = model.generate(ANCHOR_TEXT, language_id="ko", exaggeration=0.55, cfg_weight=0.50, temperature=0.80)
    torchaudio.save(str(anchor_path), anchor_wav, model.sr, encoding="PCM_S", bits_per_sample=16)
    anchor_seconds = anchor_wav.shape[-1] / model.sr
    if not 7.5 <= anchor_seconds <= 10.5:
        raise FemaleStyleV2PocError(f"synthetic anchor 길이가 8~10초 목표에서 벗어났습니다: {anchor_seconds:.3f}초")

    references = []
    outputs = []
    for candidate in CANDIDATES:
        reference_path = run_dir / "references" / f"{candidate['id']}-praat.wav"
        transformation = _change_gender_reference(anchor_path, reference_path, candidate)
        references.append({
            "candidate_id": candidate["id"],
            "audio": reference_path.relative_to(run_dir).as_posix(),
            "source_audio": anchor_path.relative_to(run_dir).as_posix(),
            "transformation": transformation,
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
            peak_normalization = BASE.normalize_peak(destination)
            output_sound = parselmouth.Sound(str(destination))
            outputs.append({
                "candidate_id": candidate["id"],
                "formant_ratio": candidate["formant_ratio"],
                "target_pitch_median_hz": candidate["pitch_median_hz"],
                "pitch_range_factor": candidate["pitch_range_factor"],
                "script_id": script_id,
                "text": text,
                "audio": destination.relative_to(run_dir).as_posix(),
                **settings,
                "measured_pitch": _pitch_metrics(output_sound),
                "peak_normalization": peak_normalization,
                "generation_seconds": round(time.perf_counter() - started, 3),
            })

    (run_dir / "generation.json").write_text(
        json.dumps({
            "model": "Chatterbox Multilingual V3",
            "identity_source": "bundled conds.pt → synthetic anchor → Praat Change gender reference",
            "reference_origin": "chatterbox-bundled-synthetic-only",
            "external_reference_used": False,
            "forbidden_reference_sources_used": [],
            "rubberband_used": False,
            "conds_sha256": BASE.sha256(conds_path),
            "anchor": {
                "display_name": "태오 built-in synthetic anchor",
                "text": ANCHOR_TEXT,
                "audio": anchor_path.relative_to(run_dir).as_posix(),
                "seed": 740_900,
                "measured_pitch": _pitch_metrics(parselmouth.Sound(str(anchor_path))),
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
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        if completed.returncode:
            raise FemaleStyleV2PocError(
                "Chatterbox 여성 synthetic style 2차 합성 실패: "
                f"exit {completed.returncode}: {completed.stderr[-1200:]}"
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


def analyze_identity(run_dir: Path, generation: dict[str, Any]) -> dict[str, Any]:
    from services.ai.app.tts.speaker_identity import SpeakerIdentityVerifier

    verifier = SpeakerIdentityVerifier(PROJECT_ROOT / "vendor" / "GPT-SoVITS", device="cpu")
    anchor_embedding = verifier.embedding(run_dir / generation["anchor"]["audio"])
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
            "similarity_to_changed_gender_reference": round(float(verifier.similarity(embedding, reference_embeddings[item["candidate_id"]])), 6),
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
        f"<article><h2>태오 built-in anchor</h2><p>{html.escape(generation['anchor']['text'])}</p><audio controls preload='metadata' src='{html.escape(generation['anchor']['audio'])}'></audio><small>median F0 {generation['anchor']['measured_pitch']['median_hz']} Hz</small></article>"
    ]
    reference_cards.extend(
        f"<article><h2>{html.escape(item['candidate_id'])} reference</h2><audio controls preload='metadata' src='{html.escape(item['audio'])}'></audio><small>formant ×{item['transformation']['formant_ratio']:.2f} · target {item['transformation']['new_pitch_median_hz']:.0f} Hz · measured {item['transformation']['measured_pitch']['median_hz']} Hz</small></article>"
        for item in generation["references"]
    )
    output_cards = []
    for item in manifest["outputs"]:
        output_cards.append(
            f"<article><h2>{html.escape(item['candidate_id'])} · {html.escape(item['script_id'])}</h2><p>{html.escape(item['text'])}</p>"
            f"<audio controls preload='metadata' src='{html.escape(item['audio'])}'></audio>"
            f"<small>ASR {item['asr']['character_similarity']:.3f} · median F0 {item['measured_pitch']['median_hz']} Hz · 태오 {item['identity']['similarity_to_taeo_builtin_anchor']:.3f} · reference {item['identity']['similarity_to_changed_gender_reference']:.3f}</small></article>"
        )
    (run_dir / "listen.html").write_text(
        """<!doctype html><html lang='ko'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>Chatterbox 여성 high-tension style 2차 PoC</title><style>:root{color-scheme:dark;font-family:system-ui;background:#0f172a;color:#f8fafc}body{max-width:1200px;margin:auto;padding:24px}.notice{padding:14px;border:1px solid #f59e0b;background:#451a03;border-radius:12px}.grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:14px}article{background:#1e293b;border:1px solid #475569;border-radius:14px;padding:16px}audio{width:100%}small{display:block;color:#fbbf24;margin-top:8px}@media(max-width:760px){.grid{grid-template-columns:1fr}}</style></head><body><h1>Chatterbox V3 · 여성 high-tension style 2차 PoC</h1><p class='notice'>Chatterbox bundled synthetic anchor만 사용했습니다. Praat Change gender로 pitch median과 formant를 독립 제어했습니다. 여성적 인상, chipmunk, metallic, 치찰음은 자동 확정하지 않으며 블라인드 청취가 필요합니다. Registry 미등록 격리 PoC입니다.</p><h2>Anchor와 변환 reference</h2><main class='grid'>"""
        + "".join(reference_cards)
        + "</main><h2>재조건화 출력</h2><main class='grid'>"
        + "".join(output_cards)
        + "</main><script>document.querySelectorAll('audio').forEach(a=>a.onplay=()=>document.querySelectorAll('audio').forEach(b=>{if(a!==b)b.pause()}))</script></body></html>",
        encoding="utf-8",
    )


async def main_async(args: argparse.Namespace) -> int:
    run_dir = prepare_run_directory(OUTPUT_ROOT, args.run_id)
    before = {"prompts": BASE.tree_fingerprint(PROMPTS_ROOT), "public": BASE.tree_fingerprint(PUBLIC_VOICE_ROOT)}
    engine_state = await run_gpu_generation(run_dir)
    generation = json.loads((run_dir / "generation.json").read_text(encoding="utf-8"))
    artifacts = [generation["anchor"], *generation["references"], *generation["outputs"]]
    paths = [run_dir / item["audio"] for item in artifacts]
    transcripts = BASE.transcribe_many(paths)
    identity = analyze_identity(run_dir, generation)
    identity_lookup = {(row["candidate_id"], row["script_id"]): row for row in identity["output_comparisons"]}
    output_lookup = {(item["candidate_id"], item["script_id"]): item for item in generation["outputs"]}
    for item in artifacts:
        path = run_dir / item["audio"]
        expected = item.get("text", ANCHOR_TEXT)
        recognized = transcripts[str(path)]
        score = SequenceMatcher(None, BASE.normalize_transcript(expected), BASE.normalize_transcript(recognized)).ratio()
        item["wav"] = BASE.inspect_wav(path)
        item["asr"] = {"recognized": recognized, "character_similarity": round(score, 6), "passed": score >= 0.90}
    outputs = []
    for key, item in output_lookup.items():
        item["identity"] = identity_lookup[key]
        outputs.append(item)
    after = {"prompts": BASE.tree_fingerprint(PROMPTS_ROOT), "public": BASE.tree_fingerprint(PUBLIC_VOICE_ROOT)}
    manifest = {
        "schema_version": 1,
        "run_id": args.run_id,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "model": "Chatterbox Multilingual V3",
        "transformation_engine": "Praat Change gender via Parselmouth",
        "rubberband_used": False,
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
            "manual_artifact_review_required": ["chipmunk", "metallic", "sibilance", "pronunciation_collapse"],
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
    parser = argparse.ArgumentParser(description="Chatterbox bundled synthetic anchor 기반 여성 high-tension style 2차 PoC입니다.")
    parser.add_argument("--run-id", default=f"female-style-v2-{datetime.now():%Y%m%d-%H%M%S}")
    parser.add_argument("--generate-only", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--run-dir", type=Path, help=argparse.SUPPRESS)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if args.generate_only:
        if args.run_dir is None or args.run_dir.resolve().parent != OUTPUT_ROOT.resolve():
            raise FemaleStyleV2PocError("generate-only 출력 경계가 올바르지 않습니다.")
        generate_only(args.run_dir.resolve())
        return 0
    return asyncio.run(main_async(args))


if __name__ == "__main__":
    raise SystemExit(main())
