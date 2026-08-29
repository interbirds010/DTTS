from __future__ import annotations

import subprocess
import wave
from io import BytesIO
from pathlib import Path

import pytest

from services.ai.scripts import chatterbox_worker
from services.ai.tests.wav_factory import make_wav


def test_phrase_parser_preserves_text_and_assigns_conservative_pauses() -> None:
    text = (
        "첫 번째 구절입니다, 다음 구절입니다: 계속 이어갑니다; "
        "잠시 쉽니다. 정말인가요? 마지막 구절입니다!"
    )

    phrases = chatterbox_worker.split_speech_phrases(text)

    assert "".join(phrase.text for phrase in phrases) == text
    assert [phrase.pause_seconds for phrase in phrases] == [
        0.18,
        0.22,
        0.22,
        0.30,
        0.26,
        0.0,
    ]


def test_phrase_parser_keeps_short_fragments_and_numeric_punctuation_together() -> None:
    short = "네, 이것은 충분히 긴 문장입니다. 끝."
    numeric = "온도는 3.14도이고, 시간은 10:30입니다. 다음 문장입니다."

    short_phrases = chatterbox_worker.split_speech_phrases(short)
    numeric_phrases = chatterbox_worker.split_speech_phrases(numeric)

    assert short_phrases == [chatterbox_worker.SpeechPhrase(short)]
    assert "".join(phrase.text for phrase in numeric_phrases) == numeric
    assert "3.14" in numeric_phrases[0].text
    assert "10:30" in "".join(phrase.text for phrase in numeric_phrases)


def test_pcm_merge_inserts_fixed_pause_between_already_sped_up_chunks() -> None:
    first = make_wav(frame_count=120)
    second = make_wav(frame_count=240)

    merged = chatterbox_worker.merge_pcm_wav_chunks([first, second], [0.18])

    with wave.open(BytesIO(merged), "rb") as wav_file:
        assert wav_file.getnframes() == 120 + round(24_000 * 0.18) + 240
        frames = wav_file.readframes(wav_file.getnframes())
    pause_start = 120 * 2
    pause_end = pause_start + round(24_000 * 0.18) * 2
    assert frames[pause_start:pause_end] == b"\x00" * (pause_end - pause_start)


def test_phrase_pace_contract_reduces_chunk_density_spread() -> None:
    texts = [
        "여기 서울 한복판에는 강인데 흐르지 않는 물이 있습니다.",
        "유람선이 떠 있는,",
        "지금의 한강이죠.",
        "오늘은 조금 특별한 이야기를 들려드리겠습니다.",
        "마지막 문장까지 빠짐없이 들리는지 확인해주세요.",
    ]
    durations = [3.16, 1.37, 1.26, 2.93, 3.14]
    phrases = [chatterbox_worker.SpeechPhrase(text) for text in texts]
    chunks = [
        make_wav(frame_count=round(24_000 * duration)) for duration in durations
    ]

    rates = chatterbox_worker.phrase_pace_rates(phrases, chunks)
    character_counts = [
        chatterbox_worker._voiced_character_count(phrase.text) for phrase in phrases
    ]
    before = [
        character_count / duration
        for character_count, duration in zip(character_counts, durations, strict=True)
    ]
    after = [
        character_count / (duration / rate)
        for character_count, duration, rate in zip(
            character_counts, durations, rates, strict=True
        )
    ]

    assert rates[1] == chatterbox_worker.MAX_PACE_RATE
    assert max(before) / min(before) > 1.4
    assert max(after) / min(after) < 1.08


def test_custom_phrase_batch_conditions_once_and_generates_in_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reference = tmp_path / "reference.wav"
    reference.write_bytes(make_wav())
    prepare_calls: list[tuple[str, float]] = []
    generation_calls: list[tuple[str, float, int]] = []

    class FakeModel:
        def prepare_conditionals(self, path: str, exaggeration: float) -> None:
            prepare_calls.append((path, exaggeration))

    runtime = chatterbox_worker.ChatterboxRuntime.__new__(
        chatterbox_worker.ChatterboxRuntime
    )
    runtime.model = FakeModel()

    def fake_generate(
        text: str,
        *,
        exaggeration: float,
        cfg_weight: float,
        temperature: float,
        speed: float,
        seed: int,
    ) -> bytes:
        del exaggeration, cfg_weight, temperature
        generation_calls.append((text, speed, seed))
        characters = chatterbox_worker._voiced_character_count(text)
        return make_wav(frame_count=characters * 480)

    monkeypatch.setattr(runtime, "_generate_phrase", fake_generate)

    payload = {
        "text": "첫 번째 문장이 충분히 깁니다, 두 번째 문장도 충분히 깁니다.",
        "reference_path": str(reference),
        "seed": 100,
        "exaggeration": 0.5,
        "speed": 1.1,
        "phrase_pauses": True,
    }
    audio = runtime.synthesize(payload)
    repeated_audio = runtime.synthesize(payload)

    assert prepare_calls == [
        (str(reference.resolve()), 0.5),
        (str(reference.resolve()), 0.5),
    ]
    assert generation_calls == [
        ("첫 번째 문장이 충분히 깁니다,", 1.1, 100),
        ("두 번째 문장도 충분히 깁니다.", 1.1, 100),
        ("첫 번째 문장이 충분히 깁니다,", 1.1, 100),
        ("두 번째 문장도 충분히 깁니다.", 1.1, 100),
    ]
    assert repeated_audio == audio
    with wave.open(BytesIO(audio), "rb") as wav_file:
        generated_frames = sum(
            chatterbox_worker._voiced_character_count(text) * 480
            for text, _, _ in generation_calls[:2]
        )
        assert wav_file.getnframes() == generated_frames + round(24_000 * 0.18)


