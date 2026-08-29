from services.ai.app.tts.engine import (
    build_gpt_sovits_payload,
    is_suspiciously_long,
    is_suspiciously_short,
    split_recovery_text,
)
from services.ai.app.tts.models import EmotionId, PromptReference, TtsRequest
from services.ai.app.tts.prosody import (
    auxiliary_reference_count,
    choose_split_method,
    get_inference_preset,
    normalize_korean_text,
    punctuation_pause_seconds,
    split_synthesis_text,
)
from services.ai.tests.wav_factory import make_wav


def test_normalize_korean_text_handles_common_technical_abbreviations() -> None:
    text = normalize_korean_text("  AI TTS를 GPU로 실행합니다\nAPI도 사용합니다  ")

    assert text == "에이아이 티티에스를 지피유로 실행합니다 에이피아이도 사용합니다."


def test_short_sentence_keeps_its_full_prosody_context() -> None:
    assert choose_split_method("안녕하세요, 오늘도 반갑습니다.") == "cut0"
    assert choose_split_method("가" * 100) == "cut0"


def test_long_text_is_grouped_on_sentence_boundaries() -> None:
    text = "첫 번째 문장입니다. " + ("두 번째로 조금 긴 문장입니다. " * 2) + "마지막 문장입니다."
    chunks = split_synthesis_text(text, max_chars=40)

    assert len(chunks) > 1
    assert all(len(chunk) <= 40 for chunk in chunks)
    assert " ".join(chunks) == text


def test_multiple_short_sentences_are_synthesized_separately() -> None:
    text = (
        "네가 이긴 거 같지? 착각하지 마. 난 고통 같은 거 몰라. "
        "네가 나한테 얻어낼 수 있는 건 아무것도 없어."
    )

    assert split_synthesis_text(text) == [
        "네가 이긴 거 같지?",
        "착각하지 마.",
        "난 고통 같은 거 몰라.",
        "네가 나한테 얻어낼 수 있는 건 아무것도 없어.",
    ]


def test_detects_audio_that_is_too_short_for_the_input() -> None:
    text = "네가 나한테 얻어낼 수 있는 건 아무것도 없어."

    assert is_suspiciously_short(make_wav(frame_count=4_800), text, speed=1.0)
    assert not is_suspiciously_short(make_wav(frame_count=72_000), text, speed=1.0)


def test_detects_audio_with_an_implausibly_long_tail() -> None:
    text = "키친타월 아직도 물 닦는데 쓰세요?"

    assert is_suspiciously_long(make_wav(frame_count=1_440_000), text, speed=1.0)
    assert not is_suspiciously_long(make_wav(frame_count=120_000), text, speed=1.0)


def test_recovery_split_prefers_a_word_boundary_near_the_middle() -> None:
    text = "아주 긴 문장이 중간에서 갑자기 종료되는 현상을 자동으로 복구합니다."
    parts = split_recovery_text(text)

    assert len(parts) == 2
    assert " ".join(parts) == text


def test_builtin_normal_uses_standard_sampling_preset() -> None:
    preset = get_inference_preset(EmotionId.NORMAL, "nari")

    assert preset == get_inference_preset(EmotionId.NORMAL)
    assert (preset.top_k, preset.top_p, preset.temperature) == (5, 0.86, 0.68)


def test_custom_normal_uses_stable_zero_shot_sampling() -> None:
    zero_shot = get_inference_preset(EmotionId.NORMAL, "custom-123456789abc")
    trained = get_inference_preset(EmotionId.NORMAL, "custom-trained-abc123")

    assert (zero_shot.top_k, zero_shot.temperature) == (5, 0.66)
    assert (zero_shot.top_p, zero_shot.repetition_penalty) == (0.90, 1.20)
    assert (trained.top_k, trained.temperature) == (6, 0.70)
    assert zero_shot.temperature < get_inference_preset(EmotionId.NORMAL).temperature


def test_normalize_multiline_script_does_not_duplicate_punctuation() -> None:
    text = normalize_korean_text(
        "키친타올 아직도 물 닦는데 쓰세요?\n"
        "저도 매일 몇 장씩 썼는데\n"
        "이거 쓰고 확 줄었어요.\n"
        "작은데 진짜 편해요."
    )
    assert "?." not in text
    assert text == (
        "키친타올 아직도 물 닦는데 쓰세요? 저도 매일 몇 장씩 썼는데 "
        "이거 쓰고 확 줄었어요. 작은데 진짜 편해요."
    )


def test_normalize_multiline_block_keeps_an_unpunctuated_line_continuous() -> None:
    text = normalize_korean_text(
        "여기 서울 한복판에는 강인데\n"
        "흐르지 않는 물이 있습니다.\n"
        "유람선이 떠 있는, 지금의 한강이죠."
    )

    assert text == (
        "여기 서울 한복판에는 강인데 흐르지 않는 물이 있습니다. "
        "유람선이 떠 있는, 지금의 한강이죠."
    )


