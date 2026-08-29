from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import wave
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
EMOTIONS = ("normal", "happy", "sad", "angry")
DEFAULT_SOURCE = (
    PROJECT_ROOT / "storage/original-voices/emotion-candidates/final-8voices-emotions-v1-20260828"
)
DEFAULT_VALIDATION = (
    PROJECT_ROOT / "storage/original-voices/emotion-validations/"
    "final-8voices-emotions-v1-strict-20260828/manifest.json"
)
DEFAULT_DESTINATION = PROJECT_ROOT / "services/ai/prompts/voices"
MAX_REFERENCE_SECONDS = 10.0
NORMALIZED_TARGET_SECONDS = 9.75
MIN_REFERENCE_SECONDS = 3.0


class RegistrationError(RuntimeError):
    pass


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def load_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RegistrationError(f"JSON 파일을 읽을 수 없습니다: {path}") from exc
    if not isinstance(data, dict):
        raise RegistrationError(f"JSON 최상위 값은 객체여야 합니다: {path}")
    return data


def relative_to_project(path: Path) -> str:
    try:
        return path.resolve().relative_to(PROJECT_ROOT).as_posix()
    except ValueError:
        return str(path.resolve())


def wav_duration(path: Path) -> float:
    try:
        with wave.open(str(path), "rb") as audio:
            return audio.getnframes() / audio.getframerate()
    except (OSError, wave.Error, ZeroDivisionError) as exc:
        raise RegistrationError(f"유효한 PCM WAV가 아닙니다: {path}") from exc


def write_runtime_reference(source: Path, destination: Path) -> dict[str, Any]:
    source_duration = wav_duration(source)
    if source_duration < MIN_REFERENCE_SECONDS:
        raise RegistrationError(
            f"GPT-SoVITS 참고 음성은 {MIN_REFERENCE_SECONDS:.1f}초 이상이어야 합니다: {source}"
        )

    if source_duration <= MAX_REFERENCE_SECONDS:
        shutil.copyfile(source, destination)
        installed_duration = wav_duration(destination)
        return {
            "transformed": False,
            "method": "copy",
            "source_duration_seconds": round(source_duration, 6),
            "installed_duration_seconds": round(installed_duration, 6),
        }

    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise RegistrationError("10초 초과 참고 음성을 정규화하려면 ffmpeg가 필요합니다.")
    speed_ratio = source_duration / NORMALIZED_TARGET_SECONDS
    command = [
        ffmpeg,
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(source),
        "-filter:a",
        f"atempo={speed_ratio:.12f}",
        "-ac",
        "1",
        "-ar",
        "44100",
        "-c:a",
        "pcm_s16le",
        str(destination),
    ]
    completed = subprocess.run(command, capture_output=True, text=True, check=False)
    if completed.returncode != 0:
        detail = completed.stderr.strip() or "알 수 없는 ffmpeg 오류"
        raise RegistrationError(f"참고 음성 길이 정규화에 실패했습니다: {detail}")
    installed_duration = wav_duration(destination)
    if not MIN_REFERENCE_SECONDS <= installed_duration <= MAX_REFERENCE_SECONDS:
        raise RegistrationError(
            f"정규화된 참고 음성 길이가 허용 범위를 벗어났습니다: {installed_duration:.6f}초"
        )
    return {
        "transformed": True,
        "method": "ffmpeg-atempo",
        "atempo_ratio": round(speed_ratio, 12),
        "target_seconds": NORMALIZED_TARGET_SECONDS,
        "maximum_allowed_seconds": MAX_REFERENCE_SECONDS,
        "source_duration_seconds": round(source_duration, 6),
        "installed_duration_seconds": round(installed_duration, 6),
        "audio_format": "pcm_s16le/mono/44100Hz",
    }


