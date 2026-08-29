from __future__ import annotations

import json
import re
from collections.abc import Mapping
from functools import lru_cache
from pathlib import Path

_PRONUNCIATION_DATA_DIR = Path(__file__).resolve().parents[2] / "data" / "pronunciation"
_HANGUL_TOKEN_PATTERN = re.compile(r"[가-힣]+")

# 긴 조사를 먼저 검사해 한 토큰에서 조사 하나만 분리합니다. 이 목록은 형태소
# 분석기가 아니라 사전 표제어 뒤에 붙는 흔한 조사만 처리하는 보수적인 경계입니다.
_KOREAN_PARTICLES = tuple(
    sorted(
        {
            "으로부터",
            "에게서",
            "한테서",
            "으로써",
            "으로서",
            "께서",
            "에게",
            "한테",
            "에서",
            "으로",
            "부터",
            "까지",
            "보다",
            "처럼",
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
            "과",
            "와",
        },
        key=len,
        reverse=True,
    )
)


def _load_entries(path: Path) -> dict[str, str]:
    if not path.is_file():
        raise FileNotFoundError(f"필수 발음사전 파일을 찾지 못했습니다: {path}")
    payload = json.loads(path.read_text(encoding="utf-8-sig"))
    entries = payload.get("entries", [])
    if not isinstance(entries, list):
        raise ValueError(f"발음사전 entries가 배열이 아닙니다: {path}")

    readings: dict[str, str] = {}
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError(f"발음사전 항목이 객체가 아닙니다: {path}")
        word = entry.get("word")
        reading = entry.get("selected_reading")
        if (
            not isinstance(word, str)
            or not word
            or not isinstance(reading, str)
            or not reading
        ):
            raise ValueError(f"word/selected_reading이 유효하지 않습니다: {path}")
        if not _HANGUL_TOKEN_PATTERN.fullmatch(word):
            raise ValueError(f"발음사전 표제어는 완성형 한글이어야 합니다: {word}")
        if "ː" in reading:
            raise ValueError(
                f"selected_reading에는 장음 기호를 포함할 수 없습니다: {word}"
            )
        readings[word] = reading
    return readings


@lru_cache(maxsize=1)
def load_base_pronunciation_readings() -> dict[str, str]:
    """KRDict보다 DTTS 수동 예외가 우선하는 기본 사전을 한 번만 로드합니다."""
    readings = _load_entries(_PRONUNCIATION_DATA_DIR / "krdict-generated.json")
    readings.update(_load_entries(_PRONUNCIATION_DATA_DIR / "manual-overrides.json"))
    return readings


def effective_pronunciation_readings(
    user_overrides: Mapping[str, str] | None = None,
) -> Mapping[str, str]:
    """향후 사용자 사전이 기본 사전을 덮어쓸 수 있는 우선순위 map을 만듭니다."""
    base_readings = load_base_pronunciation_readings()
    if not user_overrides:
        return base_readings
    readings = base_readings.copy()
    readings.update(user_overrides)
    return readings


def _replace_hangul_token(match: re.Match[str], readings: Mapping[str, str]) -> str:
    token = match.group(0)
    exact = readings.get(token)
    if exact is not None:
        return exact

    for particle in _KOREAN_PARTICLES:
        if not token.endswith(particle) or len(token) <= len(particle):
            continue
        stem = token[: -len(particle)]
        reading = readings.get(stem)
        if reading is not None:
            return f"{reading}{particle}"
    return token


def apply_pronunciation_dictionary(
    text: str,
    *,
    user_overrides: Mapping[str, str] | None = None,
) -> str:
    """한글 토큰을 한 번 스캔해 사전 치환하며 출력에 재귀 적용하지 않습니다."""
    readings = effective_pronunciation_readings(user_overrides)
    if not readings or not _HANGUL_TOKEN_PATTERN.search(text):
        return text
    return _HANGUL_TOKEN_PATTERN.sub(
        lambda match: _replace_hangul_token(match, readings), text
    )
