from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import wave
from array import array
from datetime import datetime, timezone
from math import sqrt
from pathlib import Path
from sys import byteorder
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = PROJECT_ROOT / "services" / "ai" / "config" / "original-voices-v1.json"
DEFAULT_OUTPUT_ROOT = PROJECT_ROOT / "storage" / "original-voices" / "candidates"
PROMPTS_ROOT = (PROJECT_ROOT / "services" / "ai" / "prompts").resolve()
EMOTIONS = ("normal", "happy", "sad", "angry")
AUDITION_TESTS = ("mixed", "long")
EXPECTED_VOICE_IDS = (
    "nari",
    "nseoa",
    "nyuna",
    "njia",
    "nminjun",
    "njihoon",
    "ndoyoon",
    "nharam",
    "nbomi",
    "ntori",
)
EXPECTED_PRESETS = {"F1", "F2", "F3", "F4", "F5", "M1", "M2", "M3", "M4", "M5"}
PINNED_MODEL_REVISION = "724fb5abbf5502583fb520898d45929e62f02c0b"
RUN_ID_PATTERN = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$")
SILENCE_THRESHOLD = 64
EDGE_PADDING_SECONDS = 0.08
TARGET_PEAK = 0.8


class ConfigError(ValueError):
    pass


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def load_config(path: Path) -> dict[str, Any]:
    try:
        config = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ConfigError(f"후보 음성 설정을 읽을 수 없습니다: {path}") from exc
    validate_config(config)
    return config


def validate_config(config: dict[str, Any]) -> None:
    generator = config.get("generator")
    if not isinstance(generator, dict):
        raise ConfigError("generator 설정이 필요합니다.")
    if generator.get("sdk") != "supertonic" or generator.get("model") != "supertonic-3":
        raise ConfigError("Supertonic 3 Python SDK만 후보 생성에 사용할 수 있습니다.")
    if generator.get("model_revision") != PINNED_MODEL_REVISION:
        raise ConfigError("검증된 Supertonic 3 모델 revision을 사용해야 합니다.")
    if generator.get("language") != "ko":
        raise ConfigError("후보 음성 언어는 ko여야 합니다.")
    audition_tests = config.get("audition_tests")
    if not isinstance(audition_tests, dict) or tuple(audition_tests) != AUDITION_TESTS:
        raise ConfigError("혼합 발음과 긴 문장 검수 설정이 필요합니다.")
    for test_id, settings in audition_tests.items():
        if not isinstance(settings, dict) or not isinstance(settings.get("text"), str):
            raise ConfigError(f"{test_id} 검수 대사가 올바르지 않습니다.")
        if not settings["text"].strip() or not isinstance(settings.get("steps"), int):
            raise ConfigError(f"{test_id} 검수 설정이 올바르지 않습니다.")

    voices = config.get("voices")
    if not isinstance(voices, list) or len(voices) != len(EXPECTED_VOICE_IDS):
        raise ConfigError("원본 후보 음성은 정확히 10개여야 합니다.")
    ids = [voice.get("id") for voice in voices if isinstance(voice, dict)]
    presets = [voice.get("preset") for voice in voices if isinstance(voice, dict)]
    if tuple(ids) != EXPECTED_VOICE_IDS:
        raise ConfigError("후보 음성 ID 또는 순서가 명세와 다릅니다.")
    if set(presets) != EXPECTED_PRESETS or len(set(presets)) != len(EXPECTED_PRESETS):
        raise ConfigError("F1~F5와 M1~M5 preset은 각각 한 번만 사용해야 합니다.")

    for voice in voices:
        for key in ("display_name", "gender", "description"):
            if not isinstance(voice.get(key), str) or not voice[key].strip():
                raise ConfigError(f"{voice.get('id', '?')}의 {key} 값이 비어 있습니다.")
        tags = voice.get("tags")
        if not isinstance(tags, list) or not tags or not all(isinstance(tag, str) for tag in tags):
            raise ConfigError(f"{voice['id']}의 tags가 올바르지 않습니다.")
        emotions = voice.get("emotions")
        if not isinstance(emotions, dict) or tuple(emotions) != EMOTIONS:
            raise ConfigError(f"{voice['id']}에는 네 감정 설정이 순서대로 모두 필요합니다.")
        for emotion_id, settings in emotions.items():
            if not isinstance(settings, dict):
                raise ConfigError(f"{voice['id']}/{emotion_id} 설정이 올바르지 않습니다.")
            text = settings.get("text")
            speed = settings.get("speed")
            steps = settings.get("steps")
            if not isinstance(text, str) or not text.strip():
                raise ConfigError(f"{voice['id']}/{emotion_id} 대사가 비어 있습니다.")
            if not isinstance(speed, (int, float)) or not 0.7 <= speed <= 2.0:
                raise ConfigError(f"{voice['id']}/{emotion_id} speed가 범위를 벗어났습니다.")
            if not isinstance(steps, int) or not 1 <= steps <= 100:
                raise ConfigError(f"{voice['id']}/{emotion_id} steps가 범위를 벗어났습니다.")


