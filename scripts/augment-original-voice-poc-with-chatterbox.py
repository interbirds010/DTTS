# ruff: noqa: E501

from __future__ import annotations

import argparse
import asyncio
import importlib.util
import json
import sys
import time
from pathlib import Path
from typing import Any

import httpx

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

GENERATOR_SCRIPT = PROJECT_ROOT / "scripts" / "generate-original-voice-new-character-poc.py"
CHATTERBOX_URL = "http://127.0.0.1:9881"
CHARACTER_SPEEDS = {
    "male-shortform": 1.08,
    "male-cinematic": 0.96,
    "female-shortform": 1.06,
    "female-cinematic": 0.99,
}


def load_generator_module() -> Any:
    spec = importlib.util.spec_from_file_location("dtts_new_voice_poc", GENERATOR_SCRIPT)
    if spec is None or spec.loader is None:
        raise RuntimeError("신규 음성 PoC 생성 모듈을 읽을 수 없습니다.")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def _request_audio(payload: dict[str, Any]) -> bytes:
    from services.ai.app.tts.wav import normalize_wav_peak

    async with httpx.AsyncClient(timeout=420.0) as client:
        response = await client.post(f"{CHATTERBOX_URL}/synthesize", json=payload)
    if response.status_code != 200 or not response.content.startswith(b"RIFF"):
        raise RuntimeError(f"Chatterbox V3 합성 실패: {response.text[:500]}")
    return normalize_wav_peak(response.content)


def _directory_size(path: Path) -> int:
    return sum(item.stat().st_size for item in path.rglob("*") if item.is_file()) if path.exists() else 0


