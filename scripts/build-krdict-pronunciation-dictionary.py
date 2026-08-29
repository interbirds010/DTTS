from __future__ import annotations

import argparse
import concurrent.futures
import gzip
import importlib.util
import json
import math
import os
import re
import sys
import threading
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from xml.etree import ElementTree as ET

PROJECT_ROOT = Path(__file__).resolve().parents[1]
POC_SCRIPT = PROJECT_ROOT / "scripts" / "krdict-pronunciation-poc.py"
STORAGE_ROOT = PROJECT_ROOT / "storage" / "krdict-analysis" / "full-dictionary"
DEFAULT_RAW = STORAGE_ROOT / "search-results.json"
DEFAULT_STATS = STORAGE_ROOT / "build-stats.json"
PRODUCT_ROOT = PROJECT_ROOT / "services" / "ai" / "data" / "pronunciation"
HANGUL_RE = re.compile(r"^[가-힣]+$")
LONG_MARK = "ː"
MAX_RESULTS_PER_REQUEST = 100
DEFAULT_REQUEST_BUDGET = 15_000
CONTEXTUAL_STABILITY_WORDS = {"물기"}


def load_poc_module():
    spec = importlib.util.spec_from_file_location("krdict_pronunciation_poc", POC_SCRIPT)
    if spec is None or spec.loader is None:
        raise RuntimeError("PoC 모듈을 불러올 수 없습니다.")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def hangul_syllables() -> list[str]:
    return [chr(codepoint) for codepoint in range(ord("가"), ord("힣") + 1)]


def expanded_pronunciations(values: list[str]) -> list[str]:
    result: list[str] = []
    for value in values:
        for part in value.split("/"):
            reading = part.strip()
            if reading and reading not in result:
                result.append(reading)
    return result


class RequestBudget:
    def __init__(self, limit: int) -> None:
        self.limit = limit
        self.count = 0
        self._lock = threading.Lock()

    def reserve(self) -> None:
        with self._lock:
            if self.count >= self.limit:
                raise RuntimeError(f"명시적 API 호출 예산 {self.limit}회를 소진했습니다.")
            self.count += 1


def request_search(poc, key: str, prefix: str, start: int, timeout: float, budget: RequestBudget):
    budget.reserve()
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
            "start": str(start),
            "num": str(MAX_RESULTS_PER_REQUEST),
        },
        timeout,
    )
    return poc.parse_search(root)


def fetch_prefix(
    poc,
    key: str,
    prefix: str,
    timeout: float,
    budget: RequestBudget,
    retries: int,
) -> dict[str, object]:
    def request_with_retry(start: int):
        last_error: Exception | None = None
        for attempt in range(retries + 1):
            try:
                return request_search(poc, key, prefix, start, timeout, budget)
            except (RuntimeError, ET.ParseError, TimeoutError) as exc:
                last_error = exc
                if attempt < retries:
                    time.sleep(0.3 * (attempt + 1))
        raise RuntimeError(f"접두어 {prefix!r} 조회 실패: {last_error}")

    first = request_with_retry(1)
    total = int(first["total"])
    items = list(first["items"])
    for page_number in range(2, math.ceil(total / MAX_RESULTS_PER_REQUEST) + 1):
        page = request_with_retry(page_number)
        items.extend(page["items"])
    if len(items) != total:
        raise RuntimeError(f"접두어 {prefix!r} 결과 누락: total={total}, items={len(items)}")
    return {"prefix": prefix, "total": total, "items": items}


def load_checkpoint(path: Path) -> dict[str, object]:
    if not path.exists():
        return {"schema_version": 1, "completed_prefixes": {}, "items": []}
    return json.loads(path.read_text(encoding="utf-8"))


def write_checkpoint(
    path: Path,
    completed: dict[str, int],
    items: list[dict[str, object]],
    requests_this_run: int,
    requests_total: int,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema_version": 1,
        "updated_at": utc_now(),
        "source": "국립국어원 한국어기초사전 Open API",
        "request_count_this_run": requests_this_run,
        "request_count_total": requests_total,
        "completed_prefixes": completed,
        "items": items,
    }
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)


def provenance_entry(item: dict[str, object]) -> dict[str, object]:
    return {
        "word": str(item.get("word") or ""),
        "target_code": str(item.get("target_code") or ""),
        "sup_no": str(item.get("sup_no") or "0") or "0",
        "pos": str(item.get("pos") or ""),
        "raw_pronunciations": expanded_pronunciations(
            [str(value) for value in item.get("pronunciations", [])]
        ),
    }


