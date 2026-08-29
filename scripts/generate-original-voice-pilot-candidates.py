from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import re
import sys
import wave
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
DEFAULT_CONFIG = PROJECT_ROOT / "services" / "ai" / "config" / "original-voices-pilot-v1.json"
DEFAULT_OUTPUT_ROOT = PROJECT_ROOT / "storage" / "original-voices" / "pilot-candidates"
PROMPTS_ROOT = (PROJECT_ROOT / "services" / "ai" / "prompts").resolve()
PINNED_REVISION = "724fb5abbf5502583fb520898d45929e62f02c0b"
APPROVED_VOICES = ("nseoa", "njihoon", "ntori")
ORIGINAL_VOICE_IDS = (
    "nari",
    "nseoa",
    "nyuna",
    "njia",
    "nminjun",
    "njihoon",
    "ndoyoon",
    "nharam",
    "nbomi",
    "ntori",
)
PRESETS = {f"F{index}" for index in range(1, 6)} | {f"M{index}" for index in range(1, 6)}
RUN_ID_PATTERN = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$")
EDGE_SILENCE_THRESHOLD = 64 / 32768
EDGE_PADDING_SECONDS = 0.08
STANDARD_WEIGHT_MIN = 0.05
STANDARD_WEIGHT_MAX = 0.8
EXTRAPOLATED_WEIGHT_MIN = -0.35
EXTRAPOLATED_WEIGHT_MAX = 1.35
WEIGHT_SUM_TARGET = 1.0


class PilotConfigError(ValueError):
    pass


def style_weight_policy(generator: dict[str, Any]) -> dict[str, Any]:
    enabled = generator.get("allow_style_extrapolation", False)
    if not isinstance(enabled, bool):
        raise PilotConfigError("generator.allow_style_extrapolation은 boolean이어야 합니다.")
    minimum = EXTRAPOLATED_WEIGHT_MIN if enabled else STANDARD_WEIGHT_MIN
    maximum = EXTRAPOLATED_WEIGHT_MAX if enabled else STANDARD_WEIGHT_MAX
    return {
        "enabled": enabled,
        "minimum_weight": minimum,
        "maximum_weight": maximum,
        "maximum_absolute_weight": max(abs(minimum), abs(maximum)),
        "sum_target": WEIGHT_SUM_TARGET,
        "minimum_presets": 2,
        "maximum_presets": 4,
    }


def _validate_weights(weights: Any, location: str, policy: dict[str, Any]) -> None:
    if not isinstance(weights, dict) or not 2 <= len(weights) <= 4:
        raise PilotConfigError(f"{location}은 2~4개 preset을 혼합해야 합니다.")
    if not set(weights).issubset(PRESETS):
        raise PilotConfigError(f"{location}에 알 수 없는 preset이 있습니다.")
    minimum = policy["minimum_weight"]
    maximum = policy["maximum_weight"]
    maximum_absolute = policy["maximum_absolute_weight"]
    if not all(
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
        and minimum <= value <= maximum
        and abs(value) <= maximum_absolute
        for value in weights.values()
    ):
        raise PilotConfigError(f"{location}의 가중치는 {minimum}~{maximum}이어야 합니다.")
    if abs(sum(weights.values()) - WEIGHT_SUM_TARGET) > 1e-6:
        raise PilotConfigError(f"{location}의 가중치 합은 1이어야 합니다.")


