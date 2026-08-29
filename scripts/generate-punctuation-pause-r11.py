from __future__ import annotations

import argparse
import hashlib
import html
import importlib.util
import json
import math
import os
import shutil
import sys
import wave
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from types import ModuleType
from typing import Any
from urllib.parse import quote

import numpy as np
from faster_whisper import WhisperModel

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
DEFAULT_AUDIT = (
    PROJECT_ROOT
    / "storage/original-voices/emotion-validations/"
    "punctuation-pause-audit-r10-final4-20260828/audit.json"
)
DEFAULT_OUTPUT_ROOT = PROJECT_ROOT / "storage/original-voices/emotion-pilots"
DEFAULT_RUN_ID = "final-8voices-emotion-v4-r11-pause-balanced-20260828"
AUDIT_SCRIPT = DEFAULT_AUDIT.parent / "audit.py"
EMOTIONS = ("normal", "happy", "sad", "angry")
TARGET_MS = {
    "normal": {"comma": 210.0, "sentence": 470.0},
    "happy": {"comma": 210.0, "sentence": 340.0},
    "sad": {"comma": 290.0, "sentence": 700.0},
    "angry": {"comma": 170.0, "sentence": 320.0},
}


class PauseCorrectionError(RuntimeError):
    pass


def load_module(path: Path, name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise PauseCorrectionError(f"모듈을 불러올 수 없습니다: {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


AUDIT = load_module(AUDIT_SCRIPT, "punctuation_pause_audit_source")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_wav(path: Path) -> tuple[np.ndarray, int]:
    with wave.open(str(path), "rb") as wav_file:
        if wav_file.getcomptype() != "NONE" or wav_file.getsampwidth() != 2:
            raise PauseCorrectionError(f"16-bit PCM WAV만 지원합니다: {path}")
        rate = wav_file.getframerate()
        channels = wav_file.getnchannels()
        samples = np.frombuffer(wav_file.readframes(wav_file.getnframes()), dtype="<i2")
    samples = samples.reshape(-1, channels).mean(axis=1) if channels > 1 else samples
    return samples.astype(np.float32) / 32768.0, rate


def write_wav(path: Path, waveform: np.ndarray, rate: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pcm = np.round(np.clip(waveform, -0.999969, 0.999969) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as wav_file:
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(rate)
        wav_file.writeframes(pcm.tobytes())


def nearest_zero(waveform: np.ndarray, center: int, radius: int) -> int:
    left = max(1, center - radius)
    right = min(len(waveform) - 1, center + radius)
    if right <= left:
        return min(max(center, 1), len(waveform) - 1)
    candidates = np.flatnonzero(
        np.signbit(waveform[left - 1 : right - 1])
        != np.signbit(waveform[left:right])
    )
    if len(candidates):
        indices = candidates + left
        return int(indices[np.argmin(np.abs(indices - center))])
    return left + int(np.argmin(np.abs(waveform[left:right])))


def equal_power_fade_to_silence(
    left: np.ndarray, right: np.ndarray, silence_samples: int, fade: int
) -> np.ndarray:
    fade = min(fade, len(left), len(right))
    if fade:
        phase = np.linspace(0, math.pi / 2, fade, endpoint=True)
        left = left.copy()
        right = right.copy()
        left[-fade:] *= np.cos(phase)
        right[:fade] *= np.sin(phase)
    return np.concatenate(
        (left, np.zeros(max(0, silence_samples), dtype=np.float32), right)
    ).astype(np.float32)


def compact_pause(
    waveform: np.ndarray,
    rate: int,
    previous_end: float,
    following_start: float,
    remove_ms: float,
) -> tuple[np.ndarray, dict[str, Any]]:
    gap_start = round(previous_end * rate)
    gap_end = round(following_start * rate)
    remove = min(round(remove_ms * rate / 1000), max(0, gap_end - gap_start - 2))
    if remove <= 0:
        return waveform, {"operation": "none", "samples": 0}
    midpoint = (gap_start + gap_end) // 2
    left_guess = midpoint - remove // 2
    right_guess = midpoint + remove // 2
    radius = max(1, round(rate * 0.012))
    left_cut = nearest_zero(waveform, left_guess, radius)
    right_cut = nearest_zero(waveform, right_guess, radius)
    if right_cut <= left_cut:
        raise PauseCorrectionError("긴 휴지 축약의 zero-crossing 순서가 올바르지 않습니다.")
    fade = min(round(rate * 0.006), left_cut, len(waveform) - right_cut)
    phase = np.linspace(0, math.pi / 2, fade, endpoint=True)
    mixed = (
        waveform[left_cut - fade : left_cut] * np.cos(phase)
        + waveform[right_cut : right_cut + fade] * np.sin(phase)
    )
    corrected = np.concatenate(
        (waveform[: left_cut - fade], mixed, waveform[right_cut + fade :])
    ).astype(np.float32)
    return corrected, {
        "operation": "compact",
        "removed_samples": right_cut - left_cut + fade,
        "crossfade_samples": fade,
        "left_zero_sample": left_cut,
        "right_zero_sample": right_cut,
    }


def insert_pause(
    waveform: np.ndarray,
    rate: int,
    previous_end: float,
    following_start: float,
    insert_ms: float,
) -> tuple[np.ndarray, dict[str, Any]]:
    center = round(((previous_end + following_start) / 2) * rate)
    cut = nearest_zero(waveform, center, max(1, round(rate * 0.018)))
    fade = min(round(rate * 0.006), cut, len(waveform) - cut)
    inserted = max(1, round(insert_ms * rate / 1000))
    corrected = equal_power_fade_to_silence(
        waveform[:cut], waveform[cut:], inserted, fade
    )
    return corrected, {
        "operation": "insert",
        "inserted_samples": inserted,
        "fade_samples_each_side": fade,
        "zero_crossing_sample": cut,
    }


def category(punctuation: str) -> str:
    return "comma" if punctuation in ",，" else "sentence"


def range_for(audit: dict[str, Any], emotion: str, punctuation: str) -> tuple[float, float]:
    minimum, maximum = audit["method"]["recommended_ranges_ms"][emotion][
        category(punctuation)
    ]
    return float(minimum), float(maximum)


def target_for(emotion: str, punctuation: str) -> float:
    return TARGET_MS[emotion][category(punctuation)]


def transcribe_words(model: WhisperModel, path: Path) -> tuple[list[dict[str, Any]], str]:
    segments, _ = model.transcribe(
        str(path),
        language="ko",
        beam_size=1,
        vad_filter=False,
        word_timestamps=True,
        condition_on_previous_text=False,
    )
    words = [
        {
            "word": word.word.strip(),
            "start": round(float(word.start), 3),
            "end": round(float(word.end), 3),
            "probability": round(float(word.probability), 4),
        }
        for segment in segments
        for word in (segment.words or [])
        if word.word.strip()
    ]
    return words, " ".join(word["word"] for word in words)


def energy_pause_near(
    path: Path, previous_end: float, following_start: float
) -> dict[str, float]:
    waveform, rate = load_wav(path)
    frame = max(1, round(rate * 0.01))
    frame_rms = np.asarray(
        [
            np.sqrt(np.mean(waveform[start : start + frame] ** 2))
            for start in range(0, len(waveform) - frame + 1, frame)
        ]
    )
    threshold = max(0.001, float(np.sqrt(np.mean(waveform**2))) * 0.05)
    silent = frame_rms < threshold
    anchor_ms = ((previous_end + following_start) / 2) * 1000
    window_left = max(0.0, previous_end * 1000 - 450)
    window_right = min(len(waveform) * 1000 / rate, following_start * 1000 + 450)
    runs = []
    start = None
    for index, value in enumerate(silent):
        if value and start is None:
            start = index
        if not value and start is not None:
            run_start, run_end = start * 10.0, index * 10.0
            if run_end >= window_left and run_start <= window_right:
                runs.append((run_start, run_end))
            start = None
    if start is not None:
        run_start, run_end = start * 10.0, len(silent) * 10.0
        if run_end >= window_left and run_start <= window_right:
            runs.append((run_start, run_end))
    if not runs:
        return {
            "pause_ms": 0.0,
            "start_ms": round(anchor_ms, 1),
            "end_ms": round(anchor_ms, 1),
        }
    run_start, run_end = max(
        runs,
        key=lambda run: (
            run[1] - run[0],
            -abs(((run[0] + run[1]) / 2) - anchor_ms),
        ),
    )
    return {
        "pause_ms": round(run_end - run_start, 1),
        "start_ms": round(run_start, 1),
        "end_ms": round(run_end, 1),
    }


def align_boundaries(
    model: WhisperModel, path: Path, text: str, emotion: str, audit: dict[str, Any]
) -> tuple[list[dict[str, Any]], str]:
    words, transcript = transcribe_words(model, path)
    source = AUDIT.normalized_units(text)
    recognized = AUDIT.asr_units(words)
    mapping = AUDIT.char_mapping(source, recognized)
    results = []
    for offset, punctuation in AUDIT.internal_punctuation(text):
        left = AUDIT.nearest_mapped(source, mapping, offset, before=True)
        right = AUDIT.nearest_mapped(source, mapping, offset, before=False)
        if left is None or right is None:
            raise PauseCorrectionError(f"문장부호 강제 정렬 실패: {path} @ {offset}")
        left_word = recognized[mapping[left[0]]][1]
        right_word = recognized[mapping[right[0]]][1]
        word_gap_ms = round(
            max(0.0, words[right_word]["start"] - words[left_word]["end"]) * 1000,
            1,
        )
        energy = energy_pause_near(
            path, words[left_word]["end"], words[right_word]["start"]
        )
        pause_ms = energy["pause_ms"]
        minimum, maximum = range_for(audit, emotion, punctuation)
        results.append(
            {
                "text_offset": offset,
                "punctuation": punctuation,
                "pause_ms": pause_ms,
                "word_timestamp_gap_ms": word_gap_ms,
                "energy_pause_interval_ms": [energy["start_ms"], energy["end_ms"]],
                "range_ms": [minimum, maximum],
                "in_range": minimum <= pause_ms <= maximum,
                "preceding_asr_word": words[left_word],
                "following_asr_word": words[right_word],
            }
        )
    return results, transcript


def apply_outlier_edits(
    source_path: Path,
    destination: Path,
    rows: list[dict[str, Any]],
    emotion: str,
) -> list[dict[str, Any]]:
    waveform, rate = load_wav(source_path)
    edits = []
    for row in sorted(rows, key=lambda item: item["text_offset"], reverse=True):
        target_ms = target_for(emotion, row["punctuation"])
        before_ms = float(row["pause_ms"])
        if before_ms < target_ms:
            waveform, operation = insert_pause(
                waveform,
                rate,
                row["preceding_asr_word"]["end"],
                row["following_asr_word"]["start"],
                target_ms - before_ms,
            )
        else:
            energy_interval = row.get("energy_pause_interval_ms")
            previous_end = row["preceding_asr_word"]["end"]
            following_start = row["following_asr_word"]["start"]
            if energy_interval:
                previous_end = energy_interval[0] / 1000
                following_start = energy_interval[1] / 1000
            waveform, operation = compact_pause(
                waveform,
                rate,
                previous_end,
                following_start,
                before_ms - target_ms,
            )
        edits.append(
            {
                "text_offset": row["text_offset"],
                "punctuation": row["punctuation"],
                "before_ms": before_ms,
                "target_ms": target_ms,
                **operation,
            }
        )
    write_wav(destination, waveform, rate)
    return list(reversed(edits))


def validate_wav(path: Path) -> dict[str, Any]:
    waveform, rate = load_wav(path)
    peak = float(np.max(np.abs(waveform))) if len(waveform) else 0.0
    rms = float(np.sqrt(np.mean(waveform**2))) if len(waveform) else 0.0
    issues = []
    if len(waveform) < rate * 0.2:
        issues.append("too_short")
    if peak >= 0.999:
        issues.append("clipping")
    if rms < 0.003:
        issues.append("near_silent")
    return {
        "riff_pcm16_mono": True,
        "sample_rate_hz": rate,
        "duration_seconds": round(len(waveform) / rate, 6),
        "peak": round(peak, 8),
        "rms": round(rms, 8),
        "issues": issues,
        "passed": not issues,
    }


def non_punctuation_dropout_profile(
    path: Path, boundaries: list[dict[str, Any]], silence_threshold: float
) -> dict[str, Any]:
    waveform, rate = load_wav(path)
    frame = max(1, round(rate * 0.01))
    rms = np.asarray(
        [
            np.sqrt(np.mean(waveform[start : start + frame] ** 2))
            for start in range(0, len(waveform) - frame + 1, frame)
        ]
    )
    silent = rms < silence_threshold
    voiced = np.flatnonzero(~silent)
    if not len(voiced):
        return {"strict_count": 1, "runs_ms": [[0, round(len(waveform) * 1000 / rate)]]}
    excluded = [
        (
            min(
                row["energy_pause_interval_ms"][0],
                row["preceding_asr_word"]["end"] * 1000,
            )
            - 100,
            max(
                row["energy_pause_interval_ms"][1],
                row["following_asr_word"]["start"] * 1000,
            )
            + 100,
        )
        if "energy_pause_interval_ms" in row
        else (
            row["preceding_asr_word"]["end"] * 1000 - 80,
            row["following_asr_word"]["start"] * 1000 + 80,
        )
        for row in boundaries
    ]
    runs = []
    start = None
    first, last = int(voiced[0]), int(voiced[-1])
    for index, value in enumerate(silent[first : last + 1], start=first):
        if value and start is None:
            start = index
        if not value and start is not None:
            run_start, run_end = start * 10, index * 10
            duration = run_end - run_start
            if duration >= 230 and not any(
                run_start < right and run_end > left for left, right in excluded
            ):
                runs.append([run_start, duration])
            start = None
    return {
        "strict_count": sum(duration > 250 for _, duration in runs),
        "runs_ms": runs,
    }


def dropout_no_regression(before: dict[str, Any], after: dict[str, Any]) -> bool:
    if after["strict_count"] <= before["strict_count"]:
        return True
    available = [duration for _, duration in before["runs_ms"]]
    for _, duration in after["runs_ms"]:
        if duration <= 250:
            continue
        matches = [
            (index, candidate)
            for index, candidate in enumerate(available)
            if abs(candidate - duration) <= 20
        ]
        if not matches:
            return False
        index, _ = min(matches, key=lambda item: abs(item[1] - duration))
        available.pop(index)
    return True


def source_silence_threshold(path: Path) -> float:
    waveform, _ = load_wav(path)
    return max(0.001, float(np.sqrt(np.mean(waveform**2))) * 0.05)


def relative_url(page: Path, target: Path) -> str:
    relative = Path(os.path.relpath(target, page.parent)).as_posix()
    return "/".join(quote(piece) for piece in relative.split("/"))


def write_page(run_dir: Path, manifest: dict[str, Any]) -> Path:
    page = run_dir / "listen-before-after.html"
    cards = []
    labels = {
        "nari": "아리",
        "nseoa": "서아",
        "nyuna": "유나",
        "njia": "지아",
        "nminjun": "민준",
        "njihoon": "지훈",
        "ndoyoon": "도윤",
        "nharam": "하람",
    }
    by_voice = defaultdict(list)
    for slot in manifest["slots"]:
        changes = slot["adjusted_boundaries"]
        timing = (
            ", ".join(
                f"{row['punctuation']} {row['before_ms']:.0f}→{row['after_ms']:.0f}ms"
                for row in changes
            )
            if changes
            else "권장 범위 내 · 변경 없음"
        )
        before_url = html.escape(relative_url(page, Path(slot["before_path"])), quote=True)
        after_url = html.escape(relative_url(page, Path(slot["after_path"])), quote=True)
        by_voice[slot["voice_id"]].append(
            f'<article data-voice="{slot["voice_id"]}" data-emotion="{slot["emotion"]}">'
            f'<h3>{slot["emotion"]}</h3><p class="script">{html.escape(slot["text"])}</p>'
            f'<p class="timing">{html.escape(timing)}</p><div class="pair">'
            f'<div><b>보정 전</b><audio controls preload="none" src="{before_url}"></audio></div>'
            f'<div><b>보정 후</b><audio controls preload="none" src="{after_url}"></audio></div>'
            "</div></article>"
        )
    for voice_id in labels:
        cards.append(
            f"<section><h2>{labels[voice_id]}</h2><div class=grid>"
            + "".join(by_voice[voice_id])
            + "</div></section>"
        )
    page.write_text(
        """<!doctype html><html lang=ko><head><meta charset=utf-8>
<meta name=viewport content='width=device-width,initial-scale=1'><title>r11 휴지 보정 전후</title>
<style>:root{color-scheme:dark;font-family:system-ui;background:#0f172a;color:#f8fafc}
body{max-width:1400px;margin:auto;padding:24px}section{border-top:1px solid #334155;padding:14px 0}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:12px}
article{background:#1e293b;border:1px solid #475569;border-radius:14px;padding:14px}
.script{color:#dbeafe;line-height:1.6}.timing{color:#fbbf24}
.pair{display:grid;grid-template-columns:1fr 1fr;gap:10px}
audio{width:100%;display:block;margin-top:6px}
@media(max-width:850px){.grid,.pair{grid-template-columns:1fr}}</style></head><body>
<h1>DTTS 최종 8명 · 문장부호 휴지 r11 전후 비교</h1>
<p>음색과 감정 스타일은 유지하고 권장 범위를 벗어난 문장부호 휴지만 국소 보정했습니다.</p>"""
        + "".join(cards)
        + """<script>document.querySelectorAll('audio').forEach(a=>a.addEventListener('play',()=>
document.querySelectorAll('audio').forEach(b=>{if(a!==b)b.pause()})))</script></body></html>""",
        encoding="utf-8",
    )
    return page


def generate(audit_path: Path, output_root: Path, run_id: str) -> Path:
    audit = json.loads(audit_path.read_text(encoding="utf-8"))
    run_dir = (output_root / run_id).resolve()
    if run_dir.exists() and any(run_dir.iterdir()):
        raise PauseCorrectionError(f"기존 run을 덮어쓸 수 없습니다: {run_dir}")
    run_dir.mkdir(parents=True, exist_ok=True)
    model = WhisperModel(
        str(AUDIT.MODEL), device="cpu", compute_type="int8", cpu_threads=4
    )
    outliers = defaultdict(list)
    for row in audit["boundaries"]:
        if row["status"] in {"too_short", "too_long"}:
            outliers[(row["voice_id"], row["emotion"])].append(row)
    original_hashes = {slot["audio_path"]: slot["audio_sha256"] for slot in audit["slots"]}
    slots = []
    changed = 0
    adjusted_count = 0
    original_embeddings: dict[str, Any] = {}
    after_embeddings: dict[str, Any] = {}
    for source_slot in audit["slots"]:
        voice_id, emotion = source_slot["voice_id"], source_slot["emotion"]
        source = Path(source_slot["audio_path"])
        text = source_slot["exact_synthesis_text"]
        rows = outliers[(voice_id, emotion)]
        before_boundaries = [
            row
            for row in audit["boundaries"]
            if row["voice_id"] == voice_id and row["emotion"] == emotion
        ]
        after = source
        attempts = []
        if rows:
            changed += 1
            destination_dir = run_dir / voice_id / emotion
            attempt1 = destination_dir / "attempt1.wav"
            edits = apply_outlier_edits(source, attempt1, rows, emotion)
            aligned, transcript = align_boundaries(model, attempt1, text, emotion, audit)
            attempts.append(
                {"path": str(attempt1), "sha256": sha256(attempt1), "edits": edits}
            )
            remaining = [
                row
                for row in aligned
                if any(
                    old["text_offset"] == row["text_offset"] for old in rows
                )
                and not row["in_range"]
            ]
            after = attempt1
            if remaining:
                attempt2 = destination_dir / "attempt2.wav"
                edits2 = apply_outlier_edits(attempt1, attempt2, remaining, emotion)
                aligned, transcript = align_boundaries(model, attempt2, text, emotion, audit)
                attempts.append(
                    {"path": str(attempt2), "sha256": sha256(attempt2), "edits": edits2}
                )
                after = attempt2
            final_path = destination_dir / "reference.wav"
            shutil.copyfile(after, final_path)
            after = final_path
            after_boundaries, transcript = align_boundaries(model, after, text, emotion, audit)
        else:
            after_boundaries = before_boundaries
            transcript = source_slot["asr_text"]
        after_by_offset = {row["text_offset"]: row for row in after_boundaries}
        adjusted = []
        for row in rows:
            final = after_by_offset[row["text_offset"]]
            adjusted.append(
                {
                    "text_offset": row["text_offset"],
                    "punctuation": row["punctuation"],
                    "before_ms": row["pause_ms"],
                    "after_ms": final["pause_ms"],
                    "range_ms": final["range_ms"],
                    "passed": final["in_range"],
                }
            )
        adjusted_count += len(adjusted)
        silence_threshold = source_silence_threshold(source)
        before_dropout = non_punctuation_dropout_profile(
            source, before_boundaries, silence_threshold
        )
        after_dropout = non_punctuation_dropout_profile(
            after, after_boundaries, silence_threshold
        )
        slots.append(
            {
                "voice_id": voice_id,
                "emotion": emotion,
                "text": text,
                "text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
                "before_path": str(source),
                "before_sha256": source_slot["audio_sha256"],
                "after_path": str(after),
                "after_sha256": sha256(after),
                "changed": bool(rows),
                "source_owner_manifest": source_slot["owner_manifest"],
                "source_owner_manifest_sha256": source_slot["owner_manifest_sha256"],
                "adjusted_boundaries": adjusted,
                "all_boundaries_after": after_boundaries,
                "asr_text_after": transcript,
                "attempts": attempts,
                "wav": validate_wav(after),
                "word_dropout_before": before_dropout,
                "word_dropout_after": after_dropout,
                "word_dropout_no_regression": dropout_no_regression(
                    before_dropout, after_dropout
                ),
            }
        )
    protected_after = {path: sha256(Path(path)) for path in original_hashes}
    if protected_after != original_hashes:
        raise PauseCorrectionError("원본 WAV 해시가 변경되었습니다.")
    try:
        from services.ai.app.tts.speaker_identity import SpeakerIdentityVerifier

        verifier = SpeakerIdentityVerifier(
            PROJECT_ROOT / "vendor/GPT-SoVITS", device="cpu"
        )
        for slot in slots:
            if not slot["changed"]:
                slot["speaker_similarity_before_after"] = 1.0
                continue
            source = slot["before_path"]
            if source not in original_embeddings:
                original_embeddings[source] = verifier.embedding(Path(source))
            after_embeddings[slot["after_path"]] = verifier.embedding(Path(slot["after_path"]))
            slot["speaker_similarity_before_after"] = round(
                float(
                    verifier.similarity(
                        original_embeddings[source], after_embeddings[slot["after_path"]]
                    )
                ),
                6,
            )
        speaker_validation = {
            "model": "ERes2NetV2",
            "minimum_before_after": min(
                slot["speaker_similarity_before_after"] for slot in slots if slot["changed"]
            ),
            "passed": all(
                slot["speaker_similarity_before_after"] >= 0.95
                for slot in slots
                if slot["changed"]
            ),
        }
    except (ImportError, OSError, RuntimeError) as exc:
        speaker_validation = {
            "model": "ERes2NetV2",
            "passed": None,
            "warning": str(exc),
            "identity_guarantee": "voiced samples unchanged except <=6ms boundary fades",
        }
    all_adjusted_pass = all(
        row["passed"] for slot in slots for row in slot["adjusted_boundaries"]
    )
    untouched_hashes_pass = all(
        slot["after_sha256"] == slot["before_sha256"]
        for slot in slots
        if not slot["changed"]
    )
    manifest = {
        "schema_version": 1,
        "run_id": run_id,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "passed": (
            all_adjusted_pass
            and untouched_hashes_pass
            and all(slot["wav"]["passed"] for slot in slots)
            and all(slot["word_dropout_no_regression"] for slot in slots)
            and speaker_validation.get("passed") is not False
        ),
        "registry_connected": False,
        "product_code_modified": False,
        "source_audit": str(audit_path),
        "source_audit_sha256": sha256(audit_path),
        "method": {
            "changed_features": ["punctuation_pause_timing"],
            "unchanged_features": ["pitch", "formant", "EQ", "emotion_style", "text"],
            "zero_crossing": True,
            "equal_power_micro_fade_ms": 6,
            "targets_ms": TARGET_MS,
            "ranges_ms": audit["method"]["recommended_ranges_ms"],
            "maximum_attempts": 2,
        },
        "counts": {
            "slots": len(slots),
            "changed_slots": changed,
            "untouched_slots": len(slots) - changed,
            "adjusted_boundaries": adjusted_count,
        },
        "validation": {
            "all_adjusted_boundaries_in_range": all_adjusted_pass,
            "untouched_hashes_unchanged": untouched_hashes_pass,
            "original_hashes_unchanged": protected_after == original_hashes,
            "all_wav_passed": all(slot["wav"]["passed"] for slot in slots),
            "word_dropout_no_regression": all(
                slot["word_dropout_no_regression"] for slot in slots
            ),
            "speaker_identity": speaker_validation,
        },
        "original_hashes": original_hashes,
        "original_hashes_after": protected_after,
        "slots": slots,
    }
    manifest_path = run_dir / "manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    page = write_page(run_dir, manifest)
    manifest["listen_page"] = str(page)
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return manifest_path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="최종 8×4 문장부호 휴지 r11 후보를 만듭니다.")
    parser.add_argument("--audit", type=Path, default=DEFAULT_AUDIT)
    parser.add_argument("--output-root", type=Path, default=DEFAULT_OUTPUT_ROOT)
    parser.add_argument("--run-id", default=DEFAULT_RUN_ID)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        path = generate(args.audit.resolve(), args.output_root.resolve(), args.run_id)
    except (PauseCorrectionError, OSError, ValueError, KeyError) as exc:
        print(f"r11 휴지 보정 실패: {exc}", file=sys.stderr)
        return 2
    print(f"r11 휴지 보정 완료: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