def build_registration_plan(
    source_dir: Path,
    validation_path: Path,
    destination_dir: Path,
    *,
    allow_verified_existing: bool = False,
) -> list[dict[str, Any]]:
    source_dir = source_dir.resolve()
    validation_path = validation_path.resolve()
    destination_dir = destination_dir.resolve()
    source_manifest_path = source_dir / "manifest.json"
    source_manifest = load_json(source_manifest_path)
    validation = load_json(validation_path)

    if source_manifest.get("passed") is not True:
        raise RegistrationError("감정 음성 생성 manifest가 통과 상태가 아닙니다.")
    if source_manifest.get("registry_connected") is not False:
        raise RegistrationError("이미 레지스트리에 연결된 생성 결과는 재등록할 수 없습니다.")
    if validation.get("passed") is not True:
        raise RegistrationError("엄격 화자 일관성 검증을 통과하지 못했습니다.")

    validation_voices = validation.get("input", {}).get("voices", {})
    artifacts = source_manifest.get("artifacts", [])
    if not isinstance(artifacts, list) or not isinstance(validation_voices, dict):
        raise RegistrationError("생성 또는 검증 manifest 구조가 올바르지 않습니다.")

    grouped: dict[str, list[dict[str, Any]]] = {}
    for artifact in artifacts:
        if not isinstance(artifact, dict):
            continue
        voice_id = artifact.get("voice_id")
        if isinstance(voice_id, str):
            grouped.setdefault(voice_id, []).append(artifact)

    if len(grouped) != 8:
        raise RegistrationError(f"등록 대상은 8명이어야 합니다: 현재 {len(grouped)}명")

    plan: list[dict[str, Any]] = []
    for voice_id in sorted(grouped):
        target_dir = destination_dir / voice_id
        if target_dir.exists():
            if not allow_verified_existing:
                raise RegistrationError(f"기존 음성 디렉터리를 덮어쓸 수 없습니다: {target_dir}")
            existing_metadata = load_json(target_dir / "voice.json")
            existing_provenance = load_json(target_dir / "provenance.json")
            if (
                existing_metadata.get("training_kind") != "dtts_original_v1"
                or existing_provenance.get("voice_id") != voice_id
            ):
                raise RegistrationError(f"DTTS 오리지널 등록본만 갱신할 수 있습니다: {target_dir}")

        records = {item.get("emotion_id"): item for item in grouped[voice_id]}
        if set(records) != set(EMOTIONS):
            raise RegistrationError(f"{voice_id}의 4개 감정 구성이 완전하지 않습니다.")
        verified_voice = validation_voices.get(voice_id, {}).get("emotions", {})
        if not isinstance(verified_voice, dict):
            raise RegistrationError(f"{voice_id}의 엄격 검증 기록이 없습니다.")

        display_name = records["normal"].get("display_name")
        candidate_id = records["normal"].get("candidate_id")
        if not isinstance(display_name, str) or not display_name.startswith("n"):
            raise RegistrationError(f"{voice_id} 표시명에는 n 접두어가 필요합니다.")
        if not isinstance(candidate_id, str):
            raise RegistrationError(f"{voice_id} 후보 식별자가 없습니다.")

        emotions: dict[str, dict[str, Any]] = {}
        for emotion_id in EMOTIONS:
            record = records[emotion_id]
            relative_path = record.get("relative_path")
            expected_hash = record.get("sha256")
            verified_hash = verified_voice.get(emotion_id, {}).get("sha256")
            if not isinstance(relative_path, str) or not isinstance(expected_hash, str):
                raise RegistrationError(f"{voice_id}/{emotion_id} 산출물 정보가 없습니다.")
            source_wav = (source_dir / relative_path).resolve()
            if source_dir not in source_wav.parents or not source_wav.is_file():
                raise RegistrationError(f"안전하지 않거나 누락된 WAV입니다: {source_wav}")
            actual_hash = sha256_file(source_wav)
            if actual_hash != expected_hash or actual_hash != verified_hash:
                raise RegistrationError(f"검증 후 WAV가 변경되었습니다: {source_wav}")
            segments = record.get("text_segments")
            if not isinstance(segments, list) or not all(
                isinstance(segment, str) and segment.strip() for segment in segments
            ):
                raise RegistrationError(f"{voice_id}/{emotion_id} 참고 문장이 없습니다.")
            emotions[emotion_id] = {
                "source_wav": source_wav,
                "sha256": actual_hash,
                "prompt_text": " ".join(segment.strip() for segment in segments),
                "source": record.get("source", {}),
                "wav": record.get("wav", {}),
            }

        plan.append(
            {
                "voice_id": voice_id,
                "display_name": display_name,
                "candidate_id": candidate_id,
                "target_dir": target_dir,
                "emotions": emotions,
            }
        )
    return plan


