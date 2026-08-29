from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache

from .models import EmotionId


@dataclass(frozen=True)
class InferencePreset:
    top_k: int
    top_p: float
    temperature: float
    repetition_penalty: float


_PRESETS = {
    EmotionId.NORMAL: InferencePreset(5, 0.86, 0.68, 1.22),
    EmotionId.HAPPY: InferencePreset(15, 0.92, 0.88, 1.20),
    EmotionId.SAD: InferencePreset(10, 0.90, 0.76, 1.24),
    EmotionId.ANGRY: InferencePreset(12, 0.90, 0.82, 1.20),
}

_STRONG_PRESETS = {
    EmotionId.HAPPY: InferencePreset(20, 0.95, 0.94, 1.18),
    EmotionId.SAD: InferencePreset(8, 0.86, 0.70, 1.28),
    EmotionId.ANGRY: InferencePreset(16, 0.93, 0.90, 1.18),
}

_CUSTOM_ZERO_SHOT_NORMAL_PRESET = InferencePreset(5, 0.90, 0.66, 1.20)
_CUSTOM_TRAINED_NORMAL_PRESET = InferencePreset(6, 0.86, 0.70, 1.22)

_KOREAN_READINGS = {
    "hello": "헬로",
    "GPT-SoVITS": "지피티 소비츠",
    "DTTS": "디티티에스",
    "TTS": "티티에스",
    "GPU": "지피유",
    "CPU": "씨피유",
    "API": "에이피아이",
    "URL": "유알엘",
    "WAV": "웨이브",
    "MP3": "엠피쓰리",
    "AI": "에이아이",
}

# GPT-SoVITS의 일반 한국어 G2P로 결정할 수 없는 외래어 표기와 관용 발음을
# 합성 입력에서만 실제 발화에 가까운 표기로 보정합니다.
_KOREAN_PRONUNCIATION_READINGS = {
    "키친타올": "키친타월",
    "자장면": "짜장면",
}

# 짧은 의태어는 받침을 한 음절에 압축해 합성하면 일부 음색에서 갈라짐이
# 생길 수 있습니다. 원문은 보존하고 합성 입력에서만 실제로 힘주어 말할 때의
# 늘임 표기로 전달합니다. 일반 어휘까지 바뀌지 않도록 독립된 표현만 다룹니다.
_KOREAN_EXPRESSIVE_READINGS = {
    "쫙": "쫘악",
    "꽉": "꽈악",
    "쓱": "쓰윽",
    "쏙": "쏘옥",
    "푹": "푸욱",
    "휙": "휘익",
}


@lru_cache(maxsize=1)
def _cmu_pronunciations() -> dict[str, list[list[str]]]:
    from nltk.corpus import cmudict

    return cmudict.dict()


def transliterate_english_words(text: str) -> str:
    """한국어 음색이 안정적으로 읽도록 영단어를 CMU 발음 기반 한글로 바꿉니다."""
    if not re.search(r"[A-Za-z]", text):
        return text
    from g2pk2.english import convert_eng

    return convert_eng(text, _cmu_pronunciations())


def normalize_korean_text(text: str) -> str:
    """사용자 표기를 보존하면서 한국어 G2P가 흔들리는 형식만 정리합니다."""
    normalized = unicodedata.normalize("NFKC", text)
    normalized = normalized.replace("\r\n", "\n").replace("\r", "\n")
    # 이미 문장부호로 끝난 줄에는 마침표를 덧붙이지 않는다.
    normalized = re.sub(r"(?<=[.!?…])\s*\n+\s*", " ", normalized)
    # 블록 안의 줄바꿈은 편집용 개행일 수 있으므로 합성에서는 자연스럽게 이어 읽는다.
    normalized = re.sub(r"\s*\n+\s*", " ", normalized)

    for source, reading in _KOREAN_READINGS.items():
        normalized = re.sub(
            rf"(?<![A-Za-z]){re.escape(source)}(?![A-Za-z])",
            reading,
            normalized,
            flags=re.IGNORECASE,
        )

    # 일반 영단어는 영어 음소를 그대로 섞을 때 일부 한국어 체크포인트가 중간에
    # 끊는 문제가 있어, 실제 발음에 가까운 한글 표기로 합성 엔진에만 전달합니다.
    normalized = transliterate_english_words(normalized)

    for source, reading in _KOREAN_PRONUNCIATION_READINGS.items():
        normalized = re.sub(
            (
                rf"(?<![가-힣]){re.escape(source)}"
                r"(?P<particle>은|는|이|가|을|를|도|만|에|의|로|과|와|부터|까지)?"
                r"(?![가-힣])"
            ),
            lambda match, reading=reading: (
                f"{reading}{match.group('particle') or ''}"
            ),
            normalized,
        )

    # '물기'는 동사 '물다'의 명사형과 겹치므로 무조건 바꾸지 않고, 물기를
    # 뜻하는 문맥이 분명한 결합만 된소리 표기로 전달합니다.
    normalized = re.sub(
        r"((?:남은|젖은|묻은|고인|흘린)\s+)물기(?![가-힣])", r"\1물끼", normalized
    )
    normalized = re.sub(
        r"(?<![가-힣])물기(?=\s*(?:쫙|제거|흡수|닦|없|남|마르))", "물끼", normalized
    )
    normalized = re.sub(
        r"(?<![가-힣])물기(?=(?:가|는|를|도|만|에|의|로|와|까지|부터)(?![가-힣]))",
        "물끼",
        normalized,
    )

    for source, reading in _KOREAN_EXPRESSIVE_READINGS.items():
        normalized = re.sub(
            rf"(?<![가-힣]){re.escape(source)}(?![가-힣])",
            reading,
            normalized,
        )

    # GPT-SoVITS 한국어 G2P가 조사까지 붙은 "언어를"을 간혹 "언얼르"처럼
    # 발음하므로 합성 입력에서만 표준 발음에 가까운 표기로 전달합니다.
    normalized = re.sub(r"(?<![가-힣])언어를(?![가-힣])", "어너를", normalized)

    normalized = re.sub(r"[ \t]+", " ", normalized)
    normalized = re.sub(r"\s+([,.!?…])", r"\1", normalized)
    normalized = re.sub(r"([,.!?])(?=[^\s,.!?])", r"\1 ", normalized)
    normalized = normalized.strip()
    if normalized and normalized[-1] not in ".!?…,;:":
        normalized += "."
    return normalized