def test_atempo_runs_exact_ffmpeg_command_without_shell(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "source.wav"
    target = tmp_path / "adjusted.wav"
    source.write_bytes(b"source")
    calls: list[tuple[list[str], dict[str, object]]] = []

    def fake_run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess:
        calls.append((command, kwargs))
        target.write_bytes(b"adjusted")
        return subprocess.CompletedProcess(command, 0, stdout=b"", stderr=b"")

    monkeypatch.setattr(chatterbox_worker.subprocess, "run", fake_run)

    chatterbox_worker.apply_ffmpeg_atempo(
        source, target, 1.1, ffmpeg_path="C:/tools/ffmpeg.exe"
    )

    command, kwargs = calls[0]
    assert command == [
        "C:/tools/ffmpeg.exe",
        "-hide_banner",
        "-loglevel",
        "error",
        "-nostdin",
        "-y",
        "-i",
        str(source),
        "-filter:a",
        "atempo=1.100000",
        "-c:a",
        "pcm_s16le",
        str(target),
    ]
    assert kwargs["shell"] is False
    assert kwargs["stdin"] is subprocess.DEVNULL
    assert kwargs["timeout"] == chatterbox_worker.ATEMPO_TIMEOUT_SECONDS
    assert kwargs["creationflags"] == getattr(subprocess, "CREATE_NO_WINDOW", 0)


def test_atempo_supports_full_allowed_speed_boundary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "source.wav"
    source.write_bytes(b"source")
    filters: list[str] = []

    def fake_run(command: list[str], **_: object) -> subprocess.CompletedProcess:
        filters.append(command[command.index("-filter:a") + 1])
        Path(command[-1]).write_bytes(b"adjusted")
        return subprocess.CompletedProcess(command, 0, stdout=b"", stderr=b"")

    monkeypatch.setattr(chatterbox_worker.subprocess, "run", fake_run)

    chatterbox_worker.apply_ffmpeg_atempo(
        source, tmp_path / "slow.wav", 0.5, ffmpeg_path="ffmpeg"
    )
    chatterbox_worker.apply_ffmpeg_atempo(
        source, tmp_path / "fast.wav", 2.0, ffmpeg_path="ffmpeg"
    )

    assert filters == ["atempo=0.500000", "atempo=2.000000"]


def test_atempo_reports_timeout_and_ffmpeg_error_in_korean(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "source.wav"
    source.write_bytes(b"source")

    def timeout_run(command: list[str], **_: object) -> subprocess.CompletedProcess:
        raise subprocess.TimeoutExpired(command, 120)

    monkeypatch.setattr(chatterbox_worker.subprocess, "run", timeout_run)
    with pytest.raises(RuntimeError, match="시간이 초과"):
        chatterbox_worker.apply_ffmpeg_atempo(
            source, tmp_path / "timeout.wav", 1.1, ffmpeg_path="ffmpeg"
        )

    def failed_run(command: list[str], **_: object) -> subprocess.CompletedProcess:
        return subprocess.CompletedProcess(
            command, 1, stdout=b"", stderr="필터 오류".encode()
        )

    monkeypatch.setattr(chatterbox_worker.subprocess, "run", failed_run)
    with pytest.raises(RuntimeError, match="속도 조절에 실패"):
        chatterbox_worker.apply_ffmpeg_atempo(
            source, tmp_path / "failed.wav", 1.1, ffmpeg_path="ffmpeg"
        )


def test_temporary_wav_path_is_removed_after_success_and_failure() -> None:
    with chatterbox_worker.temporary_wav_path() as success_path:
        success_path.write_bytes(b"audio")
        assert success_path.is_file()
    assert not success_path.exists()

    with (
        pytest.raises(RuntimeError),
        chatterbox_worker.temporary_wav_path() as failed_path,
    ):
        failed_path.write_bytes(b"audio")
        raise RuntimeError("합성 실패")
    assert not failed_path.exists()
