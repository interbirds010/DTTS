from __future__ import annotations

import argparse
import json
import sys
import wave
from array import array
from datetime import datetime, timezone
from math import log10, sqrt
from pathlib import Path
from sys import byteorder
from typing import Any

SILENCE_THRESHOLD = 64
MIN_SAMPLE_RATE = 16_000
MAX_SAMPLE_RATE = 48_000
MIN_DURATION_SECONDS = 0.5
MAX_DURATION_SECONDS = 30.0
MIN_PEAK = 0.01
MIN_RMS = 0.003
MAX_EDGE_SILENCE_SECONDS = 0.75


def _edge_silence(samples: array[int], channels: int, sample_rate: int) -> tuple[float, float]:
    frame_count = len(samples) // channels
    first_active = frame_count
    last_active = -1
    for frame_index in range(frame_count):
        offset = frame_index * channels
        if any(abs(samples[offset + channel]) >= SILENCE_THRESHOLD for channel in range(channels)):
            first_active = frame_index
            break
    for frame_index in range(frame_count - 1, -1, -1):
        offset = frame_index * channels
        if any(abs(samples[offset + channel]) >= SILENCE_THRESHOLD for channel in range(channels)):
            last_active = frame_index
            break
    if last_active < 0:
        return frame_count / sample_rate, frame_count / sample_rate
    return first_active / sample_rate, (frame_count - 1 - last_active) / sample_rate


def inspect_wav(path: Path) -> dict[str, Any]:
    issues: list[str] = []
    try:
        with wave.open(str(path), "rb") as source:
            channels = source.getnchannels()
            sample_width = source.getsampwidth()
            sample_rate = source.getframerate()
            frame_count = source.getnframes()
            compression = source.getcomptype()
            frames = source.readframes(frame_count)
    except (EOFError, OSError, wave.Error) as exc:
        return {"path": str(path), "passed": False, "issues": [f"WAV를 열 수 없습니다: {exc}"]}

    if channels != 1:
        issues.append(f"채널 수가 mono가 아닙니다: {channels}")
    if sample_width != 2:
        issues.append(f"샘플 폭이 16-bit PCM이 아닙니다: {sample_width * 8}bit")
    if compression != "NONE":
        issues.append(f"압축 WAV는 지원하지 않습니다: {compression}")
    if not MIN_SAMPLE_RATE <= sample_rate <= MAX_SAMPLE_RATE:
        issues.append(f"샘플레이트가 허용 범위를 벗어났습니다: {sample_rate}Hz")
    duration = frame_count / sample_rate if sample_rate else 0.0
    if not MIN_DURATION_SECONDS <= duration <= MAX_DURATION_SECONDS:
        issues.append(f"재생 시간이 허용 범위를 벗어났습니다: {duration:.3f}초")

    metrics: dict[str, int | float | str] = {
        "channels": channels,
        "sample_width_bytes": sample_width,
        "sample_rate_hz": sample_rate,
        "frame_count": frame_count,
        "duration_seconds": round(duration, 6),
        "compression": compression,
    }
    if sample_width == 2 and frames:
        samples = array("h")
        samples.frombytes(frames)
        if byteorder == "big":
            samples.byteswap()
        peak_sample = max((abs(sample) for sample in samples), default=0)
        peak = peak_sample / 32768.0
        rms = sqrt(sum(sample * sample for sample in samples) / len(samples)) / 32768.0
        leading, trailing = _edge_silence(samples, max(channels, 1), max(sample_rate, 1))
        clipped_samples = sum(abs(sample) >= 32767 for sample in samples)
        metrics.update(
            peak=round(peak, 8),
            peak_dbfs=round(20 * log10(peak), 3) if peak else "-inf",
            rms=round(rms, 8),
            rms_dbfs=round(20 * log10(rms), 3) if rms else "-inf",
            leading_silence_seconds=round(leading, 6),
            trailing_silence_seconds=round(trailing, 6),
            clipped_samples=clipped_samples,
        )
        if peak < MIN_PEAK:
            issues.append(f"피크가 너무 낮거나 무음입니다: {peak:.6f}")
        if rms < MIN_RMS:
            issues.append(f"RMS가 너무 낮습니다: {rms:.6f}")
        if leading > MAX_EDGE_SILENCE_SECONDS:
            issues.append(f"앞 무음이 너무 깁니다: {leading:.3f}초")
        if trailing > MAX_EDGE_SILENCE_SECONDS:
            issues.append(f"뒤 무음이 너무 깁니다: {trailing:.3f}초")
        if clipped_samples:
            issues.append(f"클리핑 샘플이 있습니다: {clipped_samples}개")
    else:
        issues.append("PCM 샘플을 분석할 수 없습니다.")
    return {"path": str(path), "passed": not issues, "issues": issues, "wav": metrics}


def verify_run(run_dir: Path) -> dict[str, Any]:
    run_dir = run_dir.resolve()
    wav_paths = sorted(run_dir.rglob("*.wav")) if run_dir.is_dir() else []
    results = [inspect_wav(path) for path in wav_paths]
    if not wav_paths:
        results.append(
            {"path": str(run_dir), "passed": False, "issues": ["검사할 reference.wav가 없습니다."]}
        )
    failed = sum(not result["passed"] for result in results)
    return {
        "schema_version": 1,
        "run_directory": str(run_dir),
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "thresholds": {
            "channels": 1,
            "sample_width_bytes": 2,
            "sample_rate_hz": [MIN_SAMPLE_RATE, MAX_SAMPLE_RATE],
            "duration_seconds": [MIN_DURATION_SECONDS, MAX_DURATION_SECONDS],
            "minimum_peak": MIN_PEAK,
            "minimum_rms": MIN_RMS,
            "maximum_edge_silence_seconds": MAX_EDGE_SILENCE_SECONDS,
            "maximum_clipped_samples": 0,
        },
        "summary": {"total": len(results), "passed": len(results) - failed, "failed": failed},
        "passed": failed == 0,
        "files": results,
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="DTTS 원본 보이스 후보 WAV를 검증합니다.")
    parser.add_argument("run_directory", type=Path)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    report = verify_run(args.run_directory)
    run_dir = args.run_directory.resolve()
    run_dir.mkdir(parents=True, exist_ok=True)
    report_path = run_dir / "report.json"
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"검증 보고서 저장 완료: {report_path}")
    if not report["passed"]:
        print(f"WAV 품질 검사 실패: {report['summary']['failed']}개", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
