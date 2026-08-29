from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import math
import sys
import wave
from datetime import datetime, timezone
from itertools import combinations
from pathlib import Path
from types import ModuleType
from typing import Any

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = (
    PROJECT_ROOT / "services" / "ai" / "config" / "original-voices-emotions-v1.json"
)
DEFAULT_OUTPUT_ROOT = PROJECT_ROOT / "storage" / "original-voices" / "emotion-candidates"
PILOT_OUTPUT_ROOT = (
    PROJECT_ROOT / "storage" / "original-voices" / "pilot-candidates"
).resolve()
PROMPTS_ROOT = (PROJECT_ROOT / "services" / "ai" / "prompts").resolve()
EMOTIONS = ("normal", "happy", "sad", "angry")
PINNED_REVISION = "724fb5abbf5502583fb520898d45929e62f02c0b"
EXPECTED_VOICE_COUNT = 8


class EmotionGenerationError(ValueError):
    pass


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_pilot_module() -> ModuleType:
    path = PROJECT_ROOT / "scripts" / "generate-original-voice-pilot-candidates.py"
    spec = importlib.util.spec_from_file_location("original_voice_pilot_for_emotions", path)
    if spec is None or spec.loader is None:
        raise RuntimeError("기존 원본 화자 생성 모듈을 불러올 수 없습니다.")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _read_json(path: Path, label: str) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise EmotionGenerationError(f"{label}을 읽을 수 없습니다: {path}") from exc
    if not isinstance(value, dict):
        raise EmotionGenerationError(f"{label}은 JSON 객체여야 합니다.")
    return value


def _finite_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def load_config(path: Path) -> dict[str, Any]:
    config = _read_json(path.resolve(), "감정 생성 설정")
    generator = config.get("generator")
    if not isinstance(generator, dict):
        raise EmotionGenerationError("generator 설정이 필요합니다.")
    if generator.get("model") != "supertonic-3":
        raise EmotionGenerationError("감정 음성은 검증된 supertonic-3 모델을 사용해야 합니다.")
    if generator.get("model_revision") != PINNED_REVISION:
        raise EmotionGenerationError("검증된 Supertonic 3 revision이 아닙니다.")
    if not isinstance(generator.get("seed"), int) or isinstance(generator.get("seed"), bool):
        raise EmotionGenerationError("generator.seed는 정수여야 합니다.")
    if not isinstance(generator.get("steps"), int) or not 2 <= generator["steps"] <= 30:
        raise EmotionGenerationError("generator.steps는 2~30이어야 합니다.")

    emotions = config.get("emotions")
    if not isinstance(emotions, dict) or tuple(emotions) != EMOTIONS:
        raise EmotionGenerationError("감정은 normal/happy/sad/angry 순서로 정확히 정의해야 합니다.")
    ranges = {
        "speed_multiplier": (0.94, 1.06),
        "pause_multiplier": (0.80, 1.20),
        "cadence_multiplier": (0.88, 1.12),
        "energy_gain_db": (-1.0, 1.0),
        "terminal_gain_db": (-0.8, 0.8),
    }
    for emotion_id, profile in emotions.items():
        if not isinstance(profile, dict):
            raise EmotionGenerationError(f"{emotion_id} 감정 설정이 올바르지 않습니다.")
        segments = profile.get("segments")
        if not isinstance(segments, list) or len(segments) < 2 or not all(
            isinstance(item, str) and item.strip() for item in segments
        ):
            raise EmotionGenerationError(f"{emotion_id} 감정에는 두 개 이상의 대사가 필요합니다.")
        for key, (minimum, maximum) in ranges.items():
            value = profile.get(key)
            if not _finite_number(value) or not minimum <= value <= maximum:
                raise EmotionGenerationError(
                    f"{emotion_id}/{key}는 화자 보존 범위 {minimum}~{maximum}를 벗어났습니다."
                )
    identity = config.get("identity_validation")
    minimum = identity.get("minimum_similarity") if isinstance(identity, dict) else None
    review = identity.get("manual_review_below") if isinstance(identity, dict) else None
    if not (_finite_number(minimum) and _finite_number(review) and 0 < minimum < review <= 1):
        raise EmotionGenerationError("화자 일관성 임계값이 올바르지 않습니다.")
    if not isinstance(config.get("selection"), str):
        raise EmotionGenerationError("최종 8명 선택 파일 경로가 필요합니다.")
    return config


def _resolve_project_path(relative_path: str, label: str) -> Path:
    path = (PROJECT_ROOT / relative_path).resolve()
    if path != PROJECT_ROOT and PROJECT_ROOT not in path.parents:
        raise EmotionGenerationError(f"{label} 경로가 프로젝트 밖을 가리킵니다.")
    return path


