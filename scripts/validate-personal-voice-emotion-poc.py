"""개인 음성 4감정 PoC를 CPU 모델과 음향 지표로 검증합니다."""

from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import math
import os
import re
import sys
import wave
from datetime import datetime, timezone
from itertools import combinations
from pathlib import Path
from typing import Any

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from services.ai.app.tts.speaker_identity import SpeakerIdentityVerifier  # noqa: E402

OUTPUT_ROOT = (PROJECT_ROOT / "storage" / "personal-voice-emotion-pocs").resolve()
REFERENCE = (
    PROJECT_ROOT
    / "services/ai/prompts/voices/custom-zero-shot-9446fe89e9f1/normal/reference.wav"
).resolve()
REFERENCE_SHA256 = "4d18b15ddb5b9d6969af453c62b1fcc9943aa60450ccf08d5bbe635015f4e5ce"
EMOTIONS = ("normal", "happy", "sad", "angry")
REFERENCE_MINIMUM = 0.75
NORMAL_EMOTION_TARGET = 0.86
PRONUNCIATION_MINIMUM = 0.92


class ValidationError(RuntimeError):
    pass


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def normalize_text(value: str) -> str:
    return "".join(re.findall(r"[0-9A-Za-z가-힣]+", value)).lower()


def text_similarity(expected: str, actual: str) -> float:
    return difflib.SequenceMatcher(
        None, normalize_text(expected), normalize_text(actual), autojunk=False
    ).ratio()


def boundary_tokens(value: str) -> tuple[str, str]:
    tokens = re.findall(r"[0-9A-Za-z가-힣]+", value)
    return (tokens[0], tokens[-1]) if tokens else ("", "")


def boundary_words_match(expected: str, actual: str) -> bool:
    """한국어 보조용언 띄어쓰기 결합은 허용하되 첫끝 어절 묶음은 보존합니다."""
    actual_normalized = normalize_text(actual)
    expected_tokens = re.findall(r"[0-9A-Za-z가-힣]+", expected)
    if not actual_normalized or not expected_tokens:
        return False
    prefix = normalize_text("".join(expected_tokens[:2]))
    suffix = normalize_text("".join(expected_tokens[-2:]))
    first_preserved = actual_normalized.startswith(prefix)
    last_preserved = actual_normalized.endswith(suffix)
    return first_preserved and last_preserved


def load_pcm(path: Path) -> tuple[np.ndarray, int]:
    try:
        with wave.open(str(path), "rb") as source:
            if (
                source.getcomptype() != "NONE"
                or source.getnchannels() != 1
                or source.getsampwidth() != 2
            ):
                raise ValidationError(f"mono PCM16 WAV가 아닙니다: {path}")
            sample_rate = source.getframerate()
            data = np.frombuffer(source.readframes(source.getnframes()), dtype="<i2")
    except (EOFError, wave.Error) as exc:
        raise ValidationError(f"WAV를 읽을 수 없습니다: {path}") from exc
    if sample_rate <= 0 or not len(data):
        raise ValidationError(f"빈 WAV입니다: {path}")
    return data.astype(np.float32) / 32768.0, sample_rate


def _rms_frames(waveform: np.ndarray, sample_rate: int) -> tuple[np.ndarray, int]:
    frame = max(1, round(sample_rate * 0.02))
    values = np.asarray(
        [
            math.sqrt(float(np.mean(waveform[start : start + frame] ** 2)))
            for start in range(0, len(waveform) - frame + 1, frame)
        ]
    )
    return values, frame


