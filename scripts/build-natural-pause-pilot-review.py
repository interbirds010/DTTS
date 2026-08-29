from __future__ import annotations

import hashlib
import html
import json
import os
from pathlib import Path
from typing import Any
from urllib.parse import quote

PROJECT_ROOT = Path(__file__).resolve().parents[1]
V3 = PROJECT_ROOT / (
    "storage/original-voices/emotion-pilots/"
    "nari-nseoa-natural-pause-pilot-v3-20260828"
)
V4 = PROJECT_ROOT / (
    "storage/original-voices/emotion-pilots/"
    "nari-nseoa-natural-pause-pilot-v4-targeted-20260828"
)
OUTPUT = PROJECT_ROOT / (
    "storage/original-voices/emotion-pilots/"
    "nari-nseoa-natural-pause-pilot-final-review-20260828"
)
EMOTIONS = ("normal", "happy", "sad", "angry")


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def audio_url(page: Path, audio: Path) -> str:
    return quote(os.path.relpath(audio, page.parent).replace("\\", "/"))


def pause_summary(item: dict[str, Any]) -> str:
    targets = item["join"]["sentence_boundaries"]
    actuals = item["boundary_validation"]
    if not targets:
        return "문장 경계 휴지: 해당 없음 (단일 문장)"
    if len(targets) != len(actuals):
        raise RuntimeError("문장 휴지 목표와 실측 개수가 다릅니다.")
    values = []
    for target, actual in zip(targets, actuals, strict=True):
        if target["sentence_index"] != actual["sentence_index"]:
            raise RuntimeError("문장 휴지 경계 index가 일치하지 않습니다.")
        values.append(
            f"#{target['sentence_index'] + 1} "
            f"{target['target_pause_ms']:.1f}→{actual['actual_pause_ms']:.1f} ms"
        )
    return "문장 경계 휴지: " + " · ".join(values)


def build() -> Path:
    OUTPUT.mkdir(parents=True, exist_ok=True)
    v3 = json.loads((V3 / "manifest.json").read_text(encoding="utf-8"))
    v4 = json.loads((V4 / "manifest.json").read_text(encoding="utf-8"))
    selected = {
        (item["voice_id"], item["emotion"]): (item, "v3")
        for item in v3["artifacts"]
    }
    for item in v4["artifacts"]:
        selected[(item["voice_id"], item["emotion"])] = (item, "v4-targeted")
    if len(selected) != 8:
        raise RuntimeError("2명×4감정 최종 후보 8개가 필요합니다.")

    artifacts = []
    for voice_id in ("nari", "nseoa"):
        for emotion in EMOTIONS:
            source, revision = selected[(voice_id, emotion)]
            item = json.loads(json.dumps(source))
            item["selected_revision"] = revision
            if sha256(Path(item["before_path"])) != item["before_sha256"]:
                raise RuntimeError("비교 원본 hash가 변경되었습니다.")
            if sha256(Path(item["after_path"])) != item["after_sha256"]:
                raise RuntimeError("새 후보 hash가 변경되었습니다.")
            artifacts.append(item)

    page = OUTPUT / "listen-before-after.html"
    cards = []
    for item in artifacts:
        before = audio_url(page, Path(item["before_path"]))
        after = audio_url(page, Path(item["after_path"]))
        rate = item["rate_validation"]
        cards.append(
            "<article data-slot='"
            f"{item['voice_id']}:{item['emotion']}'>"
            f"<h2>{html.escape(item['display_name'])} · {item['emotion']}</h2>"
            f"<p class='script'>{html.escape(item['text'])}</p>"
            f"<p class='metric'>휴지 제외 발화율 {rate['before_syllables_per_second']:.2f} → "
            f"{rate['after_syllables_per_second']:.2f} syll/s · 감속 "
            f"{rate['slowdown_ratio'] * 100:.1f}% · identity "
            f"{item['speaker_similarity_before_after']:.3f}</p>"
            f"<p class='pause'>{html.escape(pause_summary(item))}</p>"
            "<div class='pair'><section><strong>Before · r10 logical</strong>"
            f"<audio controls preload='metadata' src='{before}'></audio></section>"
            f"<section><strong>After · {item['selected_revision']}</strong>"
            f"<audio controls preload='metadata' src='{after}'></audio></section></div>"
            "</article>"
        )
    page.write_text(
        """<!doctype html><html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>자연 발화 파일럿</title>
<style>body{font-family:system-ui;background:#0f172a;color:#f8fafc;
max-width:1180px;margin:auto;padding:24px}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:14px}
article{background:#1e293b;border:1px solid #475569;border-radius:14px;padding:16px}
.script{color:#dbeafe;line-height:1.65}.metric{color:#fbbf24}
.pause{color:#a7f3d0}
.pair{display:grid;grid-template-columns:1fr 1fr;gap:10px}
audio{display:block;width:100%;margin-top:7px}
@media(max-width:850px){.grid,.pair{grid-template-columns:1fr}}</style>
</head><body><h1>아리·서아 자연 발화 파일럿</h1>
<p>r11은 미채택입니다. Before는 r10 논리 조합, After는 완결 문장 원천
재합성 후보입니다.</p><main class="grid">"""
        + "".join(cards)
        + """</main><script>
document.querySelectorAll('audio').forEach(a=>a.addEventListener('play',()=>
document.querySelectorAll('audio').forEach(b=>{if(a!==b)b.pause()})))
</script></body></html>""",
        encoding="utf-8",
    )
    manifest = {
        "schema_version": 1,
        "run_id": OUTPUT.name,
        "passed": all(item["rate_validation"]["passed"] for item in artifacts)
        and all(item["speaker_identity_status"] != "failed" for item in artifacts),
        "r11_adopted": False,
        "registry_connected": False,
        "product_code_modified": False,
        "source_manifests": {
            "v3": {"path": str(V3 / "manifest.json"), "sha256": sha256(V3 / "manifest.json")},
            "v4_targeted": {
                "path": str(V4 / "manifest.json"),
                "sha256": sha256(V4 / "manifest.json"),
            },
        },
        "artifacts": artifacts,
        "listen_page": str(page),
    }
    output = OUTPUT / "manifest.json"
    output.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return output


if __name__ == "__main__":
    print(build())
