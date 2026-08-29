from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx
import pytest

from services.ai.app.tts import pronunciation
from services.ai.app.tts.chatterbox_engine import ChatterboxWorkerEngine
from services.ai.app.tts.models import EmotionId, PromptReference, TtsRequest
from services.ai.app.tts.prosody import normalize_korean_text
from services.ai.tests.wav_factory import make_wav


def _write_dictionary(path: Path, entries: list[dict[str, object]]) -> None:
    path.write_text(
        json.dumps({"_meta": {"schema_version": 1}, "entries": entries}, ensure_ascii=False),
        encoding="utf-8",
    )


@pytest.fixture
def pronunciation_data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    _write_dictionary(
        tmp_path / "krdict-generated.json",
        [
            {
                "word": "국립",
                "raw_pronunciations": ["궁닙"],
                "selected_reading": "궁닙",
            },
            {"word": "가게", "selected_reading": "상점"},
            {"word": "상점", "selected_reading": "마켓"},
            {"word": "확인", "selected_reading": "화긴"},
        ],
    )
    _write_dictionary(
        tmp_path / "manual-overrides.json",
        [
            {"word": "자장면", "selected_reading": "짜장면"},
            {"word": "국립", "selected_reading": "수동국립"},
        ],
    )
    _write_dictionary(
        tmp_path / "krdict-review-required.json",
        [
            {
                "word": "효과",
                "raw_pronunciations": ["효ː과", "효ː꽈"],
                "selected_reading": None,
            }
        ],
    )
    monkeypatch.setattr(pronunciation, "_PRONUNCIATION_DATA_DIR", tmp_path)
    pronunciation.load_base_pronunciation_readings.cache_clear()
    yield tmp_path
    pronunciation.load_base_pronunciation_readings.cache_clear()


def test_dictionary_uses_manual_then_future_user_priority(
    pronunciation_data: Path,
) -> None:
    del pronunciation_data

    assert pronunciation.apply_pronunciation_dictionary("국립 효과") == "수동국립 효과"
    assert pronunciation.apply_pronunciation_dictionary(
        "국립 효과", user_overrides={"국립": "사용자국립"}
    ) == "사용자국립 효과"


def test_dictionary_scans_tokens_and_separates_one_particle(
    pronunciation_data: Path,
) -> None:
    del pronunciation_data
    text = "국립 국립이 국립도 국립에서, 자장면을 키친타올로 닦고 미등록어를 둡니다."

    assert pronunciation.apply_pronunciation_dictionary(text) == (
        "수동국립 수동국립이 수동국립도 수동국립에서, "
        "짜장면을 키친타올로 닦고 미등록어를 둡니다."
    )


def test_dictionary_does_not_cascade_replacement_output(
    pronunciation_data: Path,
) -> None:
    del pronunciation_data

    assert pronunciation.apply_pronunciation_dictionary("가게") == "상점"


def test_dictionary_does_not_split_verb_or_connective_suffixes(
    pronunciation_data: Path,
) -> None:
    del pronunciation_data

    assert pronunciation.apply_pronunciation_dictionary("확인을 하고 확인하고") == (
        "화긴을 하고 확인하고"
    )


def test_loader_fails_fast_when_a_required_dictionary_is_missing(
    pronunciation_data: Path,
) -> None:
    (pronunciation_data / "manual-overrides.json").unlink()
    pronunciation.load_base_pronunciation_readings.cache_clear()

    with pytest.raises(FileNotFoundError, match="manual-overrides.json"):
        pronunciation.load_base_pronunciation_readings()


def test_full_normalization_keeps_stability_and_mixed_english_rules_separate(
    pronunciation_data: Path,
) -> None:
    del pronunciation_data
    long_text = (
        "국립이 운영하는 DTTS studio에서 자장면을 먹고 남은 물기를 쫙 닦습니다. "
        "효과와 사전에 없는 새로운단어는 그대로 유지합니다."
    )

    normalized = normalize_korean_text(long_text)

    assert "수동국립이" in normalized
    assert "디티티에스 스투디오" in normalized
    assert "짜장면을" in normalized
    assert "물끼를 쫘악" in normalized
    assert "효과" in normalized
    assert "새로운단어" in normalized


def test_chatterbox_applies_shared_dictionary_before_worker_g2p(
    pronunciation_data: Path,
) -> None:
    del pronunciation_data
    payloads: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payloads.append(json.loads(request.content))
        return httpx.Response(200, content=make_wav())

    engine = ChatterboxWorkerEngine(
        "http://chatterbox.test", transport=httpx.MockTransport(handler)
    )
    request = TtsRequest(text="국립도 자장면을 먹습니다.", voice_id="custom-test")
    prompt = PromptReference(
        voice_id="custom-test",
        emotion_id=EmotionId.NORMAL,
        audio_path="C:/voices/reference.wav",
        prompt_text="안내 문장입니다.",
        prompt_lang="ko",
        engine="chatterbox-multilingual-v3",
    )

    audio = asyncio.run(engine.synthesize(request, prompt))

    assert audio.startswith(b"RIFF")
    assert payloads[0]["text"] == "수동국립도 짜장면을 먹습니다."


def test_product_dictionaries_keep_approved_and_manual_boundaries() -> None:
    pronunciation.load_base_pronunciation_readings.cache_clear()
    readings = pronunciation.load_base_pronunciation_readings()

    assert readings["국립"] == "궁닙"
    assert readings["자장면"] == "짜장면"
    assert "키친타올" not in readings
    assert "효과" not in readings
    assert pronunciation.apply_pronunciation_dictionary("확인을 하고 확인하고") == (
        "화긴을 하고 확인하고"
    )
    assert pronunciation.apply_pronunciation_dictionary(
        "국립 국립이 국립도 국립에서 효과 자장면을 키친타올 미등록어"
    ) == "궁닙 궁닙이 궁닙도 궁닙에서 효과 짜장면을 키친타올 미등록어"