def load_selected_sources(selection_path: Path) -> list[dict[str, Any]]:
    selection_path = selection_path.resolve()
    selection = _read_json(selection_path, "최종 화자 선택 기록")
    voices = selection.get("voices")
    if (
        selection.get("voice_count") != EXPECTED_VOICE_COUNT
        or not isinstance(voices, list)
        or len(voices) != EXPECTED_VOICE_COUNT
    ):
        raise EmotionGenerationError("최종 선택 기록에는 정확히 8명의 화자가 있어야 합니다.")
    voice_ids = [voice.get("voice_id") for voice in voices if isinstance(voice, dict)]
    if len(voice_ids) != EXPECTED_VOICE_COUNT or len(set(voice_ids)) != EXPECTED_VOICE_COUNT:
        raise EmotionGenerationError("최종 선택 화자 ID가 누락되거나 중복되었습니다.")

    resolved: list[dict[str, Any]] = []
    for voice in voices:
        source_wav = _resolve_project_path(voice["path"], f"{voice['voice_id']} source WAV")
        if not source_wav.is_file() or PILOT_OUTPUT_ROOT not in source_wav.parents:
            raise EmotionGenerationError(
                f"{voice['voice_id']} 선택 WAV가 승인 후보 저장소에 없습니다."
            )
        run_dir = next(
            (parent for parent in source_wav.parents if parent.parent == PILOT_OUTPUT_ROOT), None
        )
        if run_dir is None:
            raise EmotionGenerationError(f"{voice['voice_id']} 원본 run을 찾을 수 없습니다.")
        manifest_path = run_dir / "manifest.json"
        manifest = _read_json(manifest_path, "원본 후보 manifest")
        if manifest.get("passed") is not True:
            raise EmotionGenerationError("품질 검증을 통과한 원본 후보만 사용할 수 있습니다.")
        policy = manifest.get("input_policy")
        external_voice_used = (
            policy.get("external_voice_audio_used") if isinstance(policy, dict) else None
        )
        if isinstance(policy, dict) and external_voice_used is None:
            legacy_audio_flags = [
                value for key, value in policy.items() if key.endswith("_audio_used")
            ]
            external_voice_used = legacy_audio_flags[0] if len(legacy_audio_flags) == 1 else None
        if (
            not isinstance(policy, dict)
            or external_voice_used is not False
            or policy.get("personal_voice_used") is not False
        ):
            raise EmotionGenerationError(
                "외부 데이터·개인 음성이 사용되지 않은 후보만 사용할 수 있습니다."
            )
        relative = source_wav.relative_to(run_dir).as_posix()
        artifacts = manifest.get("artifacts")
        artifact = next(
            (
                item
                for item in artifacts or []
                if item.get("voice_id") == voice["voice_id"]
                and item.get("candidate_id") == voice["candidate_id"]
                and item.get("relative_path") == relative
            ),
            None,
        )
        if not isinstance(artifact, dict):
            raise EmotionGenerationError(f"{voice['voice_id']} 선택 artifact를 찾을 수 없습니다.")
        source_sha256 = sha256_file(source_wav)
        if artifact.get("sha256") != source_sha256:
            raise EmotionGenerationError(f"{voice['voice_id']} 선택 WAV checksum이 달라졌습니다.")
        for key in ("ttl_weights", "dp_weights", "rhythm", "processing"):
            if not isinstance(artifact.get(key), dict):
                raise EmotionGenerationError(f"{voice['voice_id']} 원본 {key}가 누락되었습니다.")
        resolved.append(
            {
                **voice,
                "source_wav": source_wav,
                "source_wav_sha256": source_sha256,
                "source_manifest": manifest_path,
                "source_manifest_sha256": sha256_file(manifest_path),
                "source_artifact": artifact,
            }
        )
    return resolved


