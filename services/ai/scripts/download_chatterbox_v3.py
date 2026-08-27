"""Chatterbox Multilingual V3 필수 모델만 프로젝트 캐시에 내려받습니다."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from huggingface_hub import snapshot_download

MODEL_FILES = (
    "ve.pt",
    "t3_mtl23ls_v3.safetensors",
    "s3gen.pt",
    "grapheme_mtl_merged_expanded_v1.json",
    "conds.pt",
    "Cangjie5_TC.json",
)
MODEL_REVISION = "5bb1f6ee58e50c3b8d408bc82a6d3740c2db6e18"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cache-dir", type=Path, required=True)
    parser.add_argument("--marker", type=Path, required=True)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    cache_dir = args.cache_dir.resolve()
    cache_dir.mkdir(parents=True, exist_ok=True)
    snapshot_path = Path(
        snapshot_download(
            repo_id="ResembleAI/chatterbox",
            repo_type="model",
            revision=MODEL_REVISION,
            allow_patterns=list(MODEL_FILES),
            cache_dir=cache_dir / "hub",
            token=os.getenv("HF_TOKEN"),
        )
    )
    missing = [name for name in MODEL_FILES if not (snapshot_path / name).is_file()]
    if missing:
        raise RuntimeError(f"필수 Chatterbox 모델 파일이 없습니다: {', '.join(missing)}")

    marker = args.marker.resolve()
    marker.parent.mkdir(parents=True, exist_ok=True)
    temporary = marker.with_suffix(".tmp")
    temporary.write_text(
        json.dumps(
            {
                "model": "ResembleAI/chatterbox",
                "variant": "Multilingual V3",
                "revision": MODEL_REVISION,
                "snapshot": snapshot_path.name,
                "files": list(MODEL_FILES),
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    temporary.replace(marker)


if __name__ == "__main__":
    main()
