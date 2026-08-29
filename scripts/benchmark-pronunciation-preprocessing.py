"""대규모 로컬 발음사전의 DTTS 전처리 비용을 재현 가능하게 측정합니다.

제품 런타임 코드를 import하거나 변경하지 않으며, 합성 데이터는 메모리에서만
만듭니다. 결과에는 JSON/gzip 크기, Python dict 메모리, 로드 시간과
문장 단위 치환 시간이 포함됩니다.
"""

from __future__ import annotations

import argparse
import gc
import gzip
import json
import re
import statistics
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field

HANGUL_BASE = 0xAC00
HANGUL_COUNT = 11_172
PARTICLES = (
    "으로부터",
    "에게서",
    "한테서",
    "으로써",
    "으로서",
    "부터",
    "까지",
    "처럼",
    "보다",
    "에게",
    "한테",
    "께서",
    "으로",
    "와",
    "과",
    "은",
    "는",
    "이",
    "가",
    "을",
    "를",
    "도",
    "만",
    "에",
    "의",
    "로",
)
PARTICLE_SET = frozenset(PARTICLES)
HANGUL_TOKEN_RE = re.compile(r"[가-힣]+")


def _hangul_word(index: int, *, offset: int = 0) -> str:
    """인덱스마다 고유한 4음절 한글 키를 만듭니다."""
    value = index
    syllables: list[str] = []
    for position in range(4):
        syllable = (value % HANGUL_COUNT + offset + position * 997) % HANGUL_COUNT
        syllables.append(chr(HANGUL_BASE + syllable))
        value //= HANGUL_COUNT
    return "".join(syllables)


def build_readings(size: int) -> dict[str, str]:
    return {
        _hangul_word(index): _hangul_word(index, offset=37)
        for index in range(size)
    }


def deep_size(value: object) -> int:
    """공유 객체를 중복 계산하지 않는 대략적인 Python heap 크기입니다."""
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
        elif isinstance(item, TrieNode):
            total += visit(item.children) + visit(item.reading)
        return total

    return visit(value)


def token_dict_replace(text: str, readings: dict[str, str]) -> str:
    """한글 토큰을 한 번 훑고 exact lookup 또는 조사 1개를 분리합니다."""

    def replace(match: re.Match[str]) -> str:
        token = match.group(0)
        direct = readings.get(token)
        if direct is not None:
            return direct
        for particle in PARTICLES:
            if token.endswith(particle):
                stem = token[: -len(particle)]
                reading = readings.get(stem)
                if reading is not None:
                    return f"{reading}{particle}"
        return token

    return HANGUL_TOKEN_RE.sub(replace, text)


@dataclass(slots=True)
class TrieNode:
    children: dict[str, TrieNode] = field(default_factory=dict)
    reading: str | None = None


def build_trie(readings: dict[str, str]) -> TrieNode:
    root = TrieNode()
    for source, reading in readings.items():
        node = root
        for syllable in source:
            node = node.children.setdefault(syllable, TrieNode())
        node.reading = reading
    return root


def trie_replace(text: str, root: TrieNode) -> str:
    """토큰의 최장 사전 접두사를 찾고 나머지가 조사일 때만 치환합니다."""

    def replace(match: re.Match[str]) -> str:
        token = match.group(0)
        node = root
        candidates: list[tuple[int, str]] = []
        for index, syllable in enumerate(token, start=1):
            node = node.children.get(syllable)
            if node is None:
                break
            if node.reading is not None:
                candidates.append((index, node.reading))
        for end, reading in reversed(candidates):
            remainder = token[end:]
            if not remainder or remainder in PARTICLE_SET:
                return f"{reading}{remainder}"
        return token

    return HANGUL_TOKEN_RE.sub(replace, text)


def sequential_regex_replace(text: str, readings: dict[str, str]) -> str:
    """현재 소수 하드코딩 규칙을 수만 건으로 그대로 확장한 비교 기준입니다."""
    result = text
    particle = "|".join(map(re.escape, PARTICLES))
    for source, reading in readings.items():
        result = re.sub(
            rf"(?<![가-힣]){re.escape(source)}(?P<p>{particle})?(?![가-힣])",
            lambda match, replacement=reading: f"{replacement}{match.group('p') or ''}",
            result,
        )
    return result


def make_sentences(readings: dict[str, str], count: int) -> list[str]:
    keys = list(readings)
    sentences: list[str] = []
    for index in range(count):
        selected = [keys[(index * 7919 + step * 101) % len(keys)] for step in range(4)]
        sentences.append(
            f"오늘은 {selected[0]}을 확인하고 {selected[1]}도 읽습니다. "
            f"일반문장은 유지하며 {selected[2]}으로 {selected[3]}까지 비교합니다."
        )
    return sentences


