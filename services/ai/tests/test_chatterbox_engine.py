import asyncio
import json
from pathlib import Path

import httpx
import pytest

from services.ai.app.tts.chatterbox_engine import ChatterboxWorkerEngine
from services.ai.app.tts.engine import HybridTtsEngine
from services.ai.app.tts.gpu_lock import GpuInferenceFileLock
from services.ai.app.tts.models import EmotionId, PromptReference, TtsRequest
from services.ai.tests.wav_factory import make_wav


class RecordingEngine:
    def __init__(self, name: str, events: list[str]) -> None:
        self.name = name
        self.events = events
        self.invalidated = 0

    async def synthesize(self, request: TtsRequest, prompt: PromptReference) -> bytes:
        del request, prompt
        self.events.append(f"{self.name}:synthesize")
        return make_wav()

    async def healthcheck(self) -> bool:
        return True

    def invalidate_model_cache(self) -> None:
        self.invalidated += 1


class RecordingController:
    def __init__(self, name: str, events: list[str], running: bool) -> None:
        self.name = name
        self.events = events
        self.running = running

    async def stop_if_running(self) -> bool:
        self.events.append(f"{self.name}:stop")
        was_running = self.running
        self.running = False
        return was_running

    async def start(self) -> None:
        self.events.append(f"{self.name}:start")
        self.running = True


class FailingStartController(RecordingController):
    async def start(self) -> None:
        self.events.append(f"{self.name}:start-failed")
        raise RuntimeError("worker failed")


def prompt(engine: str) -> PromptReference:
    return PromptReference(
        voice_id="custom-test",
        emotion_id=EmotionId.NORMAL,
        audio_path="reference.wav",
        prompt_text="기준 문장입니다.",
        prompt_lang="ko",
        engine=engine,
    )


def test_hybrid_engine_keeps_chatterbox_warm_until_gpt_profile_is_requested(
    tmp_path: Path,
) -> None:
    events: list[str] = []
    gpt = RecordingEngine("gpt", events)
    chatterbox = RecordingEngine("chatterbox", events)
    gpt_controller = RecordingController("gpt", events, running=True)
    chatterbox_controller = RecordingController("chatterbox", events, running=False)
    engine = HybridTtsEngine(
        gpt_sovits=gpt,  # type: ignore[arg-type]
        chatterbox=chatterbox,  # type: ignore[arg-type]
        gpt_controller=gpt_controller,
        chatterbox_controller=chatterbox_controller,  # type: ignore[arg-type]
        gpu_lock_path=tmp_path / "gpu.lock",
    )
    request = TtsRequest(text="Chatterbox 음성을 확인합니다.", voice_id="custom-test")

    asyncio.run(engine.synthesize(request, prompt("chatterbox-multilingual-v3")))
    asyncio.run(engine.synthesize(request, prompt("chatterbox-multilingual-v3")))

    assert events == [
        "gpt:stop",
        "chatterbox:start",
        "chatterbox:synthesize",
        "gpt:stop",
        "chatterbox:start",
        "chatterbox:synthesize",
    ]
    assert gpt_controller.running is False
    assert chatterbox_controller.running is True


def test_hybrid_engine_stops_chatterbox_before_starting_gpt(tmp_path: Path) -> None:
    events: list[str] = []
    gpt = RecordingEngine("gpt", events)
    chatterbox = RecordingEngine("chatterbox", events)
    gpt_controller = RecordingController("gpt", events, running=False)
    chatterbox_controller = RecordingController("chatterbox", events, running=True)
    engine = HybridTtsEngine(
        gpt_sovits=gpt,  # type: ignore[arg-type]
        chatterbox=chatterbox,  # type: ignore[arg-type]
        gpt_controller=gpt_controller,
        chatterbox_controller=chatterbox_controller,  # type: ignore[arg-type]
        gpu_lock_path=tmp_path / "gpu.lock",
    )
    request = TtsRequest(text="GPT 음성을 확인합니다.", voice_id="nari")

    asyncio.run(engine.synthesize(request, prompt("gpt-sovits")))

    assert events == ["chatterbox:stop", "gpt:start", "gpt:synthesize"]
    assert gpt.invalidated == 1
    assert chatterbox_controller.running is False
    assert gpt_controller.running is True


def test_hybrid_engine_restores_gpt_when_chatterbox_cannot_start(tmp_path: Path) -> None:
    events: list[str] = []
    gpt = RecordingEngine("gpt", events)
    chatterbox = RecordingEngine("chatterbox", events)
    gpt_controller = RecordingController("gpt", events, running=True)
    chatterbox_controller = FailingStartController(
        "chatterbox", events, running=False
    )
    engine = HybridTtsEngine(
        gpt_sovits=gpt,  # type: ignore[arg-type]
        chatterbox=chatterbox,  # type: ignore[arg-type]
        gpt_controller=gpt_controller,
        chatterbox_controller=chatterbox_controller,  # type: ignore[arg-type]
        gpu_lock_path=tmp_path / "gpu.lock",
    )
    request = TtsRequest(text="Chatterbox 전환 실패를 확인합니다.", voice_id="custom-test")

    try:
        asyncio.run(engine.synthesize(request, prompt("chatterbox-multilingual-v3")))
    except RuntimeError as exc:
        assert str(exc) == "worker failed"
    else:
        raise AssertionError("Chatterbox 시작 실패가 전달되어야 합니다.")

    assert events == ["gpt:stop", "chatterbox:start-failed", "gpt:start"]
    assert gpt_controller.running is True
    assert gpt.invalidated == 1