def load_config(path: Path) -> dict[str, Any]:
    try:
        config = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise PilotConfigError(f"시범 후보 설정을 읽을 수 없습니다: {path}") from exc
    generator = config.get("generator")
    if not isinstance(generator, dict):
        raise PilotConfigError("generator 설정이 필요합니다.")
    if generator.get("model") != "supertonic-3":
        raise PilotConfigError("시범 후보 모델은 supertonic-3여야 합니다.")
    if generator.get("model_revision") != PINNED_REVISION:
        raise PilotConfigError("검증된 Supertonic 3 revision을 사용해야 합니다.")
    weight_policy = style_weight_policy(generator)
    seed = generator.get("seed")
    if not isinstance(seed, int) or isinstance(seed, bool) or not 0 <= seed <= 0xFFFFFFFF:
        raise PilotConfigError("generator seed는 0~4294967295 범위의 정수여야 합니다.")
    segments = generator.get("audition_segments")
    if not isinstance(segments, list) or len(segments) < 2 or not all(segments):
        raise PilotConfigError("리듬 검사용 대사가 두 구간 이상 필요합니다.")
    similarity = config.get("similarity")
    similarity_keys = (
        "baseline_speaker_threshold",
        "baseline_acoustic_threshold",
        "candidate_speaker_threshold",
        "candidate_acoustic_threshold",
    )
    if not isinstance(similarity, dict) or not all(
        isinstance(similarity.get(key), (int, float)) and 0 < similarity[key] <= 1
        for key in similarity_keys
    ):
        raise PilotConfigError("화자·음향 유사도 임계값은 0 초과 1 이하여야 합니다.")
    if similarity.get("minimum_accepted_per_voice") not in (4, 5, 6):
        raise PilotConfigError("캐릭터별 최소 채택 후보 수는 4~6이어야 합니다.")
    voices = config.get("voices")
    voice_ids = [item.get("id") for item in voices] if isinstance(voices, list) else []
    if not voice_ids or len(voice_ids) != len(set(voice_ids)):
        raise PilotConfigError("고유한 원본 보이스 ID가 하나 이상 필요합니다.")
    if not set(voice_ids).issubset(ORIGINAL_VOICE_IDS):
        raise PilotConfigError("명세에 없는 원본 보이스 ID가 포함되어 있습니다.")
    for voice in voices:
        candidates = voice.get("candidates")
        if not isinstance(candidates, list) or not 4 <= len(candidates) <= 6:
            raise PilotConfigError(f"{voice['id']} 후보는 4~6개여야 합니다.")
        candidate_ids = [item.get("id") for item in candidates]
        if len(candidate_ids) != len(set(candidate_ids)):
            raise PilotConfigError(f"{voice['id']} 후보 ID가 중복됩니다.")
        for candidate in candidates:
            location = f"{voice['id']}/{candidate.get('id', '?')}"
            _validate_weights(
                candidate.get("ttl_weights"), f"{location}/ttl_weights", weight_policy
            )
            _validate_weights(
                candidate.get("dp_weights"), f"{location}/dp_weights", weight_policy
            )
            rhythm = candidate.get("rhythm")
            processing = candidate.get("processing")
            if not isinstance(rhythm, dict) or not 0.7 <= rhythm.get("speed", 0) <= 1.3:
                raise PilotConfigError(f"{location}의 rhythm 설정이 안전 범위를 벗어났습니다.")
            if not 0.05 <= rhythm.get("pause_seconds", 0) <= 0.35:
                raise PilotConfigError(f"{location}의 pause가 안전 범위를 벗어났습니다.")
            if not 0.7 <= rhythm.get("cadence", 0) <= 1.3:
                raise PilotConfigError(f"{location}의 cadence가 안전 범위를 벗어났습니다.")
            if not isinstance(processing, dict):
                raise PilotConfigError(f"{location}의 processing 설정이 필요합니다.")
            if not 0.9 <= processing.get("formant_ratio", 0) <= 1.1:
                raise PilotConfigError(f"{location}의 formant 변형이 안전 범위를 벗어났습니다.")
            for key in ("resonance_db", "low_db", "presence_db", "high_db"):
                if not -3.0 <= processing.get(key, 99) <= 3.0:
                    raise PilotConfigError(f"{location}/{key}가 안전 범위를 벗어났습니다.")
    return config


