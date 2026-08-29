from __future__ import annotations

import argparse
import csv
import importlib.util
import json
import sys
import time
from itertools import combinations
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

GENERATOR_SCRIPT = PROJECT_ROOT / "scripts" / "generate-original-voice-new-character-poc.py"


def load_generator_module() -> Any:
    spec = importlib.util.spec_from_file_location("dtts_new_voice_poc", GENERATOR_SCRIPT)
    if spec is None or spec.loader is None:
        raise RuntimeError("신규 음성 PoC 생성 모듈을 읽을 수 없습니다.")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def analyze(run_dir: Path) -> Path:
    run_dir = run_dir.resolve()
    manifest_path = run_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    if manifest.get("registry_connected") is not False:
        raise ValueError("Registry와 분리된 PoC만 분석할 수 있습니다.")
    generator = load_generator_module()

    from services.ai.app.tts.speaker_identity import SpeakerIdentityVerifier

    entries: list[dict[str, Any]] = []
    for item in manifest["existing_voices"]:
        entries.append(
            {
                "key": f"existing:{item['voice_id']}",
                "kind": "existing",
                "display_name": item["display_name"],
                "audio": item["audio"],
                "record": item,
            }
        )
    for character in manifest["characters"]:
        for item in character["candidates"]:
            entries.append(
                {
                    "key": f"candidate:{character['character_id']}:{item['candidate_id']}",
                    "kind": "candidate",
                    "display_name": (
                        f"{character['display_name']} / {item['candidate_name']}"
                    ),
                    "audio": item["neutral_audio"],
                    "record": item,
                }
            )
    for entry in entries:
        path = (run_dir / entry["audio"]).resolve()
        if run_dir not in path.parents or not path.is_file():
            raise ValueError(f"PoC 중립 음원이 run 경계를 벗어났습니다: {entry['audio']}")

    started = time.perf_counter()
    verifier = SpeakerIdentityVerifier(PROJECT_ROOT / "vendor" / "GPT-SoVITS", device="cpu")
    embeddings = {
        entry["key"]: verifier.embedding(run_dir / entry["audio"])
        for entry in entries
    }
    rows: list[dict[str, Any]] = []
    thresholds = manifest["similarity"]["thresholds"]
    for left, right in combinations(entries, 2):
        score = float(verifier.similarity(embeddings[left["key"]], embeddings[right["key"]]))
        rows.append(
            {
                "left": left["key"],
                "left_name": left["display_name"],
                "left_kind": left["kind"],
                "right": right["key"],
                "right_name": right["display_name"],
                "right_kind": right["kind"],
                "speaker_similarity": round(score, 6),
                "review_status": generator.classify_similarity(score, thresholds),
            }
        )

    candidates = [entry for entry in entries if entry["kind"] == "candidate"]
    for target in candidates:
        scored = []
        for other in candidates:
            if target is other:
                continue
            score = float(verifier.similarity(embeddings[target["key"]], embeddings[other["key"]]))
            scored.append((score, other))
        score, closest = max(scored, key=lambda item: item[0])
        target["record"]["closest_new_candidate"] = {
            "key": closest["key"],
            "display_name": closest["display_name"],
            "score": round(score, 6),
            "review_status": generator.classify_similarity(score, thresholds),
        }

    csv_path = run_dir / "full-speaker-similarity.csv"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=tuple(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

    candidate_pairs = [
        row for row in rows if row["left_kind"] == row["right_kind"] == "candidate"
    ]
    cross_pairs = [row for row in rows if row["left_kind"] != row["right_kind"]]
    existing_pairs = [
        row for row in rows if row["left_kind"] == row["right_kind"] == "existing"
    ]
    manifest["full_similarity"] = {
        "model": "ERes2NetV2",
        "device": "cpu",
        "same_neutral_script": True,
        "voice_count": len(entries),
        "existing_voice_count": len(entries) - len(candidates),
        "candidate_count": len(candidates),
        "all_pair_count": len(rows),
        "candidate_pair_count": len(candidate_pairs),
        "candidate_vs_existing_pair_count": len(cross_pairs),
        "existing_pair_count": len(existing_pairs),
        "analysis_seconds": round(time.perf_counter() - started, 3),
        "minimum_similarity": min(row["speaker_similarity"] for row in rows),
        "maximum_similarity": max(row["speaker_similarity"] for row in rows),
        "csv": csv_path.relative_to(run_dir).as_posix(),
    }
    temporary = manifest_path.with_suffix(".tmp")
    temporary.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    temporary.replace(manifest_path)
    (run_dir / "listen.html").write_text(generator._html_page(manifest), encoding="utf-8")
    return manifest_path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="PoC 기존 8명과 신규 후보의 전체 화자 유사도 행렬을 생성합니다."
    )
    parser.add_argument("run_directory", type=Path)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        manifest = analyze(args.run_directory)
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"PoC 전체 유사도 분석 실패: {exc}", file=sys.stderr)
        return 1
    print(f"PoC 전체 유사도 분석 완료: {manifest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
