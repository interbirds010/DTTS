from __future__ import annotations

import asyncio
import importlib.util
import sys
import wave
from array import array
from io import BytesIO
from pathlib import Path

import numpy as np
import pytest


def load_script():
    path = (
        Path(__file__).resolve().parents[3]
        / "scripts"
        / "generate-personal-voice-emotion-poc.py"
    )
    spec = importlib.util.spec_from_file_location("personal_voice_emotion_poc", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


POC = load_script()


def load_validator():
    path = (
        Path(__file__).resolve().parents[3]
        / "scripts"
        / "validate-personal-voice-emotion-poc.py"
    )
    spec = importlib.util.spec_from_file_location("validate_personal_voice_emotion_poc", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


VALIDATOR = load_validator()


class FakeController:
    def __init__(self, events: list[str], name: str, *, stop_result: bool = True):
        self.events = events
        self.name = name
        self.stop_result = stop_result

    async def start(self) -> None:
        self.events.append(f"{self.name}:start")

    async def stop_if_running(self) -> bool:
        self.events.append(f"{self.name}:stop")
        return self.stop_result


def wav_bytes(samples: array, sample_rate: int = 24_000) -> bytes:
    result = BytesIO()
    with wave.open(result, "wb") as target:
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(sample_rate)
        target.writeframes(samples.tobytes())
    return result.getvalue()


def test_profiles_are_identity_safe_and_complete() -> None:
    POC.validate_profiles()
    assert tuple(POC.PROFILES) == ("normal", "happy", "sad", "angry")
    assert {profile.speed for profile in POC.PROFILES.values()} != {1.0}
    assert max(
        abs(value)
        for profile in POC.PROFILES.values()
        for value in profile.pitch_contour_semitones
    ) <= 0.4
    assert POC.PROFILE_VERSION == 2
    assert POC.PROFILES["happy"].exaggeration == 0.82
    assert POC.PROFILES["angry"].exaggeration == 0.92


def test_output_directory_refuses_overwrite_and_traversal(tmp_path: Path) -> None:
    created = POC.create_output_directory(tmp_path, "safe-run")
    assert created == tmp_path / "safe-run"
    with pytest.raises(POC.PocError, match="덮어쓰지"):
        POC.create_output_directory(tmp_path, "safe-run")
    with pytest.raises(POC.PocError, match="run-id"):
        POC.create_output_directory(tmp_path, "../escape")


def test_reference_requires_exact_approved_hash(tmp_path: Path) -> None:
    reference = tmp_path / POC.REFERENCE_RELATIVE_PATH
    reference.parent.mkdir(parents=True)
    reference.write_bytes(b"not-the-approved-reference")
    with pytest.raises(POC.PocError, match="해시"):
        POC.resolve_reference(tmp_path)


def test_postprocessing_preserves_length_and_valid_pcm() -> None:
    sample_rate = 24_000
    time = np.arange(sample_rate, dtype=np.float32) / sample_rate
    source = 0.25 * np.sin(2 * np.pi * 180 * time)
    processed = POC.apply_identity_safe_postprocessing(
        source, sample_rate, POC.PROFILES["happy"]
    )
    assert len(processed) == len(source)
    assert np.all(np.isfinite(processed))
    encoded = POC.encode_pcm16_wav(processed, sample_rate)
    metrics = POC.inspect_wav(encoded)
    assert metrics["encoding"] == "PCM16"
    assert metrics["duration_seconds"] == 1.0
    assert metrics["peak"] < 0.999


def test_safe_session_restores_gpt_even_when_generation_fails() -> None:
    events: list[str] = []

    async def exercise() -> None:
        with pytest.raises(RuntimeError, match="generation failed"):
            async with POC.safe_chatterbox_session(
                gpt_controller=FakeController(events, "gpt"),
                chatterbox_controller=FakeController(events, "chatterbox"),
                gpt_was_running=True,
                chatterbox_was_running=False,
            ):
                events.append("generate")
                raise RuntimeError("generation failed")

    asyncio.run(exercise())
    assert events == [
        "gpt:stop",
        "chatterbox:start",
        "generate",
        "chatterbox:stop",
        "gpt:start",
    ]


def test_safe_session_leaves_preexisting_chatterbox_running() -> None:
    events: list[str] = []

    async def exercise() -> None:
        async with POC.safe_chatterbox_session(
            gpt_controller=FakeController(events, "gpt"),
            chatterbox_controller=FakeController(events, "chatterbox"),
            gpt_was_running=False,
            chatterbox_was_running=True,
        ):
            events.append("generate")

    asyncio.run(exercise())
    assert events == ["generate"]


def test_validation_identity_threshold_boundaries() -> None:
    assert VALIDATOR.classify_identity(0.7499, normal_anchor=False) == "failed"
    assert VALIDATOR.classify_identity(0.75, normal_anchor=False) == "passed"
    assert VALIDATOR.classify_identity(0.8599, normal_anchor=True) == "manual_review"
    assert VALIDATOR.classify_identity(0.86, normal_anchor=True) == "passed"


def test_text_similarity_and_boundary_tokens() -> None:
    expected = "좋은 소식이 도착했어요, 함께 나누고 싶어요!"
    actual = "좋은 소식이 도착했어요 함께 나누고 싶어요"
    assert VALIDATOR.text_similarity(expected, actual) == 1.0
    assert VALIDATOR.boundary_tokens(expected) == ("좋은", "싶어요")


def test_boundary_match_allows_only_spacing_join_at_korean_ending() -> None:
    assert VALIDATOR.boundary_words_match(
        "마지막까지 편안하게 들어 주세요.",
        "마지막까지 편안하게 들어주세요.",
    )
    assert VALIDATOR.boundary_words_match(
        "잘못된 부분은 분명하게 바로잡아 주세요.",
        "잘못된 부분은 분명하게 바로 잡아주세요.",
    )
    assert not VALIDATOR.boundary_words_match(
        "마지막까지 편안하게 들어 주세요.",
        "마지막까지 편안하게 들었습니다.",
    )
    assert not VALIDATOR.boundary_words_match(
        "마지막까지 편안하게 들어 주세요.",
        "마지막까지 편안하게 엉터리 주세요.",
    )


def test_internal_dropout_distinguishes_expected_comma_pause() -> None:
    sample_rate = 24_000
    tone = array("h", [5000] * sample_rate)
    comma_silence = array("h", [0] * round(sample_rate * 0.22))
    audio = wav_bytes(tone + comma_silence + tone, sample_rate)
    waveform, rate = POC.decode_pcm16_wav(audio)
    metrics = VALIDATOR.silence_and_boundary_metrics(
        waveform, rate, "앞부분을 말합니다, 뒷부분을 이어갑니다."
    )
    assert metrics["passed"] is True
    assert metrics["punctuation_pause_runs"]