def timed_load(payload: bytes, repeats: int = 5) -> tuple[dict[str, str], float]:
    measurements: list[float] = []
    parsed: dict[str, str] = {}
    for _ in range(repeats):
        gc.collect()
        started = time.perf_counter_ns()
        parsed = json.loads(payload)
        measurements.append((time.perf_counter_ns() - started) / 1_000_000)
    return parsed, statistics.median(measurements)


def timed_sentences(
    transform: Callable[[str], str], sentences: list[str], repeats: int
) -> dict[str, float]:
    # 첫 실행의 정규식 캐시/바이트코드 준비 비용을 측정에서 분리합니다.
    for sentence in sentences[: min(10, len(sentences))]:
        transform(sentence)
    samples_ms: list[float] = []
    checksum = 0
    for _ in range(repeats):
        for sentence in sentences:
            started = time.perf_counter_ns()
            output = transform(sentence)
            samples_ms.append((time.perf_counter_ns() - started) / 1_000_000)
            checksum += len(output)
    ordered = sorted(samples_ms)
    p95_index = min(len(ordered) - 1, int(len(ordered) * 0.95))
    return {
        "sentence_count": len(samples_ms),
        "mean_ms": round(statistics.fmean(samples_ms), 6),
        "median_ms": round(statistics.median(samples_ms), 6),
        "p95_ms": round(ordered[p95_index], 6),
        "sentences_per_second": round(1000 / statistics.fmean(samples_ms), 1),
        "checksum": checksum,
    }


def benchmark(size: int, sentence_count: int, repeats: int) -> dict[str, object]:
    source = build_readings(size)
    compact_json = json.dumps(
        source, ensure_ascii=False, separators=(",", ":")
    ).encode("utf-8")
    compressed = gzip.compress(compact_json, compresslevel=9, mtime=0)
    readings, load_ms = timed_load(compact_json)
    sentences = make_sentences(readings, sentence_count)

    trie_started = time.perf_counter_ns()
    trie = build_trie(readings)
    trie_build_ms = (time.perf_counter_ns() - trie_started) / 1_000_000

    expected = token_dict_replace(sentences[0], readings)
    if trie_replace(sentences[0], trie) != expected:
        raise RuntimeError("token+dict와 trie 결과가 일치하지 않습니다.")

    # 순차 정규식은 패턴 컴파일까지 O(사전 크기 × 문장 수)입니다. 전체 10만 건을
    # 반복 실행하지 않고 1천 건을 실측한 뒤 선형 환산해 위험을 확인합니다.
    regex_sample_size = min(size, 1_000)
    regex_readings = dict(list(readings.items())[:regex_sample_size])
    regex_sentences = make_sentences(regex_readings, 3)
    regex_expected = token_dict_replace(regex_sentences[0], regex_readings)
    regex_result = timed_sentences(
        lambda text: sequential_regex_replace(text, regex_readings), regex_sentences, 1
    )
    regex_result["sample_dictionary_entries"] = regex_sample_size
    regex_result["estimated_full_dictionary_mean_ms"] = round(
        float(regex_result["mean_ms"]) * size / regex_sample_size, 3
    )
    if sequential_regex_replace(regex_sentences[0], regex_readings) != regex_expected:
        raise RuntimeError("token+dict와 순차 정규식 결과가 일치하지 않습니다.")

    return {
        "entries": size,
        "compact_json_bytes": len(compact_json),
        "gzip_bytes": len(compressed),
        "python_dict_deep_bytes": deep_size(readings),
        "json_load_median_ms": round(load_ms, 3),
        "trie_build_ms": round(trie_build_ms, 3),
        "trie_deep_bytes": deep_size(trie),
        "token_dict": timed_sentences(
            lambda text: token_dict_replace(text, readings), sentences, repeats
        ),
        "trie": timed_sentences(lambda text: trie_replace(text, trie), sentences, repeats),
        "sequential_regex": regex_result,
        "sentence_shape": "약 70자, 사전 적중 4개(조사 포함), 미적중 토큰 포함",
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sizes", nargs="+", type=int, default=[10_000, 50_000, 100_000])
    parser.add_argument("--sentences", type=int, default=300)
    parser.add_argument("--repeats", type=int, default=10)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    result = {
        "python": sys.version.split()[0],
        "platform": sys.platform,
        "method": "synthetic 4-syllable Hangul source -> reading",
        "particles": list(PARTICLES),
        "runs": [
            benchmark(size, args.sentences, args.repeats) for size in args.sizes
        ],
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