def silence_and_boundary_metrics(
    waveform: np.ndarray, sample_rate: int, text: str
) -> dict[str, Any]:
    rms, frame = _rms_frames(waveform, sample_rate)
    threshold = max(0.0015, float(np.max(rms, initial=0.0)) * 0.025)
    active = np.flatnonzero(rms >= threshold)
    if not len(active):
        return {"passed": False, "issues": ["no_active_speech"]}
    first, last = int(active[0]), int(active[-1])
    leading_ms = first * frame * 1000 / sample_rate
    trailing_ms = (len(rms) - 1 - last) * frame * 1000 / sample_rate
    runs: list[dict[str, float | bool]] = []
    run_start: int | None = None
    comma_index = text.find(",")
    comma_ratio = comma_index / len(text) if comma_index >= 0 else None
    for index in range(first, last + 2):
        silent = index <= last and rms[index] < threshold
        if silent and run_start is None:
            run_start = index
        elif not silent and run_start is not None:
            center_ratio = ((run_start + index) / 2) / max(1, len(rms))
            duration_ms = (index - run_start) * frame * 1000 / sample_rate
            punctuation_pause = (
                comma_ratio is not None and abs(center_ratio - comma_ratio) <= 0.10
            )
            if duration_ms >= 60:
                runs.append(
                    {
                        "start_ms": round(run_start * frame * 1000 / sample_rate, 3),
                        "duration_ms": round(duration_ms, 3),
                        "punctuation_pause": punctuation_pause,
                    }
                )
            run_start = None
    unexpected = [
        item
        for item in runs
        if not item["punctuation_pause"] and float(item["duration_ms"]) >= 180
    ]
    punctuation = [item for item in runs if item["punctuation_pause"]]
    issues = []
    if leading_ms > 600:
        issues.append("excessive_leading_silence")
    if trailing_ms > 700:
        issues.append("excessive_trailing_silence")
    if unexpected:
        issues.append("word_like_internal_dropout")
    return {
        "passed": not issues,
        "threshold_rms": round(threshold, 7),
        "leading_silence_ms": round(leading_ms, 3),
        "trailing_silence_ms": round(trailing_ms, 3),
        "internal_silence_runs": runs,
        "punctuation_pause_runs": punctuation,
        "unexpected_dropout_runs": unexpected,
        "issues": issues,
    }


