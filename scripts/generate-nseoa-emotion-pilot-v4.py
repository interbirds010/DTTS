from __future__ import annotations

import argparse
import hashlib
import html
import importlib.util
import json
import math
import os
import sys
from datetime import datetime, timezone
from itertools import combinations
from pathlib import Path
from types import ModuleType
from typing import Any
from urllib.parse import quote

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = PROJECT_ROOT / "services" / "ai" / "config" / "nseoa-emotion-pilot-v4.json"
DEFAULT_OUTPUT_ROOT = PROJECT_ROOT / "storage" / "original-voices" / "emotion-pilots"
EMOTIONS = ("normal", "happy", "sad", "angry")
GENERATED_EMOTIONS = EMOTIONS[1:]


class PilotV4Error(RuntimeError):
    pass


def load_module(path: Path, name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise PilotV4Error(f"스크립트를 불러올 수 없습니다: {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


LEGACY = load_module(
    PROJECT_ROOT / "scripts" / "generate-nseoa-emotion-pilot.py", "nseoa_v4_legacy"
)
PILOT = load_module(
    PROJECT_ROOT / "scripts" / "generate-original-voice-pilot-candidates.py", "nseoa_v4_pilot"
)
COMPARE = load_module(
    PROJECT_ROOT / "scripts" / "compare-original-voice-engines.py", "nseoa_v4_compare"
)


def sha256_file(path: Path) -> str:
    return LEGACY.sha256_file(path)


def resolve_project_path(value: str) -> Path:
    return LEGACY.resolve_project_path(value)


def load_config(path: Path) -> dict[str, Any]:
    config = json.loads(path.read_text(encoding="utf-8-sig"))
    if isinstance(config.get("extends"), str):
        base_path = resolve_project_path(config["extends"])
        base = load_config(base_path)

        def merge(target: dict[str, Any], updates: dict[str, Any]) -> None:
            for key, value in updates.items():
                if isinstance(value, dict) and isinstance(target.get(key), dict):
                    merge(target[key], value)
                else:
                    target[key] = value

        merge(base, config.get("overrides", {}))
        base["config_lineage"] = {
            "base_path": str(base_path),
            "base_sha256": sha256_file(base_path),
            "overlay_path": str(path.resolve()),
            "overlay_sha256": sha256_file(path.resolve()),
        }
        config = base
    if config.get("schema_version") != 2:
        raise PilotV4Error("v4 schema_version 2가 필요합니다.")
    if config["generator"]["model_revision"] != "724fb5abbf5502583fb520898d45929e62f02c0b":
        raise PilotV4Error("승인된 Python Supertonic revision이 아닙니다.")
    for group in ("custom", "controlled"):
        if tuple(config["comparisons"][group]) != GENERATED_EMOTIONS:
            raise PilotV4Error(f"{group}에 happy/sad/angry가 순서대로 필요합니다.")
        for emotion, phrases in config["comparisons"][group].items():
            if len(phrases) != 2 or not all(text[-1] in ".!?" for text in phrases):
                raise PilotV4Error(
                    f"{group}/{emotion}은 문장부호로 끝나는 자연 문장 2개여야 합니다."
                )
    for emotion, profile in config["emotions"].items():
        if len(profile["sentence_speeds"]) != 2:
            raise PilotV4Error(f"{emotion} sentence_speeds는 문장 수와 같아야 합니다.")
        if max(abs(value) for value in profile["pitch_contour_semitones"]) > 0.4:
            raise PilotV4Error(f"{emotion} 연속 피치 보정이 안전 범위를 넘었습니다.")
    provenance = config["provenance"]
    for path_key, hash_key in (
        ("approved_normal_wav", "approved_normal_sha256"),
        ("source_wav", "source_wav_sha256"),
        ("source_manifest", "source_manifest_sha256"),
    ):
        source = resolve_project_path(provenance[path_key])
        if not source.is_file() or sha256_file(source) != provenance[hash_key]:
            raise PilotV4Error(f"provenance가 변경되었습니다: {path_key}")
    return config


def contour_positions(length: int, semitones: list[float]) -> np.ndarray:
    points = np.linspace(0, 1, len(semitones))
    smooth = np.interp(np.linspace(0, 1, length), points, semitones)
    smooth = np.convolve(smooth, np.ones(801) / 801, mode="same")
    increments = np.power(2.0, smooth / 12.0)
    positions = np.cumsum(increments)
    positions -= positions[0]
    positions *= (length - 1) / positions[-1]
    return positions


def continuous_pitch_contour(waveform: np.ndarray, semitones: list[float]) -> np.ndarray:
    """작은 연속 변속 곡선으로 불연속 피치 시프트 없이 억양 방향만 보조합니다."""
    source = np.asarray(waveform, dtype=np.float64).reshape(-1)
    if len(source) < 2:
        return source.astype(np.float32)
    positions = contour_positions(len(source), semitones)
    return np.interp(positions, np.arange(len(source)), source).astype(np.float32)


def nearest_zero_crossing(waveform: np.ndarray, center: int, radius: int) -> int:
    left = max(1, center - radius)
    right = min(len(waveform) - 1, center + radius)
    candidates = np.flatnonzero(waveform[left - 1 : right] * waveform[left : right + 1] <= 0) + left
    if not len(candidates):
        return center
    return int(candidates[np.argmin(np.abs(candidates - center))])


def trim_edge_silence(waveform: np.ndarray, sample_rate: int, keep_ms: float = 2) -> np.ndarray:
    """문장 합성기가 붙인 긴 가장자리 무음만 줄이고 발성 여유는 보존합니다."""
    source = np.asarray(waveform, dtype=np.float32).reshape(-1)
    frame = max(1, round(sample_rate * 0.005))
    rms = np.asarray(
        [
            np.sqrt(np.mean(source[start : start + frame] ** 2))
            for start in range(0, len(source) - frame + 1, frame)
        ]
    )
    active = np.flatnonzero(rms > max(0.0015, float(np.max(rms)) * 0.015))
    if not len(active):
        return source
    keep = round(sample_rate * keep_ms / 1000)
    start = max(0, int(active[0]) * frame - keep)
    end = min(len(source), (int(active[-1]) + 1) * frame + keep)
    return source[start:end]


def active_rms(waveform: np.ndarray, sample_rate: int) -> float:
    source = np.asarray(waveform, dtype=np.float64).reshape(-1)
    frame = max(1, round(sample_rate * 0.02))
    values = np.asarray(
        [
            np.sqrt(np.mean(source[start : start + frame] ** 2))
            for start in range(0, len(source) - frame + 1, frame)
        ]
    )
    active = values[values > max(0.002, float(np.median(values)) * 0.2)]
    return float(np.median(active)) if len(active) else 0.0


def align_complete_sentences(
    parts: list[np.ndarray], sample_rate: int, profile: dict[str, Any]
) -> tuple[list[np.ndarray], dict[str, float]]:
    """완결 문장 전체의 레벨·중앙 F0만 제한적으로 맞추며 단어 내부는 건드리지 않습니다."""
    if len(parts) != 2:
        raise PilotV4Error("문장 정렬은 완결 문장 2개에만 적용합니다.")
    left, right = parts
    max_pitch = float(profile.get("match_sentence_f0_max_semitones", 0.0))
    pitch_adjustment = 0.0
    if max_pitch > 0:
        left_f0 = LEGACY.estimate_f0(left, sample_rate)
        right_f0 = LEGACY.estimate_f0(right, sample_rate)
        if len(left_f0) >= 5 and len(right_f0) >= 5:
            wanted = 12 * math.log2(float(np.median(left_f0)) / float(np.median(right_f0)))
            pitch_adjustment = float(np.clip(wanted, -max_pitch, max_pitch))
            right = LEGACY.pitch_shift(right, sample_rate, pitch_adjustment)
    max_gain = float(profile.get("match_sentence_rms_max_db", 0.0))
    gain_adjustment = 0.0
    if max_gain > 0:
        left_rms = active_rms(left, sample_rate)
        right_rms = active_rms(right, sample_rate)
        if left_rms > 1e-8 and right_rms > 1e-8:
            wanted = 20 * math.log10(left_rms / right_rms)
            gain_adjustment = float(np.clip(wanted, -max_gain, max_gain))
            right = right * (10 ** (gain_adjustment / 20))
    return [left, np.asarray(right, dtype=np.float32)], {
        "sentence_f0_adjustment_semitones": round(pitch_adjustment, 6),
        "sentence_rms_adjustment_db": round(gain_adjustment, 6),
    }


def locate_sentence_pause(
    waveform: np.ndarray, sample_rate: int, first_text: str, second_text: str
) -> int:
    source = np.asarray(waveform, dtype=np.float32).reshape(-1)
    frame = max(1, round(sample_rate * 0.01))
    rms = np.asarray(
        [
            np.sqrt(np.mean(source[start : start + frame] ** 2))
            for start in range(0, len(source) - frame + 1, frame)
        ]
    )
    expected = len(first_text) / max(1, len(first_text) + len(second_text))
    left = max(1, round(len(rms) * max(0.15, expected - 0.14)))
    right = min(len(rms) - 1, round(len(rms) * min(0.85, expected + 0.14)))
    if right <= left:
        return round(len(source) * expected)
    return (left + int(np.argmin(rms[left:right]))) * frame


def equal_power_join(
    left: np.ndarray, right: np.ndarray, sample_rate: int, crossfade_ms: float, search_ms: float
) -> tuple[np.ndarray, dict[str, Any]]:
    requested = max(1, round(sample_rate * crossfade_ms / 1000))
    radius = max(1, round(sample_rate * search_ms / 1000))
    overlap = min(requested, len(left) // 4, len(right) // 4)
    left_cut = nearest_zero_crossing(left, len(left) - overlap, radius)
    right_cut = nearest_zero_crossing(right, overlap, radius)
    overlap = min(len(left) - left_cut, right_cut)
    if overlap < round(sample_rate * 0.02):
        overlap = min(requested, len(left), len(right))
        left_cut, right_cut = len(left) - overlap, overlap
    phase = np.linspace(0, math.pi / 2, overlap, endpoint=True)
    mixed = left[left_cut : left_cut + overlap] * np.cos(phase) + right[:overlap] * np.sin(phase)
    joined = np.concatenate((left[:left_cut], mixed, right[overlap:])).astype(np.float32)
    boundary = left_cut + overlap // 2
    return joined, {
        "boundary_sample": boundary,
        "crossfade_samples": overlap,
        "crossfade_ms": round(overlap * 1000 / sample_rate, 3),
    }


def synthesize_two_sentences(
    tts: Any,
    style: Any,
    phrases: list[str],
    profile: dict[str, Any],
    settings: dict[str, Any],
    seed_key: str,
    join: dict[str, float],
) -> tuple[np.ndarray, dict[str, Any]]:
    if profile.get("single_utterance"):
        np.random.seed(
            int.from_bytes(
                hashlib.sha256(f"{settings['seed']}:{seed_key}:complete".encode()).digest()[:4],
                "big",
            )
        )
        utterance_text = " ".join(phrases)
        waveform, _ = tts.synthesize(
            utterance_text,
            voice_style=style,
            total_steps=settings["steps"],
            speed=float(np.mean(profile["sentence_speeds"])),
            silence_duration=0,
            lang=settings["language"],
        )
        joined = trim_edge_silence(waveform, tts.sample_rate)
        positions = contour_positions(len(joined), profile["pitch_contour_semitones"])
        boundary = None
        if len(phrases) == 2:
            boundary = locate_sentence_pause(joined, tts.sample_rate, phrases[0], phrases[1])
            boundary = int(np.argmin(np.abs(positions - boundary)))
        joined = continuous_pitch_contour(joined, profile["pitch_contour_semitones"])
        pre = np.zeros(round(tts.sample_rate * profile["pre_silence_seconds"]), dtype=np.float32)
        post = np.zeros(round(tts.sample_rate * profile["post_silence_seconds"]), dtype=np.float32)
        return np.concatenate((pre, joined, post)), {
            "boundary_sample": boundary + len(pre) if boundary is not None else None,
            "crossfade_samples": 0,
            "crossfade_ms": 0.0,
            "single_utterance": True,
            "single_complete_sentence": len(phrases) == 1,
            "sentence_f0_adjustment_semitones": 0.0,
            "sentence_rms_adjustment_db": 0.0,
        }
    parts = []
    for index, text in enumerate(phrases):
        np.random.seed(
            int.from_bytes(
                hashlib.sha256(f"{settings['seed']}:{seed_key}:{index}".encode()).digest()[:4],
                "big",
            )
        )
        waveform, _ = tts.synthesize(
            text,
            voice_style=style,
            total_steps=settings["steps"],
            speed=profile["sentence_speeds"][index],
            silence_duration=0,
            lang=settings["language"],
        )
        sentence_shifts = profile.get("sentence_pitch_shifts", [0.0] * len(phrases))
        waveform = LEGACY.pitch_shift(
            np.asarray(waveform, dtype=np.float32).reshape(-1),
            tts.sample_rate,
            sentence_shifts[index],
        )
        parts.append(trim_edge_silence(waveform, tts.sample_rate))
    parts, alignment = align_complete_sentences(parts, tts.sample_rate, profile)
    joined, info = equal_power_join(
        parts[0], parts[1], tts.sample_rate, join["crossfade_ms"], join["zero_crossing_search_ms"]
    )
    info.update(alignment)
    positions = contour_positions(len(joined), profile["pitch_contour_semitones"])
    info["boundary_sample"] = int(np.argmin(np.abs(positions - info["boundary_sample"])))
    joined = continuous_pitch_contour(joined, profile["pitch_contour_semitones"])
    pre = np.zeros(round(tts.sample_rate * profile["pre_silence_seconds"]), dtype=np.float32)
    post = np.zeros(round(tts.sample_rate * profile["post_silence_seconds"]), dtype=np.float32)
    info["boundary_sample"] += len(pre)
    return np.concatenate((pre, joined, post)), info


def continuity_metrics(
    path: Path, boundary_sample: int, thresholds: dict[str, float]
) -> dict[str, Any]:
    waveform, rate = LEGACY.load_audio(path)
    window = max(1, round(rate * 0.02))
    left = waveform[max(0, boundary_sample - window) : boundary_sample]
    right = waveform[boundary_sample : boundary_sample + window]
    left_rms = float(np.sqrt(np.mean(left * left))) if len(left) else 0.0
    right_rms = float(np.sqrt(np.mean(right * right))) if len(right) else 0.0
    peak_jump = abs(float(waveform[boundary_sample]) - float(waveform[boundary_sample - 1]))
    rms_ratio = max(left_rms, right_rms) / max(min(left_rms, right_rms), 1e-6)
    frame = max(1, round(rate * 0.01))
    frame_rms = np.asarray(
        [
            np.sqrt(np.mean(waveform[start : start + frame] ** 2))
            for start in range(0, len(waveform) - frame + 1, frame)
        ]
    )
    voiced = frame_rms > max(0.002, float(np.median(frame_rms)) * 0.18)
    silence_runs = []
    if np.any(voiced):
        first, last = np.flatnonzero(voiced)[[0, -1]]
        run_start = None
        for index, value in enumerate(voiced[first : last + 1], start=first):
            if not value and run_start is None:
                run_start = index
            if value and run_start is not None:
                silence_runs.append((run_start * 10, (index - run_start) * 10))
                run_start = None
        if run_start is not None:
            silence_runs.append((run_start * 10, (last + 1 - run_start) * 10))
    boundary_ms = boundary_sample * 1000 / rate
    non_boundary_runs = [
        (start, duration)
        for start, duration in silence_runs
        if abs((start + duration / 2) - boundary_ms) > 1500
    ]
    # 40~140ms의 짧은 탈락은 이전 조각 연결 결함의 전형적인 범위입니다.
    # 한국어 어절 사이의 정상 휴지도 포함될 수 있어 개수 기반의 보수적 게이트를 씁니다.
    suspicious_runs = [item for item in non_boundary_runs if 40 <= item[1] <= 140]
    dropout_ms = max((duration for _, duration in non_boundary_runs), default=0)
    issues = []
    if peak_jump > thresholds["boundary_peak_jump_max"]:
        issues.append("boundary_peak_jump")
    if rms_ratio > thresholds["boundary_rms_ratio_max"]:
        issues.append("boundary_rms_discontinuity")
    if len(suspicious_runs) > thresholds["suspicious_dropout_count_max"]:
        issues.append("repeated_word_like_energy_dropout")
    return {
        "passed": not issues,
        "boundary_peak_jump": round(peak_jump, 8),
        "boundary_rms_ratio": round(rms_ratio, 6),
        "longest_interior_dropout_ms": dropout_ms,
        "suspicious_dropout_count": len(suspicious_runs),
        "suspicious_dropout_runs_ms": suspicious_runs,
        "issues": issues,
    }


def relative_url(page: Path, target: Path) -> str:
    return "/".join(
        quote(piece) for piece in Path(os.path.relpath(target, page.parent)).as_posix().split("/")
    )


def write_html(
    path: Path,
    normal: Path,
    audio: dict[str, dict[str, Path]],
    texts: dict[str, Any],
    identities: list[dict[str, Any]],
) -> None:
    score_map = {(row["comparison"], row["emotion"]): row for row in identities}
    sections = []
    for group, heading in (
        ("custom", "A · 감정별 맞춤 대사"),
        ("controlled", "B · 동일 중립 대사"),
    ):
        cards = []
        for emotion in EMOTIONS:
            target = normal if emotion == "normal" else audio[group][emotion]
            text = texts["normal"] if emotion == "normal" else " ".join(texts[group][emotion])
            identity = score_map.get((group, emotion))
            score = (
                "승인 원본"
                if emotion == "normal"
                else f"정체성 {identity['similarity']:.3f} · {identity['status']}"
            )
            url = html.escape(relative_url(path, target), quote=True)
            cards.append(
                f"<article><h3>{html.escape(emotion)}</h3>"
                f"<p>{html.escape(text)}</p>"
                f'<audio controls preload="none" src="{url}"></audio>'
                f"<small>{score}</small></article>"
            )
        sections.append(
            f"<section><h2>{heading}</h2><div class=grid>{''.join(cards)}</div></section>"
        )
    path.write_text(
        """<!doctype html><html lang=ko><head><meta charset=utf-8>
<meta name=viewport content='width=device-width,initial-scale=1'>
<title>서아 감정 v4</title><style>
:root{color-scheme:dark;font-family:system-ui;background:#0f172a;color:#f8fafc}
body{max-width:1240px;margin:auto;padding:28px}
.grid{display:grid;grid-template-columns:repeat(4,1fr);gap:14px}
article{background:#1e293b;border:1px solid #475569;border-radius:16px;padding:16px}
p{min-height:7em;color:#cbd5e1}audio{width:100%}
small{display:block;margin-top:8px;color:#94a3b8}
@media(max-width:900px){.grid{grid-template-columns:1fr 1fr}}</style></head><body>
<h1>서아 감정 v4 비교</h1><p>normal은 승인 원본을 그대로 참조합니다.
A에서 감정 전달력을, B에서 동일 문장일 때 화자·감정 차이를 비교해 주세요.</p>"""
        + "".join(sections)
        + """<script>document.querySelectorAll('audio').forEach(a=>
a.addEventListener('play',()=>document.querySelectorAll('audio').forEach(b=>
{if(a!==b)b.pause()})))</script></body></html>""",
        encoding="utf-8",
    )


def generate(config_path: Path, output_root: Path, run_id: str) -> Path:
    config_path = config_path.resolve()
    config = load_config(config_path)
    run_dir = LEGACY.prepare_run_directory(output_root, run_id)
    provenance = config["provenance"]
    normal = resolve_project_path(provenance["approved_normal_wav"])
    protected = {
        normal,
        resolve_project_path(provenance["source_wav"]),
        resolve_project_path(provenance["source_manifest"]),
    }
    before = {str(path): sha256_file(path) for path in protected}
    from supertonic import TTS, Style
    from supertonic import __version__ as sdk_version
    from supertonic.config import get_model_revision

    settings = config["generator"]
    if get_model_revision(settings["model"]) != settings["model_revision"]:
        raise PilotV4Error("Supertonic model revision이 다릅니다.")
    tts = TTS(model=settings["model"])
    presets = {name: tts.get_voice_style(name) for name in sorted(PILOT.PRESETS)}
    audio: dict[str, dict[str, Path]] = {"custom": {}, "controlled": {}}
    artifacts = []
    for group in ("custom", "controlled"):
        for emotion in GENERATED_EMOTIONS:
            profile = config["emotions"][emotion]
            style = PILOT.blend_style(presets, profile["ttl_weights"], profile["dp_weights"], Style)
            waveform, join_info = synthesize_two_sentences(
                tts,
                style,
                config["comparisons"][group][emotion],
                profile,
                settings,
                f"{group}:{emotion}",
                config["join"],
            )
            waveform = PILOT.apply_character_processing(
                waveform, tts.sample_rate, profile["processing"]
            )
            waveform = LEGACY.apply_dynamic_compression(waveform, profile["compression_drive"])
            waveform = LEGACY.apply_global_energy_shape(
                waveform,
                profile["energy_curve_db"],
                round(tts.sample_rate * profile["fade_in_seconds"]),
                round(tts.sample_rate * profile["fade_out_seconds"]),
                profile["target_peak"],
            )
            destination = run_dir / group / emotion / "reference.wav"
            LEGACY.write_wav(destination, waveform, tts.sample_rate)
            audio[group][emotion] = destination
            continuity = continuity_metrics(
                destination, join_info["boundary_sample"], config["continuity_thresholds"]
            )
            artifacts.append(
                {
                    "comparison": group,
                    "emotion": emotion,
                    "path": str(destination),
                    "sha256": sha256_file(destination),
                    "wav": COMPARE.inspect_wav(destination),
                    "join": join_info,
                    "continuity": continuity,
                    "recipe": profile,
                }
            )
    from services.ai.app.tts.speaker_identity import SpeakerIdentityVerifier

    verifier = SpeakerIdentityVerifier(PROJECT_ROOT / "vendor" / "GPT-SoVITS", device="cpu")
    normal_embedding = verifier.embedding(normal)
    identities = []
    for group in audio:
        for emotion, path in audio[group].items():
            score = float(verifier.similarity(normal_embedding, verifier.embedding(path)))
            identities.append(
                {
                    "comparison": group,
                    "emotion": emotion,
                    "similarity": round(score, 6),
                    "status": LEGACY.classify_identity(score, config["identity_thresholds"]),
                }
            )
    controlled_metrics = {"normal": LEGACY.acoustic_metrics(normal, config["approved_normal_text"])}
    for emotion, path in audio["controlled"].items():
        controlled_metrics[emotion] = LEGACY.acoustic_metrics(path, config["approved_normal_text"])
    targets = [
        LEGACY.target_checks(
            emotion, controlled_metrics["normal"], controlled_metrics[emotion], target
        )
        for emotion, target in config["acoustic_targets"].items()
    ]
    pairwise = []
    for left, right in combinations(EMOTIONS, 2):
        pairwise.append(
            {
                "left": left,
                "right": right,
                **LEGACY.pairwise_features(
                    controlled_metrics[left], controlled_metrics[right], config["pairwise_minimums"]
                ),
            }
        )
    after = {str(path): sha256_file(path) for path in protected}
    if before != after:
        raise PilotV4Error("보호된 원본이 변경되었습니다.")
    passed = (
        all(item["wav"]["passed"] and item["continuity"]["passed"] for item in artifacts)
        and all(row["status"] != "failed" for row in identities)
        and all(row["passed"] for row in targets)
        and all(row["passed"] for row in pairwise)
    )
    manifest = {
        "schema_version": 2,
        "run_id": run_id,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "passed": passed,
        "registry_connected": False,
        "normal_reused_read_only": True,
        "generator": {**settings, "sdk_version": sdk_version, "sequential": True},
        "provenance": {
            **provenance,
            "config_path": str(config_path),
            "config_sha256": sha256_file(config_path),
            "protected_hashes_before": before,
            "protected_hashes_after": after,
        },
        "texts": {"normal": config["approved_normal_text"], **config["comparisons"]},
        "audio": {
            group: {emotion: str(path) for emotion, path in paths.items()}
            for group, paths in audio.items()
        },
        "artifacts": artifacts,
        "identity": identities,
        "controlled_acoustic_metrics": controlled_metrics,
        "acoustic_targets": targets,
        "pairwise_differences": pairwise,
        "notes": [
            "v1~v3와 승인 normal은 읽기 전용이며 v4 폴더에 복사하지 않았습니다.",
            "v3의 5개 독립 합성·피치 시프트·무음 연결을 제거했습니다.",
            "v4는 문장부호 경계 2문장을 합성하고 30ms equal-power crossfade 및 "
            "zero-crossing 근접 정렬을 적용했습니다.",
            "피치는 torchaudio pitch_shift 대신 ±0.4 semitone 이내의 연속 곡선만 적용했습니다.",
            "별도 감정 분류 모델은 설치하거나 사용하지 않았습니다.",
        ],
    }
    manifest_path = run_dir / "manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    write_html(run_dir / "listen.html", normal, audio, manifest["texts"], identities)
    identity_text = json.dumps(identities, ensure_ascii=False)
    target_text = json.dumps(targets, ensure_ascii=False)
    pairwise_text = json.dumps(pairwise, ensure_ascii=False)
    (run_dir / "comparison.md").write_text(
        f"# 서아 감정 v4\n\n- 전체 통과: **{'예' if passed else '아니오'}**\n"
        f"- identity: `{identity_text}`\n- acoustic targets: `{target_text}`\n"
        f"- pairwise: `{pairwise_text}`\n",
        encoding="utf-8",
    )
    return manifest_path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="승인 normal을 보존한 서아 감정 v4를 생성합니다.")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--output-root", type=Path, default=DEFAULT_OUTPUT_ROOT)
    parser.add_argument(
        "--run-id", default=datetime.now(timezone.utc).strftime("nseoa-emotion-v4-%Y%m%d-%H%M%S")
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        manifest_path = generate(args.config, args.output_root, args.run_id)
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (FileExistsError, PilotV4Error, OSError, RuntimeError, ValueError) as exc:
        print(f"서아 감정 v4 실패: {exc}", file=sys.stderr)
        return 2
    print(f"서아 감정 v4 완료: {manifest_path}")
    return 0 if manifest["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