def prepare_run_directory(output_root: Path, run_id: str) -> Path:
    if not RUN_ID_PATTERN.fullmatch(run_id):
        raise ValueError("run-id는 영문자 또는 숫자로 시작하는 안전한 파일명이어야 합니다.")
    root = output_root.resolve()
    if root == PROMPTS_ROOT or PROMPTS_ROOT in root.parents:
        raise ValueError("후보 출력 경로는 services/ai/prompts 안에 둘 수 없습니다.")
    run_dir = (root / run_id).resolve()
    if root != run_dir.parent:
        raise ValueError("run-id가 후보 출력 루트를 벗어났습니다.")
    if run_dir.exists() and any(run_dir.iterdir()):
        raise FileExistsError(f"비어 있지 않은 기존 run-id는 덮어쓸 수 없습니다: {run_dir}")
    run_dir.mkdir(parents=True, exist_ok=True)
    return run_dir


def select_voices(config: dict[str, Any], requested: list[str] | None) -> list[dict[str, Any]]:
    voices = config["voices"]
    if not requested:
        return voices
    normalized = [item for value in requested for item in value.split(",") if item]
    if len(normalized) != len(set(normalized)):
        raise ValueError("--voices에 같은 음성을 중복 지정할 수 없습니다.")
    by_id = {voice["id"]: voice for voice in voices}
    unknown = [voice_id for voice_id in normalized if voice_id not in by_id]
    if unknown:
        raise ValueError(f"알 수 없는 후보 음성 ID입니다: {', '.join(unknown)}")
    return [by_id[voice_id] for voice_id in normalized]


def wav_metadata(path: Path) -> dict[str, int | float]:
    with wave.open(str(path), "rb") as source:
        channels = source.getnchannels()
        sample_width = source.getsampwidth()
        sample_rate = source.getframerate()
        frame_count = source.getnframes()
        frames = source.readframes(frame_count)
    if sample_width != 2:
        raise ValueError(f"16-bit PCM이 아닌 WAV가 생성되었습니다: {path}")
    samples = array("h")
    samples.frombytes(frames)
    if byteorder == "big":
        samples.byteswap()
    peak = max((abs(sample) for sample in samples), default=0) / 32768.0
    rms = sqrt(sum(sample * sample for sample in samples) / len(samples)) / 32768.0
    return {
        "channels": channels,
        "sample_width_bytes": sample_width,
        "sample_rate_hz": sample_rate,
        "frame_count": frame_count,
        "duration_seconds": round(frame_count / sample_rate, 6),
        "peak": round(peak, 8),
        "rms": round(rms, 8),
    }


