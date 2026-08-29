from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import re
import sys
import wave
from datetime import datetime, timezone
from itertools import combinations
from pathlib import Path
from typing import Any
from urllib.parse import quote

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

DEFAULT_OUTPUT_ROOT = PROJECT_ROOT / "storage" / "original-voices" / "emotion-validations"
PROMPTS_ROOT = (PROJECT_ROOT / "services" / "ai" / "prompts").resolve()
VOICE_IDS = (
    "nari",
    "nseoa",
    "nyuna",
    "njia",
    "nminjun",
    "njihoon",
    "ndoyoon",
    "nharam",
)
EMOTIONS = ("normal", "happy", "sad", "angry")
EMOTION_LABELS = {"normal": "일반", "happy": "기쁨", "sad": "슬픔", "angry": "화남"}
DEFAULT_IDENTITY_MIN = 0.75
DEFAULT_IDENTITY_REVIEW_BELOW = 0.82
DEFAULT_COLLISION_WARN_AT = 0.86
DEFAULT_COLLISION_EXCLUDE_AT = 0.90
RUN_ID_PATTERN = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$")


class EmotionValidationError(ValueError):
    pass


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise EmotionValidationError(f"JSON 키가 중복되었습니다: {key}")
        result[key] = value
    return result


def _validate_wav(path: Path) -> dict[str, int | float]:
    try:
        with wave.open(str(path), "rb") as source:
            channels = source.getnchannels()
            sample_width = source.getsampwidth()
            sample_rate = source.getframerate()
            frame_count = source.getnframes()
            compression = source.getcomptype()
    except (OSError, EOFError, wave.Error) as exc:
        raise EmotionValidationError(f"WAV를 읽을 수 없습니다: {path}") from exc
    if channels < 1 or sample_width < 1 or sample_rate < 1 or frame_count < 1:
        raise EmotionValidationError(f"비어 있거나 형식이 올바르지 않은 WAV입니다: {path}")
    if compression != "NONE":
        raise EmotionValidationError(f"비압축 PCM WAV만 검증할 수 있습니다: {path}")
    return {
        "channels": channels,
        "sample_width_bytes": sample_width,
        "sample_rate_hz": sample_rate,
        "frame_count": frame_count,
        "duration_seconds": round(frame_count / sample_rate, 6),
    }


def load_emotion_mapping(path: Path) -> dict[str, dict[str, Any]]:
    """최종 8명과 네 감정의 서로 다른 WAV 32개를 검증합니다."""
    try:
        raw = json.loads(
            path.read_text(encoding="utf-8-sig"), object_pairs_hook=_unique_object
        )
    except EmotionValidationError:
        raise
    except (OSError, json.JSONDecodeError) as exc:
        raise EmotionValidationError(f"감정 음성 매핑을 읽을 수 없습니다: {path}") from exc

    voices = raw.get("voices") if isinstance(raw, dict) else None
    if not isinstance(voices, list) or len(voices) != len(VOICE_IDS):
        raise EmotionValidationError("매핑에는 최종 화자 8명이 정확히 필요합니다.")

    resolved: dict[str, dict[str, Any]] = {}
    all_paths: list[Path] = []
    for item in voices:
        if not isinstance(item, dict):
            raise EmotionValidationError("각 화자 매핑은 JSON 객체여야 합니다.")
        voice_id = item.get("voice_id")
        if voice_id in resolved:
            raise EmotionValidationError(f"voice_id가 중복되었습니다: {voice_id}")
        if voice_id not in VOICE_IDS:
            raise EmotionValidationError(f"최종 8명에 없는 voice_id입니다: {voice_id}")
        display_name = item.get("display_name")
        if not isinstance(display_name, str) or not display_name.strip():
            raise EmotionValidationError(f"{voice_id}의 표시 이름이 비어 있습니다.")
        emotions = item.get("emotions")
        if not isinstance(emotions, dict) or set(emotions) != set(EMOTIONS):
            raise EmotionValidationError(f"{voice_id}에는 normal/happy/sad/angry가 필요합니다.")
        emotion_paths: dict[str, Path] = {}
        metadata: dict[str, dict[str, int | float]] = {}
        for emotion in EMOTIONS:
            value = emotions[emotion]
            if not isinstance(value, str) or not value.strip():
                raise EmotionValidationError(f"{voice_id}/{emotion} WAV 경로가 비어 있습니다.")
            candidate = Path(value)
            wav_path = (
                (path.parent / candidate).resolve()
                if not candidate.is_absolute()
                else candidate.resolve()
            )
            if wav_path.suffix.lower() != ".wav" or not wav_path.is_file():
                raise EmotionValidationError(f"WAV 파일을 찾을 수 없습니다: {wav_path}")
            metadata[emotion] = _validate_wav(wav_path)
            emotion_paths[emotion] = wav_path
            all_paths.append(wav_path)
        resolved[voice_id] = {
            "display_name": display_name.strip(),
            "emotions": emotion_paths,
            "metadata": metadata,
        }

    if set(resolved) != set(VOICE_IDS):
        raise EmotionValidationError("매핑의 voice_id는 최종 확정된 8명과 정확히 일치해야 합니다.")
    if len(all_paths) != 32 or len(set(all_paths)) != 32:
        raise EmotionValidationError("8명×4감정의 서로 다른 WAV 32개가 정확히 필요합니다.")
    return resolved


