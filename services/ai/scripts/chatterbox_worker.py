"""Chatterbox Multilingual V3를 9881에서 단일 GPU 상주시키는 로컬 worker입니다."""

from __future__ import annotations

import argparse
import json
import math
import os
import random
import re
import shutil
import subprocess
import tempfile
import threading
import wave
from array import array
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import BytesIO
from pathlib import Path
from sys import byteorder
from urllib.parse import parse_qs, urlparse

MODEL_REVISION = "5bb1f6ee58e50c3b8d408bc82a6d3740c2db6e18"
MAX_REQUEST_BYTES = 32 * 1024
ATEMPO_TIMEOUT_SECONDS = 120
MIN_PHRASE_VOICED_CHARACTERS = 4
MAX_PHRASE_CHUNKS = 12
MIN_PACE_RATE = 0.85
MAX_PACE_RATE = 1.25
BOUNDARY_PATTERN = re.compile(r"[,，:：;；.!?。？！…]+[\"'”’)}\]]*\s*")
NON_VOICED_CHARACTERS = frozenset(
    ",，:：;；.!?。？！…\"'“”‘’()[]{}<>《》〈〉「」『』【】"
)


@dataclass(frozen=True)
class SpeechPhrase:
    text: str
    pause_seconds: float = 0.0


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=9881)
    return parser.parse_args()


def model_snapshot() -> Path:
    cache = Path(os.environ["HF_HOME"]).resolve()
    snapshot = (
        cache
        / "hub"
        / "models--ResembleAI--chatterbox"
        / "snapshots"
        / MODEL_REVISION
    )
    required = (
        "ve.pt",
        "t3_mtl23ls_v3.safetensors",
        "s3gen.pt",
        "grapheme_mtl_merged_expanded_v1.json",
        "conds.pt",
        "Cangjie5_TC.json",
    )
    missing = [name for name in required if not (snapshot / name).is_file()]
    if missing:
        raise RuntimeError(
            "Chatterbox V3 필수 모델이 없습니다. 선택 설치를 다시 실행해 주세요: "
            + ", ".join(missing)
        )
    return snapshot


@contextmanager
def temporary_wav_path() -> Iterator[Path]:
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as temporary:
        path = Path(temporary.name)
    try:
        yield path
    finally:
        path.unlink(missing_ok=True)


def apply_ffmpeg_atempo(
    input_path: Path,
    output_path: Path,
    speed: float,
    *,
    ffmpeg_path: str | None = None,
) -> None:
    if not 0.5 <= speed <= 2.0:
        raise ValueError("음성 속도는 0.5에서 2.0 사이여야 합니다.")
    executable = ffmpeg_path or shutil.which("ffmpeg")
    if not executable:
        raise RuntimeError(
            "고품질 속도 조절에 필요한 FFmpeg를 찾지 못했습니다. "
            "FFmpeg 설치 상태를 확인해 주세요."
        )
    command = [
        executable,
        "-hide_banner",
        "-loglevel",
        "error",
        "-nostdin",
        "-y",
        "-i",
        str(input_path),
        "-filter:a",
        f"atempo={speed:.6f}",
        "-c:a",
        "pcm_s16le",
        str(output_path),
    ]
    try:
        completed = subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=ATEMPO_TIMEOUT_SECONDS,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            shell=False,
            check=False,
        )
    except FileNotFoundError as exc:
        raise RuntimeError(
            "고품질 속도 조절에 필요한 FFmpeg를 실행하지 못했습니다."
        ) from exc
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("Chatterbox 음성 속도 조절 시간이 초과되었습니다.") from exc
    if completed.returncode != 0 or not output_path.is_file() or output_path.stat().st_size == 0:
        detail = completed.stderr.decode("utf-8", errors="replace").strip()[:600]
        message = "Chatterbox 음성 속도 조절에 실패했습니다."
        if detail:
            message = f"{message} FFmpeg: {detail}"
        raise RuntimeError(message)


def apply_atempo_to_wav_bytes(audio: bytes, speed: float) -> bytes:
    if abs(speed - 1.0) < 0.001:
        return audio
    with temporary_wav_path() as input_path, temporary_wav_path() as output_path:
        input_path.write_bytes(audio)
        apply_ffmpeg_atempo(input_path, output_path, speed)
        return output_path.read_bytes()