def build_generation_plan(config_path: Path) -> tuple[dict[str, Any], Path, list[dict[str, Any]]]:
    config_path = config_path.resolve()
    config = load_config(config_path)
    selection_path = _resolve_project_path(config["selection"], "최종 화자 선택 파일")
    sources = load_selected_sources(selection_path)
    plan: list[dict[str, Any]] = []
    for source in sources:
        artifact = source["source_artifact"]
        for emotion_id in EMOTIONS:
            profile = config["emotions"][emotion_id]
            base_rhythm = artifact["rhythm"]
            plan.append(
                {
                    "voice_id": source["voice_id"],
                    "display_name": source["display_name"],
                    "candidate_id": source["candidate_id"],
                    "emotion_id": emotion_id,
                    "segments": profile["segments"],
                    "ttl_weights": artifact["ttl_weights"],
                    "dp_weights": artifact["dp_weights"],
                    "processing": artifact["processing"],
                    "rhythm": {
                        "speed": round(base_rhythm["speed"] * profile["speed_multiplier"], 6),
                        "pause_seconds": round(
                            base_rhythm["pause_seconds"] * profile["pause_multiplier"], 6
                        ),
                        "cadence": round(
                            base_rhythm["cadence"] * profile["cadence_multiplier"], 6
                        ),
                    },
                    "emotion_dynamics": {
                        "energy_gain_db": profile["energy_gain_db"],
                        "terminal_gain_db": profile["terminal_gain_db"],
                    },
                    "source_wav": source["source_wav"],
                    "source_wav_sha256": source["source_wav_sha256"],
                    "source_manifest": source["source_manifest"],
                    "source_manifest_sha256": source["source_manifest_sha256"],
                }
            )
    if len(plan) != EXPECTED_VOICE_COUNT * len(EMOTIONS):
        raise EmotionGenerationError("감정 생성 계획은 정확히 32개여야 합니다.")
    return config, selection_path, plan


def prepare_run_directory(output_root: Path, run_id: str) -> Path:
    safe_characters = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-"
    if not run_id or any(character not in safe_characters for character in run_id):
        raise EmotionGenerationError("run-id는 안전한 파일명이어야 합니다.")
    root = output_root.resolve()
    if root == PROMPTS_ROOT or PROMPTS_ROOT in root.parents:
        raise EmotionGenerationError("감정 후보를 서비스 prompt 폴더에 직접 생성할 수 없습니다.")
    run_dir = (root / run_id).resolve()
    if run_dir.parent != root:
        raise EmotionGenerationError("run-id가 출력 루트를 벗어났습니다.")
    if run_dir.exists() and any(run_dir.iterdir()):
        raise FileExistsError(f"기존 감정 후보 run을 덮어쓸 수 없습니다: {run_dir}")
    run_dir.mkdir(parents=True, exist_ok=True)
    return run_dir


def apply_emotion_dynamics(waveform: np.ndarray, settings: dict[str, float]) -> np.ndarray:
    """피치와 스펙트럼을 바꾸지 않고 제한된 음량·문장 끝 에너지만 적용합니다."""
    result = np.asarray(waveform, dtype=np.float64).reshape(-1).copy()
    result *= 10 ** (settings["energy_gain_db"] / 20)
    terminal_frames = min(len(result), max(1, round(len(result) * 0.18)))
    terminal_gain = 10 ** (settings["terminal_gain_db"] / 20)
    result[-terminal_frames:] *= np.linspace(1.0, terminal_gain, terminal_frames)
    peak = float(np.max(np.abs(result))) if len(result) else 0.0
    if peak < 1e-8:
        raise EmotionGenerationError("감정 후처리 결과가 무음입니다.")
    if peak > 0.88:
        result *= 0.88 / peak
    return result.astype(np.float32)


def wav_metadata(path: Path) -> dict[str, int | float]:
    with wave.open(str(path), "rb") as source:
        frames = source.getnframes()
        rate = source.getframerate()
        channels = source.getnchannels()
        width = source.getsampwidth()
    if channels != 1 or width != 2 or rate < 16_000 or frames < rate * 2:
        raise EmotionGenerationError(f"PCM WAV 품질 조건을 충족하지 않습니다: {path}")
    return {
        "channels": channels,
        "sample_width_bytes": width,
        "sample_rate_hz": rate,
        "frame_count": frames,
        "duration_seconds": round(frames / rate, 6),
    }


def classify_identity(score: float, minimum: float, review_below: float) -> str:
    if score < minimum:
        return "failed"
    if score < review_below:
        return "manual_review"
    return "passed"