def validate_thresholds(
    identity_min: float,
    identity_review_below: float,
    collision_warn_at: float,
    collision_exclude_at: float,
) -> None:
    values = (identity_min, identity_review_below, collision_warn_at, collision_exclude_at)
    if not all(0 < value <= 1 for value in values):
        raise EmotionValidationError("유사도 기준은 0보다 크고 1 이하여야 합니다.")
    if identity_min >= identity_review_below:
        raise EmotionValidationError("화자 경고 기준은 화자 실패 기준보다 높아야 합니다.")
    if collision_warn_at >= collision_exclude_at:
        raise EmotionValidationError("혼동 제외 기준은 혼동 경고 기준보다 높아야 합니다.")


def classify_identity(score: float, minimum: float, review_below: float) -> str:
    if score < minimum:
        return "failed"
    if score < review_below:
        return "manual_review"
    return "passed"


def classify_collision(score: float, warn_at: float, exclude_at: float) -> str:
    if score >= exclude_at:
        return "excluded"
    if score >= warn_at:
        return "manual_review"
    return "passed"


def prepare_run_directory(output_root: Path, run_id: str) -> Path:
    if not RUN_ID_PATTERN.fullmatch(run_id):
        raise EmotionValidationError("run-id는 안전한 파일명이어야 합니다.")
    root = output_root.resolve()
    if root == PROMPTS_ROOT or PROMPTS_ROOT in root.parents:
        raise EmotionValidationError("검증 결과는 services/ai/prompts 안에 쓸 수 없습니다.")
    run_dir = (root / run_id).resolve()
    if run_dir.parent != root:
        raise EmotionValidationError("run-id가 출력 루트를 벗어났습니다.")
    if run_dir.exists() and any(run_dir.iterdir()):
        raise FileExistsError(f"기존 검증 run을 덮어쓸 수 없습니다: {run_dir}")
    run_dir.mkdir(parents=True, exist_ok=True)
    return run_dir