def test_hybrid_engine_cancellation_does_not_leak_gpu_lock(tmp_path: Path) -> None:
    lock_path = tmp_path / "gpu.lock"
    occupied = GpuInferenceFileLock(lock_path)
    occupied.acquire()
    events: list[str] = []
    engine = HybridTtsEngine(
        gpt_sovits=RecordingEngine("gpt", events),  # type: ignore[arg-type]
        chatterbox=RecordingEngine("chatterbox", events),  # type: ignore[arg-type]
        gpt_controller=RecordingController("gpt", events, running=True),
        chatterbox_controller=RecordingController(  # type: ignore[arg-type]
            "chatterbox", events, running=False
        ),
        gpu_lock_path=lock_path,
    )

    async def cancel_while_waiting() -> None:
        task = asyncio.create_task(
            engine.synthesize(
                TtsRequest(text="취소 안전성을 확인합니다.", voice_id="custom-test"),
                prompt("chatterbox-multilingual-v3"),
            )
        )
        await asyncio.sleep(0.05)
        task.cancel()
        occupied.release()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(cancel_while_waiting())

    probe = GpuInferenceFileLock(lock_path, timeout_seconds=0.5)
    probe.acquire()
    probe.release()


def test_chatterbox_worker_engine_sends_korean_v3_controls() -> None:
    payloads: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payloads.append(json.loads(request.content))
        return httpx.Response(200, content=make_wav())

    engine = ChatterboxWorkerEngine(
        "http://chatterbox.test",
        transport=httpx.MockTransport(handler),
    )
    request = TtsRequest(
        text="화난 목소리입니다.",
        voice_id="custom-test",
        emotion_id=EmotionId.ANGRY,
        emotion_strength=1.0,
        speed=1.25,
    )
    reference = prompt("chatterbox-multilingual-v3").model_copy(
        update={"audio_path": "C:/voices/reference.wav", "inference_seed": 137_541}
    )

    audio = asyncio.run(engine.synthesize(request, reference))

    assert audio.startswith(b"RIFF")
    assert payloads == [
        {
            "text": "화난 목소리입니다.",
            "conditioning_mode": "reference",
            "reference_path": "C:/voices/reference.wav",
            "seed": 137_541,
            "exaggeration": 0.5,
            "cfg_weight": 0.5,
            "temperature": 0.8,
            "speed": 1.25,
            "phrase_pauses": True,
        }
    ]


def test_chatterbox_worker_does_not_enable_phrase_pauses_for_builtin_voice() -> None:
    payloads: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payloads.append(json.loads(request.content))
        return httpx.Response(200, content=make_wav())

    engine = ChatterboxWorkerEngine(
        "http://chatterbox.test",
        transport=httpx.MockTransport(handler),
    )
    request = TtsRequest(text="기본 캐릭터 문장입니다.", voice_id="narrator")
    reference = prompt("chatterbox-multilingual-v3").model_copy(
        update={"voice_id": "narrator", "is_custom": False}
    )

    asyncio.run(engine.synthesize(request, reference))

    assert payloads[0]["phrase_pauses"] is False


def test_chatterbox_worker_engine_sends_builtin_voice_controls_without_reference() -> None:
    payloads: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payloads.append(json.loads(request.content))
        return httpx.Response(200, content=make_wav())

    engine = ChatterboxWorkerEngine(
        "http://chatterbox.test",
        transport=httpx.MockTransport(handler),
    )
    request = TtsRequest(text="태오의 밝은 음성입니다.", voice_id="ntaeo")
    reference = prompt("chatterbox-multilingual-v3").model_copy(
        update={
            "voice_id": "ntaeo",
            "audio_path": None,
            "conditioning_mode": "builtin",
            "inference_seed": 246814,
            "chatterbox_exaggeration": 0.9,
            "chatterbox_cfg_weight": 0.45,
            "chatterbox_temperature": 0.85,
            "chatterbox_speed_multiplier": 1.05,
        }
    )

    asyncio.run(engine.synthesize(request, reference))

    assert payloads == [
        {
            "text": "태오의 밝은 음성입니다.",
            "conditioning_mode": "builtin",
            "seed": 246814,
            "exaggeration": 0.9,
            "cfg_weight": 0.45,
            "temperature": 0.85,
            "speed": 1.05,
            "phrase_pauses": False,
        }
    ]
