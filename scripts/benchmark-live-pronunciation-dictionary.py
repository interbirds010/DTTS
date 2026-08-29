#!/usr/bin/env python3
"""제품 발음사전의 실제 로딩·메모리·문장 전처리 비용을 측정한다."""

from __future__ import annotations

import argparse
import gc
import gzip
import json
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from services.ai.app.tts.pronunciation import (  # noqa: E402
    apply_pronunciation_dictionary,
    load_base_pronunciation_readings,
)
from services.ai.app.tts.prosody import normalize_korean_text  # noqa: E402

DATA_DIR = ROOT / "services" / "ai" / "data" / "pronunciation"
DEFAULT_OUTPUT = (
    ROOT / "storage" / "krdict-analysis" / "live-runtime-benchmark.json"
)
NORMAL_SENTENCE = (
    "국립이 국립도 자장면을 먹고 키친타올로 닦았습니다. "
    "효과와 댕댕쏘를 확인하고 DTTS API와 hello를 함께 읽습니다."
)
LONG_SENTENCE = " ".join([NORMAL_SENTENCE] * 100)


def deep_size(value: object) -> int:
    seen: set[int] = set()

    def visit(item: object) -> int:
        identity = id(item)
        if identity in seen:
            return 0
        seen.add(identity)
        total = sys.getsizeof(item)
        if isinstance(item, dict):
            total += sum(visit(key) + visit(child) for key, child in item.items())
        elif isinstance(item, (list, tuple, set, frozenset)):
            total += sum(visit(child) for child in item)
        return total

    return visit(value)


def time_calls(function, text: str, repeats: int) -> dict[str, float | int]:
    function(text)
    samples: list[float] = []
    checksum = 0
    for _ in range(repeats):
        started = time.perf_counter_ns()
        result = function(text)
        samples.append((time.perf_counter_ns() - started) / 1_000_000)
        checksum += len(result)
    ordered = sorted(samples)
    p95 = ordered[min(len(ordered) - 1, int(len(ordered) * 0.95))]
    return {
        "characters": len(text),
        "repeats": repeats,
        "mean_ms": round(statistics.fmean(samples), 6),
        "median_ms": round(statistics.median(samples), 6),
        "p95_ms": round(p95, 6),
        "checksum": checksum,
    }


def cold_load(repeats: int) -> dict[str, float | int]:
    samples = []
    entry_count = 0
    for _ in range(repeats):
        load_base_pronunciation_readings.cache_clear()
        gc.collect()
        started = time.perf_counter_ns()
        entry_count = len(load_base_pronunciation_readings())
        samples.append((time.perf_counter_ns() - started) / 1_000_000)
    return {
        "entries": entry_count,
        "repeats": repeats,
        "median_ms": round(statistics.median(samples), 6),
        "min_ms": round(min(samples), 6),
        "max_ms": round(max(samples), 6),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--normal-repeats", type=int, default=10_000)
    parser.add_argument("--long-repeats", type=int, default=500)
    args = parser.parse_args()

    file_sizes = {}
    for name in (
        "manual-overrides.json",
        "krdict-generated.json",
        "krdict-review-required.json",
    ):
        payload = (DATA_DIR / name).read_bytes()
        file_sizes[name] = {
            "json_bytes": len(payload),
            "gzip_bytes": len(gzip.compress(payload, compresslevel=9)),
        }

    load = cold_load(10)
    readings = load_base_pronunciation_readings()
    # 영어 사전의 최초 지연은 발음사전 자체와 무관하므로 full pipeline 측정 전에 준비한다.
    normalize_korean_text(NORMAL_SENTENCE)
    report = {
        "python": sys.version.split()[0],
        "runtime_entries": len(readings),
        "runtime_dict_deep_bytes": deep_size(readings),
        "file_sizes": file_sizes,
        "cold_load": load,
        "dictionary_only": {
            "normal": time_calls(
                apply_pronunciation_dictionary,
                NORMAL_SENTENCE,
                args.normal_repeats,
            ),
            "long": time_calls(
                apply_pronunciation_dictionary,
                LONG_SENTENCE,
                args.long_repeats,
            ),
        },
        "gpt_full_normalization": {
            "normal": time_calls(
                normalize_korean_text,
                NORMAL_SENTENCE,
                args.normal_repeats,
            ),
            "long": time_calls(
                normalize_korean_text,
                LONG_SENTENCE,
                args.long_repeats,
            ),
        },
        "sample_output": apply_pronunciation_dictionary(NORMAL_SENTENCE),
    }
    output = args.output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(report, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
