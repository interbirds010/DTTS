import wave
from array import array
from io import BytesIO
from math import pow, sqrt
from struct import iter_unpack
from sys import byteorder

from .errors import EngineResponseError


def validate_wav(audio: bytes) -> None:
    if len(audio) < 44:
        raise EngineResponseError("GPT-SoVITS returned an empty or truncated WAV file.")
    try:
        with wave.open(BytesIO(audio), "rb") as wav_file:
            if wav_file.getnchannels() < 1 or wav_file.getframerate() < 8000:
                raise EngineResponseError("GPT-SoVITS returned an invalid WAV format.")
            if wav_file.getnframes() < 1:
                raise EngineResponseError("GPT-SoVITS returned a WAV file with no audio frames.")
            if wav_file.getsampwidth() != 2 or wav_file.getcomptype() != "NONE":
                raise EngineResponseError("GPT-SoVITS returned an unsupported WAV encoding.")

            # 정상 RIFF 헤더만 가진 무음 파일도 실패로 처리합니다. GTX 16xx에서
            # 일부 FP16 디코더 연산이 오류 없이 0 샘플을 반환할 수 있습니다.
            peak = 0
            while frames := wav_file.readframes(4096):
                peak = max(peak, max(abs(sample[0]) for sample in iter_unpack("<h", frames)))
                if peak >= 32:
                    break
            if peak < 32:
                raise EngineResponseError("GPT-SoVITS returned a silent WAV file.")
    except (EOFError, wave.Error) as exc:
        raise EngineResponseError("GPT-SoVITS response is not a valid WAV file.") from exc


def wav_duration_seconds(audio: bytes) -> float:
    """검증된 WAV의 재생 시간을 초 단위로 반환합니다."""
    try:
        with wave.open(BytesIO(audio), "rb") as wav_file:
            return wav_file.getnframes() / wav_file.getframerate()
    except (EOFError, wave.Error, ZeroDivisionError) as exc:
        raise EngineResponseError("GPT-SoVITS response is not a valid WAV file.") from exc


def has_excessive_silence(
    audio: bytes,
    max_silence_seconds: float = 2.0,
    silence_threshold: int = 64,
) -> bool:
    """합성 오류로 생긴 비정상적인 장시간 무음 구간을 찾습니다."""
    try:
        with wave.open(BytesIO(audio), "rb") as wav_file:
            channels = wav_file.getnchannels()
            sample_rate = wav_file.getframerate()
            samples = array("h")
            samples.frombytes(wav_file.readframes(wav_file.getnframes()))
    except (EOFError, wave.Error) as exc:
        raise EngineResponseError("GPT-SoVITS response is not a valid WAV file.") from exc

    if byteorder == "big":
        samples.byteswap()
    maximum_silent_frames = round(sample_rate * max_silence_seconds)
    silent_frames = 0
    for offset in range(0, len(samples), channels):
        frame = samples[offset : offset + channels]
        if frame and all(abs(sample) < silence_threshold for sample in frame):
            silent_frames += 1
            if silent_frames > maximum_silent_frames:
                return True
        else:
            silent_frames = 0
    return False