def install_plan(
    plan: list[dict[str, Any]],
    source_dir: Path,
    validation_path: Path,
    *,
    replace_verified_existing: bool = False,
) -> None:
    config = load_json(PROJECT_ROOT / "services/ai/config/original-voices-v1.json")
    specs = {item["id"]: item for item in config.get("voices", [])}
    source_manifest_path = source_dir.resolve() / "manifest.json"

    for voice in plan:
        voice_id = voice["voice_id"]
        spec = specs.get(voice_id)
        if not isinstance(spec, dict):
            raise RegistrationError(f"{voice_id}의 DTTS 음성 명세를 찾을 수 없습니다.")
        target_dir: Path = voice["target_dir"]
        temporary = target_dir.parent / f".{voice_id}.registering"
        backup = target_dir.parent / f".{voice_id}.before-reference-normalization"
        if temporary.exists():
            raise RegistrationError(f"이전 임시 등록 폴더를 확인해 주세요: {temporary}")
        if backup.exists():
            raise RegistrationError(f"이전 백업 폴더를 확인해 주세요: {backup}")

        try:
            temporary.mkdir(parents=True)
            voice_config = {
                "display_name": voice["display_name"],
                "description": spec["description"],
                "language": "ko",
                "gender": spec["gender"],
                "tags": [
                    "dtts-original",
                    "DTTS 오리지널",
                    "한국어",
                    *(tag for tag in spec.get("tags", []) if tag not in {"원본 후보", "한국어"}),
                ],
                "is_custom": False,
                "created_at": "2026-08-28",
                "training_kind": "dtts_original_v1",
                "engine": "gpt-sovits",
                "model_family": "v2",
                "quality_verified": True,
                "user_approved": True,
            }
            (temporary / "voice.json").write_text(
                json.dumps(voice_config, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )

            provenance_emotions: dict[str, Any] = {}
            for emotion_id in EMOTIONS:
                emotion = voice["emotions"][emotion_id]
                emotion_dir = temporary / emotion_id
                emotion_dir.mkdir()
                transformation = write_runtime_reference(
                    emotion["source_wav"], emotion_dir / "reference.wav"
                )
                prompt = {
                    "prompt_text": emotion["prompt_text"],
                    "prompt_lang": "ko",
                    "reference_file": "reference.wav",
                    "auxiliary_files": [],
                    "source_ids": [f"dtts-original:{voice_id}:{emotion_id}:{emotion['sha256']}"],
                }
                (emotion_dir / "prompt.json").write_text(
                    json.dumps(prompt, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8",
                )
                copied_hash = sha256_file(emotion_dir / "reference.wav")
                if not transformation["transformed"] and copied_hash != emotion["sha256"]:
                    raise RegistrationError(f"{voice_id}/{emotion_id} 복사 검증에 실패했습니다.")
                provenance_emotions[emotion_id] = {
                    "registered_sha256": copied_hash,
                    "source_path": relative_to_project(emotion["source_wav"]),
                    "source_sha256": emotion["sha256"],
                    "source_wav": emotion["wav"],
                    "transformation": transformation,
                    "upstream": emotion["source"],
                }

            provenance = {
                "schema_version": 1,
                "registered_at": "2026-08-28",
                "voice_id": voice_id,
                "display_name": voice["display_name"],
                "candidate_id": voice["candidate_id"],
                "generator": "supertonic-3",
                "runtime_engine": "gpt-sovits-v2",
                "source_manifest": {
                    "path": relative_to_project(source_manifest_path),
                    "sha256": sha256_file(source_manifest_path),
                },
                "strict_validation_manifest": {
                    "path": relative_to_project(validation_path),
                    "sha256": sha256_file(validation_path),
                    "passed": True,
                },
                "normal_identity_anchor": "normal/reference.wav",
                "emotions": provenance_emotions,
            }
            (temporary / "provenance.json").write_text(
                json.dumps(provenance, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            if target_dir.exists():
                if not replace_verified_existing:
                    raise RegistrationError(
                        f"기존 음성 디렉터리를 덮어쓸 수 없습니다: {target_dir}"
                    )
                os.replace(target_dir, backup)
                try:
                    os.replace(temporary, target_dir)
                except Exception:
                    os.replace(backup, target_dir)
                    raise
                shutil.rmtree(backup)
            else:
                os.replace(temporary, target_dir)
        except Exception:
            if temporary.exists():
                shutil.rmtree(temporary)
            if backup.exists() and not target_dir.exists():
                os.replace(backup, target_dir)
            raise


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="승인된 DTTS 오리지널 음성을 안전하게 등록합니다.")
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--validation", type=Path, default=DEFAULT_VALIDATION)
    parser.add_argument("--destination", type=Path, default=DEFAULT_DESTINATION)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--refresh-verified-existing",
        action="store_true",
        help="검증된 dtts_original_v1 등록본만 원자적으로 다시 생성합니다.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    plan = build_registration_plan(
        args.source,
        args.validation,
        args.destination,
        allow_verified_existing=args.refresh_verified_existing,
    )
    if not args.dry_run:
        install_plan(
            plan,
            args.source,
            args.validation,
            replace_verified_existing=args.refresh_verified_existing,
        )
    print(
        json.dumps(
            {
                "voices": [item["voice_id"] for item in plan],
                "dry_run": args.dry_run,
                "refreshed": args.refresh_verified_existing,
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