def estimate_f0(waveform: np.ndarray, sample_rate: int) -> np.ndarray:
    frame = max(1, round(sample_rate * 0.04))
    hop = max(1, round(sample_rate * 0.02))
    minimum_lag = max(1, sample_rate // 420)
    maximum_lag = min(frame - 2, sample_rate // 65)
    values = []
    for start in range(0, len(waveform) - frame + 1, hop):
        chunk = waveform[start : start + frame].astype(np.float64)
        if math.sqrt(float(np.mean(chunk * chunk))) < 0.008:
            continue
        chunk -= float(np.mean(chunk))
        correlation = np.correlate(chunk, chunk, mode="full")[frame - 1 :]
        if correlation[0] <= 0:
            continue
        region = correlation[minimum_lag : maximum_lag + 1]
        if not len(region):
            continue
        lag = minimum_lag + int(np.argmax(region))
        if correlation[lag] / correlation[0] >= 0.25:
            values.append(sample_rate / lag)
    return np.asarray(values)


def acoustic_metrics(path: Path, text: str) -> dict[str, float]:
    waveform, sample_rate = load_pcm(path)
    rms_frames, frame = _rms_frames(waveform, sample_rate)
    active = rms_frames >= max(0.0015, float(np.max(rms_frames)) * 0.025)
    active_seconds = float(np.sum(active) * frame / sample_rate)
    f0 = estimate_f0(waveform, sample_rate)
    window = waveform[: min(len(waveform), sample_rate * 12)].astype(np.float64)
    spectrum = np.abs(np.fft.rfft(window * np.hanning(len(window))))
    frequencies = np.fft.rfftfreq(len(window), 1 / sample_rate)
    centroid = float(np.sum(frequencies * spectrum) / max(np.sum(spectrum), 1e-12))
    voiced_chars = len(normalize_text(text))
    return {
        "duration_seconds": round(len(waveform) / sample_rate, 4),
        "active_speech_seconds": round(active_seconds, 4),
        "characters_per_active_second": round(voiced_chars / max(active_seconds, 0.01), 4),
        "rms": round(float(np.sqrt(np.mean(waveform.astype(np.float64) ** 2))), 7),
        "peak": round(float(np.max(np.abs(waveform))), 7),
        "f0_median_hz": round(float(np.median(f0)), 4) if len(f0) else 0.0,
        "f0_range_hz": round(float(np.percentile(f0, 90) - np.percentile(f0, 10)), 4)
        if len(f0)
        else 0.0,
        "spectral_centroid_hz": round(centroid, 4),
    }


def emotion_direction(
    emotion: str, normal: dict[str, float], target: dict[str, float]
) -> dict[str, Any]:
    def ratio(key: str) -> float:
        return target[key] / max(normal[key], 1e-9)

    checks: dict[str, bool]
    if emotion == "happy":
        checks = {
            "f0_median_not_lower": ratio("f0_median_hz") >= 0.98,
            "f0_range_more_dynamic": ratio("f0_range_hz") >= 1.03,
            "energy_not_flat": ratio("rms") >= 0.92,
        }
    elif emotion == "sad":
        checks = {
            "f0_not_higher": ratio("f0_median_hz") <= 1.03,
            "energy_softer": ratio("rms") <= 1.02,
            "speech_not_faster": ratio("characters_per_active_second") <= 1.03,
        }
    elif emotion == "angry":
        checks = {
            "energy_supported": ratio("rms") >= 0.94,
            "f0_range_supported": ratio("f0_range_hz") >= 0.92,
            "brightness_supported": ratio("spectral_centroid_hz") >= 0.92,
        }
    else:
        return {"emotion": emotion, "passed": True, "checks": {}}
    return {
        "emotion": emotion,
        "passed": sum(checks.values()) >= 2,
        "checks": checks,
        "ratios_vs_normal": {
            key: round(ratio(key), 5)
            for key in (
                "f0_median_hz",
                "f0_range_hz",
                "rms",
                "characters_per_active_second",
                "spectral_centroid_hz",
            )
        },
    }


def classify_identity(score: float, *, normal_anchor: bool) -> str:
    if score < REFERENCE_MINIMUM:
        return "failed"
    if normal_anchor and score < NORMAL_EMOTION_TARGET:
        return "manual_review"
    return "passed"


def transcribe(recognizer: Any, path: Path) -> tuple[str, list[dict[str, Any]]]:
    segments, _ = recognizer.transcribe(
        str(path), language="ko", beam_size=5, vad_filter=True, word_timestamps=True
    )
    text_parts = []
    words = []
    for segment in segments:
        text_parts.append(segment.text.strip())
        for word in segment.words or []:
            words.append(
                {"word": word.word.strip(), "start": word.start, "end": word.end}
            )
    return " ".join(part for part in text_parts if part), words


def resolve_run(run_dir: Path) -> tuple[Path, dict[str, Any]]:
    resolved = run_dir.resolve()
    if resolved.parent != OUTPUT_ROOT:
        raise ValidationError("검증 run은 personal-voice-emotion-pocs 바로 아래여야 합니다.")
    manifest_path = resolved / "manifest.json"
    if not manifest_path.is_file():
        raise ValidationError(f"manifest.json을 찾지 못했습니다: {resolved}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    if manifest.get("voice", {}).get("voice_id") != "custom-zero-shot-9446fe89e9f1":
        raise ValidationError("병천 개인 음성 PoC manifest가 아닙니다.")
    if manifest.get("voice", {}).get("reference_sha256") != REFERENCE_SHA256:
        raise ValidationError("manifest의 승인 참고음 해시가 다릅니다.")
    outputs = manifest.get("outputs")
    if not isinstance(outputs, list) or tuple(item.get("emotion") for item in outputs) != EMOTIONS:
        raise ValidationError("manifest에 정확히 4감정 출력이 필요합니다.")
    return manifest_path, manifest


def validate(run_dir: Path, recognizer: Any | None = None, verifier: Any | None = None) -> Path:
    manifest_path, manifest = resolve_run(run_dir)
    if not REFERENCE.is_file() or sha256_file(REFERENCE) != REFERENCE_SHA256:
        raise ValidationError("승인된 병천 normal 참고음이 변경되었습니다.")
    audio_paths: dict[str, Path] = {}
    scripts: dict[str, str] = {}
    before_hashes: dict[str, str] = {}
    for item in manifest["outputs"]:
        path = (run_dir / item["audio_file"]).resolve()
        if run_dir.resolve() not in path.parents or not path.is_file():
            raise ValidationError(f"PoC 출력 경로가 올바르지 않습니다: {path}")
        if sha256_file(path) != item["sha256"]:
            raise ValidationError(f"PoC 출력 해시가 manifest와 다릅니다: {path.name}")
        audio_paths[item["emotion"]] = path
        scripts[item["emotion"]] = item["script"]
        before_hashes[str(path)] = sha256_file(path)

    if recognizer is None:
        from faster_whisper import WhisperModel

        recognizer = WhisperModel("small", device="cpu", compute_type="int8")
    pronunciation = []
    continuity = []
    acoustics = {}
    for emotion in EMOTIONS:
        path = audio_paths[emotion]
        recognized, words = transcribe(recognizer, path)
        score = text_similarity(scripts[emotion], recognized)
        expected_edges = boundary_tokens(scripts[emotion])
        actual_edges = boundary_tokens(recognized)
        boundary_match = boundary_words_match(scripts[emotion], recognized)
        pronunciation.append(
            {
                "emotion": emotion,
                "expected_text": scripts[emotion],
                "recognized_text": recognized,
                "score": round(score, 6),
                "threshold": PRONUNCIATION_MINIMUM,
                "boundary_words_match": boundary_match,
                "expected_boundary_words": expected_edges,
                "recognized_boundary_words": actual_edges,
                "word_timestamps": words,
                "passed": score >= PRONUNCIATION_MINIMUM and boundary_match,
            }
        )
        waveform, sample_rate = load_pcm(path)
        continuity.append(
            {
                "emotion": emotion,
                **silence_and_boundary_metrics(waveform, sample_rate, scripts[emotion]),
            }
        )
        acoustics[emotion] = acoustic_metrics(path, scripts[emotion])

    if verifier is None:
        verifier = SpeakerIdentityVerifier(
            PROJECT_ROOT / "vendor" / "GPT-SoVITS", device="cpu"
        )
    reference_embedding = verifier.embedding(REFERENCE)
    embeddings = {emotion: verifier.embedding(path) for emotion, path in audio_paths.items()}
    reference_identity = []
    for emotion in EMOTIONS:
        score = float(verifier.similarity(reference_embedding, embeddings[emotion]))
        reference_identity.append(
            {
                "emotion": emotion,
                "similarity": round(score, 6),
                "minimum": REFERENCE_MINIMUM,
                "status": classify_identity(score, normal_anchor=False),
            }
        )
    emotion_identity = []
    for left, right in combinations(EMOTIONS, 2):
        score = float(verifier.similarity(embeddings[left], embeddings[right]))
        normal_anchor = left == "normal"
        emotion_identity.append(
            {
                "left": left,
                "right": right,
                "normal_anchor": normal_anchor,
                "similarity": round(score, 6),
                "minimum": REFERENCE_MINIMUM,
                "target": NORMAL_EMOTION_TARGET if normal_anchor else None,
                "status": classify_identity(score, normal_anchor=normal_anchor),
            }
        )
    directions = [
        emotion_direction(emotion, acoustics["normal"], acoustics[emotion])
        for emotion in EMOTIONS[1:]
    ]
    after_hashes = {path: sha256_file(Path(path)) for path in before_hashes}
    if before_hashes != after_hashes or sha256_file(REFERENCE) != REFERENCE_SHA256:
        raise ValidationError("검증 중 입력 WAV가 변경되었습니다.")
    passed = (
        all(item["passed"] for item in pronunciation)
        and all(item["passed"] for item in continuity)
        and all(item["status"] != "failed" for item in reference_identity)
        and all(item["status"] != "failed" for item in emotion_identity)
        and all(item["passed"] for item in directions)
    )
    result = {
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "passed": passed,
        "thresholds": {
            "reference_similarity_minimum": REFERENCE_MINIMUM,
            "normal_emotion_similarity_target": NORMAL_EMOTION_TARGET,
            "pronunciation_minimum": PRONUNCIATION_MINIMUM,
            "identity_target_behavior": "0.75 미만 실패, normal↔emotion 0.86 미만 직접 청취",
        },
        "pronunciation": pronunciation,
        "continuity": continuity,
        "acoustic_metrics": acoustics,
        "emotion_direction": directions,
        "reference_identity": reference_identity,
        "emotion_identity_pairs": emotion_identity,
        "protected_hashes_before": {
            "reference": REFERENCE_SHA256,
            "outputs": before_hashes,
        },
        "protected_hashes_after": {
            "reference": sha256_file(REFERENCE),
            "outputs": after_hashes,
        },
    }
    validation_path = run_dir / "validation.json"
    if validation_path.exists():
        raise ValidationError(f"기존 validation.json은 덮어쓰지 않습니다: {validation_path}")
    validation_path.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    manifest["validation"] = {
        "file": validation_path.name,
        "sha256": sha256_file(validation_path),
        "passed": passed,
        "thresholds": result["thresholds"],
        "emotion_direction": directions,
        "summary": {
            "pronunciation_failed": sum(not item["passed"] for item in pronunciation),
            "continuity_failed": sum(not item["passed"] for item in continuity),
            "reference_identity_failed": sum(
                item["status"] == "failed" for item in reference_identity
            ),
            "normal_emotion_manual_review": sum(
                item["normal_anchor"] and item["status"] == "manual_review"
                for item in emotion_identity
            ),
            "emotion_direction_failed": sum(not item["passed"] for item in directions),
        },
    }
    temporary = manifest_path.with_suffix(".json.tmp")
    temporary.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    os.replace(temporary, manifest_path)
    return validation_path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_dir", type=Path)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    result = validate(args.run_dir)
    print(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