def has_waveform_artifacts(
    audio: bytes,
    jump_threshold: int = 20_000,
    maximum_jumps: int = 2,
    clipped_run_frames: int = 4,
) -> bool:
    """목 갈라짐·클릭으로 들리는 명백한 파형 불연속과 포화를 찾습니다."""
    try:
        with wave.open(BytesIO(audio), "rb") as wav_file:
            channels = wav_file.getnchannels()
            sample_rate = wav_file.getframerate()
            frame_count = wav_file.getnframes()
            samples = array("h")
            samples.frombytes(wav_file.readframes(frame_count))
    except (EOFError, wave.Error) as exc:
        raise EngineResponseError("GPT-SoVITS response is not a valid WAV file.") from exc

    if byteorder == "big":
        samples.byteswap()
    if frame_count < 3 or channels < 1:
        return False

    guard_frames = min(round(sample_rate * 0.02), max(0, frame_count // 4))
    start_frame = guard_frames
    end_frame = frame_count - guard_frames
    if end_frame - start_frame < 2:
        return False

    clipped_run = 0
    jump_count = 0
    previous = [samples[start_frame * channels + channel] for channel in range(channels)]
    for frame_index in range(start_frame + 1, end_frame):
        offset = frame_index * channels
        frame = samples[offset : offset + channels]
        if any(abs(sample) >= 32_760 for sample in frame):
            clipped_run += 1
            if clipped_run >= clipped_run_frames:
                return True
        else:
            clipped_run = 0

        for channel, sample in enumerate(frame):
            if abs(sample - previous[channel]) >= jump_threshold:
                jump_count += 1
                if jump_count > maximum_jumps:
                    return True
            previous[channel] = sample
    return False


def trim_excessive_leading_silence(
    audio: bytes,
    trigger_seconds: float = 0.25,
    keep_seconds: float = 0.08,
    silence_threshold: int = 64,
) -> bytes:
    """긴 시작 무음만 줄이고 첫 음절 앞의 짧은 여유는 보존합니다."""
    with wave.open(BytesIO(audio), "rb") as source:
        params = source.getparams()
        frames = source.readframes(source.getnframes())

    samples = array("h")
    samples.frombytes(frames)
    if byteorder == "big":
        samples.byteswap()

    first_active_frame = None
    for offset in range(0, len(samples), params.nchannels):
        frame = samples[offset : offset + params.nchannels]
        if frame and any(abs(sample) >= silence_threshold for sample in frame):
            first_active_frame = offset // params.nchannels
            break
    trigger_frames = round(params.framerate * trigger_seconds)
    if first_active_frame is None or first_active_frame <= trigger_frames:
        return audio

    keep_frames = round(params.framerate * keep_seconds)
    trim_frames = max(0, first_active_frame - keep_frames)
    bytes_per_frame = params.nchannels * params.sampwidth
    output = BytesIO()
    with wave.open(output, "wb") as destination:
        destination.setparams(params)
        destination.writeframes(frames[trim_frames * bytes_per_frame :])
    return output.getvalue()


def ensure_leading_silence(
    audio: bytes,
    minimum_seconds: float = 0.20,
    silence_threshold: int = 64,
) -> bytes:
    """첫 음절이 재생 시작 경계에 붙지 않도록 최소 앞 여백을 보장합니다."""
    with wave.open(BytesIO(audio), "rb") as source:
        params = source.getparams()
        frames = source.readframes(source.getnframes())

    samples = array("h")
    samples.frombytes(frames)
    if byteorder == "big":
        samples.byteswap()

    first_active_frame = None
    for offset in range(0, len(samples), params.nchannels):
        frame = samples[offset : offset + params.nchannels]
        if frame and any(abs(sample) >= silence_threshold for sample in frame):
            first_active_frame = offset // params.nchannels
            break
    if first_active_frame is None:
        return audio

    minimum_frames = round(params.framerate * minimum_seconds)
    missing_frames = max(0, minimum_frames - first_active_frame)
    if missing_frames == 0:
        return audio

    silence = b"\x00" * (missing_frames * params.nchannels * params.sampwidth)
    output = BytesIO()
    with wave.open(output, "wb") as destination:
        destination.setparams(params)
        destination.writeframes(silence)
        destination.writeframes(frames)
    return output.getvalue()


def normalize_wav_peak(
    audio: bytes,
    target_dbfs: float = -3.0,
    max_gain_db: float = 18.0,
) -> bytes:
    """16-bit PCM WAV의 억양을 보존하며 전체 음량만 안전하게 맞춥니다."""
    with wave.open(BytesIO(audio), "rb") as source:
        params = source.getparams()
        frames = source.readframes(source.getnframes())

    samples = array("h")
    samples.frombytes(frames)
    if byteorder == "big":
        samples.byteswap()

    peak = max(abs(sample) for sample in samples)
    target_peak = int(32767 * pow(10.0, target_dbfs / 20.0))
    max_gain = pow(10.0, max_gain_db / 20.0)
    gain = min(target_peak / peak, max_gain)
    normalized = array(
        "h",
        (max(-32768, min(32767, round(sample * gain))) for sample in samples),
    )
    if byteorder == "big":
        normalized.byteswap()

    output = BytesIO()
    with wave.open(output, "wb") as destination:
        destination.setparams(params)
        destination.writeframes(normalized.tobytes())
    return output.getvalue()


def normalize_wav_loudness(
    audio: bytes,
    target_dbfs: float = -20.0,
    peak_ceiling_dbfs: float = -3.0,
    max_gain_db: float = 18.0,
) -> bytes:
    """무음을 제외한 RMS를 기준으로 조각 사이의 체감 음량을 맞춥니다."""
    with wave.open(BytesIO(audio), "rb") as source:
        params = source.getparams()
        frames = source.readframes(source.getnframes())

    samples = array("h")
    samples.frombytes(frames)
    if byteorder == "big":
        samples.byteswap()

    active = [sample for sample in samples if abs(sample) >= 64]
    if not active:
        return audio
    rms = sqrt(sum(sample * sample for sample in active) / len(active))
    peak = max(abs(sample) for sample in samples)
    target_rms = 32767 * pow(10.0, target_dbfs / 20.0)
    peak_ceiling = 32767 * pow(10.0, peak_ceiling_dbfs / 20.0)
    max_gain = pow(10.0, max_gain_db / 20.0)
    gain = min(target_rms / rms, peak_ceiling / peak, max_gain)

    normalized = array(
        "h",
        (max(-32768, min(32767, round(sample * gain))) for sample in samples),
    )
    if byteorder == "big":
        normalized.byteswap()

    output = BytesIO()
    with wave.open(output, "wb") as destination:
        destination.setparams(params)
        destination.writeframes(normalized.tobytes())
    return output.getvalue()


def merge_wav_chunks(
    chunks: list[bytes], silence_seconds: float | list[float] = 0.12
) -> bytes:
    """동일 형식의 PCM WAV 조각을 짧은 무음과 함께 하나로 연결합니다."""
    if not chunks:
        raise EngineResponseError("No WAV chunks were provided for merging.")
    if len(chunks) == 1:
        return chunks[0]

    params = None
    frame_parts: list[bytes] = []
    for chunk in chunks:
        with wave.open(BytesIO(chunk), "rb") as source:
            chunk_params = source.getparams()
            if params is None:
                params = chunk_params
            elif (
                chunk_params.nchannels,
                chunk_params.sampwidth,
                chunk_params.framerate,
                chunk_params.comptype,
            ) != (
                params.nchannels,
                params.sampwidth,
                params.framerate,
                params.comptype,
            ):
                raise EngineResponseError("GPT-SoVITS returned incompatible WAV chunks.")
            frame_parts.append(source.readframes(source.getnframes()))

    assert params is not None
    if isinstance(silence_seconds, list):
        if len(silence_seconds) != len(frame_parts) - 1:
            raise EngineResponseError("A pause is required between every WAV chunk.")
        pause_values = silence_seconds
    else:
        pause_values = [silence_seconds] * (len(frame_parts) - 1)

    combined = bytearray(frame_parts[0])
    for pause, frames in zip(pause_values, frame_parts[1:], strict=True):
        combined.extend(
            b"\x00"
            * (round(params.framerate * pause) * params.nchannels * params.sampwidth)
        )
        combined.extend(frames)
    output = BytesIO()
    with wave.open(output, "wb") as destination:
        destination.setparams(params)
        destination.writeframes(combined)
    return output.getvalue()
