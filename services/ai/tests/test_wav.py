import wave
from array import array
from io import BytesIO
from struct import unpack

import pytest

from services.ai.app.tts.errors import EngineResponseError
from services.ai.app.tts.wav import (
    ensure_leading_silence,
    has_excessive_silence,
    has_waveform_artifacts,
    merge_wav_chunks,
    normalize_wav_loudness,
    normalize_wav_peak,
    trim_excessive_leading_silence,
    validate_wav,
    wav_duration_seconds,
)
from services.ai.tests.wav_factory import make_wav


def test_validate_wav_accepts_pcm_wav() -> None:
    validate_wav(make_wav())


def test_validate_wav_rejects_non_audio() -> None:
    with pytest.raises(EngineResponseError):
        validate_wav(b"not a wav")


def test_validate_wav_rejects_silence() -> None:
    with pytest.raises(EngineResponseError, match="silent WAV"):
        validate_wav(make_wav(amplitude=0))


def test_wav_duration_seconds_reads_frame_duration() -> None:
    assert wav_duration_seconds(make_wav(frame_count=24_000)) == pytest.approx(1.0)


def test_detects_an_excessive_internal_silence() -> None:
    audio = merge_wav_chunks(
        [make_wav(frame_count=24_000), make_wav(frame_count=24_000)],
        silence_seconds=2.5,
    )

    assert has_excessive_silence(audio)
    assert not has_excessive_silence(make_wav(frame_count=72_000))


def test_detects_repeated_waveform_discontinuities_and_clipping_plateau() -> None:
    def from_samples(samples: list[int]) -> bytes:
        output = BytesIO()
        with wave.open(output, "wb") as wav_file:
            wav_file.setnchannels(1)
            wav_file.setsampwidth(2)
            wav_file.setframerate(24_000)
            wav_file.writeframes(array("h", samples).tobytes())
        return output.getvalue()

    stable = from_samples([1000] * 2400)
    jumps = from_samples([1000] * 600 + [22_000, -1000] * 4 + [1000] * 1792)
    clipped = from_samples([1000] * 600 + [32_767] * 5 + [1000] * 1795)

    assert not has_waveform_artifacts(stable)
    assert has_waveform_artifacts(jumps)
    assert has_waveform_artifacts(clipped)


def test_trims_long_leading_silence_but_keeps_a_short_preroll() -> None:
    audio = merge_wav_chunks(
        [make_wav(amplitude=0, frame_count=16_800), make_wav(frame_count=24_000)],
        silence_seconds=0,
    )

    trimmed = trim_excessive_leading_silence(audio)

    assert wav_duration_seconds(trimmed) == pytest.approx(1.08)
    assert trim_excessive_leading_silence(make_wav(frame_count=24_000)) == make_wav(
        frame_count=24_000
    )


def test_ensures_200ms_leading_silence_without_rewriting_existing_preroll() -> None:
    audio = make_wav(frame_count=24_000)
    protected = ensure_leading_silence(audio)

    assert wav_duration_seconds(protected) == pytest.approx(1.2)
    with wave.open(BytesIO(protected), "rb") as wav_file:
        leading = array("h")
        leading.frombytes(wav_file.readframes(4_800))
    assert all(sample == 0 for sample in leading)

    existing = merge_wav_chunks(
        [make_wav(amplitude=0, frame_count=6_000), audio], silence_seconds=0
    )
    assert ensure_leading_silence(existing) == existing


def test_normalize_wav_peak_increases_quiet_audio() -> None:
    normalized = normalize_wav_peak(make_wav(amplitude=100))

    with wave.open(BytesIO(normalized), "rb") as wav_file:
        first_sample = unpack("<h", wav_file.readframes(1))[0]

    assert first_sample > 100
    validate_wav(normalized)


def test_normalize_wav_loudness_balances_different_input_levels() -> None:
    quiet = normalize_wav_loudness(make_wav(amplitude=500))
    loud = normalize_wav_loudness(make_wav(amplitude=5000))

    def peak(audio: bytes) -> int:
        with wave.open(BytesIO(audio), "rb") as wav_file:
            samples = array("h")
            samples.frombytes(wav_file.readframes(wav_file.getnframes()))
            return max(abs(sample) for sample in samples)

    assert abs(peak(quiet) - peak(loud)) <= 1


def test_merge_wav_chunks_accepts_a_pause_for_each_boundary() -> None:
    merged = merge_wav_chunks(
        [make_wav(frame_count=24_000), make_wav(frame_count=24_000)],
        silence_seconds=[0.18],
    )

    assert wav_duration_seconds(merged) == pytest.approx(2.18)