def compare_emotions(
    verifier: Any,
    embeddings: dict[str, dict[str, Any]],
    identity_min: float,
    identity_review_below: float,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for voice_id in VOICE_IDS:
        for left, right in combinations(EMOTIONS, 2):
            score = float(
                verifier.similarity(embeddings[voice_id][left], embeddings[voice_id][right])
            )
            rows.append(
                {
                    "voice_id": voice_id,
                    "left_emotion": left,
                    "right_emotion": right,
                    "normal_anchor_pair": left == "normal",
                    "speaker_similarity": round(score, 6),
                    "status": classify_identity(score, identity_min, identity_review_below),
                }
            )
    if len(rows) != 48:
        raise AssertionError("8명×감정 6쌍은 정확히 48쌍이어야 합니다.")
    return rows


def compare_same_emotion_across_voices(
    verifier: Any,
    embeddings: dict[str, dict[str, Any]],
    warn_at: float,
    exclude_at: float,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for emotion in EMOTIONS:
        for left, right in combinations(VOICE_IDS, 2):
            score = float(
                verifier.similarity(embeddings[left][emotion], embeddings[right][emotion])
            )
            rows.append(
                {
                    "emotion": emotion,
                    "left_voice_id": left,
                    "right_voice_id": right,
                    "speaker_similarity": round(score, 6),
                    "status": classify_collision(score, warn_at, exclude_at),
                }
            )
    if len(rows) != 112:
        raise AssertionError("감정별 8명 비교는 정확히 112쌍이어야 합니다.")
    return rows


def _relative_audio_url(html_path: Path, wav_path: Path) -> str:
    relative = Path(os.path.relpath(wav_path, html_path.parent)).as_posix()
    return "/".join(quote(piece) for piece in relative.split("/"))


def write_listening_html(path: Path, manifest: dict[str, Any]) -> None:
    cards: list[str] = []
    for voice_id in VOICE_IDS:
        voice = manifest["input"]["voices"][voice_id]
        players = []
        for emotion in EMOTIONS:
            item = voice["emotions"][emotion]
            url = _relative_audio_url(path, Path(item["wav_path"]))
            players.append(
                '<div class="emotion">'
                f'<strong>{html.escape(EMOTION_LABELS[emotion])}</strong>'
                f'<audio controls preload="none" src="{html.escape(url, quote=True)}"></audio>'
                "</div>"
            )
        cards.append(
            '<section class="voice">'
            f'<h2>{html.escape(voice["display_name"])} '
            f'<small>{html.escape(voice_id)}</small></h2>'
            f'<div class="grid">{"".join(players)}</div></section>'
        )
    document = f"""<!doctype html>
<html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>DTTS 최종 8명 감정 비교</title>
<style>
:root{{color-scheme:dark;font-family:system-ui,sans-serif;background:#111827;color:#f8fafc}}
body{{max-width:1400px;margin:auto;padding:28px}} h1{{margin-bottom:8px}}
.note{{color:#cbd5e1;margin-bottom:24px}} .voice{{background:#1f2937;border:1px solid #374151;
border-radius:16px;padding:18px;margin:16px 0}} h2{{margin:0 0 14px}}
small{{color:#94a3b8;font-weight:400}}
.grid{{display:grid;grid-template-columns:repeat(4,minmax(210px,1fr));gap:12px}}
.emotion{{background:#111827;border-radius:12px;padding:12px}}
strong{{display:block;margin-bottom:9px}}
audio{{width:100%;height:38px}} @media(max-width:900px){{.grid{{grid-template-columns:1fr 1fr}}}}
@media(max-width:520px){{.grid{{grid-template-columns:1fr}}body{{padding:14px}}}}
</style></head><body><h1>DTTS 최종 8명 감정 비교</h1>
<p class="note">한 캐릭터의 일반·기쁨·슬픔·화남이 같은 사람으로 들리는지
비교해 주세요. 재생 시 다른 음성은 자동으로 멈춥니다.</p>
{"".join(cards)}
<script>document.querySelectorAll('audio').forEach(player=>player.addEventListener('play',()=>
document.querySelectorAll('audio').forEach(other=>{{if(other!==player)other.pause()}})));</script>
</body></html>"""
    path.write_text(document, encoding="utf-8")


def write_markdown(path: Path, manifest: dict[str, Any]) -> None:
    summary = manifest["summary"]
    labels = {"failed": "실패", "excluded": "제외", "manual_review": "직접 청취", "passed": "통과"}
    lines = [
        "# DTTS 최종 8명 감정 화자 일관성 검증",
        "",
        f"- 전체 필수 기준 통과: **{'예' if manifest['passed'] else '아니오'}**",
        f"- 동일 화자 감정 비교: **{summary['identity_total']}쌍** (normal 기준 24쌍 포함)",
        f"- 동일 화자 실패: **{summary['identity_failed']}쌍**",
        f"- 동일 화자 직접 청취: **{summary['identity_manual_review']}쌍**",
        f"- 캐릭터 간 동일 감정 혼동 비교: **{summary['collision_total']}쌍**",
        f"- 캐릭터 간 제외: **{summary['collision_excluded']}쌍**",
        f"- 캐릭터 간 직접 청취: **{summary['collision_manual_review']}쌍**",
        "",
        "## 동일 캐릭터의 감정 간 화자 일관성",
        "",
        "| 화자 | 감정 A | 감정 B | normal 기준 | 유사도 | 판정 |",
        "| --- | --- | --- | --- | ---: | --- |",
    ]
    for row in manifest["identity_pairs"]:
        lines.append(
            f"| {row['voice_id']} | {row['left_emotion']} | {row['right_emotion']} | "
            f"{'예' if row['normal_anchor_pair'] else '아니오'} | "
            f"{row['speaker_similarity']:.6f} | "
            f"{labels[row['status']]} |"
        )
    lines.extend(
        [
            "",
            "## 서로 다른 캐릭터의 동일 감정 혼동",
            "",
            "| 감정 | 화자 A | 화자 B | 유사도 | 판정 |",
            "| --- | --- | --- | ---: | --- |",
        ]
    )
    for row in manifest["collision_pairs"]:
        lines.append(
            f"| {row['emotion']} | {row['left_voice_id']} | {row['right_voice_id']} | "
            f"{row['speaker_similarity']:.6f} | {labels[row['status']]} |"
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def validate_emotion_set(
    mapping_path: Path,
    output_root: Path,
    run_id: str,
    verifier: Any | None = None,
    *,
    identity_min: float = DEFAULT_IDENTITY_MIN,
    identity_review_below: float = DEFAULT_IDENTITY_REVIEW_BELOW,
    collision_warn_at: float = DEFAULT_COLLISION_WARN_AT,
    collision_exclude_at: float = DEFAULT_COLLISION_EXCLUDE_AT,
) -> Path:
    validate_thresholds(
        identity_min, identity_review_below, collision_warn_at, collision_exclude_at
    )
    mapping_path = mapping_path.resolve()
    voices = load_emotion_mapping(mapping_path)
    before_hashes = {
        (voice_id, emotion): sha256_file(voices[voice_id]["emotions"][emotion])
        for voice_id in VOICE_IDS
        for emotion in EMOTIONS
    }
    if verifier is None:
        from services.ai.app.tts.speaker_identity import SpeakerIdentityVerifier

        verifier = SpeakerIdentityVerifier(PROJECT_ROOT / "vendor" / "GPT-SoVITS", device="cpu")
    embeddings = {
        voice_id: {
            emotion: verifier.embedding(voices[voice_id]["emotions"][emotion])
            for emotion in EMOTIONS
        }
        for voice_id in VOICE_IDS
    }
    identity_pairs = compare_emotions(
        verifier, embeddings, identity_min, identity_review_below
    )
    collision_pairs = compare_same_emotion_across_voices(
        verifier, embeddings, collision_warn_at, collision_exclude_at
    )
    after_hashes = {
        key: sha256_file(voices[key[0]]["emotions"][key[1]]) for key in before_hashes
    }
    if before_hashes != after_hashes:
        raise RuntimeError("검증 중 입력 WAV가 변경되었습니다. 결과를 기록하지 않습니다.")

    summary = {
        "identity_total": len(identity_pairs),
        "identity_normal_anchor_total": sum(row["normal_anchor_pair"] for row in identity_pairs),
        "identity_failed": sum(row["status"] == "failed" for row in identity_pairs),
        "identity_manual_review": sum(
            row["status"] == "manual_review" for row in identity_pairs
        ),
        "identity_passed": sum(row["status"] == "passed" for row in identity_pairs),
        "collision_total": len(collision_pairs),
        "collision_excluded": sum(row["status"] == "excluded" for row in collision_pairs),
        "collision_manual_review": sum(
            row["status"] == "manual_review" for row in collision_pairs
        ),
        "collision_passed": sum(row["status"] == "passed" for row in collision_pairs),
    }
    run_dir = prepare_run_directory(output_root, run_id)
    manifest = {
        "schema_version": 1,
        "run_id": run_id,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "passed": summary["identity_failed"] == 0 and summary["collision_excluded"] == 0,
        "thresholds": {
            "identity_fail_below": identity_min,
            "identity_manual_review_below": identity_review_below,
            "collision_manual_review_at_or_above": collision_warn_at,
            "collision_exclude_at_or_above": collision_exclude_at,
        },
        "speaker_verifier": {"model": "ERes2NetV2", "device": "cpu", "loaded_once": True},
        "input": {
            "mapping_path": str(mapping_path),
            "mapping_sha256": sha256_file(mapping_path),
            "read_only_verified": True,
            "voices": {
                voice_id: {
                    "display_name": voices[voice_id]["display_name"],
                    "emotions": {
                        emotion: {
                            "wav_path": str(voices[voice_id]["emotions"][emotion]),
                            "sha256": before_hashes[(voice_id, emotion)],
                            **voices[voice_id]["metadata"][emotion],
                        }
                        for emotion in EMOTIONS
                    },
                }
                for voice_id in VOICE_IDS
            },
        },
        "summary": summary,
        "identity_pairs": identity_pairs,
        "collision_pairs": collision_pairs,
    }
    manifest_path = run_dir / "manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    write_markdown(run_dir / "comparison.md", manifest)
    write_listening_html(run_dir / "listen.html", manifest)
    return manifest_path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="최종 DTTS 8명×4감정의 화자 일관성과 캐릭터 간 혼동을 검증합니다."
    )
    parser.add_argument("--mapping", type=Path, required=True, help="8명×4감정 WAV 매핑 JSON")
    parser.add_argument("--output-root", type=Path, default=DEFAULT_OUTPUT_ROOT)
    parser.add_argument("--run-id", default=datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S"))
    parser.add_argument("--identity-min", type=float, default=DEFAULT_IDENTITY_MIN)
    parser.add_argument(
        "--identity-review-below", type=float, default=DEFAULT_IDENTITY_REVIEW_BELOW
    )
    parser.add_argument("--collision-warn-at", type=float, default=DEFAULT_COLLISION_WARN_AT)
    parser.add_argument(
        "--collision-exclude-at", type=float, default=DEFAULT_COLLISION_EXCLUDE_AT
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        manifest_path = validate_emotion_set(
            args.mapping,
            args.output_root,
            args.run_id,
            identity_min=args.identity_min,
            identity_review_below=args.identity_review_below,
            collision_warn_at=args.collision_warn_at,
            collision_exclude_at=args.collision_exclude_at,
        )
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (FileExistsError, EmotionValidationError, OSError, RuntimeError) as exc:
        print(f"감정 화자 일관성 검증 실패: {exc}", file=sys.stderr)
        return 2
    print(f"감정 화자 일관성 검증 완료: {manifest_path}")
    return 0 if manifest["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