def prepare_run_directory(output_root: Path, run_id: str) -> Path:
    if not RUN_ID_PATTERN.fullmatch(run_id):
        raise ValueError("run-id는 안전한 파일명이어야 합니다.")
    root = output_root.resolve()
    if root == PROMPTS_ROOT or PROMPTS_ROOT in root.parents:
        raise ValueError("시범 후보 출력은 services/ai/prompts 안에 둘 수 없습니다.")
    run_dir = (root / run_id).resolve()
    if run_dir.parent != root:
        raise ValueError("run-id가 출력 루트를 벗어났습니다.")
    if run_dir.exists() and any(run_dir.iterdir()):
        raise FileExistsError(f"기존 시범 run을 덮어쓸 수 없습니다: {run_dir}")
    run_dir.mkdir(parents=True, exist_ok=True)
    return run_dir


def load_external_accepted_references(run_directory: Path) -> list[dict[str, Any]]:
    run_directory = run_directory.resolve()
    allowed_root = DEFAULT_OUTPUT_ROOT.resolve()
    if run_directory != allowed_root and allowed_root not in run_directory.parents:
        raise ValueError("외부 승인 reference는 pilot-candidates 저장소 안에 있어야 합니다.")
    manifest_path = run_directory / "manifest.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"외부 승인 run의 manifest를 읽을 수 없습니다: {manifest_path}") from exc
    if manifest.get("passed") is not True:
        raise ValueError("품질 게이트를 통과한 외부 승인 run만 참조할 수 있습니다.")
    input_policy = manifest.get("input_policy")
    external_voice_used = (
        input_policy.get("external_voice_audio_used") if isinstance(input_policy, dict) else None
    )
    if isinstance(input_policy, dict) and external_voice_used is None:
        legacy_audio_flags = [
            value for key, value in input_policy.items() if key.endswith("_audio_used")
        ]
        external_voice_used = legacy_audio_flags[0] if len(legacy_audio_flags) == 1 else None
    if (
        not isinstance(input_policy, dict)
        or external_voice_used is not False
        or input_policy.get("personal_voice_used") is not False
    ):
        raise ValueError("외부 데이터·개인 음성을 쓰지 않은 승인 run만 참조할 수 있습니다.")
    artifacts = manifest.get("artifacts")
    if not isinstance(artifacts, list) or not artifacts:
        raise ValueError("외부 승인 run에 채택 artifact가 없습니다.")
    references: list[dict[str, Any]] = []
    for artifact in artifacts:
        relative_path = artifact.get("relative_path")
        if not isinstance(relative_path, str):
            raise ValueError("외부 승인 artifact 경로가 올바르지 않습니다.")
        wav_path = (run_directory / relative_path).resolve()
        if run_directory not in wav_path.parents or not wav_path.is_file():
            raise ValueError(f"외부 승인 WAV가 run 경계를 벗어나거나 없습니다: {relative_path}")
        expected_sha256 = artifact.get("sha256")
        if expected_sha256 and sha256_file(wav_path) != expected_sha256:
            raise ValueError(f"외부 승인 WAV checksum이 manifest와 다릅니다: {relative_path}")
        references.append(
            {
                "key": f"external:{artifact.get('voice_id')}/{artifact.get('candidate_id')}",
                "path": wav_path,
                "artifact": artifact,
            }
        )
    return references


def blend_style(
    styles: dict[str, Any],
    ttl_weights: dict[str, float],
    dp_weights: dict[str, float],
    style_factory: Callable[[np.ndarray, np.ndarray], Any],
) -> Any:
    ttl = sum(np.asarray(styles[name].ttl) * weight for name, weight in ttl_weights.items())
    dp = sum(np.asarray(styles[name].dp) * weight for name, weight in dp_weights.items())
    return style_factory(ttl.astype(np.float32), dp.astype(np.float32))