def generate(config_path: Path, output_root: Path, run_id: str) -> Path:
    config_path = config_path.resolve()
    config, selection_path, plan = build_generation_plan(config_path)
    run_dir = prepare_run_directory(output_root, run_id)
    pilot = load_pilot_module()

    from supertonic import TTS, Style
    from supertonic import __version__ as sdk_version
    from supertonic.config import get_model_revision

    from services.ai.app.tts.speaker_identity import SpeakerIdentityVerifier

    generator = config["generator"]
    if get_model_revision(generator["model"]) != generator["model_revision"]:
        raise RuntimeError("Supertonic 모델 revision 환경 override를 제거해 주세요.")
    tts = TTS(model=generator["model"])
    preset_styles = {name: tts.get_voice_style(name) for name in sorted(pilot.PRESETS)}
    verifier = SpeakerIdentityVerifier(PROJECT_ROOT / "vendor" / "GPT-SoVITS", device="cpu")
    artifacts: list[dict[str, Any]] = []
    embeddings: dict[tuple[str, str], Any] = {}
    for item in plan:
        style = pilot.blend_style(
            preset_styles, item["ttl_weights"], item["dp_weights"], Style
        )
        waveform = pilot.synthesize_with_rhythm(
            tts,
            style,
            item["segments"],
            item["rhythm"],
            generator["steps"],
            generator["language"],
            generator["seed"],
            f"emotion:{item['voice_id']}:{item['emotion_id']}",
        )
        waveform = pilot.apply_character_processing(
            waveform, tts.sample_rate, item["processing"]
        )
        waveform = apply_emotion_dynamics(waveform, item["emotion_dynamics"])
        destination = run_dir / item["voice_id"] / item["emotion_id"] / "reference.wav"
        pilot._write_wav(destination, waveform, tts.sample_rate)
        metadata = wav_metadata(destination)
        embeddings[(item["voice_id"], item["emotion_id"])] = verifier.embedding(destination)
        artifacts.append(
            {
                "voice_id": item["voice_id"],
                "display_name": item["display_name"],
                "candidate_id": item["candidate_id"],
                "emotion_id": item["emotion_id"],
                "relative_path": destination.relative_to(run_dir).as_posix(),
                "sha256": sha256_file(destination),
                "wav": metadata,
                "text_segments": item["segments"],
                "identity_parameters": {
                    "ttl_weights": item["ttl_weights"],
                    "dp_weights": item["dp_weights"],
                    "processing": item["processing"],
                },
                "emotion_parameters": {
                    "rhythm": item["rhythm"],
                    **item["emotion_dynamics"],
                    "pitch_shift": 0.0,
                },
                "source": {
                    "wav": str(item["source_wav"]),
                    "wav_sha256": item["source_wav_sha256"],
                    "manifest": str(item["source_manifest"]),
                    "manifest_sha256": item["source_manifest_sha256"],
                },
            }
        )

    identity = config["identity_validation"]
    comparisons: list[dict[str, Any]] = []
    for voice_id in dict.fromkeys(item["voice_id"] for item in plan):
        for left, right in combinations(EMOTIONS, 2):
            score = float(
                verifier.similarity(embeddings[(voice_id, left)], embeddings[(voice_id, right)])
            )
            comparisons.append(
                {
                    "voice_id": voice_id,
                    "left_emotion": left,
                    "right_emotion": right,
                    "speaker_similarity": round(score, 6),
                    "status": classify_identity(
                        score,
                        identity["minimum_similarity"],
                        identity["manual_review_below"],
                    ),
                }
            )
    summary = {
        status: sum(row["status"] == status for row in comparisons)
        for status in ("failed", "manual_review", "passed")
    }
    manifest = {
        "schema_version": 1,
        "run_id": run_id,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "passed": summary["failed"] == 0,
        "registry_connected": False,
        "input_policy": {
            "external_voice_audio_used": False,
            "personal_voice_used": False,
        },
        "sdk": {"name": generator["sdk"], "version": sdk_version},
        "model": {
            "name": generator["model"],
            "repo": generator["model_repo"],
            "revision": generator["model_revision"],
        },
        "selection": {"path": str(selection_path), "sha256": sha256_file(selection_path)},
        "config": {"path": str(config_path), "sha256": sha256_file(config_path)},
        "identity_policy": {
            **identity,
            "comparison_scope": "all-six-emotion-pairs-per-voice",
            "expected_comparisons": EXPECTED_VOICE_COUNT * 6,
        },
        "summary": {"artifacts": len(artifacts), "comparisons": len(comparisons), **summary},
        "artifacts": artifacts,
        "identity_comparisons": comparisons,
    }
    manifest_path = run_dir / "manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return manifest_path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="최종 8명 화자의 감정 4종 후보를 생성합니다.")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--output-root", type=Path, default=DEFAULT_OUTPUT_ROOT)
    parser.add_argument(
        "--run-id", default=datetime.now(timezone.utc).strftime("emotions-%Y%m%d-%H%M%S")
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        manifest_path = generate(args.config, args.output_root, args.run_id)
    except (EmotionGenerationError, FileExistsError, OSError, RuntimeError) as exc:
        print(f"감정 후보 생성 실패: {exc}", file=sys.stderr)
        return 1
    print(f"감정 후보 생성 완료: {manifest_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
