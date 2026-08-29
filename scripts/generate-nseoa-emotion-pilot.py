from __future__ import annotations

import argparse
import hashlib
import html
import importlib.util
import json
import math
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
DEFAULT_CONFIG = PROJECT_ROOT / "services" / "ai" / "config" / "nseoa-emotion-pilot-v1.json"
DEFAULT_OUTPUT_ROOT = PROJECT_ROOT / "storage" / "original-voices" / "emotion-pilots"
EMOTIONS = ("normal", "happy", "sad", "angry")
GENERATED_EMOTIONS = ("happy", "sad", "angry")
RUN_ID_PATTERN = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$")


class PilotError(RuntimeError):
    pass


def load_script(path: Path, name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise PilotError(f"스크립트를 불러올 수 없습니다: {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def resolve_project_path(value: str) -> Path:
    path = (PROJECT_ROOT / value).resolve()
    if path != PROJECT_ROOT and PROJECT_ROOT not in path.parents:
        raise PilotError("provenance 경로가 프로젝트 밖을 가리킵니다.")
    return path


def load_config(path: Path) -> dict[str, Any]:
    try:
        config = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise PilotError(f"서아 감정 설정을 읽을 수 없습니다: {path}") from exc
    if isinstance(config, dict) and isinstance(config.get("extends"), str):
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
    if config.get("generator", {}).get("model_revision") != (
        "724fb5abbf5502583fb520898d45929e62f02c0b"
    ):
        raise PilotError("승인된 Python Supertonic revision이 아닙니다.")
    if tuple(config.get("emotions", {})) != GENERATED_EMOTIONS:
        raise PilotError("happy/sad/angry 설정이 순서대로 필요합니다.")
    segments = config.get("text_segments")
    if not isinstance(segments, list) or len(segments) != 5:
        raise PilotError("동일 테스트 대사는 5개 국소 구간이어야 합니다.")
    for emotion, profile in config["emotions"].items():
        for key in (
            "local_speeds",
            "pitch_semitones",
            "phrase_gain_db",
            "energy_curve_db",
        ):
            if not isinstance(profile.get(key), list) or len(profile[key]) != len(segments):
                raise PilotError(f"{emotion}/{key}는 대사 구간 수와 같아야 합니다.")
        for key in ("pause_seconds", "breath_seconds"):
            if not isinstance(profile.get(key), list) or len(profile[key]) != len(segments) - 1:
                raise PilotError(f"{emotion}/{key}는 구간 사이 수와 같아야 합니다.")
        if not 0.85 <= profile.get("anchor_ratio", 0) <= 1:
            raise PilotError(f"{emotion} identity anchor 비율이 너무 낮습니다.")
    provenance = config.get("provenance", {})
    for path_key, hash_key in (
        ("approved_normal_wav", "approved_normal_sha256"),
        ("source_wav", "source_wav_sha256"),
        ("source_manifest", "source_manifest_sha256"),
    ):
        source = resolve_project_path(provenance[path_key])
        if not source.is_file() or sha256_file(source) != provenance[hash_key]:
            raise PilotError(f"provenance가 변경되었습니다: {path_key}")
    return config


def prepare_run_directory(output_root: Path, run_id: str) -> Path:
    if not RUN_ID_PATTERN.fullmatch(run_id):
        raise PilotError("run-id는 안전한 파일명이어야 합니다.")
    root = output_root.resolve()
    run_dir = (root / run_id).resolve()
    if run_dir.parent != root:
        raise PilotError("run-id가 출력 루트를 벗어났습니다.")
    if run_dir.exists() and any(run_dir.iterdir()):
        raise FileExistsError(f"기존 감정 시범 run을 덮어쓸 수 없습니다: {run_dir}")
    run_dir.mkdir(parents=True, exist_ok=True)
    return run_dir


def classify_identity(score: float, thresholds: dict[str, float]) -> str:
    if score < thresholds["fail_below"]:
        return "failed"
    if score < thresholds["manual_review_below"]:
        return "manual_review"
    return "passed"


def pitch_shift(waveform: np.ndarray, sample_rate: int, semitones: float) -> np.ndarray:
    if abs(semitones) < 1e-6:
        return np.asarray(waveform, dtype=np.float32).reshape(-1)
    import torch
    import torchaudio.functional as audio_functional

    tensor = torch.from_numpy(np.asarray(waveform, dtype=np.float32).reshape(1, -1))
    shifted = audio_functional.pitch_shift(tensor, sample_rate, semitones)
    result = shifted.squeeze(0).numpy()
    target_length = len(np.asarray(waveform).reshape(-1))
    if len(result) < target_length:
        result = np.pad(result, (0, target_length - len(result)))
    return np.asarray(result[:target_length], dtype=np.float32)


def apply_gain_envelope(waveform: np.ndarray, gain_db: float) -> np.ndarray:
    result = np.asarray(waveform, dtype=np.float64).reshape(-1).copy()
    if not len(result):
        return result.astype(np.float32)
    curve = np.interp(
        np.linspace(0, 1, len(result)),
        (0, 0.18, 0.72, 1),
        (-0.35, gain_db, gain_db, gain_db - 0.25),
    )
    return (result * np.power(10, curve / 20)).astype(np.float32)


def breath_wave(sample_rate: int, seconds: float, seed: int) -> np.ndarray:
    count = round(sample_rate * seconds)
    if count <= 0:
        return np.zeros(0, dtype=np.float32)
    generator = np.random.default_rng(seed)
    noise = generator.standard_normal(count)
    kernel = np.ones(19) / 19
    smooth = np.convolve(noise, kernel, mode="same")
    envelope = np.sin(np.linspace(0, np.pi, count)) ** 1.5
    return np.asarray(smooth * envelope * 0.0025, dtype=np.float32)


def apply_global_energy_shape(
    waveform: np.ndarray,
    energy_curve_db: list[float],
    fade_in: int,
    fade_out: int,
    target_peak: float,
) -> np.ndarray:
    result = np.asarray(waveform, dtype=np.float64).reshape(-1).copy()
    positions = np.linspace(0, 1, len(energy_curve_db))
    gains = np.interp(np.linspace(0, 1, len(result)), positions, energy_curve_db)
    result *= np.power(10, gains / 20)
    if fade_in:
        result[:fade_in] *= np.linspace(0, 1, min(fade_in, len(result)))
    if fade_out:
        actual = min(fade_out, len(result))
        result[-actual:] *= np.linspace(1, 0, actual)
    peak = float(np.max(np.abs(result))) if len(result) else 0
    if peak < 1e-8:
        raise PilotError("감정 후처리 결과가 무음입니다.")
    if peak > target_peak:
        result *= target_peak / peak
    return result.astype(np.float32)


def apply_dynamic_compression(waveform: np.ndarray, drive: float) -> np.ndarray:
    """국소 강세의 작은 신호를 살리되 피크와 파형 부호는 보존합니다."""
    result = np.asarray(waveform, dtype=np.float64).reshape(-1)
    if drive <= 1:
        return result.astype(np.float32)
    peak = float(np.max(np.abs(result))) if len(result) else 0
    if peak < 1e-8:
        return result.astype(np.float32)
    normalized = result / peak
    compressed = np.tanh(normalized * drive) / np.tanh(drive)
    return np.asarray(compressed * peak, dtype=np.float32)


def synthesize_emotion(
    tts: Any,
    style: Any,
    segments: list[str],
    profile: dict[str, Any],
    generator_settings: dict[str, Any],
    emotion: str,
) -> np.ndarray:
    chunks = [np.zeros(round(tts.sample_rate * profile["pre_silence_seconds"]), dtype=np.float32)]
    for index, text in enumerate(segments):
        np.random.seed(
            int.from_bytes(
                hashlib.sha256(
                    f"nseoa-pilot:{generator_settings['seed']}:{emotion}:{index}".encode()
                ).digest()[:4],
                "big",
            )
        )
        waveform, _ = tts.synthesize(
            text,
            voice_style=style,
            total_steps=generator_settings["steps"],
            speed=profile["local_speeds"][index],
            silence_duration=0,
            lang=generator_settings["language"],
        )
        phrase = pitch_shift(
            np.asarray(waveform).reshape(-1),
            tts.sample_rate,
            profile["pitch_semitones"][index],
        )
        chunks.append(apply_gain_envelope(phrase, profile["phrase_gain_db"][index]))
        if index < len(segments) - 1:
            chunks.append(
                breath_wave(
                    tts.sample_rate,
                    profile["breath_seconds"][index],
                    generator_settings["seed"] + index,
                )
            )
            chunks.append(
                np.zeros(round(tts.sample_rate * profile["pause_seconds"][index]), dtype=np.float32)
            )
    chunks.append(
        np.zeros(round(tts.sample_rate * profile["post_silence_seconds"]), dtype=np.float32)
    )
    return np.concatenate(chunks)


def write_wav(path: Path, waveform: np.ndarray, sample_rate: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pcm = (np.clip(np.asarray(waveform).reshape(-1), -1, 1) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as target:
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(sample_rate)
        target.writeframes(pcm.tobytes())


def load_audio(path: Path) -> tuple[np.ndarray, int]:
    with wave.open(str(path), "rb") as source:
        channels = source.getnchannels()
        width = source.getsampwidth()
        rate = source.getframerate()
        frames = source.readframes(source.getnframes())
    if channels != 1 or width != 2:
        raise PilotError("음향 분석은 mono 16-bit PCM이 필요합니다.")
    return np.frombuffer(frames, dtype="<i2").astype(np.float64) / 32768, rate


def estimate_f0(waveform: np.ndarray, sample_rate: int) -> np.ndarray:
    frame_size = round(sample_rate * 0.04)
    hop = round(sample_rate * 0.01)
    minimum_lag = max(1, sample_rate // 400)
    maximum_lag = sample_rate // 70
    values = []
    for start in range(0, max(0, len(waveform) - frame_size), hop):
        frame = waveform[start : start + frame_size]
        frame = frame - np.mean(frame)
        rms = float(np.sqrt(np.mean(frame * frame)))
        if rms < 0.008:
            continue
        correlation = np.correlate(frame, frame, mode="full")[frame_size - 1 :]
        if correlation[0] <= 0:
            continue
        search = correlation[minimum_lag : maximum_lag + 1]
        lag = int(np.argmax(search)) + minimum_lag
        if correlation[lag] / correlation[0] < 0.28:
            continue
        values.append(sample_rate / lag)
    return np.asarray(values, dtype=np.float64)


def acoustic_metrics(path: Path, text: str) -> dict[str, Any]:
    waveform, rate = load_audio(path)
    duration = len(waveform) / rate
    peak = float(np.max(np.abs(waveform)))
    rms = float(np.sqrt(np.mean(waveform * waveform)))
    frame_size = max(1, round(rate * 0.02))
    frames = [waveform[index : index + frame_size] for index in range(0, len(waveform), frame_size)]
    frame_rms = np.asarray([np.sqrt(np.mean(frame * frame)) for frame in frames if len(frame)])
    pause_threshold = max(0.002, rms * 0.22)
    pause_ratio = float(np.mean(frame_rms < pause_threshold)) if len(frame_rms) else 1.0
    f0 = estimate_f0(waveform, rate)
    if len(f0) < 5:
        raise PilotError(f"F0를 안정적으로 측정할 수 없습니다: {path}")
    terminal = f0[max(0, round(len(f0) * 0.7)) :]
    terminal_slope = float(np.polyfit(np.arange(len(terminal)) * 0.01, terminal, 1)[0])
    windowed = waveform * np.hanning(len(waveform))
    spectrum = np.abs(np.fft.rfft(windowed)) ** 2
    frequencies = np.fft.rfftfreq(len(waveform), 1 / rate)
    total = float(np.sum(spectrum)) or 1.0
    centroid = float(np.sum(frequencies * spectrum) / total)
    low = float(np.sum(spectrum[(frequencies >= 200) & (frequencies < 1200)])) + 1e-12
    high = float(np.sum(spectrum[(frequencies >= 2500) & (frequencies < 8000)])) + 1e-12
    quarters = np.array_split(frame_rms, 4)
    return {
        "duration_seconds": round(duration, 6),
        "speaking_rate_chars_per_second": round(
            len(text.replace(" ", "")) / max(0.01, duration * (1 - pause_ratio)), 6
        ),
        "peak": round(peak, 8),
        "rms": round(rms, 8),
        "rms_dbfs": round(20 * math.log10(max(rms, 1e-12)), 6),
        "energy_contour_rms": [round(float(np.mean(item)), 8) for item in quarters],
        "pause_ratio": round(pause_ratio, 6),
        "f0_median_hz": round(float(np.median(f0)), 6),
        "f0_p10_hz": round(float(np.percentile(f0, 10)), 6),
        "f0_p90_hz": round(float(np.percentile(f0, 90)), 6),
        "f0_range_hz": round(float(np.percentile(f0, 90) - np.percentile(f0, 10)), 6),
        "terminal_f0_slope_hz_per_second": round(terminal_slope, 6),
        "spectral_centroid_hz": round(centroid, 6),
        "spectral_tilt_high_low_db": round(10 * math.log10(high / low), 6),
    }


def target_checks(
    emotion: str, normal: dict[str, float], current: dict[str, float], target: dict[str, float]
) -> dict[str, Any]:
    f0_ratio = current["f0_median_hz"] / normal["f0_median_hz"]
    range_ratio = current["f0_range_hz"] / max(normal["f0_range_hz"], 1e-6)
    duration_ratio = current["duration_seconds"] / normal["duration_seconds"]
    rms_delta = current["rms_dbfs"] - normal["rms_dbfs"]
    pause_delta = current["pause_ratio"] - normal["pause_ratio"]
    centroid_ratio = current["spectral_centroid_hz"] / normal["spectral_centroid_hz"]
    actual = {
        "f0_median_ratio": f0_ratio,
        "f0_range_ratio": range_ratio,
        "duration_ratio": duration_ratio,
        "rms_delta_db": rms_delta,
        "pause_ratio_delta": pause_delta,
        "spectral_centroid_ratio": centroid_ratio,
    }
    checks = {}
    for key, threshold in target.items():
        metric = key.removesuffix("_min").removesuffix("_max")
        checks[key] = (
            actual[metric] >= threshold if key.endswith("_min") else actual[metric] <= threshold
        )
    return {"emotion": emotion, "passed": all(checks.values()), "actual": actual, "checks": checks}


def pairwise_features(
    left: dict[str, float], right: dict[str, float], minimums: dict[str, float]
) -> dict[str, Any]:
    changes = {
        "f0_median_relative": abs(left["f0_median_hz"] - right["f0_median_hz"])
        / max(left["f0_median_hz"], right["f0_median_hz"]),
        "f0_range_relative": abs(left["f0_range_hz"] - right["f0_range_hz"])
        / max(left["f0_range_hz"], right["f0_range_hz"], 1e-6),
        "duration_relative": abs(left["duration_seconds"] - right["duration_seconds"])
        / max(left["duration_seconds"], right["duration_seconds"]),
        "rms_db": abs(left["rms_dbfs"] - right["rms_dbfs"]),
        "pause_ratio": abs(left["pause_ratio"] - right["pause_ratio"]),
        "spectral_centroid_relative": abs(
            left["spectral_centroid_hz"] - right["spectral_centroid_hz"]
        )
        / max(left["spectral_centroid_hz"], right["spectral_centroid_hz"]),
        "terminal_slope_hz_per_second": abs(
            left["terminal_f0_slope_hz_per_second"] - right["terminal_f0_slope_hz_per_second"]
        ),
    }
    passed_features = {
        key: value >= minimums[key] for key, value in changes.items() if key in minimums
    }
    required = int(minimums["minimum_changed_features"])
    return {
        "passed": sum(passed_features.values()) >= required,
        "changed_features": sum(passed_features.values()),
        "required_changed_features": required,
        "actual": changes,
        "checks": passed_features,
    }


def relative_url(page: Path, audio: Path) -> str:
    relative = Path(os.path.relpath(audio, page.parent)).as_posix()
    return "/".join(quote(piece) for piece in relative.split("/"))


def write_html(path: Path, audio_paths: dict[str, Path], metrics: dict[str, Any]) -> None:
    labels = {"normal": "일반(승인 원본)", "happy": "기쁨", "sad": "슬픔", "angry": "화남"}
    cards = []
    for emotion in EMOTIONS:
        url = html.escape(relative_url(path, audio_paths[emotion]), quote=True)
        item = metrics[emotion]
        cards.append(
            f"<article><h2>{labels[emotion]}</h2>"
            f'<audio controls preload="none" src="{url}"></audio>'
            f"<dl><dt>F0 중앙값</dt><dd>{item['f0_median_hz']:.1f} Hz</dd>"
            f"<dt>길이</dt><dd>{item['duration_seconds']:.2f}초</dd>"
            f"<dt>RMS</dt><dd>{item['rms_dbfs']:.1f} dBFS</dd>"
            f"<dt>휴지율</dt><dd>{item['pause_ratio']:.1%}</dd></dl></article>"
        )
    path.write_text(
        """<!doctype html><html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>서아 감정 시범</title>
<style>:root{color-scheme:dark;font-family:system-ui;background:#0f172a;color:#f8fafc}
body{max-width:1200px;margin:auto;padding:28px}.grid{display:grid;
grid-template-columns:repeat(4,1fr);gap:14px}
article{background:#1e293b;border:1px solid #475569;border-radius:16px;padding:16px}
audio{width:100%}
dl{display:grid;grid-template-columns:1fr 1fr;gap:6px}dt{color:#94a3b8}dd{margin:0;text-align:right}
@media(max-width:850px){.grid{grid-template-columns:1fr 1fr}}</style></head><body>
<h1>서아 · 동일 문장 감정 4종</h1>
<p>normal은 승인 원본을 그대로 참조하며 수정하거나 복사하지 않았습니다.</p>
<div class="grid">"""
        + "".join(cards)
        + """</div><script>
document.querySelectorAll('audio').forEach(a=>a.addEventListener('play',()=>
document.querySelectorAll('audio').forEach(b=>{if(a!==b)b.pause()})));</script></body></html>""",
        encoding="utf-8",
    )


def generate(config_path: Path, output_root: Path, run_id: str) -> Path:
    config_path = config_path.resolve()
    config = load_config(config_path)
    run_dir = prepare_run_directory(output_root, run_id)
    provenance = config["provenance"]
    normal_path = resolve_project_path(provenance["approved_normal_wav"])
    old_emotion_root = normal_path.parent.parent
    protected_paths = {
        normal_path,
        resolve_project_path(provenance["source_wav"]),
        resolve_project_path(provenance["source_manifest"]),
    }
    before_hashes = {str(path): sha256_file(path) for path in protected_paths}

    pilot = load_script(
        PROJECT_ROOT / "scripts" / "generate-original-voice-pilot-candidates.py",
        "nseoa_emotion_pilot_base",
    )
    compare = load_script(
        PROJECT_ROOT / "scripts" / "compare-original-voice-engines.py",
        "nseoa_emotion_pilot_wav",
    )
    from supertonic import TTS, Style
    from supertonic import __version__ as sdk_version
    from supertonic.config import get_model_revision

    generator_settings = config["generator"]
    if get_model_revision(generator_settings["model"]) != generator_settings["model_revision"]:
        raise PilotError("Supertonic model revision이 다릅니다.")
    tts = TTS(model=generator_settings["model"])
    preset_styles = {name: tts.get_voice_style(name) for name in sorted(pilot.PRESETS)}
    audio_paths = {"normal": normal_path}
    artifacts = []
    for emotion in GENERATED_EMOTIONS:
        profile = config["emotions"][emotion]
        style = pilot.blend_style(
            preset_styles, profile["ttl_weights"], profile["dp_weights"], Style
        )
        waveform = synthesize_emotion(
            tts,
            style,
            config["text_segments"],
            profile,
            generator_settings,
            emotion,
        )
        waveform = pilot.apply_character_processing(
            waveform, tts.sample_rate, profile["processing"]
        )
        waveform = apply_dynamic_compression(waveform, profile.get("compression_drive", 1.0))
        waveform = apply_global_energy_shape(
            waveform,
            profile["energy_curve_db"],
            round(tts.sample_rate * profile["fade_in_seconds"]),
            round(tts.sample_rate * profile["fade_out_seconds"]),
            profile["target_peak"],
        )
        destination = run_dir / emotion / "reference.wav"
        write_wav(destination, waveform, tts.sample_rate)
        audio_paths[emotion] = destination
        artifacts.append(
            {
                "emotion": emotion,
                "path": str(destination),
                "sha256": sha256_file(destination),
                "recipe": profile,
                "wav": compare.inspect_wav(destination),
            }
        )

    text = " ".join(config["text_segments"])
    acoustics = {emotion: acoustic_metrics(path, text) for emotion, path in audio_paths.items()}
    from services.ai.app.tts.speaker_identity import SpeakerIdentityVerifier

    verifier = SpeakerIdentityVerifier(PROJECT_ROOT / "vendor" / "GPT-SoVITS", device="cpu")
    embeddings = {emotion: verifier.embedding(path) for emotion, path in audio_paths.items()}
    identity_rows = []
    thresholds = config["identity_thresholds"]
    for emotion in GENERATED_EMOTIONS:
        old_path = old_emotion_root / emotion / "reference.wav"
        old_embedding = verifier.embedding(old_path)
        normal_score = float(verifier.similarity(embeddings[emotion], embeddings["normal"]))
        old_score = float(verifier.similarity(embeddings[emotion], old_embedding))
        score = normal_score
        identity_rows.append(
            {
                "emotion": emotion,
                "approved_normal_similarity": round(normal_score, 6),
                "previous_same_emotion_similarity": round(old_score, 6),
                "gate_score": round(score, 6),
                "gate_reference": "approved_normal",
                "status": classify_identity(score, thresholds),
            }
        )
    targets = [
        target_checks(emotion, acoustics["normal"], acoustics[emotion], target)
        for emotion, target in config["acoustic_targets"].items()
    ]
    pairwise = []
    for left, right in combinations(EMOTIONS, 2):
        result = pairwise_features(acoustics[left], acoustics[right], config["pairwise_minimums"])
        pairwise.append({"left": left, "right": right, **result})
    after_hashes = {str(path): sha256_file(path) for path in protected_paths}
    if before_hashes != after_hashes:
        raise PilotError("보호된 승인 원본 또는 provenance 파일이 변경되었습니다.")
    passed = (
        all(item["wav"]["passed"] for item in artifacts)
        and all(row["status"] != "failed" for row in identity_rows)
        and all(row["passed"] for row in targets)
        and all(row["passed"] for row in pairwise)
    )
    manifest = {
        "schema_version": 1,
        "run_id": run_id,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "passed": passed,
        "registry_connected": False,
        "normal_reused_read_only": True,
        "generator": {
            **generator_settings,
            "sdk_version": sdk_version,
            "sequential": True,
        },
        "provenance": {
            **provenance,
            "config_path": str(config_path),
            "config_sha256": sha256_file(config_path),
            "protected_hashes_before": before_hashes,
            "protected_hashes_after": after_hashes,
        },
        "text": text,
        "audio": {emotion: str(path) for emotion, path in audio_paths.items()},
        "artifacts": artifacts,
        "identity": identity_rows,
        "acoustic_metrics": acoustics,
        "acoustic_targets": targets,
        "pairwise_differences": pairwise,
        "notes": [
            "normal은 승인 WAV를 직접 참조하며 새 run에 복사하지 않았습니다.",
            "세 감정은 local speed, phrase-level F0 shift, energy envelope, "
            "pause/breath, formant/resonance/EQ와 시작·끝 fade를 함께 적용했습니다.",
            "F0는 설치된 별도 감정 분류 모델 없이 autocorrelation으로 측정했습니다.",
        ],
    }
    manifest_path = run_dir / "manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    write_html(run_dir / "listen.html", audio_paths, acoustics)
    lines = [
        "# 서아 감정 시범 검증",
        "",
        f"- 전체 통과: **{'예' if passed else '아니오'}**",
        f"- identity: `{json.dumps(identity_rows, ensure_ascii=False)}`",
        f"- acoustic targets: `{json.dumps(targets, ensure_ascii=False)}`",
        f"- pairwise: `{json.dumps(pairwise, ensure_ascii=False)}`",
    ]
    (run_dir / "comparison.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return manifest_path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="승인 normal을 보존한 서아 감정 시범을 생성합니다."
    )
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--output-root", type=Path, default=DEFAULT_OUTPUT_ROOT)
    parser.add_argument(
        "--run-id", default=datetime.now(timezone.utc).strftime("nseoa-emotion-%Y%m%d-%H%M%S")
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        manifest_path = generate(args.config, args.output_root, args.run_id)
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (FileExistsError, PilotError, OSError, RuntimeError, ValueError) as exc:
        print(f"서아 감정 시범 실패: {exc}", file=sys.stderr)
        return 2
    print(f"서아 감정 시범 완료: {manifest_path}")
    return 0 if manifest["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