async def augment(run_dir: Path) -> Path:
    run_dir = run_dir.resolve()
    manifest_path = run_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    if manifest.get("registry_connected") is not False or manifest.get("normal_only") is not True:
        raise ValueError("Registry와 분리된 normal PoC manifest만 확장할 수 있습니다.")
    if manifest.get("chatterbox_comparison"):
        raise ValueError("이 PoC run에는 Chatterbox 비교 후보가 이미 있습니다.")

    from services.ai.app.config import get_settings
    from services.ai.app.tts.chatterbox_engine import (
        ChatterboxWorkerController,
        GptSovitsProcessController,
    )
    from services.ai.app.tts.gpu_lock import GpuInferenceFileLock
    from services.ai.app.tts.speaker_identity import SpeakerIdentityVerifier

    settings = get_settings()
    runtime_dir = PROJECT_ROOT / "storage" / "run"
    log_dir = PROJECT_ROOT / "storage" / "logs"
    gpt_controller = GptSovitsProcessController(
        base_url=settings.gpt_sovits_api_url,
        engine_python=settings.gpt_sovits_python,
        engine_root=PROJECT_ROOT / "vendor" / "GPT-SoVITS",
        inference_config=PROJECT_ROOT / "services" / "ai" / "config" / "gpt-sovits-v2pro.yaml",
        runtime_dir=runtime_dir,
        log_dir=log_dir,
    )
    chatterbox_controller = ChatterboxWorkerController(
        base_url=CHATTERBOX_URL,
        project_root=PROJECT_ROOT,
        python_path=Path.home() / "miniforge3" / "envs" / "dtts-chatterbox" / "python.exe",
        runtime_dir=runtime_dir,
        log_dir=log_dir,
    )

    generated: list[dict[str, Any]] = []
    gpt_was_running = False
    started = time.perf_counter()
    lock = GpuInferenceFileLock(runtime_dir / "gpu-inference.lock")
    await asyncio.to_thread(lock.acquire)
    try:
        gpt_was_running = await gpt_controller.stop_if_running()
        await chatterbox_controller.start()
        for character in manifest["characters"]:
            character_id = character["character_id"]
            source_id = manifest["provisional_recommendations"][character_id]
            if source_id is None:
                continue
            source = next(item for item in character["candidates"] if item["candidate_id"] == source_id)
            reference = (run_dir / source["neutral_audio"]).resolve()
            if run_dir not in reference.parents or not reference.is_file():
                raise ValueError("Chatterbox synthetic reference가 PoC run 경계를 벗어났습니다.")
            output_dir = run_dir / "audio" / "chatterbox" / character_id
            output_dir.mkdir(parents=True, exist_ok=True)
            neutral_path = output_dir / "synthetic-reference-neutral.wav"
            character_path = output_dir / "synthetic-reference-character.wav"
            common = {
                "reference_path": str(reference),
                "seed": 20260829,
                "exaggeration": 0.5,
                "phrase_pauses": True,
            }
            neutral_path.write_bytes(
                await _request_audio(
                    {
                        **common,
                        "text": manifest["neutral_script"],
                        "speed": 1.0,
                    }
                )
            )
            character_path.write_bytes(
                await _request_audio(
                    {
                        **common,
                        "text": character["style_script"],
                        "speed": CHARACTER_SPEEDS[character_id],
                    }
                )
            )
            generated.append(
                {
                    "character_id": character_id,
                    "candidate_id": "chatterbox-synthetic-reference",
                    "candidate_name": f"Chatterbox · {source_id}",
                    "engine": "chatterbox-multilingual-v3",
                    "source_supertonic_candidate": source_id,
                    "reference_audio": source["neutral_audio"],
                    "neutral_audio": neutral_path.relative_to(run_dir).as_posix(),
                    "character_audio": character_path.relative_to(run_dir).as_posix(),
                }
            )
    finally:
        try:
            await chatterbox_controller.stop_if_running()
        finally:
            if gpt_was_running:
                await gpt_controller.start()
            await asyncio.to_thread(lock.release)

    generator_module = load_generator_module()
    verifier = SpeakerIdentityVerifier(PROJECT_ROOT / "vendor" / "GPT-SoVITS", device="cpu")
    existing_embeddings = {
        item["voice_id"]: verifier.embedding(run_dir / item["audio"])
        for item in manifest["existing_voices"]
    }
    existing_names = {item["voice_id"]: item["display_name"] for item in manifest["existing_voices"]}
    source_embeddings: dict[str, Any] = {}
    for character in manifest["characters"]:
        for item in character["candidates"]:
            source_embeddings[f"{character['character_id']}:{item['candidate_id']}"] = verifier.embedding(
                run_dir / item["neutral_audio"]
            )
    for item in generated:
        neutral_path = run_dir / item["neutral_audio"]
        embedding = verifier.embedding(neutral_path)
        scores = [
            {
                "voice_id": voice_id,
                "display_name": existing_names[voice_id],
                "score": round(float(verifier.similarity(embedding, existing_embedding)), 6),
            }
            for voice_id, existing_embedding in existing_embeddings.items()
        ]
        scores.sort(key=lambda row: row["score"], reverse=True)
        source_key = f"{item['character_id']}:{item['source_supertonic_candidate']}"
        item.update(
            neutral_wav=generator_module._wav_metrics(neutral_path),
            character_wav=generator_module._wav_metrics(run_dir / item["character_audio"]),
            existing_voice_scores=scores,
            closest_existing=scores[0],
            source_similarity=round(
                float(verifier.similarity(embedding, source_embeddings[source_key])), 6
            ),
            review_status=generator_module.classify_similarity(
                scores[0]["score"], manifest["similarity"]["thresholds"]
            ),
        )
        character = next(
            row for row in manifest["characters"] if row["character_id"] == item["character_id"]
        )
        character["candidates"].append(item)

    chatterbox_cache = PROJECT_ROOT / "storage" / "models" / "chatterbox" / "huggingface"
    manifest["chatterbox_comparison"] = {
        "engine": "chatterbox-multilingual-v3",
        "model_revision": "5bb1f6ee58e50c3b8d408bc82a6d3740c2db6e18",
        "candidate_count": len(generated),
        "synthetic_supertonic_reference_only": True,
        "external_or_personal_reference_used": False,
        "new_model_downloaded": False,
        "installed_model_cache_bytes": _directory_size(chatterbox_cache),
        "generation_and_analysis_seconds": round(time.perf_counter() - started, 3),
        "candidates": generated,
    }
    manifest["total_audition_candidate_count"] = sum(
        len(character["candidates"]) for character in manifest["characters"]
    )
    temporary = manifest_path.with_suffix(".tmp")
    temporary.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(manifest_path)
    (run_dir / "listen.html").write_text(generator_module._html_page(manifest), encoding="utf-8")
    return manifest_path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="신규 Original Voice PoC에 Chatterbox synthetic-reference 비교 4개를 추가합니다.")
    parser.add_argument("run_directory", type=Path)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        manifest = asyncio.run(augment(args.run_directory))
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"Chatterbox PoC 확장 실패: {exc}", file=sys.stderr)
        return 1
    print(f"Chatterbox PoC 확장 완료: {manifest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