def classify_entries(
    items: list[dict[str, object]],
) -> tuple[list[dict[str, object]], list[dict[str, object]], Counter[str]]:
    word_counts = Counter(str(item.get("word") or "") for item in items)
    generated: list[dict[str, object]] = []
    review: list[dict[str, object]] = []
    reasons: Counter[str] = Counter()

    for item in items:
        base = provenance_entry(item)
        word = str(base["word"])
        pronunciations = list(base["raw_pronunciations"])
        pos = str(base["pos"])
        sup_no = str(base["sup_no"])
        reason_codes: list[str] = []

        if not pronunciations:
            reasons["no_pronunciation"] += 1
            continue
        if len(pronunciations) > 1:
            reason_codes.append("multiple_pronunciations")
        if any(LONG_MARK in value for value in pronunciations):
            reason_codes.append("long_mark")
        if word_counts[word] > 1 or sup_no != "0":
            reason_codes.append("homograph")

        normalized = pronunciations[0].replace(LONG_MARK, "")
        if normalized == word and not reason_codes:
            reasons["same_as_word"] += 1
            continue
        if not HANGUL_RE.fullmatch(word) or any(
            not HANGUL_RE.fullmatch(value.replace(LONG_MARK, "")) for value in pronunciations
        ):
            reasons["non_plain_hangul"] += 1
            continue
        if pos != "명사":
            reason_codes.append("context_or_inflection_risk")
        if len(word) == 1:
            reason_codes.append("short_token_ambiguity")
        if word in CONTEXTUAL_STABILITY_WORDS:
            reason_codes.append("contextual_stability_rule")

        if reason_codes:
            record = {
                **base,
                "selected_reading": None,
                "normalization_flags": ["preserve_raw_long_mark"]
                if any(LONG_MARK in value for value in pronunciations)
                else [],
                "review_status": "required",
                "reason_codes": list(dict.fromkeys(reason_codes)),
            }
            review.append(record)
            for reason in record["reason_codes"]:
                reasons[str(reason)] += 1
            continue

        if len(pronunciations) == 1 and normalized != word:
            generated.append(
                {
                    **base,
                    "selected_reading": normalized,
                    "normalization_flags": [],
                    "review_status": "approved_automatic",
                }
            )
            reasons["approved_automatic"] += 1
        else:
            reasons["not_actionable"] += 1

    def sort_key(value: dict[str, object]) -> tuple[str, str]:
        return str(value["word"]), str(value["target_code"])

    generated.sort(key=sort_key)
    review.sort(key=sort_key)
    return generated, review, reasons


def common_meta(kind: str, count: int) -> dict[str, object]:
    return {
        "schema_version": 1,
        "kind": kind,
        "entry_count": count,
        "generated_at": utc_now(),
        "source": {
            "name": "국립국어원 한국어기초사전",
            "url": "https://krdict.korean.go.kr",
            "copyright_policy_url": (
                "https://krdict.korean.go.kr/kor/kboardPolicy/copyRightTermsInfo"
            ),
            "license": "CC BY-SA 2.0 KR",
            "license_url": "https://creativecommons.org/licenses/by-sa/2.0/kr/",
        },
        "transformations": [
            "발음 필드 선별",
            "자동 안전성 분류",
            "원본 발음의 장음 기호 보존",
            "TTS용 selected_reading 생성 시 장음 기호 제거",
        ],
        "distribution_scope": {
            "full_api_responses_included": False,
            "multimedia_included": False,
            "description": "제품 실행에 필요한 최소 발음 필드와 출처 식별자만 포함",
        },
        "collection_scope": {
            "method": "완성형 한글 첫 음절 11,172개에 대한 접두 검색 및 전 페이지 수집",
            "pagination": "start는 1부터 시작하는 페이지 번호, num은 페이지 크기 100",
            "excluded_prefixes": "숫자, Latin 문자, 기호로 시작하는 표제어",
            "impact": (
                "자동 후보는 순수 한글 조건이므로 영향이 없으나 검토 파일은 사전 전체 B 목록이 아님"
            ),
        },
    }