def test_normalize_korean_text_stabilizes_language_particle_pronunciation() -> None:
    assert normalize_korean_text("원하는 언어를 선택하세요.") == "원하는 어너를 선택하세요."


def test_normalize_korean_text_uses_contextual_and_lexical_pronunciation() -> None:
    text = normalize_korean_text(
        "설거지 후 남은 물기 그냥 쓱 밀어요. 물기를 닦고 자장면을 먹어요."
    )

    assert text == (
        "설거지 후 남은 물끼 그냥 쓰윽 밀어요. 물끼를 닦고 짜장면을 먹어요."
    )


def test_normalize_korean_text_stabilizes_short_expressive_words_as_a_family() -> None:
    text = normalize_korean_text(
        "물기를 쫙! 문을 꽉 닫고 쓱 밀어요. 주머니에 쏙, 푹 쉬고 휙 돌아요."
    )

    assert text == (
        "물끼를 쫘악! 문을 꽈악 닫고 쓰윽 밀어요. "
        "주머니에 쏘옥, 푸욱 쉬고 휘익 돌아요."
    )


def test_expressive_reading_does_not_rewrite_part_of_a_longer_word() -> None:
    assert normalize_korean_text("쫙쫙이를 소개합니다.") == "쫙쫙이를 소개합니다."


def test_normalize_korean_text_does_not_change_ambiguous_biting_form() -> None:
    assert normalize_korean_text("강아지가 물기 쉬워요.") == "강아지가 물기 쉬워요."


def test_normalize_korean_text_transliterates_embedded_english() -> None:
    assert normalize_korean_text("안녕하세요는 hello world~") == "안녕하세요는 헬로 월드~."


def test_payload_uses_emotion_preset_and_auxiliary_references() -> None:
    request = TtsRequest(text="정말 반가워요", emotion_id=EmotionId.HAPPY)
    prompt = PromptReference(
        voice_id="nari",
        emotion_id=EmotionId.HAPPY,
        audio_path="reference.wav",
        identity_audio_path="normal-reference.wav",
        auxiliary_audio_paths=["auxiliary-1.wav", "auxiliary-2.wav"],
        prompt_text="그래요, 정말 재미있게 되었네요.",
        prompt_lang="ko",
    )

    payload = build_gpt_sovits_payload(request, prompt)

    assert payload["text"] == "정말 반가워요."
    assert payload["text_split_method"] == "cut0"
    assert payload["aux_ref_audio_paths"] == ["normal-reference.wav", "auxiliary-1.wav"]
    assert payload["temperature"] == 0.88


def test_default_seed_is_stable_per_text_instead_of_reusing_one_voice_seed() -> None:
    prompt = PromptReference(
        voice_id="nari",
        emotion_id=EmotionId.NORMAL,
        audio_path="reference.wav",
        prompt_text="안내 문장을 읽습니다.",
        prompt_lang="ko",
    )
    first = build_gpt_sovits_payload(
        TtsRequest(text="키친타올을 확인합니다.", voice_id="nari"), prompt
    )
    repeated = build_gpt_sovits_payload(
        TtsRequest(text="키친타올을 확인합니다.", voice_id="nari"), prompt
    )
    different = build_gpt_sovits_payload(
        TtsRequest(text="작은데 진짜 편해요.", voice_id="nari"), prompt
    )

    assert first["seed"] == repeated["seed"]
    assert first["seed"] != different["seed"]


def test_strong_emotion_uses_more_expressive_sampling_and_primary_reference() -> None:
    request = TtsRequest(
        text="정말 반가워요!",
        emotion_id=EmotionId.HAPPY,
        emotion_strength=1.0,
    )
    prompt = PromptReference(
        voice_id="nari",
        emotion_id=EmotionId.HAPPY,
        audio_path="reference.wav",
        identity_audio_path="normal-reference.wav",
        auxiliary_audio_paths=["auxiliary-1.wav", "auxiliary-2.wav"],
        prompt_text="그래요, 정말 재미있게 되었네요.",
        prompt_lang="ko",
    )

    payload = build_gpt_sovits_payload(request, prompt)

    assert payload["aux_ref_audio_paths"] == ["normal-reference.wav"]
    assert payload["temperature"] == 0.94
    assert get_inference_preset(EmotionId.HAPPY, emotion_strength=0.35).temperature < 0.88


def test_reference_count_and_punctuation_pause_follow_emotion_strength() -> None:
    assert auxiliary_reference_count(EmotionId.HAPPY, 0.35) == 2
    assert auxiliary_reference_count(EmotionId.HAPPY, 0.7) == 1
    assert auxiliary_reference_count(EmotionId.HAPPY, 1.0) == 0
    assert auxiliary_reference_count(EmotionId.NORMAL, 1.0) == 2
    assert punctuation_pause_seconds("정말인가요?", EmotionId.SAD, 1.0) > 0.18
    assert punctuation_pause_seconds("좋아요!", EmotionId.HAPPY, 1.0) < 0.11
