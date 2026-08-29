from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from itertools import combinations
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

DEFAULT_OUTPUT_ROOT = PROJECT_ROOT / "storage" / "original-voices" / "final-set-validations"
PROMPTS_ROOT = (PROJECT_ROOT / "services" / "ai" / "prompts").resolve()
ORIGINAL_VOICE_IDS = (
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
EXCLUDE_THRESHOLD = 0.90
MANUAL_REVIEW_THRESHOLD = 0.86
RUN_ID_PATTERN = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$")


class FinalSetValidationError(ValueError):
    pass


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise FinalSetValidationError(f"voice_id가 중복되었습니다: {key}")
        result[key] = value
    return result


def load_voice_mapping(path: Path) -> dict[str, Path]:
    """최종 10명 voice_id와 WAV 경로 매핑을 검증해 절대 경로로 반환합니다."""
    try:
        raw = json.loads(
            path.read_text(encoding="utf-8-sig"),
            object_pairs_hook=_unique_object,
        )
    except FinalSetValidationError:
        raise
    except (OSError, json.JSONDecodeError) as exc:
        raise FinalSetValidationError(f"최종 음성 매핑을 읽을 수 없습니다: {path}") from exc
    if not isinstance(raw, dict):
        raise FinalSetValidationError(
            "최종 음성 매핑은 voice_id와 WAV 경로의 JSON 객체여야 합니다."
        )
    if len(raw) != 10 or set(raw) != set(ORIGINAL_VOICE_IDS):
        raise FinalSetValidationError(
            "최종 음성 매핑에는 명세의 고유 voice_id 10개가 정확히 한 번씩 필요합니다."
        )

    resolved: dict[str, Path] = {}
    for voice_id in ORIGINAL_VOICE_IDS:
        value = raw[voice_id]
        if not isinstance(value, str) or not value.strip():
            raise FinalSetValidationError(f"{voice_id}의 WAV 경로가 올바르지 않습니다.")
        candidate = Path(value)
        wav_path = (
            (path.parent / candidate).resolve()
            if not candidate.is_absolute()
            else candidate.resolve()
        )
        if wav_path.suffix.lower() != ".wav" or not wav_path.is_file():
            raise FinalSetValidationError(f"{voice_id}의 WAV 파일을 찾을 수 없습니다: {wav_path}")
        resolved[voice_id] = wav_path
    if len(set(resolved.values())) != 10:
        raise FinalSetValidationError("서로 다른 10개의 WAV 파일을 지정해야 합니다.")
    return resolved


def prepare_run_directory(output_root: Path, run_id: str) -> Path:
    if not RUN_ID_PATTERN.fullmatch(run_id):
        raise FinalSetValidationError("run-id는 안전한 파일명이어야 합니다.")
    root = output_root.resolve()
    if root == PROMPTS_ROOT or PROMPTS_ROOT in root.parents:
        raise FinalSetValidationError(
            "최종 세트 검증 결과는 services/ai/prompts 안에 쓸 수 없습니다."
        )
    run_dir = (root / run_id).resolve()
    if run_dir.parent != root:
        raise FinalSetValidationError("run-id가 출력 루트를 벗어났습니다.")
    if run_dir.exists() and any(run_dir.iterdir()):
        raise FileExistsError(f"기존 검증 run을 덮어쓸 수 없습니다: {run_dir}")
    run_dir.mkdir(parents=True, exist_ok=True)
    return run_dir


def classify_similarity(score: float) -> str:
    if score >= EXCLUDE_THRESHOLD:
        return "excluded"
    if score >= MANUAL_REVIEW_THRESHOLD:
        return "manual_review"
    return "passed"


def compare_all_pairs(verifier: Any, embeddings: dict[str, Any]) -> list[dict[str, Any]]:
    if len(embeddings) != 10 or set(embeddings) != set(ORIGINAL_VOICE_IDS):
        raise FinalSetValidationError("45쌍 비교에는 명세의 화자 임베딩 10개가 필요합니다.")
    rows: list[dict[str, Any]] = []
    for left, right in combinations(ORIGINAL_VOICE_IDS, 2):
        score = float(verifier.similarity(embeddings[left], embeddings[right]))
        rows.append(
            {
                "left_voice_id": left,
                "right_voice_id": right,
                "speaker_similarity": round(score, 6),
                "status": classify_similarity(score),
            }
        )
    if len(rows) != 45:
        raise AssertionError("최종 10명의 전체 조합은 정확히 45쌍이어야 합니다.")
    return rows


def write_markdown(path: Path, manifest: dict[str, Any]) -> None:
    counts = manifest["summary"]
    lines = [
        "# DTTS 최종 10명 화자 분리 검증",
        "",
        f"- 전체 통과: **{'예' if manifest['passed'] else '아니오'}**",
        f"- 전체 비교: **{counts['total_pairs']}쌍**",
        f"- 제외(0.90 이상): **{counts['excluded']}쌍**",
        f"- 직접 청취 경고(0.86 이상 0.90 미만): **{counts['manual_review']}쌍**",
        f"- 통과(0.86 미만): **{counts['passed']}쌍**",
        "",
        "| 화자 A | 화자 B | ERes2NetV2 유사도 | 판정 |",
        "| --- | --- | ---: | --- |",
    ]
    labels = {"excluded": "제외", "manual_review": "직접 청취 경고", "passed": "통과"}
    for row in manifest["pairs"]:
        lines.append(
            f"| {row['left_voice_id']} | {row['right_voice_id']} | "
            f"{row['speaker_similarity']:.6f} | {labels[row['status']]} |"
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def validate_final_set(
    mapping_path: Path,
    output_root: Path,
    run_id: str,
    verifier: Any | None = None,
) -> Path:
    mapping_path = mapping_path.resolve()
    voices = load_voice_mapping(mapping_path)
    run_dir = prepare_run_directory(output_root, run_id)

    if verifier is None:
        from services.ai.app.tts.speaker_identity import SpeakerIdentityVerifier

        verifier = SpeakerIdentityVerifier(PROJECT_ROOT / "vendor" / "GPT-SoVITS", device="cpu")
    embeddings = {voice_id: verifier.embedding(path) for voice_id, path in voices.items()}
    pairs = compare_all_pairs(verifier, embeddings)
    summary = {
        "total_pairs": len(pairs),
        "excluded": sum(row["status"] == "excluded" for row in pairs),
        "manual_review": sum(row["status"] == "manual_review" for row in pairs),
        "passed": sum(row["status"] == "passed" for row in pairs),
    }
    manifest = {
        "schema_version": 1,
        "run_id": run_id,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "passed": summary["excluded"] == 0,
        "thresholds": {
            "exclude_at_or_above": EXCLUDE_THRESHOLD,
            "manual_review_at_or_above": MANUAL_REVIEW_THRESHOLD,
            "manual_review_below": EXCLUDE_THRESHOLD,
        },
        "speaker_verifier": {"model": "ERes2NetV2", "device": "cpu", "loaded_once": True},
        "input": {
            "mapping_path": str(mapping_path),
            "mapping_sha256": sha256_file(mapping_path),
            "voices": {
                voice_id: {"wav_path": str(path), "sha256": sha256_file(path)}
                for voice_id, path in voices.items()
            },
        },
        "summary": summary,
        "pairs": pairs,
    }
    manifest_path = run_dir / "manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    write_markdown(run_dir / "comparison.md", manifest)
    return manifest_path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="최종 DTTS 음성 10명의 ERes2NetV2 화자 유사도 45쌍을 검증합니다."
    )
    parser.add_argument("--mapping", type=Path, required=True, help="voice_id와 WAV 경로 JSON")
    parser.add_argument("--output-root", type=Path, default=DEFAULT_OUTPUT_ROOT)
    parser.add_argument("--run-id", default=datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S"))
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        manifest_path = validate_final_set(args.mapping, args.output_root, args.run_id)
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (FileExistsError, FinalSetValidationError, OSError, RuntimeError) as exc:
        print(f"최종 화자 분리 검증 실패: {exc}", file=sys.stderr)
        return 2
    print(f"최종 화자 분리 검증 완료: {manifest_path}")
    return 0 if manifest["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