def split_speech_phrases(text: str) -> list[SpeechPhrase]:
    raw: list[SpeechPhrase] = []
    cursor = 0
    for match in BOUNDARY_PATTERN.finditer(text):
        if _embedded_numeric_boundary(text, match.start(), match.end()):
            continue
        if _voiced_character_count(text[match.end() :]) == 0:
            continue
        raw.append(
            SpeechPhrase(
                text=text[cursor : match.end()],
                pause_seconds=_boundary_pause_seconds(match.group()),
            )
        )
        cursor = match.end()
    raw.append(SpeechPhrase(text=text[cursor:]))

    phrases = raw
    index = 0
    while index < len(phrases) - 1:
        if (
            _voiced_character_count(phrases[index].text)
            < MIN_PHRASE_VOICED_CHARACTERS
            or _voiced_character_count(phrases[index + 1].text)
            < MIN_PHRASE_VOICED_CHARACTERS
        ):
            phrases[index : index + 2] = [
                SpeechPhrase(
                    text=phrases[index].text + phrases[index + 1].text,
                    pause_seconds=phrases[index + 1].pause_seconds,
                )
            ]
            index = max(0, index - 1)
            continue
        index += 1

    while len(phrases) > MAX_PHRASE_CHUNKS:
        merge_index = min(
            range(len(phrases) - 1),
            key=lambda item: _voiced_character_count(phrases[item].text)
            + _voiced_character_count(phrases[item + 1].text),
        )
        phrases[merge_index : merge_index + 2] = [
            SpeechPhrase(
                text=phrases[merge_index].text + phrases[merge_index + 1].text,
                pause_seconds=phrases[merge_index + 1].pause_seconds,
            )
        ]
    return phrases


def merge_pcm_wav_chunks(chunks: list[bytes], pauses_seconds: list[float]) -> bytes:
    if not chunks or len(pauses_seconds) != len(chunks) - 1:
        raise RuntimeError("Chatterbox 문장 조각과 호흡 간격이 올바르지 않습니다.")
    if len(chunks) == 1:
        return chunks[0]

    parameters = None
    frame_parts: list[bytes] = []
    for chunk in chunks:
        try:
            with wave.open(BytesIO(chunk), "rb") as source:
                current = source.getparams()
                frames = source.readframes(source.getnframes())
        except (EOFError, wave.Error) as exc:
            raise RuntimeError("Chatterbox 문장 조각 WAV가 손상되었습니다.") from exc
        if current.sampwidth != 2 or current.comptype != "NONE":
            raise RuntimeError("Chatterbox 문장 조각은 16-bit PCM WAV여야 합니다.")
        if parameters is None:
            parameters = current
        elif (
            current.nchannels,
            current.sampwidth,
            current.framerate,
            current.comptype,
        ) != (
            parameters.nchannels,
            parameters.sampwidth,
            parameters.framerate,
            parameters.comptype,
        ):
            raise RuntimeError("Chatterbox 문장 조각 WAV 형식이 서로 다릅니다.")
        frame_parts.append(frames)

    assert parameters is not None
    combined = bytearray(frame_parts[0])
    for pause, frames in zip(pauses_seconds, frame_parts[1:], strict=True):
        pause_frames = round(parameters.framerate * pause)
        combined.extend(
            b"\x00" * (pause_frames * parameters.nchannels * parameters.sampwidth)
        )
        combined.extend(frames)
    output = BytesIO()
    with wave.open(output, "wb") as destination:
        destination.setparams(parameters)
        destination.writeframes(combined)
    return output.getvalue()


def phrase_pace_rates(phrases: list[SpeechPhrase], chunks: list[bytes]) -> list[float]:
    if len(phrases) != len(chunks):
        raise RuntimeError("Chatterbox 문장 조각 수가 일치하지 않습니다.")
    metrics: list[tuple[int, float] | None] = []
    total_characters = 0
    total_duration = 0.0
    for phrase, chunk in zip(phrases, chunks, strict=True):
        character_count = _voiced_character_count(phrase.text)
        duration = _active_speech_duration_seconds(chunk)
        if character_count < MIN_PHRASE_VOICED_CHARACTERS or duration < 0.25:
            metrics.append(None)
            continue
        metrics.append((character_count, duration))
        total_characters += character_count
        total_duration += duration
    if total_characters == 0 or sum(metric is not None for metric in metrics) < 2:
        return [1.0] * len(chunks)

    target_seconds_per_character = total_duration / total_characters
    rates = []
    for metric in metrics:
        if metric is None:
            rates.append(1.0)
            continue
        character_count, duration = metric
        rate = (duration / character_count) / target_seconds_per_character
        rate = min(MAX_PACE_RATE, max(MIN_PACE_RATE, rate))
        rates.append(1.0 if abs(rate - 1.0) < 0.04 else round(rate, 4))
    return rates


