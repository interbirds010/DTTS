import wave
from io import BytesIO
from struct import pack


def make_wav(amplitude: int = 1000, frame_count: int = 240) -> bytes:
    output = BytesIO()
    with wave.open(output, "wb") as wav_file:
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(24000)
        wav_file.writeframes(pack("<h", amplitude) * frame_count)
    return output.getvalue()
