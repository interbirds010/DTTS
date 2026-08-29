from __future__ import annotations

import argparse
import html
import importlib.util
import json
import os
import sys
from pathlib import Path
from types import ModuleType
from typing import Any
from urllib.parse import quote

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_RUN = (
    PROJECT_ROOT
    / "storage"
    / "original-voices"
    / "emotion-pilots"
    / "final-8voices-emotion-v4-r5-20260828"
)
EMOTIONS = ("normal", "happy", "sad", "angry")


class ListenPageError(RuntimeError):
    pass


def load_module(path: Path, name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ListenPageError(f"스크립트를 불러올 수 없습니다: {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


EXPANSION = load_module(
    PROJECT_ROOT / "scripts" / "generate-final-8voices-emotion-v4.py",
    "emotion_v4_listen_source",
)


def relative_url(page: Path, target: Path) -> str:
    relative = Path(os.path.relpath(target, page.parent)).as_posix()
    return "/".join(quote(piece) for piece in relative.split("/"))


def find_owner_manifest(audio_path: Path) -> Path:
    for parent in audio_path.resolve().parents:
        candidate = parent / "manifest.json"
        if candidate.is_file():
            return candidate
        if parent == PROJECT_ROOT:
            break
    raise ListenPageError(f"오디오 소유 manifest를 찾지 못했습니다: {audio_path}")


def text_from_owner_manifest(audio_path: Path, voice_id: str, comparison: str, emotion: str) -> str:
    owner_path = find_owner_manifest(audio_path)
    owner = json.loads(owner_path.read_text(encoding="utf-8"))
    texts = owner.get("texts")
    if isinstance(texts, dict):
        phrases = texts.get(comparison, {}).get(emotion)
        if phrases:
            return " ".join(phrases)
    provenance = owner.get("provenance", {})
    config_path_value = provenance.get("config_path")
    if not config_path_value:
        raise ListenPageError(f"합성 대사 provenance가 없습니다: {audio_path}")
    config = EXPANSION.load_config(Path(config_path_value))
    correction = config.get("correction", {})
    phrases = (
        correction.get("text_overrides", {}).get(voice_id, {}).get(comparison, {}).get(emotion)
    )
    if not phrases:
        phrases = config["comparisons"][comparison][emotion]
    return " ".join(phrases)


def normal_texts(manifest: dict[str, Any]) -> dict[str, str]:
    approved_path = Path(manifest["provenance"]["approved_manifest"]).resolve()
    approved = json.loads(approved_path.read_text(encoding="utf-8"))
    result = {}
    for artifact in approved["artifacts"]:
        if artifact["emotion_id"] == "normal":
            result[artifact["voice_id"]] = " ".join(artifact["text_segments"])
    if set(result) != set(manifest["normal_audio"]):
        raise ListenPageError("승인 normal 8명의 실제 대사를 모두 찾지 못했습니다.")
    return result


def script_map(manifest: dict[str, Any]) -> dict[tuple[str, str, str], str]:
    result: dict[tuple[str, str, str], str] = {}
    normals = normal_texts(manifest)
    for voice_id in manifest["audio"]:
        for comparison in ("custom", "controlled"):
            result[(voice_id, comparison, "normal")] = normals[voice_id]
            for emotion in EMOTIONS[1:]:
                audio_path = Path(manifest["audio"][voice_id][comparison][emotion])
                result[(voice_id, comparison, emotion)] = text_from_owner_manifest(
                    audio_path, voice_id, comparison, emotion
                )
    if len(result) != 64 or any(not value.strip() for value in result.values()):
        raise ListenPageError("64개 슬롯의 실제 합성 대사가 완전하지 않습니다.")
    return result


def write_page(run_dir: Path) -> Path:
    manifest_path = run_dir.resolve() / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    page_path = run_dir.resolve() / "listen-with-scripts.html"
    texts = script_map(manifest)
    identities = {
        (row["voice_id"], row["comparison"], row["emotion"]): row for row in manifest["identity"]
    }

    def card(voice_id: str, comparison: str, emotion: str) -> str:
        target = (
            Path(manifest["normal_audio"][voice_id])
            if emotion == "normal"
            else Path(manifest["audio"][voice_id][comparison][emotion])
        )
        source = html.escape(relative_url(page_path, target), quote=True)
        script = html.escape(texts[(voice_id, comparison, emotion)])
        score = "승인 원본"
        if emotion != "normal":
            row = identities[(voice_id, comparison, emotion)]
            score = f"정체성 {row['similarity']:.3f} · {row['status']}"
        return (
            f'<article data-voice="{voice_id}" data-comparison="{comparison}" '
            f'data-emotion="{emotion}"><h3>{emotion}</h3>'
            f'<p class="script">{script}</p>'
            f'<audio controls preload="none" src="{source}"></audio>'
            f"<small>{score}</small></article>"
        )

    config = EXPANSION.load_config(Path(manifest["provenance"]["config_path"]))
    sections: dict[str, list[str]] = {"custom": [], "controlled": []}
    for comparison in sections:
        for voice_id, voice in config["voices"].items():
            cards = "".join(card(voice_id, comparison, emotion) for emotion in EMOTIONS)
            sections[comparison].append(
                f"<section><h2>{voice['display_name']}</h2>"
                f'<div class="grid">{cards}</div></section>'
            )
    page_path.write_text(
        """<!doctype html><html lang=ko><head><meta charset=utf-8>
<meta name=viewport content='width=device-width,initial-scale=1'>
<title>DTTS 8명 감정 v4 · 대사 포함</title><style>
:root{color-scheme:dark;font-family:system-ui;background:#0f172a;color:#f8fafc}
body{max-width:1240px;margin:auto;padding:28px}section{border-top:1px solid #334155;padding:12px 0}
.grid{display:grid;grid-template-columns:repeat(4,1fr);gap:12px}article{background:#1e293b;
border:1px solid #475569;border-radius:14px;padding:14px}.script{min-height:8em;color:#dbeafe;
line-height:1.65}audio{width:100%}small{display:block;color:#94a3b8;margin-top:7px}
summary{cursor:pointer;font-size:1.4rem;font-weight:700;padding:18px 0}
@media(max-width:900px){.grid{grid-template-columns:1fr 1fr}.script{min-height:0}}</style>
</head><body><h1>DTTS 최종 8명 · 감정 v4</h1>
<p>카드의 대사를 먼저 읽고 감정 표현과 화자 일관성을 함께 비교해 주세요.</p>"""
        + "".join(sections["custom"])
        + "<details><summary>동일 중립 대사 controlled 비교 열기</summary>"
        + "".join(sections["controlled"])
        + """</details><script>document.querySelectorAll('audio').forEach(a=>
a.addEventListener('play',()=>document.querySelectorAll('audio').forEach(b=>
{if(a!==b)b.pause()})))</script></body></html>""",
        encoding="utf-8",
    )
    return page_path


def main() -> int:
    parser = argparse.ArgumentParser(
        description="r5 감정 청취 페이지에 실제 합성 대사를 표시합니다."
    )
    parser.add_argument("--run-dir", type=Path, default=DEFAULT_RUN)
    args = parser.parse_args()
    try:
        path = write_page(args.run_dir)
    except (ListenPageError, OSError, ValueError, KeyError) as exc:
        print(f"대사 포함 청취 페이지 생성 실패: {exc}", file=sys.stderr)
        return 2
    print(f"대사 포함 청취 페이지 생성 완료: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
