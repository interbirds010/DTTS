from __future__ import annotations

import argparse
import hashlib
import html
import importlib.util
import json
import os
import sys
import wave
from itertools import combinations
from pathlib import Path
from types import ModuleType
from typing import Any
from urllib.parse import quote

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
DEFAULT_CONFIG = (
    PROJECT_ROOT / "services/ai/config/nari-nseoa-natural-pause-refinement-v1.json"
)
DEFAULT_OUTPUT_ROOT = PROJECT_ROOT / "storage/original-voices/emotion-pilots"
DEFAULT_RUN_ID = "nari-nseoa-natural-pause-refinement-v1-20260828"
EMOTIONS = ("normal", "happy", "sad", "angry")


class RefinementError(RuntimeError):
    pass


def load_module(path: Path, name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RefinementError(f"모듈을 불러올 수 없습니다: {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


GEN = load_module(
    PROJECT_ROOT / "scripts/generate-natural-pause-pilot.py",
    "natural_pause_refinement_generator",
)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_pcm(path: Path) -> tuple[np.ndarray, int]:
    with wave.open(str(path), "rb") as wav_file:
        if wav_file.getnchannels() != 1 or wav_file.getsampwidth() != 2:
            raise RefinementError(f"16-bit mono PCM이 아닙니다: {path}")
        rate = wav_file.getframerate()
        pcm = np.frombuffer(wav_file.readframes(wav_file.getnframes()), dtype="<i2")
    return pcm.copy(), rate


def write_pcm(path: Path, pcm: np.ndarray, rate: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wav_file:
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(rate)
        wav_file.writeframes(np.asarray(pcm, dtype="<i2").tobytes())


def stem_bytes(pcm: np.ndarray, boundaries: list[dict[str, Any]]) -> bytes:
    parts = []
    cursor = 0
    for boundary in boundaries:
        start = boundary["silence_start_sample"]
        end = boundary["silence_end_sample"]
        parts.append(pcm[cursor:start])
        cursor = end
    parts.append(pcm[cursor:])
    return np.concatenate(parts).astype("<i2").tobytes()


def rejoin_lossless(
    source: Path,
    boundaries: list[dict[str, Any]],
    pause_seconds: float,
    output: Path,
) -> tuple[list[dict[str, Any]], str]:
    pcm, rate = read_pcm(source)
    parts = []
    cursor = 0
    new_boundaries = []
    new_cursor = 0
    silence = np.zeros(round(rate * pause_seconds), dtype="<i2")
    for boundary in boundaries:
        start = boundary["silence_start_sample"]
        end = boundary["silence_end_sample"]
        stem = pcm[cursor:start]
        parts.extend((stem, silence.copy()))
        new_cursor += len(stem)
        new_boundaries.append(
            {
                "sentence_index": boundary["sentence_index"],
                "silence_start_sample": new_cursor,
                "silence_end_sample": new_cursor + len(silence),
                "target_pause_ms": round(pause_seconds * 1000, 1),
            }
        )
        new_cursor += len(silence)
        cursor = end
    parts.append(pcm[cursor:])
    joined = np.concatenate(parts).astype("<i2")
    write_pcm(output, joined, rate)
    before_stems = stem_bytes(pcm, boundaries)
    after_stems = stem_bytes(joined, new_boundaries)
    if before_stems != after_stems:
        raise RefinementError("발성 stem이 손상되었습니다.")
    return new_boundaries, hashlib.sha256(after_stems).hexdigest()


def relative_url(page: Path, target: Path) -> str:
    relative = Path(os.path.relpath(target, page.parent)).as_posix()
    return "/".join(quote(part) for part in relative.split("/"))


def pause_text(rows: list[dict[str, Any]]) -> str:
    if not rows:
        return "문장 경계 휴지: 해당 없음"
    return "문장 경계 휴지: " + " · ".join(
        f"#{row['sentence_index'] + 1} {row['actual_pause_ms']:.1f} ms" for row in rows
    )


def write_page(run_dir: Path, artifacts: list[dict[str, Any]]) -> Path:
    page = run_dir / "listen-current-vs-refined.html"
    cards = []
    for item in artifacts:
        current = relative_url(page, Path(item["current_path"]))
        refined = relative_url(page, Path(item["refined_path"]))
        cards.append(
            f"<article data-slot='{item['voice_id']}:{item['emotion']}'>"
            f"<h2>{html.escape(item['display_name'])} · {item['emotion']}</h2>"
            f"<p class='script'>{html.escape(item['text'])}</p>"
            f"<p class='metric'>발화율 {item['current_metrics']['syllables_per_active_second']:.2f}"
            f"→{item['refined_metrics']['syllables_per_active_second']:.2f} 음절/초 · "
            f"추가 감속 {item['additional_slowdown_ratio'] * 100:.1f}%</p>"
            f"<p class='pause current'>{html.escape(pause_text(item['current_boundaries']))}</p>"
            f"<audio controls preload='metadata' src='{current}'></audio>"
            f"<p class='pause refined'>{html.escape(pause_text(item['boundary_validation']))}</p>"
            f"<audio controls preload='metadata' src='{refined}'></audio></article>"
        )
    page.write_text(
        """<!doctype html><html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>휴지·속도 refinement</title>
<style>body{font-family:system-ui;background:#0f172a;color:#f8fafc;
max-width:1180px;margin:auto;padding:24px}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:14px}
article{background:#1e293b;border:1px solid #475569;border-radius:14px;padding:16px}
.script{color:#dbeafe;line-height:1.65}.metric{color:#fbbf24}
.pause{color:#a7f3d0}audio{width:100%;margin:5px 0 10px}
@media(max-width:850px){.grid{grid-template-columns:1fr}}</style></head><body>
<h1>현재 After ↔ 휴지·happy 속도 refinement</h1>
<p>위 플레이어가 현재 후보, 아래가 refinement입니다.</p><main class="grid">"""
        + "".join(cards)
        + """</main><script>
document.querySelectorAll('audio').forEach(a=>a.addEventListener('play',()=>
document.querySelectorAll('audio').forEach(b=>{if(a!==b)b.pause()})))
</script></body></html>""",
        encoding="utf-8",
    )
    return page


def generate(config_path: Path, output_root: Path, run_id: str) -> Path:
    config = json.loads(config_path.read_text(encoding="utf-8"))
    source_path = PROJECT_ROOT / config["source_manifest"]["path"]
    if sha256(source_path) != config["source_manifest"]["sha256"]:
        raise RefinementError("source manifest hash가 변경되었습니다.")
    source = json.loads(source_path.read_text(encoding="utf-8"))
    run_dir = output_root / run_id
    if run_dir.exists() and any(run_dir.iterdir()):
        raise RefinementError(f"기존 run을 덮어쓸 수 없습니다: {run_dir}")
    run_dir.mkdir(parents=True, exist_ok=True)

    from supertonic import TTS, Style
    from supertonic.config import get_model_revision

    from services.ai.app.tts.speaker_identity import SpeakerIdentityVerifier

    settings = config["generator"]
    if get_model_revision(settings["model"]) != settings["model_revision"]:
        raise RefinementError("Supertonic revision이 일치하지 않습니다.")
    tts = TTS(model=settings["model"])
    presets = {name: tts.get_voice_style(name) for name in sorted(GEN.PILOT.PRESETS)}
    verifier = SpeakerIdentityVerifier(PROJECT_ROOT / "vendor/GPT-SoVITS", device="cpu")
    artifacts = []
    embeddings = {}
    protected = {item["after_path"]: item["after_sha256"] for item in source["artifacts"]}

    for current in source["artifacts"]:
        voice_id = current["voice_id"]
        emotion = current["emotion"]
        current_path = Path(current["after_path"])
        output = run_dir / voice_id / emotion / "reference.wav"
        target_pause = config["sentence_pause_seconds"][emotion]
        synthesis_mode = "lossless_sentence_stem_rejoin"
        if emotion == "happy":
            recipe = json.loads(json.dumps(current["recipe"]))
            sentences = current["complete_sentences"]
            scale = config["happy_speed_scale"][voice_id]
            speeds = GEN.sentence_speeds(recipe, len(sentences), scale)
            style = GEN.PILOT.blend_style(
                presets, recipe["ttl_weights"], recipe["dp_weights"], Style
            )
            waveform, join = GEN.synthesize_complete_sentences(
                tts,
                style,
                sentences,
                speeds,
                target_pause,
                recipe,
                settings,
                f"natural-pause-refinement:{voice_id}:{emotion}",
            )
            GEN.write_wav(output, waveform, tts.sample_rate)
            stem_hash = None
            synthesis_mode = "source_supertonic_complete_sentences"
        else:
            join_boundaries, stem_hash = rejoin_lossless(
                current_path,
                current["join"]["sentence_boundaries"],
                target_pause,
                output,
            )
            join = {
                **current["join"],
                "sentence_boundaries": join_boundaries,
                "lossless_stem_sha256": stem_hash,
            }
            speeds = current["new_sentence_speeds"]

        current_metrics = GEN.speech_metrics(current_path, current["text"])
        refined_metrics = GEN.speech_metrics(output, current["text"])
        additional = 1 - (
            refined_metrics["syllables_per_active_second"]
            / current_metrics["syllables_per_active_second"]
        )
        original_sps = current["before_metrics"]["syllables_per_active_second"]
        total = 1 - refined_metrics["syllables_per_active_second"] / original_sps
        current_embedding = verifier.embedding(current_path)
        refined_embedding = verifier.embedding(output)
        identity = float(verifier.similarity(current_embedding, refined_embedding))
        boundaries = GEN.boundary_validation(output, join)
        embeddings[(voice_id, emotion)] = refined_embedding
        rate_passed = True
        if emotion == "happy":
            target = config["happy_rate_target"]
            rate_passed = (
                target["additional_slowdown_min"]
                <= additional
                <= target["additional_slowdown_max"]
                and target["total_slowdown_min"]
                <= total
                <= target["total_slowdown_max"]
            )
        artifacts.append(
            {
                "voice_id": voice_id,
                "display_name": current["display_name"],
                "emotion": emotion,
                "text": current["text"],
                "current_path": str(current_path),
                "current_sha256": current["after_sha256"],
                "refined_path": str(output),
                "refined_sha256": sha256(output),
                "synthesis_mode": synthesis_mode,
                "new_sentence_speeds": speeds,
                "join": join,
                "current_boundaries": current["boundary_validation"],
                "boundary_validation": boundaries,
                "current_metrics": current_metrics,
                "refined_metrics": refined_metrics,
                "additional_slowdown_ratio": round(additional, 6),
                "total_slowdown_vs_r10_ratio": round(total, 6),
                "happy_rate_target_passed": rate_passed,
                "speaker_similarity_current_refined": round(identity, 6),
                "speaker_identity_status": GEN.classify_identity(
                    identity, config["identity_thresholds"]
                ),
                "lossless_stem_sha256": stem_hash,
            }
        )

    emotion_separation = []
    for voice_id in ("nari", "nseoa"):
        for left, right in combinations(EMOTIONS, 2):
            similarity = float(
                verifier.similarity(embeddings[(voice_id, left)], embeddings[(voice_id, right)])
            )
            emotion_separation.append(
                {
                    "voice_id": voice_id,
                    "left": left,
                    "right": right,
                    "speaker_similarity": round(similarity, 6),
                    "same_speaker_floor_passed": similarity >= 0.82,
                }
            )
    protected_after = {path: sha256(Path(path)) for path in protected}
    if protected != protected_after:
        raise RefinementError("보호된 기존 후보가 변경되었습니다.")
    passed = (
        all(item["happy_rate_target_passed"] for item in artifacts)
        and all(item["speaker_identity_status"] != "failed" for item in artifacts)
        and all(row["passed"] for item in artifacts for row in item["boundary_validation"])
        and all(row["same_speaker_floor_passed"] for row in emotion_separation)
    )
    page = write_page(run_dir, artifacts)
    manifest = {
        "schema_version": 1,
        "run_id": run_id,
        "passed": passed,
        "registry_connected": False,
        "product_code_modified": False,
        "source_manifest": config["source_manifest"],
        "config_path": str(config_path),
        "config_sha256": sha256(config_path),
        "protected_hashes_before": protected,
        "protected_hashes_after": protected_after,
        "artifacts": artifacts,
        "emotion_separation": emotion_separation,
        "listen_page": str(page),
    }
    manifest_path = run_dir / "manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return manifest_path


def main() -> int:
    parser = argparse.ArgumentParser(description="자연 발화 휴지·happy 속도를 보완합니다.")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--output-root", type=Path, default=DEFAULT_OUTPUT_ROOT)
    parser.add_argument("--run-id", default=DEFAULT_RUN_ID)
    args = parser.parse_args()
    print(generate(args.config.resolve(), args.output_root.resolve(), args.run_id))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