def normalize_phrase_pace(
    phrases: list[SpeechPhrase], chunks: list[bytes]
) -> list[bytes]:
    rates = phrase_pace_rates(phrases, chunks)
    return [
        apply_atempo_to_wav_bytes(chunk, rate)
        for chunk, rate in zip(chunks, rates, strict=True)
    ]


def _voiced_character_count(text: str) -> int:
    return sum(
        1
        for character in text
        if not character.isspace() and character not in NON_VOICED_CHARACTERS
    )


def _active_speech_duration_seconds(audio: bytes) -> float:
    try:
        with wave.open(BytesIO(audio), "rb") as source:
            sample_rate = source.getframerate()
            channels = source.getnchannels()
            sample_width = source.getsampwidth()
            frames = source.readframes(source.getnframes())
    except (EOFError, wave.Error) as exc:
        raise RuntimeError("Chatterbox 문장 조각 WAV가 손상되었습니다.") from exc
    if sample_width != 2 or sample_rate <= 0 or channels < 1:
        raise RuntimeError("Chatterbox 문장 조각은 16-bit PCM WAV여야 합니다.")
    samples = array("h")
    samples.frombytes(frames)
    if byteorder == "big":
        samples.byteswap()
    window_frames = max(1, round(sample_rate * 0.01))
    window_samples = window_frames * channels
    rms_values = []
    for offset in range(0, len(samples), window_samples):
        window = samples[offset : offset + window_samples]
        if window:
            rms_values.append(math.sqrt(sum(value * value for value in window) / len(window)))
    if not rms_values:
        return 0.0
    threshold = max(64.0, max(rms_values) * 0.02)
    active = [index for index, rms in enumerate(rms_values) if rms >= threshold]
    if not active:
        return 0.0
    return (active[-1] - active[0] + 1) * window_frames / sample_rate


def _embedded_numeric_boundary(text: str, start: int, end: int) -> bool:
    punctuation = text[start:end].rstrip().rstrip("\"'”’)}]")
    return (
        punctuation in {".", ":"}
        and start > 0
        and end < len(text)
        and text[start - 1].isdigit()
        and text[end].isdigit()
    )


def _boundary_pause_seconds(boundary: str) -> float:
    punctuation = boundary.rstrip().rstrip("\"'”’)}]")
    if any(character in punctuation for character in "?!？！"):
        return 0.26
    if any(character in punctuation for character in ".。…"):
        return 0.30
    if any(character in punctuation for character in ":：;；"):
        return 0.22
    return 0.18