def postprocess_wav(path: Path) -> None:
    """생성 음성의 과도한 앞뒤 무음을 줄이고 피크 음량을 일정하게 맞춥니다."""
    with wave.open(str(path), "rb") as source:
        channels = source.getnchannels()
        sample_width = source.getsampwidth()
        sample_rate = source.getframerate()
        compression = source.getcomptype()
        frames = source.readframes(source.getnframes())
    if channels != 1 or sample_width != 2 or compression != "NONE":
        raise ValueError(f"후처리는 mono 16-bit PCM WAV만 지원합니다: {path}")

    samples = array("h")
    samples.frombytes(frames)
    if byteorder == "big":
        samples.byteswap()
    active = [index for index, sample in enumerate(samples) if abs(sample) >= SILENCE_THRESHOLD]
    if not active:
        raise ValueError(f"생성된 WAV가 무음입니다: {path}")

    padding = round(sample_rate * EDGE_PADDING_SECONDS)
    start = max(0, active[0] - padding)
    end = min(len(samples), active[-1] + padding + 1)
    trimmed = samples[start:end]
    peak = max(abs(sample) for sample in trimmed)
    gain = min(32767 / peak, TARGET_PEAK * 32768 / peak)
    normalized = array(
        "h",
        (max(-32768, min(32767, round(sample * gain))) for sample in trimmed),
    )
    if byteorder == "big":
        normalized.byteswap()
    with wave.open(str(path), "wb") as destination:
        destination.setnchannels(1)
        destination.setsampwidth(2)
        destination.setframerate(sample_rate)
        destination.writeframes(normalized.tobytes())


def write_review(run_dir: Path, run_id: str, voices: list[dict[str, Any]]) -> Path:
    lines = [
        f"# DTTS 원본 보이스 후보 검수 — {run_id}",
        "",
        "이 파일의 음원은 승인 전 후보이며 `services/ai/prompts`에 등록되지 않습니다.",
        "",
    ]
    labels = {"normal": "일반", "happy": "기쁨", "sad": "슬픔", "angry": "화남"}
    for voice in voices:
        lines.extend(
            [
                f"## {voice['display_name']} (`{voice['id']}`)",
                "",
                voice["description"],
                "",
                f"- Supertonic preset: `{voice['preset']}`",
                "",
                "| 감정 | 대사 | 후보 WAV |",
                "|---|---|---|",
            ]
        )
        for emotion_id in EMOTIONS:
            settings = voice["emotions"][emotion_id]
            relative_path = f"{voice['id']}/{emotion_id}/reference.wav"
            safe_text = settings["text"].replace("|", "\\|")
            lines.append(
                f"| {labels[emotion_id]} | {safe_text} | "
                f"[재생/열기]({relative_path}) |"
            )
        lines.extend(
            [
                "",
                "| 추가 검수 | 후보 WAV |",
                "|---|---|",
                f"| 혼합 발음 | [재생/열기]({voice['id']}/auditions/mixed.wav) |",
                f"| 긴 문장 | [재생/열기]({voice['id']}/auditions/long.wav) |",
                "",
            ]
        )
    review_path = run_dir / "review.md"
    review_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return review_path


