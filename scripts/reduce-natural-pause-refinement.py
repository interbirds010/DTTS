from __future__ import annotations

import argparse
import hashlib
import html
import importlib.util
import json
import os
import sys
from pathlib import Path
from types import ModuleType
from typing import Any
from urllib.parse import quote

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
DEFAULT_CONFIG = (
    PROJECT_ROOT / "services/ai/config/nari-nseoa-natural-pause-refinement-v3.json"
)
DEFAULT_OUTPUT_ROOT = PROJECT_ROOT / "storage/original-voices/emotion-pilots"
DEFAULT_RUN_ID = "nari-nseoa-natural-pause-refinement-v3-20260828"


class PauseReductionError(RuntimeError):
    pass


def load_module(path: Path, name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise PauseReductionError(f"모듈을 불러올 수 없습니다: {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


REFINE = load_module(
    PROJECT_ROOT / "scripts/refine-natural-pause-pilot.py",
    "natural_pause_ratio_refinement",
)
GEN = REFINE.GEN


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def rejoin_ratio_lossless(
    source: Path,
    boundaries: list[dict[str, Any]],
    ratio: float,
    output: Path,
) -> tuple[list[dict[str, Any]], str]:
    pcm, rate = REFINE.read_pcm(source)
    parts = []
    cursor = 0
    output_cursor = 0
    new_boundaries = []
    for boundary in boundaries:
        start = boundary["silence_start_sample"]
        end = boundary["silence_end_sample"]
        stem = pcm[cursor:start]
        old_samples = end - start
        new_samples = round(old_samples * ratio)
        silence = np.zeros(new_samples, dtype="<i2")
        parts.extend((stem, silence))
        output_cursor += len(stem)
        new_boundaries.append(
            {
                "sentence_index": boundary["sentence_index"],
                "silence_start_sample": output_cursor,
                "silence_end_sample": output_cursor + new_samples,
                "source_pause_samples": old_samples,
                "target_pause_samples": new_samples,
                "source_pause_ms": round(old_samples * 1000 / rate, 3),
                "target_pause_ms": round(new_samples * 1000 / rate, 3),
                "sample_ratio": new_samples / old_samples,
            }
        )
        output_cursor += new_samples
        cursor = end
    parts.append(pcm[cursor:])
    joined = np.concatenate(parts).astype("<i2")
    REFINE.write_pcm(output, joined, rate)
    before_stems = REFINE.stem_bytes(pcm, boundaries)
    after_stems = REFINE.stem_bytes(joined, new_boundaries)
    if before_stems != after_stems:
        raise PauseReductionError("완전문장 PCM stem이 변경되었습니다.")
    return new_boundaries, hashlib.sha256(after_stems).hexdigest()


def relative_url(page: Path, target: Path) -> str:
    relative = Path(os.path.relpath(target, page.parent)).as_posix()
    return "/".join(quote(part) for part in relative.split("/"))


def pause_summary(rows: list[dict[str, Any]], key: str) -> str:
    if not rows:
        return "해당 없음"
    return " · ".join(f"#{row['sentence_index'] + 1} {row[key]:.3f} ms" for row in rows)


def write_page(
    run_dir: Path,
    artifacts: list[dict[str, Any]],
    source_label: str,
    output_label: str,
    page_name: str,
) -> Path:
    page = run_dir / page_name
    cards = []
    for item in artifacts:
        current = relative_url(page, Path(item["current_path"]))
        refined = relative_url(page, Path(item["refined_path"]))
        cards.append(
            f"<article data-slot='{item['voice_id']}:{item['emotion']}'>"
            f"<h2>{html.escape(item['display_name'])} · {item['emotion']}</h2>"
            f"<p class='script'>{html.escape(item['text'])}</p>"
            f"<p class='metric'>휴지 제외 발화율 "
            f"{item['current_metrics']['syllables_per_active_second']:.2f}→"
            f"{item['refined_metrics']['syllables_per_active_second']:.2f} 음절/초</p>"
            f"<p class='pause'>휴지 "
            f"{html.escape(pause_summary(item['boundary_validation'], 'source_pause_ms'))} → "
            f"{html.escape(pause_summary(item['boundary_validation'], 'actual_pause_ms'))}</p>"
            f"<div class='pair'><section><strong>{html.escape(source_label)} 발화</strong>"
            f"<audio controls preload='metadata' src='{current}'></audio></section>"
            f"<section><strong>{html.escape(output_label)} · 휴지 축소</strong>"
            f"<audio controls preload='metadata' src='{refined}'></audio></section></div>"
            "</article>"
        )
    page.write_text(
        """<!doctype html><html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>휴지 2/3 비교</title>
<style>body{font-family:system-ui;background:#0f172a;color:#f8fafc;
max-width:1180px;margin:auto;padding:24px}.grid{display:grid;grid-template-columns:1fr 1fr;gap:14px}
article{background:#1e293b;border:1px solid #475569;border-radius:14px;padding:16px}
.script{color:#dbeafe;line-height:1.65}.metric{color:#fbbf24}.pause{color:#a7f3d0}
.pair{display:grid;grid-template-columns:1fr 1fr;gap:10px}audio{width:100%;margin-top:6px}
@media(max-width:850px){.grid,.pair{grid-template-columns:1fr}}</style></head><body>
<h1>문장 휴지 micro refinement</h1><p>발성 PCM은 동일하고 문장 사이 무음만 줄였습니다.</p>
<main class="grid">"""
        + "".join(cards)
        + """</main><script>
document.querySelectorAll('audio').forEach(a=>a.addEventListener('play',()=>
document.querySelectorAll('audio').forEach(b=>{if(a!==b)b.pause()})))
</script></body></html>""",
        encoding="utf-8",
    )
    return page


def generate(config_path: Path, output_root: Path, run_id: str) -> Path:
    config = json.loads(config_path.read_text(encoding="utf-8"))
    source_path = PROJECT_ROOT / config["source_manifest"]["path"]
    if sha256(source_path) != config["source_manifest"]["sha256"]:
        raise PauseReductionError("source manifest hash가 변경되었습니다.")
    source = json.loads(source_path.read_text(encoding="utf-8"))
    run_dir = output_root / run_id
    if run_dir.exists() and any(run_dir.iterdir()):
        raise PauseReductionError(f"기존 run을 덮어쓸 수 없습니다: {run_dir}")
    run_dir.mkdir(parents=True, exist_ok=True)
    artifacts = []
    protected = {
        item["refined_path"]: item["refined_sha256"] for item in source["artifacts"]
    }
    for current in source["artifacts"]:
        current_path = Path(current["refined_path"])
        output = run_dir / current["voice_id"] / current["emotion"] / "reference.wav"
        new_boundaries, stem_hash = rejoin_ratio_lossless(
            current_path,
            current["join"]["sentence_boundaries"],
            config["pause_ratio"],
            output,
        )
        join = {**current["join"], "sentence_boundaries": new_boundaries}
        validation = GEN.boundary_validation(output, join)
        for target, actual in zip(new_boundaries, validation, strict=True):
            actual["source_pause_ms"] = target["source_pause_ms"]
            actual["source_pause_samples"] = target["source_pause_samples"]
            actual["target_pause_samples"] = target["target_pause_samples"]
            actual["sample_ratio"] = target["sample_ratio"]
            actual["sample_tolerance_passed"] = (
                abs(actual["actual_pause_ms"] - target["target_pause_ms"])
                <= 1000 / 44100
            )
        current_metrics = GEN.speech_metrics(current_path, current["text"])
        refined_metrics = GEN.speech_metrics(output, current["text"])
        artifacts.append(
            {
                "voice_id": current["voice_id"],
                "display_name": current["display_name"],
                "emotion": current["emotion"],
                "text": current["text"],
                "current_path": str(current_path),
                "current_sha256": current["refined_sha256"],
                "refined_path": str(output),
                "refined_sha256": sha256(output),
                "synthesis_mode": "lossless_sentence_stem_pause_ratio_rejoin",
                "join": join,
                "boundary_validation": validation,
                "current_metrics": current_metrics,
                "refined_metrics": refined_metrics,
                "lossless_stem_sha256": stem_hash,
            }
        )
    protected_after = {path: sha256(Path(path)) for path in protected}
    if protected != protected_after:
        raise PauseReductionError("보호된 v2 WAV가 변경되었습니다.")
    passed = all(
        row["passed"] and row["sample_tolerance_passed"]
        for item in artifacts
        for row in item["boundary_validation"]
    )
    page = write_page(
        run_dir,
        artifacts,
        config.get("source_label", "v2"),
        config.get("output_label", "v3"),
        config.get("page_name", "listen-v2-vs-v3.html"),
    )
    manifest = {
        "schema_version": 1,
        "run_id": run_id,
        "passed": passed,
        "registry_connected": False,
        "product_code_modified": False,
        "source_manifest": config["source_manifest"],
        "config_path": str(config_path),
        "config_sha256": sha256(config_path),
        "pause_ratio": config["pause_ratio"],
        "protected_hashes_before": protected,
        "protected_hashes_after": protected_after,
        "artifacts": artifacts,
        "listen_page": str(page),
    }
    manifest_path = run_dir / "manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return manifest_path


def main() -> int:
    parser = argparse.ArgumentParser(description="승인 발화의 문장 휴지만 2/3로 줄입니다.")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--output-root", type=Path, default=DEFAULT_OUTPUT_ROOT)
    parser.add_argument("--run-id", default=DEFAULT_RUN_ID)
    args = parser.parse_args()
    print(generate(args.config.resolve(), args.output_root.resolve(), args.run_id))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
