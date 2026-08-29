from __future__ import annotations

import argparse
import html
import importlib.util
import json
import os
import sys
from pathlib import Path
from types import ModuleType
from urllib.parse import quote

PROJECT_ROOT = Path(__file__).resolve().parents[1]
R5_RUN = (
    PROJECT_ROOT
    / "storage"
    / "original-voices"
    / "emotion-pilots"
    / "final-8voices-emotion-v4-r5-20260828"
)
R8_RUN = (
    PROJECT_ROOT
    / "storage"
    / "original-voices"
    / "emotion-pilots"
    / "final-8voices-emotion-v4-r8-continuity-20260828"
)
SLOTS = (("nyuna", "happy"), ("ndoyoon", "happy"), ("ndoyoon", "angry"))


class ComparisonPageError(RuntimeError):
    pass


def load_module(path: Path, name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ComparisonPageError(f"스크립트를 불러올 수 없습니다: {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


GENERATOR = load_module(
    PROJECT_ROOT / "scripts" / "generate-final-8voices-emotion-v4.py",
    "continuity_comparison_generator",
)
SCRIPTS = load_module(
    PROJECT_ROOT / "scripts" / "write-final-emotion-listen-with-scripts.py",
    "continuity_comparison_scripts",
)


def relative_url(page: Path, target: Path) -> str:
    relative = Path(os.path.relpath(target, page.parent)).as_posix()
    return "/".join(quote(piece) for piece in relative.split("/"))


def owner_artifact(path: Path, voice_id: str, emotion: str) -> dict:
    owner_path = SCRIPTS.find_owner_manifest(path)
    owner = json.loads(owner_path.read_text(encoding="utf-8"))
    candidates = owner.get("artifacts", [])
    for artifact in candidates:
        if (
            artifact["voice_id"] == voice_id
            and artifact["comparison"] == "custom"
            and artifact["emotion"] == emotion
            and Path(artifact["path"]).resolve() == path.resolve()
        ):
            return artifact
    raise ComparisonPageError(f"원본 artifact를 찾지 못했습니다: {path}")


def write_page(r5_run: Path, r8_run: Path) -> Path:
    r5 = json.loads((r5_run / "manifest.json").read_text(encoding="utf-8"))
    r8 = json.loads((r8_run / "manifest.json").read_text(encoding="utf-8"))
    page = r8_run / "listen-before-after-with-scripts.html"
    if "r10-" in r8_run.name:
        after_label = "r10 보완"
    elif "r9-" in r8_run.name:
        after_label = "r9 보완"
    else:
        after_label = "r8 보완"
    identities = {
        (item["voice_id"], item["emotion"]): item
        for item in r8["identity"]
        if item["comparison"] == "custom"
    }
    display_names = {"nyuna": "유나", "ndoyoon": "도윤"}
    rows = []
    for voice_id, emotion in SLOTS:
        before_path = Path(r5["audio"][voice_id]["custom"][emotion])
        after_path = Path(r8["audio"][voice_id]["custom"][emotion])
        before_artifact = owner_artifact(before_path, voice_id, emotion)
        after_artifact = owner_artifact(after_path, voice_id, emotion)
        threshold = {"rms_jump_db_max": 3.0, "f0_jump_semitones_max": 2.5}
        before_boundary = GENERATOR.sentence_boundary_metrics(
            before_path, before_artifact["join"]["boundary_sample"], threshold
        )
        after_boundary = after_artifact["sentence_boundary"]
        before_script = SCRIPTS.text_from_owner_manifest(before_path, voice_id, "custom", emotion)
        after_script = SCRIPTS.text_from_owner_manifest(after_path, voice_id, "custom", emotion)

        def card(
            label: str,
            path: Path,
            artifact: dict,
            boundary: dict,
            card_voice_id: str,
            card_emotion: str,
            card_script: str,
        ) -> str:
            url = html.escape(relative_url(page, path), quote=True)
            applicable = boundary.get("applicable", True)
            rms_text = f"{boundary['rms_jump_db']:.2f} dB" if applicable else "N/A · 단일 문장"
            f0_text = f"{boundary['f0_jump_semitones']:.2f} st" if applicable else "N/A · 단일 문장"
            dropout = artifact["continuity"].get(
                "word_like_internal_dropout_count",
                artifact["continuity"].get("suspicious_dropout_count", 0),
            )
            return (
                f'<article data-voice="{card_voice_id}" data-emotion="{card_emotion}" '
                f'data-version="{label}"><h3>{label}</h3>'
                f'<p class="script">{html.escape(card_script)}</p>'
                f'<audio controls preload="none" src="{url}"></audio>'
                f"<dl><dt>경계 RMS 차이</dt><dd>{rms_text}</dd>"
                f"<dt>경계 F0 차이</dt><dd>{f0_text}</dd>"
                f"<dt>단어형 탈락 수</dt><dd>{dropout}</dd></dl></article>"
            )

        identity = identities[(voice_id, emotion)]
        rows.append(
            f"<section><h2>{display_names[voice_id]} · {emotion}</h2>"
            f"<p>보완본 정체성 {identity['similarity']:.3f} · {identity['status']}</p>"
            '<div class="grid">'
            + card(
                "r5 이전",
                before_path,
                before_artifact,
                before_boundary,
                voice_id,
                emotion,
                before_script,
            )
            + card(
                after_label,
                after_path,
                after_artifact,
                after_boundary,
                voice_id,
                emotion,
                after_script,
            )
            + "</div></section>"
        )
    page.write_text(
        """<!doctype html><html lang=ko><head><meta charset=utf-8>
<meta name=viewport content='width=device-width,initial-scale=1'>
<title>감정 연속성 보완 전후 비교</title><style>
:root{color-scheme:dark;font-family:system-ui;background:#0f172a;color:#f8fafc}
body{max-width:1080px;margin:auto;padding:28px}section{border-top:1px solid #334155;padding:18px 0}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:16px}article{background:#1e293b;
border:1px solid #475569;border-radius:16px;padding:16px}.script{color:#dbeafe;line-height:1.65}
audio{width:100%}dl{display:grid;grid-template-columns:1fr 1fr;gap:6px}dd{text-align:right}
@media(max-width:720px){.grid{grid-template-columns:1fr}}</style></head><body>
<h1>유나·도윤 감정 연속성 보완 전후</h1>
<p>같은 감정의 이전 r5와 보완본을 번갈아 듣고 단어 중간 끊김과 음량 변화를 비교해 주세요.</p>"""
        + "".join(rows)
        + """<script>document.querySelectorAll('audio').forEach(a=>
a.addEventListener('play',()=>document.querySelectorAll('audio').forEach(b=>
{if(a!==b)b.pause()})))</script></body></html>""",
        encoding="utf-8",
    )
    return page


def main() -> int:
    parser = argparse.ArgumentParser(description="감정 연속성 보완 전후 청취 페이지를 생성합니다.")
    parser.add_argument("--r5-run", type=Path, default=R5_RUN)
    parser.add_argument("--r8-run", type=Path, default=R8_RUN)
    args = parser.parse_args()
    try:
        output = write_page(args.r5_run, args.r8_run)
    except (ComparisonPageError, OSError, KeyError, ValueError) as exc:
        print(f"전후 청취 페이지 생성 실패: {exc}", file=sys.stderr)
        return 2
    print(f"전후 청취 페이지 생성 완료: {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
