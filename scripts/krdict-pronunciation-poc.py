from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from xml.etree import ElementTree as ET

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT = PROJECT_ROOT / "storage" / "krdict-poc" / "responses.json"
SEARCH_ENDPOINT = "https://krdict.korean.go.kr/api/search"
VIEW_ENDPOINT = "https://krdict.korean.go.kr/api/view"
ALLOWED_WORDS = ("자장면", "국립", "효과")
MAX_DETAIL_REQUESTS = 10


def load_root_env() -> None:
    """루트 .env를 읽되 이미 설정된 프로세스 환경 변수는 덮어쓰지 않습니다."""
    env_path = PROJECT_ROOT / ".env"
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        name = name.strip()
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
            value = value[1:-1]
        os.environ.setdefault(name, value)


def request_xml(endpoint: str, params: dict[str, str], timeout: float) -> ET.Element:
    url = f"{endpoint}?{urllib.parse.urlencode(params)}"
    request = urllib.request.Request(url, headers={"User-Agent": "DTTS-krdict-poc/1.0"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = response.read()
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"한국어기초사전 API HTTP 오류: {exc.code}") from None
    except urllib.error.URLError as exc:
        raise RuntimeError(f"한국어기초사전 API 연결 실패: {exc.reason}") from None

    root = ET.fromstring(payload)
    if root.tag == "error":
        code = root.findtext("error_code", default="unknown")
        message = root.findtext("message", default="API error")
        raise RuntimeError(f"한국어기초사전 API 오류 {code}: {message}")
    return root


def texts(parent: ET.Element | None, path: str) -> list[str]:
    if parent is None:
        return []
    return [node.text.strip() for node in parent.findall(path) if node.text and node.text.strip()]


def parse_search(root: ET.Element) -> dict[str, object]:
    items: list[dict[str, object]] = []
    for item in root.findall("item"):
        items.append(
            {
                "target_code": item.findtext("target_code"),
                "word": item.findtext("word"),
                "sup_no": item.findtext("sup_no"),
                "origin": item.findtext("origin"),
                "pronunciations": texts(item, "pronunciation"),
                "pos": item.findtext("pos"),
                "link": item.findtext("link"),
            }
        )
    return {
        "total": int(root.findtext("total", default="0")),
        "start": int(root.findtext("start", default="1")),
        "num": int(root.findtext("num", default="0")),
        "items": items,
    }


def parse_detail(root: ET.Element) -> dict[str, object]:
    item = root.find("item")
    word_info = item.find("word_info") if item is not None else None
    conjugations: list[dict[str, object]] = []
    abbreviations: list[dict[str, object]] = []
    if word_info is not None:
        for info in word_info.findall("conju_info"):
            for value in info.findall("conjugation_info"):
                conjugations.append(
                    {
                        "form": value.findtext("conjugation"),
                        "pronunciations": texts(value, "pronunciation_info/pronunciation"),
                    }
                )
        for info in word_info.findall("abbreviation_info"):
            abbreviations.append(
                {
                    "form": info.findtext("abbreviation"),
                    "pronunciations": texts(info, "pronunciation_info/pronunciation"),
                }
            )
    return {
        "target_code": item.findtext("target_code") if item is not None else None,
        "word": word_info.findtext("word") if word_info is not None else None,
        "sup_no": word_info.findtext("sup_no") if word_info is not None else None,
        "pronunciations": texts(word_info, "pronunciation_info/pronunciation"),
        "conjugations": conjugations,
        "abbreviations": abbreviations,
    }


def build_report(key: str, words: list[str], timeout: float) -> dict[str, object]:
    searches: dict[str, object] = {}
    details: list[dict[str, object]] = []
    detail_requests = 0
    for word in words:
        search_root = request_xml(
            SEARCH_ENDPOINT,
            {
                "key": key,
                "q": word,
                "part": "word",
                "advanced": "y",
                "target": "1",
                "method": "exact",
                "translated": "n",
                "start": "1",
                "num": "10",
            },
            timeout,
        )
        parsed = parse_search(search_root)
        searches[word] = parsed
        for item in parsed["items"]:  # type: ignore[index]
            if item["word"] != word or not item["target_code"]:  # type: ignore[index]
                continue
            if detail_requests >= MAX_DETAIL_REQUESTS:
                break
            detail_root = request_xml(
                VIEW_ENDPOINT,
                {
                    "key": key,
                    "method": "target_code",
                    "q": str(item["target_code"]),  # type: ignore[index]
                    "translated": "n",
                },
                timeout,
            )
            details.append(parse_detail(detail_root))
            detail_requests += 1

    return {
        "schema_version": 1,
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "source": {
            "name": "국립국어원 한국어기초사전",
            "url": "https://krdict.korean.go.kr",
            "license": "CC BY-SA 2.0 KR",
            "license_url": (
                "https://krdict.korean.go.kr/kor/kboardPolicy/copyRightTermsInfo"
            ),
        },
        "request_summary": {
            "words": words,
            "search_requests": len(words),
            "detail_requests": detail_requests,
        },
        "searches": searches,
        "details": details,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="한국어기초사전 발음 필드 소량 조회 PoC (허용 단어만 조회)"
    )
    parser.add_argument("--words", nargs="+", default=list(ALLOWED_WORDS))
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--timeout", type=float, default=15.0)
    args = parser.parse_args()

    invalid_words = sorted(set(args.words) - set(ALLOWED_WORDS))
    if invalid_words:
        parser.error(f"PoC 허용 단어가 아닙니다: {', '.join(invalid_words)}")

    load_root_env()
    key = os.environ.get("KRDICT_API_KEY", "").strip()
    if not key:
        print("루트 .env에 KRDICT_API_KEY를 설정한 뒤 다시 실행해 주세요.", file=sys.stderr)
        return 2
    if not re.fullmatch(r"[0-9A-Fa-f]{32}", key):
        print("KRDICT_API_KEY 형식이 올바르지 않습니다(32자리 16진수 필요).", file=sys.stderr)
        return 2

    try:
        report = build_report(key, list(dict.fromkeys(args.words)), args.timeout)
    except (RuntimeError, ET.ParseError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    output = args.output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    summary = report["request_summary"]
    print(
        f"PoC 완료: 검색 {summary['search_requests']}회, "
        f"상세 {summary['detail_requests']}회 -> {output}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