def generate_candidates(
    config_path: Path,
    output_root: Path,
    run_id: str,
    requested_voices: list[str] | None = None,
) -> Path:
    config_path = config_path.resolve()
    config = load_config(config_path)
    voices = select_voices(config, requested_voices)
    run_dir = prepare_run_directory(output_root, run_id)
    generator = config["generator"]

    from supertonic import TTS
    from supertonic import __version__ as sdk_version
    from supertonic.config import get_model_revision

    actual_revision = get_model_revision(generator["model"])
    if actual_revision != generator["model_revision"]:
        raise RuntimeError(
            "SUPERTONIC_MODEL_REVISION 환경 변수가 고정 revision과 다릅니다: "
            f"{actual_revision}"
        )
    tts = TTS(model=generator["model"])
    clips: list[dict[str, Any]] = []
    for voice in voices:
        style = tts.get_voice_style(voice["preset"])
        for emotion_id in EMOTIONS:
            settings = voice["emotions"][emotion_id]
            destination = run_dir / voice["id"] / emotion_id / "reference.wav"
            destination.parent.mkdir(parents=True, exist_ok=True)
            waveform, _ = tts.synthesize(
                settings["text"],
                voice_style=style,
                total_steps=settings["steps"],
                speed=settings["speed"],
                silence_duration=generator["silence_duration_seconds"],
                lang=generator["language"],
            )
            tts.save_audio(waveform, str(destination))
            postprocess_wav(destination)
            metadata = wav_metadata(destination)
            clips.append(
                {
                    "voice_id": voice["id"],
                    "display_name": voice["display_name"],
                    "emotion_id": emotion_id,
                    "relative_path": destination.relative_to(run_dir).as_posix(),
                    "preset": voice["preset"],
                    "text": settings["text"],
                    "params": {
                        "language": generator["language"],
                        "speed": settings["speed"],
                        "steps": settings["steps"],
                        "silence_duration_seconds": generator["silence_duration_seconds"],
                    },
                    "sha256": sha256_file(destination),
                    "wav": metadata,
                }
            )
            print(f"생성 완료: {voice['id']}/{emotion_id} ({metadata['duration_seconds']}초)")
        normal_speed = voice["emotions"]["normal"]["speed"]
        for test_id in AUDITION_TESTS:
            settings = config["audition_tests"][test_id]
            destination = run_dir / voice["id"] / "auditions" / f"{test_id}.wav"
            destination.parent.mkdir(parents=True, exist_ok=True)
            waveform, _ = tts.synthesize(
                settings["text"],
                voice_style=style,
                total_steps=settings["steps"],
                speed=normal_speed,
                silence_duration=generator["silence_duration_seconds"],
                lang=generator["language"],
            )
            tts.save_audio(waveform, str(destination))
            postprocess_wav(destination)
            metadata = wav_metadata(destination)
            clips.append(
                {
                    "voice_id": voice["id"],
                    "display_name": voice["display_name"],
                    "audition_test_id": test_id,
                    "relative_path": destination.relative_to(run_dir).as_posix(),
                    "preset": voice["preset"],
                    "text": settings["text"],
                    "params": {
                        "language": generator["language"],
                        "speed": normal_speed,
                        "steps": settings["steps"],
                        "silence_duration_seconds": generator["silence_duration_seconds"],
                    },
                    "sha256": sha256_file(destination),
                    "wav": metadata,
                }
            )
            print(
                f"생성 완료: {voice['id']}/auditions/{test_id} "
                f"({metadata['duration_seconds']}초)"
            )

    manifest = {
        "schema_version": 1,
        "run_id": run_id,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "input_policy": {
            "synthetic_builtin_presets_only": True,
            "external_voice_audio_used": False,
            "personal_voice_used": False,
        },
        "sdk": {"name": generator["sdk"], "version": sdk_version},
        "model": {
            "name": generator["model"],
            "repo": generator["model_repo"],
            "revision": generator["model_revision"],
        },
        "config": {"path": str(config_path), "sha256": sha256_file(config_path)},
        "clips": clips,
    }
    manifest_path = run_dir / "manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    write_review(run_dir, run_id, voices)
    return manifest_path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="DTTS 원본 보이스 후보 WAV를 생성합니다.")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--output-root", type=Path, default=DEFAULT_OUTPUT_ROOT)
    parser.add_argument(
        "--run-id",
        default=datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S"),
    )
    parser.add_argument("--voices", nargs="+", help="생성할 후보 음성 ID 목록")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        manifest = generate_candidates(args.config, args.output_root, args.run_id, args.voices)
    except (ConfigError, FileExistsError, OSError, RuntimeError, ValueError) as exc:
        print(f"후보 생성 실패: {exc}", file=sys.stderr)
        return 1
    print(f"manifest 저장 완료: {manifest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