def style_fingerprint(style: Any) -> np.ndarray:
    ttl = np.asarray(style.ttl, dtype=np.float64).reshape(-1)
    dp = np.asarray(style.dp, dtype=np.float64).reshape(-1)
    fingerprint = np.concatenate(
        (ttl / (np.linalg.norm(ttl) or 1.0), dp / (np.linalg.norm(dp) or 1.0))
    )
    return fingerprint / (np.linalg.norm(fingerprint) or 1.0)


def cosine_similarity(left: np.ndarray, right: np.ndarray) -> float:
    denominator = float(np.linalg.norm(left) * np.linalg.norm(right))
    return float(np.dot(left, right) / denominator) if denominator else 0.0


def warp_spectral_envelope(
    spectrum: np.ndarray, frequencies: np.ndarray, ratio: float
) -> np.ndarray:
    """고조파 위치와 위상을 보존하면서 cepstral spectral envelope만 이동합니다."""
    magnitude = np.maximum(np.abs(spectrum), 1e-9)
    log_magnitude = np.log(magnitude)
    cepstrum = np.fft.irfft(log_magnitude)
    lifter_size = min(80, max(12, len(cepstrum) // 200))
    liftered = np.zeros_like(cepstrum)
    liftered[:lifter_size] = cepstrum[:lifter_size]
    if lifter_size > 1:
        liftered[-(lifter_size - 1) :] = cepstrum[-(lifter_size - 1) :]
    envelope = np.fft.rfft(liftered, n=(len(spectrum) - 1) * 2).real
    source_frequencies = np.clip(frequencies / ratio, frequencies[0], frequencies[-1])
    warped_envelope = np.interp(source_frequencies, frequencies, envelope)
    fine_structure = log_magnitude - envelope
    warped_magnitude = np.exp(fine_structure + warped_envelope)
    return warped_magnitude * np.exp(1j * np.angle(spectrum))


def apply_character_processing(
    waveform: np.ndarray, sample_rate: int, settings: dict[str, float]
) -> np.ndarray:
    """피치는 유지하고 공명 중심과 저·중·고역 균형을 제한 범위에서 조정합니다."""
    mono = np.asarray(waveform, dtype=np.float64).reshape(-1)
    if not len(mono):
        raise ValueError("후처리할 음성이 비어 있습니다.")
    spectrum = np.fft.rfft(mono)
    frequencies = np.fft.rfftfreq(len(mono), 1 / sample_rate)
    spectrum = warp_spectral_envelope(spectrum, frequencies, settings["formant_ratio"])
    nyquist = sample_rate / 2
    anchors = np.array([0.0, 180.0, 2500.0, min(8000.0, nyquist), nyquist])
    gains = np.array(
        [
            settings["low_db"],
            settings["low_db"],
            settings["presence_db"],
            settings["high_db"],
            settings["high_db"],
        ]
    )
    gain_db = np.interp(frequencies, anchors, gains)
    for center in (500.0, 1500.0, 2500.0):
        shifted = center * settings["formant_ratio"]
        width = max(90.0, shifted * 0.16)
        gain_db += settings["resonance_db"] * np.exp(-0.5 * ((frequencies - shifted) / width) ** 2)
    processed = np.fft.irfft(spectrum * np.power(10.0, gain_db / 20.0), n=len(mono))
    active = np.flatnonzero(np.abs(processed) >= EDGE_SILENCE_THRESHOLD)
    if len(active):
        padding = round(sample_rate * EDGE_PADDING_SECONDS)
        start = max(0, int(active[0]) - padding)
        end = min(len(processed), int(active[-1]) + padding + 1)
        processed = processed[start:end]
    peak = float(np.max(np.abs(processed)))
    if peak < 1e-8:
        raise ValueError("후처리 결과가 무음입니다.")
    return np.asarray(processed * (0.8 / peak), dtype=np.float32)


def acoustic_fingerprint(waveform: np.ndarray, sample_rate: int) -> np.ndarray:
    mono = np.asarray(waveform, dtype=np.float64).reshape(-1)
    if len(mono) < 64:
        raise ValueError("음향 특징을 계산하기에 WAV가 너무 짧습니다.")
    mono = mono / (np.max(np.abs(mono)) or 1.0)
    windowed = mono * np.hanning(len(mono))
    spectrum = np.abs(np.fft.rfft(windowed)) + 1e-9
    frequencies = np.fft.rfftfreq(len(mono), 1 / sample_rate)
    edges = np.geomspace(80.0, min(8000.0, sample_rate / 2), 13)
    bands = []
    for low, high in zip(edges[:-1], edges[1:], strict=True):
        selected = spectrum[(frequencies >= low) & (frequencies < high)]
        bands.append(np.log(float(np.mean(selected)) + 1e-9))
    bands_array = np.asarray(bands)
    bands_array -= np.mean(bands_array)
    chunks = np.array_split(np.abs(mono), 8)
    envelope = np.asarray([float(np.sqrt(np.mean(chunk * chunk))) for chunk in chunks])
    envelope /= np.sum(envelope) or 1.0
    zero_crossing = np.mean(np.signbit(mono[1:]) != np.signbit(mono[:-1]))
    fingerprint = np.concatenate((bands_array, envelope, [zero_crossing * 10]))
    return fingerprint / (np.linalg.norm(fingerprint) or 1.0)


def synthesize_with_rhythm(
    tts: Any,
    style: Any,
    segments: list[str],
    rhythm: dict[str, float],
    steps: int,
    language: str,
    seed: int,
    namespace: str,
) -> np.ndarray:
    chunks: list[np.ndarray] = []
    for index, text in enumerate(segments):
        np.random.seed(stable_numpy_seed(seed, namespace, f"segment:{index}"))
        waveform, _ = tts.synthesize(
            text,
            voice_style=style,
            total_steps=steps,
            speed=rhythm["speed"],
            silence_duration=0.0,
            lang=language,
        )
        chunks.append(np.asarray(waveform, dtype=np.float32).reshape(-1))
        if index < len(segments) - 1:
            cadence = rhythm["cadence"] if index % 2 else 1.0
            chunks.append(np.zeros(round(tts.sample_rate * rhythm["pause_seconds"] * cadence)))
    return np.concatenate(chunks)


def stable_numpy_seed(seed: int, *namespace: str) -> int:
    payload = json.dumps([seed, *namespace], ensure_ascii=False, separators=(",", ":"))
    return int.from_bytes(hashlib.sha256(payload.encode("utf-8")).digest()[:4], "big")


def closest_similarity(target: np.ndarray, references: dict[str, np.ndarray]) -> tuple[str, float]:
    scored = [
        (name, cosine_similarity(target, fingerprint)) for name, fingerprint in references.items()
    ]
    return max(scored, key=lambda item: item[1]) if scored else ("", 0.0)


def closest_speaker_similarity(
    verifier: Any, target: Any, references: dict[str, Any]
) -> tuple[str, float]:
    scored = [
        (name, verifier.similarity(target, embedding)) for name, embedding in references.items()
    ]
    return max(scored, key=lambda item: item[1]) if scored else ("", 0.0)


def rejection_reason(metrics: dict[str, float], thresholds: dict[str, float]) -> str | None:
    if metrics["baseline_speaker_similarity"] >= thresholds["baseline_speaker_threshold"]:
        return "기존 preset과 ERes2NetV2 화자 음색이 지나치게 유사함"
    if (
        metrics["candidate_speaker_similarity"] >= thresholds["candidate_speaker_threshold"]
        and metrics["candidate_acoustic_similarity"] >= thresholds["candidate_acoustic_threshold"]
    ):
        return "이미 채택된 후보와 ERes2NetV2 화자·음향이 모두 지나치게 유사함"
    return None


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_wav(path: Path, waveform: np.ndarray, sample_rate: int) -> None:
    import soundfile as sf

    path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(path), waveform, sample_rate, subtype="PCM_16")


def _read_wav(path: Path) -> tuple[np.ndarray, int]:
    import soundfile as sf

    waveform, sample_rate = sf.read(str(path), dtype="float32", always_2d=True)
    return np.mean(waveform, axis=1), int(sample_rate)


def _wav_metadata(path: Path) -> dict[str, int | float]:
    with wave.open(str(path), "rb") as source:
        frames = source.getnframes()
        rate = source.getframerate()
        return {
            "channels": source.getnchannels(),
            "sample_width_bytes": source.getsampwidth(),
            "sample_rate_hz": rate,
            "frame_count": frames,
            "duration_seconds": round(frames / rate, 6),
        }


def write_comparison(run_dir: Path, rows: list[dict[str, Any]]) -> None:
    columns = [
        "voice_id",
        "candidate_id",
        "status",
        "reason",
        "closest_baseline",
        "baseline_style_similarity",
        "baseline_speaker_similarity",
        "baseline_acoustic_similarity",
        "closest_candidate",
        "candidate_style_similarity",
        "candidate_speaker_similarity",
        "candidate_acoustic_similarity",
        "wav",
    ]
    with (run_dir / "comparison.csv").open("w", encoding="utf-8-sig", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    lines = [
        "# 승인 보이스 시범 후보 비교",
        "",
        "실제 ERes2NetV2 화자 임베딩과 생성 음향 특징을 함께 비교합니다. "
        "TTL/DP style cosine은 진단값이며 중복 판정의 화자 점수로 사용하지 않습니다.",
        "",
        "| 보이스 | 후보 | 상태 | 기존 preset 유사도 | 후보 유사도 | WAV |",
        "|---|---|---|---|---|---|",
    ]
    for row in rows:
        wav_link = f"[재생]({row['wav']})" if row["wav"] else "자동 제외"
        lines.append(
            f"| {row['voice_id']} | {row['candidate_id']} | {row['status']} | "
            f"{row['closest_baseline']} {row['baseline_speaker_similarity']:.5f}/"
            f"{row['baseline_acoustic_similarity']:.5f} | {row['closest_candidate']} "
            f"{row['candidate_speaker_similarity']:.5f}/"
            f"{row['candidate_acoustic_similarity']:.5f} | "
            f"{wav_link} |"
        )
        if row["reason"]:
            lines.append(f"|  |  | 사유 | {row['reason']} |  |  |")
    (run_dir / "review.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def generate(
    config_path: Path,
    output_root: Path,
    run_id: str,
    external_accepted_run: Path | None = None,
) -> Path:
    config_path = config_path.resolve()
    config = load_config(config_path)
    run_dir = prepare_run_directory(output_root, run_id)
    generator = config["generator"]

    from supertonic import TTS, Style
    from supertonic import __version__ as sdk_version
    from supertonic.config import get_model_revision

    from services.ai.app.tts.speaker_identity import SpeakerIdentityVerifier

    if get_model_revision(generator["model"]) != generator["model_revision"]:
        raise RuntimeError("Supertonic 모델 revision 환경 override를 제거해 주세요.")
    tts = TTS(model=generator["model"])
    styles = {preset: tts.get_voice_style(preset) for preset in sorted(PRESETS)}
    baseline_style = {name: style_fingerprint(style) for name, style in styles.items()}
    baseline_acoustic: dict[str, np.ndarray] = {}
    baseline_speaker: dict[str, Any] = {}
    baseline_rhythm = {"speed": 1.0, "pause_seconds": 0.18, "cadence": 1.0}
    for preset, style in styles.items():
        waveform = synthesize_with_rhythm(
            tts,
            style,
            generator["audition_segments"],
            baseline_rhythm,
            generator["steps"],
            generator["language"],
            generator["seed"],
            f"baseline:{preset}",
        )
        waveform = waveform * (0.8 / (np.max(np.abs(waveform)) or 1.0))
        baseline_acoustic[preset] = acoustic_fingerprint(waveform, tts.sample_rate)
        baseline_path = run_dir / "baselines" / f"{preset}.wav"
        _write_wav(baseline_path, waveform, tts.sample_rate)

    verifier = SpeakerIdentityVerifier(PROJECT_ROOT / "vendor" / "GPT-SoVITS", device="cpu")
    for preset in styles:
        baseline_speaker[preset] = verifier.embedding(run_dir / "baselines" / f"{preset}.wav")

    rows: list[dict[str, Any]] = []
    artifacts: list[dict[str, Any]] = []
    accepted_counts: dict[str, int] = {}
    accepted_style: dict[str, np.ndarray] = {}
    accepted_acoustic: dict[str, np.ndarray] = {}
    accepted_speaker: dict[str, Any] = {}
    configured_external = generator.get("external_accepted_run")
    external_run = external_accepted_run or (
        (PROJECT_ROOT / configured_external) if configured_external else None
    )
    external_references = (
        load_external_accepted_references(external_run) if external_run is not None else []
    )
    for reference in external_references:
        waveform, sample_rate = _read_wav(reference["path"])
        accepted_acoustic[reference["key"]] = acoustic_fingerprint(waveform, sample_rate)
        accepted_speaker[reference["key"]] = verifier.embedding(reference["path"])
        artifact = reference["artifact"]
        if isinstance(artifact.get("ttl_weights"), dict) and isinstance(
            artifact.get("dp_weights"), dict
        ):
            external_style = blend_style(
                styles, artifact["ttl_weights"], artifact["dp_weights"], Style
            )
            accepted_style[reference["key"]] = style_fingerprint(external_style)
    for voice in config["voices"]:
        voice_accepted = 0
        for candidate in voice["candidates"]:
            style = blend_style(styles, candidate["ttl_weights"], candidate["dp_weights"], Style)
            waveform = synthesize_with_rhythm(
                tts,
                style,
                generator["audition_segments"],
                candidate["rhythm"],
                generator["steps"],
                generator["language"],
                generator["seed"],
                f"candidate:{voice['id']}:{candidate['id']}",
            )
            waveform = apply_character_processing(
                waveform, tts.sample_rate, candidate["processing"]
            )
            style_print = style_fingerprint(style)
            acoustic_print = acoustic_fingerprint(waveform, tts.sample_rate)
            work_path = run_dir / ".work" / voice["id"] / f"{candidate['id']}.wav"
            _write_wav(work_path, waveform, tts.sample_rate)
            speaker_print = verifier.embedding(work_path)
            closest_base_style, base_style_score = closest_similarity(style_print, baseline_style)
            closest_base_audio, base_audio_score = closest_similarity(
                acoustic_print, baseline_acoustic
            )
            closest_candidate_style, candidate_style_score = closest_similarity(
                style_print, accepted_style
            )
            closest_candidate_audio, candidate_audio_score = closest_similarity(
                acoustic_print, accepted_acoustic
            )
            closest_base_speaker, base_speaker_score = closest_speaker_similarity(
                verifier, speaker_print, baseline_speaker
            )
            closest_candidate_speaker, candidate_speaker_score = closest_speaker_similarity(
                verifier, speaker_print, accepted_speaker
            )
            metrics = {
                "baseline_style_similarity": base_style_score,
                "baseline_speaker_similarity": base_speaker_score,
                "baseline_acoustic_similarity": base_audio_score,
                "candidate_style_similarity": candidate_style_score,
                "candidate_speaker_similarity": candidate_speaker_score,
                "candidate_acoustic_similarity": candidate_audio_score,
            }
            reason = rejection_reason(metrics, config["similarity"])
            relative_path = ""
            status = "제외" if reason else "채택"
            if reason is None:
                key = f"{voice['id']}/{candidate['id']}"
                destination = run_dir / voice["id"] / candidate["id"] / "audition.wav"
                destination.parent.mkdir(parents=True, exist_ok=True)
                work_path.replace(destination)
                relative_path = destination.relative_to(run_dir).as_posix()
                accepted_style[key] = style_print
                accepted_acoustic[key] = acoustic_print
                accepted_speaker[key] = speaker_print
                voice_accepted += 1
                artifacts.append(
                    {
                        "voice_id": voice["id"],
                        "candidate_id": candidate["id"],
                        "relative_path": relative_path,
                        "sha256": sha256_file(destination),
                        "wav": _wav_metadata(destination),
                        "ttl_weights": candidate["ttl_weights"],
                        "dp_weights": candidate["dp_weights"],
                        "rhythm": candidate["rhythm"],
                        "processing": candidate["processing"],
                        "similarity": metrics,
                        "speaker_similarity": {
                            "model": "ERes2NetV2",
                            "baseline": base_speaker_score,
                            "accepted_candidates": candidate_speaker_score,
                        },
                    }
                )
            else:
                work_path.unlink()
            rows.append(
                {
                    "voice_id": voice["id"],
                    "candidate_id": candidate["id"],
                    "status": status,
                    "reason": reason or "",
                    "closest_baseline": (
                        f"speaker:{closest_base_speaker};acoustic:{closest_base_audio};"
                        f"style:{closest_base_style}"
                    ),
                    **metrics,
                    "closest_candidate": (
                        f"speaker:{closest_candidate_speaker};"
                        f"acoustic:{closest_candidate_audio};style:{closest_candidate_style}"
                    ),
                    "wav": relative_path,
                }
            )
        accepted_counts[voice["id"]] = voice_accepted
    write_comparison(run_dir, rows)
    minimum = config["similarity"]["minimum_accepted_per_voice"]
    passed = all(count >= minimum for count in accepted_counts.values())
    manifest = {
        "schema_version": 1,
        "run_id": run_id,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "passed": passed,
        "accepted_counts": accepted_counts,
        "input_policy": {
            "external_voice_audio_used": False,
            "personal_voice_used": False,
        },
        "sdk": {"name": generator["sdk"], "version": sdk_version},
        "model": {
            "name": generator["model"],
            "repo": generator["model_repo"],
            "revision": generator["model_revision"],
        },
        "randomness": {
            "algorithm": "numpy-global/sha256-namespace-v1",
            "base_seed": generator["seed"],
            "scope": "baseline-or-candidate/segment",
        },
        "style_extrapolation": style_weight_policy(generator),
        "speaker_verifier": {
            "model": "ERes2NetV2",
            "device": "cpu",
            "loaded_once": True,
        },
        "external_accepted_references": {
            "run_directory": str(external_run.resolve()) if external_run else None,
            "count": len(external_references),
            "manifest_sha256": (
                sha256_file(external_run.resolve() / "manifest.json") if external_run else None
            ),
        },
        "config": {"path": str(config_path), "sha256": sha256_file(config_path)},
        "artifacts": artifacts,
        "comparisons": rows,
    }
    manifest_path = run_dir / "manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    if not passed:
        raise RuntimeError(
            f"캐릭터별 최소 {minimum}개 후보를 확보하지 못했습니다: {accepted_counts}"
        )
    return manifest_path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="설정된 원본 보이스 subset의 혼합 후보를 생성합니다."
    )
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--output-root", type=Path, default=DEFAULT_OUTPUT_ROOT)
    parser.add_argument("--run-id", default=datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S"))
    parser.add_argument(
        "--external-accepted-run",
        type=Path,
        help="기존 승인 run의 채택 WAV를 중복 비교 reference로 읽습니다.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        manifest = generate(
            args.config,
            args.output_root,
            args.run_id,
            args.external_accepted_run,
        )
    except (FileExistsError, OSError, PilotConfigError, RuntimeError, ValueError) as exc:
        print(f"시범 후보 생성 실패: {exc}", file=sys.stderr)
        return 1
    print(f"시범 후보 생성 완료: {manifest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
