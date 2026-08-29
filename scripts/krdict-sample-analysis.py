from __future__ import annotations

import argparse
import gzip
import importlib.util
import json
import os
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
POC_SCRIPT = PROJECT_ROOT / "scripts" / "krdict-pronunciation-poc.py"
DEFAULT_OUTPUT = PROJECT_ROOT / "storage" / "krdict-analysis" / "sample-analysis.json"

# 서로 다른 초성과 세 모음을 고르게 사용한다. 첫 단계는 14개, 두 번째 단계는 42개
# 접두 검색으로 확장한다. 전체 사전을 순회하는 수집기가 아니라 분포를 보는 제한 표본이다.
INITIALS = ("ㄱ", "ㄴ", "ㄷ", "ㄹ", "ㅁ", "ㅂ", "ㅅ", "ㅇ", "ㅈ", "ㅊ", "ㅋ", "ㅌ", "ㅍ", "ㅎ")
PREFIX_ROWS = {
    "ㅏ": ("가", "나", "다", "라", "마", "바", "사", "아", "자", "차", "카", "타", "파", "하"),
    "ㅓ": ("거", "너", "더", "러", "머", "버", "서", "어", "저", "처", "커", "터", "퍼", "허"),
    "ㅗ": ("고", "노", "도", "로", "모", "보", "소", "오", "조", "초", "코", "토", "포", "호"),
}
HANGUL_WORD_RE = re.compile(r"^[가-힣]+$")
LONG_MARK = "ː"


def load_poc_module():
    spec = importlib.util.spec_from_file_location("krdict_pronunciation_poc", POC_SCRIPT)
    if spec is None or spec.loader is None:
        raise RuntimeError("PoC 모듈을 불러올 수 없습니다.")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def expanded_pronunciations(values: list[str]) -> list[str]:
    result: list[str] = []
    for value in values:
        for part in value.split("/"):
            part = part.strip()
            if part and part not in result:
                result.append(part)
    return result


def classify(item: dict[str, object], same_word_count: int) -> tuple[str, str]:
    word = str(item.get("word") or "")
    raw = [str(value) for value in item.get("pronunciations", [])]
    pronunciations = expanded_pronunciations(raw)
    pos = str(item.get("pos") or "")
    sup_no = str(item.get("sup_no") or "0")

    if not pronunciations:
        return "C", "no_pronunciation"
    if len(pronunciations) > 1:
        return "B", "multiple_pronunciations"
    pronunciation = pronunciations[0]
    if pronunciation == word:
        return "C", "same_as_word"
    if LONG_MARK in pronunciation:
        return "B", "long_mark"
    if not HANGUL_WORD_RE.fullmatch(word) or not HANGUL_WORD_RE.fullmatch(pronunciation):
        return "C", "non_plain_hangul"
    if same_word_count > 1 or sup_no not in {"", "0"}:
        return "B", "homograph"
    if pos != "명사":
        return "B", "context_or_inflection_risk"
    return "A", "single_changed_low_risk"


def summarize(items: list[dict[str, object]], request_count: int) -> dict[str, object]:
    word_counts = Counter(str(item.get("word") or "") for item in items)
    categories: Counter[str] = Counter()
    reasons: Counter[str] = Counter()
    records: list[dict[str, object]] = []
    for item in items:
        category, reason = classify(item, word_counts[str(item.get("word") or "")])
        categories[category] += 1
        reasons[reason] += 1
        records.append(
            {
                "target_code": item.get("target_code"),
                "word": item.get("word"),
                "sup_no": item.get("sup_no"),
                "pos": item.get("pos"),
                "pronunciations": item.get("pronunciations", []),
                "category": category,
                "reason": reason,
            }
        )

    total = len(records)
    with_pronunciation = total - reasons["no_pronunciation"]
    changed = sum(
        count
        for reason, count in reasons.items()
        if reason not in {"no_pronunciation", "same_as_word"}
    )
    minimal = {
        str(record["word"]): expanded_pronunciations(
            [str(value) for value in record["pronunciations"]]
        )[0]
        for record in records
        if record["category"] == "A"
    }
    compact = json.dumps(minimal, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return {
        "request_count": request_count,
        "item_count": total,
        "unique_word_count": len(word_counts),
        "with_pronunciation": with_pronunciation,
        "changed_pronunciation": changed,
        "categories": dict(sorted(categories.items())),
        "reasons": dict(sorted(reasons.items())),
        "automatic_minimal_json_bytes": len(compact),
        "automatic_minimal_gzip_bytes": len(gzip.compress(compact, compresslevel=9)),
        "records": records,
    }


def fetch_prefix(poc, key: str, prefix: str, timeout: float) -> list[dict[str, object]]:
    root = poc.request_xml(
        poc.SEARCH_ENDPOINT,
        {
            "key": key,
            "q": prefix,
            "part": "word",
            "advanced": "y",
            "target": "1",
            "method": "start",
            "translated": "n",
            "start": "1",
            "num": "100",
        },
        timeout,
    )
    return poc.parse_search(root)["items"]


def main() -> int:
    parser = argparse.ArgumentParser(description="한국어기초사전 발음 후보 단계형 표본 통계")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--timeout", type=float, default=20.0)
    parser.add_argument(
        "--stage",
        choices=("small", "expanded"),
        default="expanded",
        help="small은 14회, expanded는 누적 42회 검색합니다.",
    )
    args = parser.parse_args()

    poc = load_poc_module()
    poc.load_root_env()
    key = os.environ.get("KRDICT_API_KEY", "").strip()
    if not re.fullmatch(r"[0-9A-Fa-f]{32}", key):
        print("루트 .env의 KRDICT_API_KEY 설정을 확인해 주세요.", file=sys.stderr)
        return 2

    rows = ["ㅏ"] if args.stage == "small" else ["ㅏ", "ㅓ", "ㅗ"]
    stage_items: dict[str, list[dict[str, object]]] = defaultdict(list)
    requests = 0
    try:
        for row in rows:
            for prefix in PREFIX_ROWS[row]:
                stage_items[row].extend(fetch_prefix(poc, key, prefix, args.timeout))
                requests += 1
    except Exception as exc:
        # request_xml은 인증키와 요청 URL을 예외에 포함하지 않는다.
        print(f"표본 수집 실패: {exc}", file=sys.stderr)
        return 1

    first = summarize(stage_items["ㅏ"], len(PREFIX_ROWS["ㅏ"]))
    all_items = [item for row in rows for item in stage_items[row]]
    expanded = summarize(all_items, requests)
    report = {
        "schema_version": 1,
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "source": "국립국어원 한국어기초사전 Open API",
        "sampling": {
            "method": "14 initial consonants x selected medial-vowel prefix, first 100 results",
            "stage_1_prefixes": list(PREFIX_ROWS["ㅏ"]),
            "stage_2_added_prefixes": (
                list(PREFIX_ROWS["ㅓ"] + PREFIX_ROWS["ㅗ"]) if args.stage == "expanded" else []
            ),
            "bias_warning": "접두어별 첫 100건의 결정적 표본이며 전체 사전의 무작위 표본이 아니다.",
        },
        "stage_1": first,
        "stage_2": expanded if args.stage == "expanded" else None,
    }
    output = args.output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    stats = expanded
    print(
        "표본 분석 완료: "
        f"API {requests}회, 항목 {stats['item_count']}개, "
        f"A {stats['categories'].get('A', 0)} / "
        f"B {stats['categories'].get('B', 0)} / "
        f"C {stats['categories'].get('C', 0)} -> {output}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
