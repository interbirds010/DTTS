from __future__ import annotations

import argparse
import hashlib
import html
import importlib.util
import json
import os
import re
import sys
import wave
from datetime import datetime, timezone
from itertools import combinations
from pathlib import Path
from types import ModuleType
from typing import Any
from urllib.parse import quote

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
DEFAULT_CONFIG = PROJECT_ROOT / "services/ai/config/nari-nseoa-natural-pause-pilot-v1.json"
DEFAULT_OUTPUT_ROOT = PROJECT_ROOT / "storage/original-voices/emotion-pilots"
DEFAULT_RUN_ID = "nari-nseoa-natural-pause-pilot-v1-20260828"
EMOTIONS = ("normal", "happy", "sad", "angry")
DISPLAY_NAMES = {
    "nari": "아리",
    "nseoa": "서아",
    "nyuna": "유나",
    "njia": "지아",
    "nminjun": "민준",
    "njihoon": "지훈",
    "ndoyoon": "도윤",
    "nharam": "하람",
}


class NaturalPausePilotError(RuntimeError):
    pass


def load_module(path: Path, name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise NaturalPausePilotError(f"모듈을 불러올 수 없습니다: {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


PILOT = load_module(
    PROJECT_ROOT / "scripts/generate-original-voice-pilot-candidates.py",
    "natural_pause_pilot_styles",
)
LEGACY = load_module(
    PROJECT_ROOT / "scripts/generate-nseoa-emotion-pilot.py",
    "natural_pause_pilot_audio",
)
V4 = load_module(
    PROJECT_ROOT / "scripts/generate-nseoa-emotion-pilot-v4.py",
    "natural_pause_pilot_v4",
)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_config(path: Path) -> dict[str, Any]:
    config = json.loads(path.read_text(encoding="utf-8"))
    if config.get("schema_version") != 1:
        raise NaturalPausePilotError("자연 휴지 파일럿 schema_version 1이 필요합니다.")
    for source in config["sources"].values():
        target = (PROJECT_ROOT / source["path"]).resolve()
        if not target.is_file() or sha256(target) != source["sha256"]:
            raise NaturalPausePilotError(f"source provenance가 변경되었습니다: {target}")
    return config


def split_complete_sentences(phrases: list[str]) -> list[str]:
    sentences = []
    for phrase in phrases:
        sentences.extend(
            part.strip()
            for part in re.split(r"(?<=[.!?])\s+", phrase.strip())
            if part.strip()
        )
    if not sentences or any(sentence[-1] not in ".!?" for sentence in sentences):
        raise NaturalPausePilotError("모든 합성 단위는 완결 문장이어야 합니다.")
    return sentences


def owner_manifest(audio_path: Path) -> Path:
    for parent in audio_path.resolve().parents:
        candidate = parent / "manifest.json"
        if candidate.is_file():
            return candidate
        if parent == PROJECT_ROOT:
            break
    raise NaturalPausePilotError(f"owner manifest를 찾지 못했습니다: {audio_path}")


def emotion_recipe(audio_path: Path, voice_id: str, emotion: str) -> dict[str, Any]:
    owner = json.loads(owner_manifest(audio_path).read_text(encoding="utf-8"))
    for artifact in owner.get("artifacts", []):
        artifact_voice = artifact.get(
            "voice_id", "nseoa" if "nseoa-emotion" in str(audio_path) else None
        )
        if (
            artifact_voice == voice_id
            and artifact.get("comparison") == "custom"
            and artifact.get("emotion") == emotion
            and Path(artifact["path"]).resolve() == audio_path.resolve()
        ):
            return json.loads(json.dumps(artifact["recipe"]))
    raise NaturalPausePilotError(f"감정 recipe를 찾지 못했습니다: {audio_path}")


def normal_recipe(approved: dict[str, Any], voice_id: str) -> dict[str, Any]:
    artifact = next(
        item
        for item in approved["artifacts"]
        if item["voice_id"] == voice_id and item["emotion_id"] == "normal"
    )
    identity = artifact["identity_parameters"]
    speed = artifact["emotion_parameters"]["rhythm"]["speed"]
    return {
        "ttl_weights": identity["ttl_weights"],
        "dp_weights": identity["dp_weights"],
        "processing": identity["processing"],
        "sentence_speeds": [speed],
        "pitch_contour_semitones": [0.0, 0.0],
        "energy_curve_db": [0.0, 0.0],
        "compression_drive": 1.0,
        "pre_silence_seconds": 0.08,
        "post_silence_seconds": 0.12,
        "fade_in_seconds": 0.02,
        "fade_out_seconds": 0.06,
        "target_peak": 0.88,
    }


def edge_zero_trim(waveform: np.ndarray, sample_rate: int) -> tuple[np.ndarray, dict[str, int]]:
    source = np.asarray(waveform, dtype=np.float32).reshape(-1)
    radius = max(1, round(sample_rate * 0.005))
    start_candidates = np.flatnonzero(source[:radius - 1] * source[1:radius] <= 0) + 1
    end_offset = max(0, len(source) - radius)
    end_candidates = (
        np.flatnonzero(source[end_offset:-1] * source[end_offset + 1 :] <= 0)
        + end_offset
        + 1
    )
    start = int(start_candidates[0]) if len(start_candidates) else 0
    end = int(end_candidates[-1]) if len(end_candidates) else len(source)
    if end <= start:
        return source, {"trimmed_head_samples": 0, "trimmed_tail_samples": 0}
    return source[start:end], {
        "trimmed_head_samples": start,
        "trimmed_tail_samples": len(source) - end,
    }


def sentence_speeds(recipe: dict[str, Any], count: int, scale: float) -> list[float]:
    source = recipe["sentence_speeds"]
    if len(source) == 1:
        source = source * count
    elif count == 1:
        source = [sum(float(speed) for speed in source) / len(source)]
    elif len(source) != count:
        if count == 3 and len(source) == 2:
            source = [source[0], source[0], source[1]]
        else:
            raise NaturalPausePilotError("문장 수와 speed 수가 맞지 않습니다.")
    return [round(float(speed) * scale, 6) for speed in source]


def synthesize_complete_sentences(
    tts: Any,
    style: Any,
    sentences: list[str],
    speeds: list[float],
    pause_seconds: float,
    recipe: dict[str, Any],
    settings: dict[str, Any],
    seed_key: str,
) -> tuple[np.ndarray, dict[str, Any]]:
    parts = []
    edge_trims = []
    for index, (sentence, speed) in enumerate(zip(sentences, speeds, strict=True)):
        seed = int.from_bytes(
            hashlib.sha256(
                f"{settings['seed']}:{seed_key}:sentence:{index}".encode()
            ).digest()[:4],
            "big",
        )
        np.random.seed(seed)
        waveform, _ = tts.synthesize(
            sentence,
            voice_style=style,
            total_steps=settings["steps"],
            speed=speed,
            silence_duration=0.0,
            lang=settings["language"],
        )
        part, trim = edge_zero_trim(waveform, tts.sample_rate)
        if any(recipe["pitch_contour_semitones"]):
            part = V4.continuous_pitch_contour(
                part, recipe["pitch_contour_semitones"]
            )
        part = PILOT.apply_character_processing(
            part, tts.sample_rate, recipe["processing"]
        )
        part = LEGACY.apply_dynamic_compression(part, recipe["compression_drive"])
        part = LEGACY.apply_global_energy_shape(
            part,
            recipe["energy_curve_db"],
            round(tts.sample_rate * recipe["fade_in_seconds"]),
            round(tts.sample_rate * recipe["fade_out_seconds"]),
            recipe["target_peak"],
        )
        parts.append(part)
        edge_trims.append(trim)
    silence = np.zeros(round(tts.sample_rate * pause_seconds), dtype=np.float32)
    joined_parts = []
    boundaries = []
    cursor = 0
    for index, part in enumerate(parts):
        joined_parts.append(part)
        cursor += len(part)
        if index < len(parts) - 1:
            boundaries.append(
                {
                    "sentence_index": index,
                    "silence_start_sample": cursor,
                    "silence_end_sample": cursor + len(silence),
                    "target_pause_ms": round(pause_seconds * 1000, 1),
                }
            )
            joined_parts.append(silence.copy())
            cursor += len(silence)
    joined = np.concatenate(joined_parts).astype(np.float32)
    pre = np.zeros(round(tts.sample_rate * recipe["pre_silence_seconds"]), dtype=np.float32)
    post = np.zeros(round(tts.sample_rate * recipe["post_silence_seconds"]), dtype=np.float32)
    for boundary in boundaries:
        boundary["silence_start_sample"] += len(pre)
        boundary["silence_end_sample"] += len(pre)
    return np.concatenate((pre, joined, post)), {
        "complete_sentence_units": True,
        "word_internal_splice": False,
        "crossfade_ms": 0.0,
        "sentence_boundaries": boundaries,
        "edge_zero_trim": edge_trims,
    }


def write_wav(path: Path, waveform: np.ndarray, rate: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pcm = np.round(np.clip(waveform, -0.999969, 0.999969) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as wav_file:
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(rate)
        wav_file.writeframes(pcm.tobytes())


def load_wav(path: Path) -> tuple[np.ndarray, int]:
    with wave.open(str(path), "rb") as wav_file:
        rate = wav_file.getframerate()
        waveform = np.frombuffer(wav_file.readframes(wav_file.getnframes()), dtype="<i2")
    return waveform.astype(np.float32) / 32768.0, rate


def speech_metrics(path: Path, text: str) -> dict[str, float]:
    waveform, rate = load_wav(path)
    frame = max(1, round(rate * 0.01))
    rms = np.asarray(
        [
            np.sqrt(np.mean(waveform[start : start + frame] ** 2))
            for start in range(0, len(waveform) - frame + 1, frame)
        ]
    )
    threshold = max(0.0015, float(np.max(rms)) * 0.015)
    active_seconds = float(np.sum(rms > threshold) * 0.01)
    syllables = len(re.findall(r"[가-힣]", text))
    return {
        "duration_seconds": round(len(waveform) / rate, 6),
        "active_seconds": round(active_seconds, 6),
        "hangul_syllables": syllables,
        "syllables_per_active_second": round(syllables / max(active_seconds, 0.01), 6),
        "peak": round(float(np.max(np.abs(waveform))), 8),
        "rms": round(float(np.sqrt(np.mean(waveform**2))), 8),
    }


def boundary_validation(path: Path, join: dict[str, Any]) -> list[dict[str, Any]]:
    waveform, rate = load_wav(path)
    rows = []
    for boundary in join["sentence_boundaries"]:
        left = boundary["silence_start_sample"]
        right = boundary["silence_end_sample"]
        span = max(1, round(rate * 0.02))
        silence_rms = float(np.sqrt(np.mean(waveform[left:right] ** 2)))
        tail_rms = float(np.sqrt(np.mean(waveform[max(0, left - span) : left] ** 2)))
        head_rms = float(np.sqrt(np.mean(waveform[right : right + span] ** 2)))
        rows.append(
            {
                **boundary,
                "actual_pause_ms": round((right - left) * 1000 / rate, 3),
                "silence_rms": round(silence_rms, 8),
                "tail_rms_20ms": round(tail_rms, 8),
                "head_rms_20ms": round(head_rms, 8),
                "boundary_peak_jump": round(
                    max(
                        abs(float(waveform[left]) - float(waveform[left - 1])),
                        abs(float(waveform[right]) - float(waveform[right - 1])),
                    ),
                    8,
                ),
                "passed": silence_rms < 0.002,
            }
        )
    return rows


def classify_identity(score: float, thresholds: dict[str, float]) -> str:
    if score < thresholds["fail_below"]:
        return "failed"
    if score < thresholds["review_below"]:
        return "manual_review"
    return "passed"


def relative_url(page: Path, target: Path) -> str:
    relative = Path(os.path.relpath(target, page.parent)).as_posix()
    return "/".join(quote(piece) for piece in relative.split("/"))


def write_page(run_dir: Path, artifacts: list[dict[str, Any]]) -> Path:
    page = run_dir / "listen-before-after.html"
    sections = []
    voice_ids = list(dict.fromkeys(item["voice_id"] for item in artifacts))
    for voice_id in voice_ids:
        cards = []
        for artifact in (item for item in artifacts if item["voice_id"] == voice_id):
            before = html.escape(relative_url(page, Path(artifact["before_path"])), quote=True)
            after = html.escape(relative_url(page, Path(artifact["after_path"])), quote=True)
            rate = artifact["rate_validation"]
            cards.append(
                f'<article data-voice="{voice_id}" data-emotion="{artifact["emotion"]}">'
                f'<h3>{artifact["emotion"]}</h3><p class="script">'
                f'{html.escape(artifact["text"])}</p><p class="metric">발화율 '
                f'{rate["before_syllables_per_second"]:.2f}→'
                f'{rate["after_syllables_per_second"]:.2f}음절/초 · '
                f'느려짐 {rate["slowdown_ratio"] * 100:.1f}%</p><div class="pair">'
                f'<div><b>r10 원본</b><audio controls preload="none" src="{before}"></audio></div>'
                f'<div><b>새 원천 합성</b><audio controls preload="none" '
                f'src="{after}"></audio></div>'
                "</div></article>"
            )
        sections.append(
            f"<section><h2>{DISPLAY_NAMES[voice_id]}</h2><div class=grid>"
            + "".join(cards)
            + "</div></section>"
        )
    page.write_text(
        """<!doctype html><html lang=ko><head><meta charset=utf-8>
<meta name=viewport content='width=device-width,initial-scale=1'><title>자연 휴지 파일럿</title>
<style>:root{color-scheme:dark;font-family:system-ui;background:#0f172a;color:#f8fafc}
body{max-width:1280px;margin:auto;padding:24px}section{border-top:1px solid #334155;padding:14px 0}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:12px}article{background:#1e293b;
border:1px solid #475569;border-radius:14px;padding:14px}.script{color:#dbeafe;line-height:1.6}
.metric{color:#fbbf24}.pair{display:grid;grid-template-columns:1fr 1fr;gap:10px}
audio{width:100%;display:block;margin-top:6px}@media(max-width:850px){.grid,.pair{grid-template-columns:1fr}}
</style></head><body><h1>아리·서아 자연 휴지 파일럿</h1>
<p>r11 파형 편집본이 아니라 r10 대사·정체성 recipe에서 완결 문장 단위로 다시 합성했습니다.</p>"""
        + "".join(sections)
        + """<script>document.querySelectorAll('audio').forEach(a=>a.addEventListener('play',()=>
document.querySelectorAll('audio').forEach(b=>{if(a!==b)b.pause()})))</script></body></html>""",
        encoding="utf-8",
    )
    return page


def generate(config_path: Path, output_root: Path, run_id: str) -> Path:
    config = load_config(config_path)
    run_dir = (output_root / run_id).resolve()
    if run_dir.exists() and any(run_dir.iterdir()):
        raise NaturalPausePilotError(f"기존 run을 덮어쓸 수 없습니다: {run_dir}")
    run_dir.mkdir(parents=True, exist_ok=True)
    audit = json.loads(
        (PROJECT_ROOT / config["sources"]["audit"]["path"]).read_text(encoding="utf-8")
    )
    approved = json.loads(
        (PROJECT_ROOT / config["sources"]["approved"]["path"]).read_text(encoding="utf-8")
    )
    requested_slots = {
        (item["voice_id"], item["emotion"])
        for item in config.get(
            "slots",
            [
                {"voice_id": voice_id, "emotion": emotion}
                for voice_id in config["voices"]
                for emotion in EMOTIONS
            ],
        )
    }
    source_slots = {
        (slot["voice_id"], slot["emotion"]): slot
        for slot in audit["slots"]
        if (slot["voice_id"], slot["emotion"]) in requested_slots
    }
    if set(source_slots) != requested_slots:
        raise NaturalPausePilotError("요청한 source slot을 모두 찾지 못했습니다.")
    from supertonic import TTS, Style
    from supertonic.config import get_model_revision

    from services.ai.app.tts.speaker_identity import SpeakerIdentityVerifier

    settings = config["generator"]
    if get_model_revision(settings["model"]) != settings["model_revision"]:
        raise NaturalPausePilotError("Supertonic model revision이 일치하지 않습니다.")
    tts = TTS(model=settings["model"])
    presets = {name: tts.get_voice_style(name) for name in sorted(PILOT.PRESETS)}
    verifier = SpeakerIdentityVerifier(PROJECT_ROOT / "vendor/GPT-SoVITS", device="cpu")
    artifacts = []
    embeddings = {}
    protected = {
        slot["audio_path"]: slot["audio_sha256"] for slot in source_slots.values()
    }
    for voice_id in config["voices"]:
        for emotion in EMOTIONS:
            if (voice_id, emotion) not in requested_slots:
                continue
            source = source_slots[(voice_id, emotion)]
            before = Path(source["audio_path"])
            phrases = source["exact_synthesis_phrases"]
            sentences = split_complete_sentences(phrases)
            recipe = (
                normal_recipe(approved, voice_id)
                if emotion == "normal"
                else emotion_recipe(before, voice_id, emotion)
            )
            dp_override = (
                config.get("voice_dp_weights", {})
                .get(voice_id, {})
                .get(emotion)
            )
            if dp_override is not None:
                if abs(sum(dp_override.values()) - 1.0) > 1e-6:
                    raise NaturalPausePilotError("DP 가중치 합은 1이어야 합니다.")
                recipe["dp_weights"] = dp_override
            speed_scale = (
                config.get("voice_speed_scale", {})
                .get(voice_id, {})
                .get(emotion, config["speed_scale"][emotion])
            )
            speeds = sentence_speeds(
                recipe, len(sentences), speed_scale
            )
            explicit_speeds = (
                config.get("voice_sentence_speeds", {})
                .get(voice_id, {})
                .get(emotion)
            )
            if explicit_speeds is not None:
                if len(explicit_speeds) != len(sentences):
                    raise NaturalPausePilotError("명시적 문장 speed 개수가 맞지 않습니다.")
                speeds = [round(float(speed), 6) for speed in explicit_speeds]
            style = PILOT.blend_style(
                presets, recipe["ttl_weights"], recipe["dp_weights"], Style
            )
            waveform, join = synthesize_complete_sentences(
                tts,
                style,
                sentences,
                speeds,
                config["sentence_pause_seconds"][emotion],
                recipe,
                settings,
                f"natural-pause:{voice_id}:{emotion}",
            )
            after = run_dir / voice_id / emotion / "reference.wav"
            write_wav(after, waveform, tts.sample_rate)
            before_metrics = speech_metrics(before, source["exact_synthesis_text"])
            after_metrics = speech_metrics(after, source["exact_synthesis_text"])
            slowdown = 1 - (
                after_metrics["syllables_per_active_second"]
                / before_metrics["syllables_per_active_second"]
            )
            rate_target = config.get("rate_target_by_emotion", {}).get(
                emotion, config["rate_target"]
            )
            rate_validation = {
                "before_syllables_per_second": before_metrics[
                    "syllables_per_active_second"
                ],
                "after_syllables_per_second": after_metrics[
                    "syllables_per_active_second"
                ],
                "slowdown_ratio": round(slowdown, 6),
                "duration_ratio": round(
                    after_metrics["duration_seconds"] / before_metrics["duration_seconds"],
                    6,
                ),
                "passed": (
                    rate_target["minimum_slowdown_ratio"]
                    <= slowdown
                    <= rate_target["maximum_slowdown_ratio"]
                ),
                "minimum_slowdown_ratio": rate_target["minimum_slowdown_ratio"],
                "maximum_slowdown_ratio": rate_target["maximum_slowdown_ratio"],
            }
            before_embedding = verifier.embedding(before)
            after_embedding = verifier.embedding(after)
            identity_score = float(verifier.similarity(before_embedding, after_embedding))
            embeddings[(voice_id, emotion)] = after_embedding
            artifacts.append(
                {
                    "voice_id": voice_id,
                    "display_name": DISPLAY_NAMES[voice_id],
                    "emotion": emotion,
                    "text": source["exact_synthesis_text"],
                    "text_phrases": phrases,
                    "complete_sentences": sentences,
                    "before_path": str(before),
                    "before_sha256": source["audio_sha256"],
                    "after_path": str(after),
                    "after_sha256": sha256(after),
                    "recipe": recipe,
                    "speed_scale": speed_scale,
                    "source_speeds": recipe["sentence_speeds"],
                    "new_sentence_speeds": speeds,
                    "join": join,
                    "boundary_validation": boundary_validation(after, join),
                    "before_metrics": before_metrics,
                    "after_metrics": after_metrics,
                    "rate_validation": rate_validation,
                    "speaker_similarity_before_after": round(identity_score, 6),
                    "speaker_identity_status": classify_identity(
                        identity_score, config["identity_thresholds"]
                    ),
                }
            )
    emotion_separation = []
    for voice_id in config["voices"]:
        available = [
            emotion for emotion in EMOTIONS if (voice_id, emotion) in embeddings
        ]
        for left, right in combinations(available, 2):
            score = float(
                verifier.similarity(embeddings[(voice_id, left)], embeddings[(voice_id, right)])
            )
            emotion_separation.append(
                {
                    "voice_id": voice_id,
                    "left": left,
                    "right": right,
                    "speaker_similarity": round(score, 6),
                    "same_speaker_floor_passed": score >= 0.82,
                }
            )
    protected_after = {path: sha256(Path(path)) for path in protected}
    if protected_after != protected:
        raise NaturalPausePilotError("보호된 r10/승인 WAV가 변경되었습니다.")
    passed = (
        all(item["rate_validation"]["passed"] for item in artifacts)
        and all(item["speaker_identity_status"] != "failed" for item in artifacts)
        and all(
            row["passed"] for item in artifacts for row in item["boundary_validation"]
        )
        and all(row["same_speaker_floor_passed"] for row in emotion_separation)
    )
    manifest = {
        "schema_version": 1,
        "run_id": run_id,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "passed": passed,
        "registry_connected": False,
        "product_code_modified": False,
        "r11_adopted": False,
        "config_path": str(config_path),
        "config_sha256": sha256(config_path),
        "method": {
            "source_synthesis": "Supertonic complete-sentence units",
            "waveform_pause_edit": False,
            "word_internal_splice": False,
            "crossfade_ms": 0,
            "comma_handling": "model_input_punctuation",
            "speed_scale": config["speed_scale"],
            "sentence_pause_seconds": config["sentence_pause_seconds"],
        },
        "protected_hashes_before": protected,
        "protected_hashes_after": protected_after,
        "artifacts": artifacts,
        "emotion_separation": emotion_separation,
    }
    manifest_path = run_dir / "manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    page = write_page(run_dir, artifacts)
    manifest["listen_page"] = str(page)
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return manifest_path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="아리·서아 자연 휴지 파일럿을 생성합니다.")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--output-root", type=Path, default=DEFAULT_OUTPUT_ROOT)
    parser.add_argument("--run-id", default=DEFAULT_RUN_ID)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        output = generate(args.config.resolve(), args.output_root.resolve(), args.run_id)
    except (NaturalPausePilotError, OSError, KeyError, ValueError) as exc:
        print(f"자연 휴지 파일럿 실패: {exc}", file=sys.stderr)
        return 2
    print(f"자연 휴지 파일럿 완료: {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