class ChatterboxRuntime:
    def __init__(self) -> None:
        import torch
        from chatterbox.mtl_tts import ChatterboxMultilingualTTS, Conditionals

        if not torch.cuda.is_available():
            raise RuntimeError("Chatterbox V3를 실행할 NVIDIA CUDA GPU를 찾지 못했습니다.")
        self.torch = torch
        self.snapshot = model_snapshot()
        self.conditionals_type = Conditionals
        self.builtin_conditionals_path = self.snapshot / "conds.pt"
        self.model = ChatterboxMultilingualTTS.from_local(
            self.snapshot, device="cuda", t3_model="v3"
        )

    def synthesize(self, payload: dict[str, object]) -> bytes:
        text = payload.get("text")
        conditioning_mode = payload.get("conditioning_mode", "reference")
        reference_value = payload.get("reference_path")
        if not isinstance(text, str) or not text.strip() or len(text) > 500:
            raise ValueError("합성 문장은 1자에서 500자 사이여야 합니다.")
        if conditioning_mode not in {"reference", "builtin"}:
            raise ValueError("Chatterbox conditioning mode가 올바르지 않습니다.")
        speed = float(payload.get("speed", 1.0))
        exaggeration = float(payload.get("exaggeration", 0.5))
        cfg_weight = float(payload.get("cfg_weight", 0.5))
        temperature = float(payload.get("temperature", 0.8))
        seed = int(payload.get("seed", 246_813))
        phrase_pauses = payload.get("phrase_pauses") is True
        if not 0.5 <= speed <= 2.0:
            raise ValueError("음성 속도는 0.5에서 2.0 사이여야 합니다.")
        if not 0.0 <= exaggeration <= 2.0:
            raise ValueError("감정 강도는 0.0에서 2.0 사이여야 합니다.")
        if not 0.0 <= cfg_weight <= 1.0:
            raise ValueError("CFG weight는 0.0에서 1.0 사이여야 합니다.")
        if not 0.05 <= temperature <= 2.0:
            raise ValueError("temperature는 0.05에서 2.0 사이여야 합니다.")

        if conditioning_mode == "builtin":
            self.model.conds = self.conditionals_type.load(
                self.builtin_conditionals_path, map_location="cuda"
            ).to("cuda")
        else:
            if not isinstance(reference_value, str):
                raise ValueError("Chatterbox 기준 음성 경로가 없습니다.")
            reference = Path(reference_value).resolve()
            if not reference.is_file():
                raise ValueError("Chatterbox 기준 음성을 찾지 못했습니다.")
            self.model.prepare_conditionals(str(reference), exaggeration=exaggeration)
        phrases = (
            split_speech_phrases(text.strip())
            if phrase_pauses
            else [SpeechPhrase(text.strip())]
        )
        chunks = [
            self._generate_phrase(
                phrase.text.strip(),
                exaggeration=exaggeration,
                cfg_weight=cfg_weight,
                temperature=temperature,
                speed=speed,
                seed=seed,
            )
            for phrase in phrases
        ]
        if phrase_pauses and len(chunks) > 1:
            chunks = normalize_phrase_pace(phrases, chunks)
        return merge_pcm_wav_chunks(
            chunks,
            [phrase.pause_seconds for phrase in phrases[:-1]],
        )

    def _generate_phrase(
        self,
        text: str,
        *,
        exaggeration: float,
        cfg_weight: float,
        temperature: float,
        speed: float,
        seed: int,
    ) -> bytes:
        import torchaudio

        random.seed(seed)
        self.torch.manual_seed(seed)
        self.torch.cuda.manual_seed_all(seed)
        wav = self.model.generate(
            text,
            language_id="ko",
            exaggeration=exaggeration,
            cfg_weight=cfg_weight,
            temperature=temperature,
        )
        with temporary_wav_path() as output_path:
            torchaudio.save(
                str(output_path),
                wav,
                self.model.sr,
                encoding="PCM_S",
                bits_per_sample=16,
            )
            if speed != 1.0:
                with temporary_wav_path() as adjusted_path:
                    apply_ffmpeg_atempo(output_path, adjusted_path, speed)
                    return adjusted_path.read_bytes()
            return output_path.read_bytes()


def make_handler(runtime: ChatterboxRuntime) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        server_version = "DTTS-Chatterbox/1.0"

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            if parsed.path == "/health":
                self._send_json(HTTPStatus.OK, {"status": "ok", "model": "v3"})
                return
            if parsed.path == "/control" and parse_qs(parsed.query).get("command") == [
                "exit"
            ]:
                self._send_json(HTTPStatus.OK, {"status": "stopping"})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "지원하지 않는 경로입니다."})

        def do_POST(self) -> None:  # noqa: N802
            if urlparse(self.path).path != "/synthesize":
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "지원하지 않는 경로입니다."})
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length <= 0 or length > MAX_REQUEST_BYTES:
                    raise ValueError("Chatterbox 요청 크기가 올바르지 않습니다.")
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                if not isinstance(payload, dict):
                    raise ValueError("Chatterbox 요청 형식이 올바르지 않습니다.")
                audio = runtime.synthesize(payload)
            except (ValueError, OSError, RuntimeError) as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return
            except Exception as exc:
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {"error": f"Chatterbox V3 합성 중 오류가 발생했습니다: {exc}"},
                )
                return
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "audio/wav")
            self.send_header("Content-Length", str(len(audio)))
            self.end_headers()
            self.wfile.write(audio)

        def log_message(self, message: str, *args: object) -> None:
            print(f"[chatterbox-worker] {self.address_string()} {message % args}", flush=True)

        def _send_json(self, status: HTTPStatus, data: dict[str, object]) -> None:
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    return Handler


def main() -> None:
    args = parse_args()
    runtime = ChatterboxRuntime()
    server = HTTPServer((args.host, args.port), make_handler(runtime))
    print(f"[ready] Chatterbox Multilingual V3 worker http://{args.host}:{args.port}", flush=True)
    try:
        server.serve_forever()
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