def write_product_json(
    path: Path, meta: dict[str, object], entries: list[dict[str, object]]
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"_meta": meta, "entries": entries}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def build_product_files(items: list[dict[str, object]]) -> dict[str, object]:
    generated, review, reasons = classify_entries(items)
    write_product_json(
        PRODUCT_ROOT / "manual-overrides.json",
        {
            "schema_version": 1,
            "kind": "dtts_manual_overrides",
            "entry_count": 1,
            "license": "DTTS project data",
        },
        [
            {
                "word": "자장면",
                "selected_reading": "짜장면",
                "match": "token_with_particle",
                "note": "관용 대체 표기 수동 보정",
            },
        ],
    )
    write_product_json(
        PRODUCT_ROOT / "krdict-generated.json",
        common_meta("krdict_generated_approved", len(generated)),
        generated,
    )
    write_product_json(
        PRODUCT_ROOT / "krdict-review-required.json",
        common_meta("krdict_review_required", len(review)),
        review,
    )
    return {
        "generated_count": len(generated),
        "review_count": len(review),
        "reasons": dict(sorted(reasons.items())),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="한국어기초사전 로컬 발음사전 생성")
    parser.add_argument("--raw-output", type=Path, default=DEFAULT_RAW)
    parser.add_argument("--stats-output", type=Path, default=DEFAULT_STATS)
    parser.add_argument("--request-budget", type=int, default=DEFAULT_REQUEST_BUDGET)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--timeout", type=float, default=20.0)
    parser.add_argument("--retries", type=int, default=2)
    parser.add_argument("--checkpoint-every", type=int, default=200)
    parser.add_argument(
        "--build-only",
        action="store_true",
        help="기존 storage 수집본으로 제품 JSON만 다시 만듭니다.",
    )
    args = parser.parse_args()

    poc = None
    key = ""
    if not args.build_only:
        poc = load_poc_module()
        poc.load_root_env()
        key = os.environ.get("KRDICT_API_KEY", "").strip()
        if not re.fullmatch(r"[0-9A-Fa-f]{32}", key):
            print("루트 .env의 KRDICT_API_KEY 설정을 확인해 주세요.", file=sys.stderr)
            return 2

    raw_path = args.raw_output.resolve()
    checkpoint = load_checkpoint(raw_path)
    previous_request_count = int(
        checkpoint.get("request_count_total", checkpoint.get("request_count_this_run", 0))
    )
    completed = {str(k): int(v) for k, v in dict(checkpoint.get("completed_prefixes", {})).items()}
    items = list(checkpoint.get("items", []))
    budget = RequestBudget(args.request_budget)

    if not args.build_only:
        item_counts = Counter(
            str(item.get("word") or "")[:1] for item in items if str(item.get("word") or "")
        )
        incomplete_prefixes = {
            prefix for prefix, total in completed.items() if item_counts[prefix] != total
        }
        if incomplete_prefixes:
            items = [
                item for item in items if str(item.get("word") or "")[:1] not in incomplete_prefixes
            ]
            for prefix in incomplete_prefixes:
                completed.pop(prefix, None)
        pending = [prefix for prefix in hangul_syllables() if prefix not in completed]
        try:
            with concurrent.futures.ThreadPoolExecutor(
                max_workers=max(1, args.workers)
            ) as executor:
                futures = {
                    executor.submit(
                        fetch_prefix, poc, key, prefix, args.timeout, budget, args.retries
                    ): prefix
                    for prefix in pending
                }
                since_checkpoint = 0
                for future in concurrent.futures.as_completed(futures):
                    result = future.result()
                    prefix = str(result["prefix"])
                    completed[prefix] = int(result["total"])
                    items.extend(result["items"])
                    since_checkpoint += 1
                    if since_checkpoint >= args.checkpoint_every:
                        write_checkpoint(
                            raw_path,
                            completed,
                            items,
                            budget.count,
                            previous_request_count + budget.count,
                        )
                        since_checkpoint = 0
        except Exception as exc:
            write_checkpoint(
                raw_path,
                completed,
                items,
                budget.count,
                previous_request_count + budget.count,
            )
            print(f"수집 중단(체크포인트 저장됨): {exc}", file=sys.stderr)
            return 1
        write_checkpoint(
            raw_path,
            completed,
            items,
            budget.count,
            previous_request_count + budget.count,
        )

    unique_by_target: dict[str, dict[str, object]] = {}
    missing_target = 0
    duplicate_target = 0
    for item in items:
        target_code = str(item.get("target_code") or "")
        if not target_code:
            missing_target += 1
            continue
        if target_code in unique_by_target:
            duplicate_target += 1
        unique_by_target[target_code] = item
    unique_items = list(unique_by_target.values())
    build = build_product_files(unique_items)

    sizes: dict[str, dict[str, int]] = {}
    for name in ("manual-overrides.json", "krdict-generated.json", "krdict-review-required.json"):
        payload = (PRODUCT_ROOT / name).read_bytes()
        sizes[name] = {
            "json_bytes": len(payload),
            "gzip_bytes": len(gzip.compress(payload, compresslevel=9)),
        }
    stats = {
        "schema_version": 1,
        "finished_at": utc_now(),
        "request_budget": args.request_budget,
        "request_count_this_run": budget.count,
        "collection_request_count": previous_request_count + budget.count,
        "hangul_prefixes_expected": len(hangul_syllables()),
        "hangul_prefixes_completed": len(completed),
        "collection_scope": {
            "method": "완성형 한글 첫 음절 접두 검색",
            "pagination": "start=page_number, num=100",
            "excluded_prefixes": ["number", "latin", "symbol"],
        },
        "reported_item_total": sum(completed.values()),
        "raw_item_count": len(items),
        "unique_target_count": len(unique_items),
        "duplicate_target_count": duplicate_target,
        "missing_target_count": missing_target,
        **build,
        "file_sizes": sizes,
    }
    args.stats_output.resolve().parent.mkdir(parents=True, exist_ok=True)
    args.stats_output.resolve().write_text(
        json.dumps(stats, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(
        f"발음사전 생성 완료: API {budget.count}회, 고유 항목 {len(unique_items)}개, "
        f"자동 {build['generated_count']}개, 검토 {build['review_count']}개"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
