import asyncio
import json
import wave
from array import array
from io import BytesIO

import httpx

from services.ai.app.tts.engine import GptSovitsHttpEngine
from services.ai.app.tts.models import EmotionId, PromptReference, TtsRequest
from services.ai.app.tts.wav import merge_wav_chunks, wav_duration_seconds
from services.ai.tests.wav_factory import make_wav


def make_discontinuous_wav() -> bytes:
    samples = [1000] * 12_000 + [22_000, -1000] * 4 + [1000] * 59_992
    output = BytesIO()
    with wave.open(output, "wb") as wav_file:
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(24_000)
        wav_file.writeframes(array("h", samples).tobytes())
    return output.getvalue()


def test_engine_retries_suspiciously_short_audio_with_a_new_seed() -> None:
    seeds: list[int] = []
    responses = [
        make_wav(frame_count=4_800),
        make_wav(frame_count=72_000),
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path != "/tts":
            return httpx.Response(200, json={"message": "success"})
        payload = json.loads(request.content)
        seeds.append(payload["seed"])
        return httpx.Response(200, content=responses.pop(0), headers={"content-type": "audio/wav"})

    engine = GptSovitsHttpEngine(
        "http://engine.test",
        timeout_seconds=5,
        transport=httpx.MockTransport(handler),
    )
    request = TtsRequest(
        text="이 문장은 첫 합성이 너무 짧으면 다른 시드로 다시 생성합니다.",
        voice_id="nari",
        emotion_id=EmotionId.NORMAL,
        speed=1.0,
    )
    prompt = PromptReference(
        voice_id="nari",
        emotion_id=EmotionId.NORMAL,
        audio_path="reference.wav",
        prompt_text="안내 문장을 읽습니다.",
        prompt_lang="ko",
        inference_seed=137_541,
    )

    audio = asyncio.run(engine.synthesize(request, prompt))

    assert len(seeds) == 2
    assert seeds[0] == 137_541
    assert seeds[0] != seeds[1]
    assert wav_duration_seconds(audio) == 3.2


def test_engine_retries_audio_with_an_excessive_internal_silence() -> None:
    seeds: list[int] = []
    responses = [
        merge_wav_chunks(
            [make_wav(frame_count=24_000), make_wav(frame_count=24_000)],
            silence_seconds=3.0,
        ),
        make_wav(frame_count=72_000),
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path != "/tts":
            return httpx.Response(200, json={"message": "success"})
        payload = json.loads(request.content)
        seeds.append(payload["seed"])
        return httpx.Response(200, content=responses.pop(0), headers={"content-type": "audio/wav"})

    engine = GptSovitsHttpEngine(
        "http://engine.test",
        timeout_seconds=5,
        transport=httpx.MockTransport(handler),
    )
    request = TtsRequest(
        text="합성 중간에 비정상적으로 긴 무음이 생기면 다시 생성합니다.",
        voice_id="nari",
        emotion_id=EmotionId.ANGRY,
        speed=1.0,
    )
    prompt = PromptReference(
        voice_id="nari",
        emotion_id=EmotionId.ANGRY,
        audio_path="reference.wav",
        prompt_text="화가 난 참고 문장입니다.",
        prompt_lang="ko",
    )

    audio = asyncio.run(engine.synthesize(request, prompt))

    assert len(seeds) == 2
    assert seeds[0] != seeds[1]
    assert wav_duration_seconds(audio) == 3.2


def test_engine_retries_audio_with_repeated_waveform_discontinuities() -> None:
    seeds: list[int] = []
    responses = [make_discontinuous_wav(), make_wav(frame_count=72_000)]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path != "/tts":
            return httpx.Response(200, json={"message": "success"})
        payload = json.loads(request.content)
        seeds.append(payload["seed"])
        return httpx.Response(200, content=responses.pop(0))

    engine = GptSovitsHttpEngine(
        "http://engine.test",
        timeout_seconds=5,
        transport=httpx.MockTransport(handler),
    )
    request = TtsRequest(
        text="합성 음성의 갈라짐을 다른 시드로 자동 복구합니다.",
        voice_id="nseoa",
    )
    prompt = PromptReference(
        voice_id="nseoa",
        emotion_id=EmotionId.NORMAL,
        audio_path="reference.wav",
        prompt_text="안내 문장을 읽습니다.",
        prompt_lang="ko",
    )

    audio = asyncio.run(engine.synthesize(request, prompt))

    assert len(seeds) == 2
    assert seeds[0] != seeds[1]
    assert wav_duration_seconds(audio) == 3.2


def test_engine_retries_audio_with_an_implausibly_long_tail() -> None:
    seeds: list[int] = []
    responses = [make_wav(frame_count=1_440_000), make_wav(frame_count=72_000)]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path != "/tts":
            return httpx.Response(200, json={"message": "success"})
        payload = json.loads(request.content)
        seeds.append(payload["seed"])
        return httpx.Response(200, content=responses.pop(0))

    engine = GptSovitsHttpEngine(
        "http://engine.test",
        timeout_seconds=5,
        transport=httpx.MockTransport(handler),
    )
    request = TtsRequest(
        text="키친타월 아직도 물 닦는데 쓰세요?",
        voice_id="nari",
    )
    prompt = PromptReference(
        voice_id="nari",
        emotion_id=EmotionId.NORMAL,
        audio_path="reference.wav",
        prompt_text="안내 문장을 읽습니다.",
        prompt_lang="ko",
    )

    audio = asyncio.run(engine.synthesize(request, prompt))

    assert len(seeds) == 2
    assert seeds[0] != seeds[1]
    assert wav_duration_seconds(audio) == 3.2


def test_engine_splits_text_when_seed_retry_is_still_too_short() -> None:
    requested_texts: list[str] = []
    responses = [
        make_wav(frame_count=4_800),
        make_wav(frame_count=4_800),
        make_wav(frame_count=48_000),
        make_wav(frame_count=48_000),
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path != "/tts":
            return httpx.Response(200, json={"message": "success"})
        payload = json.loads(request.content)
        requested_texts.append(payload["text"])
        return httpx.Response(200, content=responses.pop(0), headers={"content-type": "audio/wav"})

    engine = GptSovitsHttpEngine(
        "http://engine.test",
        timeout_seconds=5,
        transport=httpx.MockTransport(handler),
    )
    request = TtsRequest(
        text="문장이 길어서 두 번 생성해도 조기에 끝나면 어절 경계에서 나누어 합성합니다.",
        voice_id="nari",
        emotion_id=EmotionId.NORMAL,
        speed=1.0,
    )
    prompt = PromptReference(
        voice_id="nari",
        emotion_id=EmotionId.NORMAL,
        audio_path="reference.wav",
        prompt_text="안내 문장을 읽습니다.",
        prompt_lang="ko",
    )

    audio = asyncio.run(engine.synthesize(request, prompt))

    assert len(requested_texts) == 4
    assert requested_texts[0] == requested_texts[1]
    assert requested_texts[2] != requested_texts[3]
    assert wav_duration_seconds(audio) == 4.28


def test_new_custom_voice_switches_to_v2pro_before_synthesis() -> None:
    requested: list[tuple[str, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append((request.url.path, request.url.params.get("weights_path")))
        if request.url.path == "/tts":
            return httpx.Response(200, content=make_wav(frame_count=72_000))
        return httpx.Response(200, json={"message": "success"})

    engine = GptSovitsHttpEngine(
        "http://engine.test",
        timeout_seconds=5,
        transport=httpx.MockTransport(handler),
    )
    request = TtsRequest(
        text="사용자 등록 목소리를 확인합니다.",
        voice_id="custom-123456789abc",
        emotion_id=EmotionId.NORMAL,
        speed=1.0,
    )
    prompt = PromptReference(
        voice_id=request.voice_id,
        emotion_id=EmotionId.NORMAL,
        audio_path="custom-reference.wav",
        prompt_text="제 목소리를 등록합니다.",
        prompt_lang="ko",
    )

    asyncio.run(engine.synthesize(request, prompt))

    assert requested == [
        ("/set_gpt_weights", "GPT_SoVITS/pretrained_models/s1v3.ckpt"),
        (
            "/set_sovits_weights",
            "GPT_SoVITS/pretrained_models/v2Pro/s2Gv2Pro.pth",
        ),
        ("/tts", None),
    ]


def test_existing_v2pro_zero_shot_voice_keeps_v2pro_model_family() -> None:
    requested: list[tuple[str, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append((request.url.path, request.url.params.get("weights_path")))
        if request.url.path == "/tts":
            return httpx.Response(200, content=make_wav(frame_count=72_000))
        return httpx.Response(200, json={"message": "success"})

    engine = GptSovitsHttpEngine(
        "http://engine.test", timeout_seconds=5, transport=httpx.MockTransport(handler)
    )
    request = TtsRequest(text="기존 V2Pro 목소리를 확인합니다.", voice_id="custom-v2pro")
    prompt = PromptReference(
        voice_id=request.voice_id,
        emotion_id=EmotionId.NORMAL,
        audio_path="reference.wav",
        prompt_text="기존 참고 문장입니다.",
        prompt_lang="ko",
        model_family="v2pro",
    )

    asyncio.run(engine.synthesize(request, prompt))

    assert requested[:2] == [
        ("/set_gpt_weights", "GPT_SoVITS/pretrained_models/s1v3.ckpt"),
        ("/set_sovits_weights", "GPT_SoVITS/pretrained_models/v2Pro/s2Gv2Pro.pth"),
    ]


def test_legacy_zero_shot_voice_keeps_v4_model_family() -> None:
    requested: list[tuple[str, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append((request.url.path, request.url.params.get("weights_path")))
        if request.url.path == "/tts":
            return httpx.Response(200, content=make_wav(frame_count=72_000))
        return httpx.Response(200, json={"message": "success"})

    engine = GptSovitsHttpEngine(
        "http://engine.test", timeout_seconds=5, transport=httpx.MockTransport(handler)
    )
    request = TtsRequest(text="기존 목소리를 확인합니다.", voice_id="custom-legacy")
    prompt = PromptReference(
        voice_id=request.voice_id,
        emotion_id=EmotionId.NORMAL,
        audio_path="reference.wav",
        prompt_text="기존 참고 문장입니다.",
        prompt_lang="ko",
        model_family="v4",
    )

    asyncio.run(engine.synthesize(request, prompt))

    assert requested[1] == (
        "/set_sovits_weights",
        "GPT_SoVITS/pretrained_models/gsv-v4-pretrained/s2Gv4.pth",
    )


def test_trained_voice_switches_to_its_personal_weights() -> None:
    requested: list[tuple[str, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append((request.url.path, request.url.params.get("weights_path")))
        if request.url.path == "/tts":
            return httpx.Response(200, content=make_wav(frame_count=72_000))
        return httpx.Response(200, json={"message": "success"})

    engine = GptSovitsHttpEngine(
        "http://engine.test", timeout_seconds=5, transport=httpx.MockTransport(handler)
    )
    request = TtsRequest(text="학습 목소리를 확인합니다.", voice_id="custom-trained-abc123")
    prompt = PromptReference(
        voice_id=request.voice_id,
        emotion_id=EmotionId.NORMAL,
        audio_path="reference.wav",
        prompt_text="학습용 안내 문장입니다.",
        prompt_lang="ko",
        gpt_weights_path="C:/training/personal.ckpt",
        sovits_weights_path="C:/training/personal.pth",
    )

    asyncio.run(engine.synthesize(request, prompt))

    assert requested[:2] == [
        ("/set_gpt_weights", "C:/training/personal.ckpt"),
        ("/set_sovits_weights", "C:/training/personal.pth"),
    ]