def choose_split_method(text: str) -> str:
    # 긴 원고는 엔진 호출 전에 직접 분할하므로 각 조각은 다시 나누지 않습니다.
    del text
    return "cut0"


def split_synthesis_text(text: str, max_chars: int = 65) -> list[str]:
    """문장별로 합성해 GPT-SoVITS의 긴 입력 조기 종료를 방지합니다."""
    sentences = [
        part.strip()
        for part in re.findall(r".+?(?:[.!?…]+(?=\s|$)|$)", text)
        if part.strip()
    ]
    units: list[str] = []
    for sentence in sentences:
        if len(sentence) <= max_chars:
            units.append(sentence)
            continue

        # 한 문장 자체가 긴 경우에만 공백 경계로 안전하게 나눕니다.
        current = ""
        for word in sentence.split():
            candidate = f"{current} {word}".strip()
            if current and len(candidate) > max_chars:
                units.append(current)
                current = word
            else:
                current = candidate
        if current:
            units.append(current)

    # 짧은 문장도 서로 묶지 않는다. GPT-SoVITS가 여러 문장을 한 요청으로 받으면
    # 첫 두 문장 뒤 의미 토큰 생성을 조기 종료해 나머지가 무음이 될 수 있다.
    return units or [text]


def _mix_preset(left: InferencePreset, right: InferencePreset, amount: float) -> InferencePreset:
    amount = min(1.0, max(0.0, amount))
    return InferencePreset(
        top_k=round(left.top_k + (right.top_k - left.top_k) * amount),
        top_p=round(left.top_p + (right.top_p - left.top_p) * amount, 3),
        temperature=round(left.temperature + (right.temperature - left.temperature) * amount, 3),
        repetition_penalty=round(
            left.repetition_penalty
            + (right.repetition_penalty - left.repetition_penalty) * amount,
            3,
        ),
    )


def get_inference_preset(
    emotion_id: EmotionId,
    voice_id: str | None = None,
    emotion_strength: float = 0.7,
) -> InferencePreset:
    """감정 강도를 올려도 발음 안정성을 잃지 않도록 보수적으로 보간합니다."""
    if emotion_id is EmotionId.NORMAL:
        if voice_id and voice_id.startswith("custom-trained-"):
            # 기존 미세학습 음성은 변화 폭을 작게 줄여 기존 결과의 회귀를 최소화합니다.
            return _CUSTOM_TRAINED_NORMAL_PRESET
        if voice_id and voice_id.startswith("custom-"):
            # 짧은 참고 음성을 쓰는 제로샷 복제는 샘플링 폭을 더 좁혀 떨림을 줄입니다.
            return _CUSTOM_ZERO_SHOT_NORMAL_PRESET
        return _PRESETS[emotion_id]

    base = _PRESETS[emotion_id]
    strength = min(1.0, max(0.0, emotion_strength))
    if strength <= 0.7:
        return _mix_preset(_PRESETS[EmotionId.NORMAL], base, strength / 0.7)
    return _mix_preset(base, _STRONG_PRESETS[emotion_id], (strength - 0.7) / 0.3)


def auxiliary_reference_count(emotion_id: EmotionId, emotion_strength: float) -> int:
    """강도별 감정 보조음 수를 정합니다. 일반 음색 앵커는 별도로 항상 유지됩니다."""
    if emotion_id is EmotionId.NORMAL:
        return 2
    if emotion_strength <= 0.45:
        return 2
    if emotion_strength <= 0.8:
        return 1
    return 0


def punctuation_pause_seconds(
    text: str,
    emotion_id: EmotionId,
    emotion_strength: float,
) -> float:
    """문장 끝 부호와 감정에 맞는 내부 문장 간 쉼을 계산합니다."""
    stripped = text.rstrip()
    if stripped.endswith("…"):
        pause = 0.24
    elif stripped.endswith("?"):
        pause = 0.18
    elif stripped.endswith("!"):
        pause = 0.11
    else:
        pause = 0.14

    strength = min(1.0, max(0.0, emotion_strength))
    if emotion_id is EmotionId.SAD:
        pause *= 1.0 + 0.18 * strength
    elif emotion_id in (EmotionId.HAPPY, EmotionId.ANGRY):
        pause *= 1.0 - 0.12 * strength
    return round(pause, 3)
