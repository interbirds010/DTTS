from __future__ import annotations

import hashlib
import html
import importlib.util
import json
import os
import sys
from itertools import combinations
from pathlib import Path
from types import ModuleType
from typing import Any
from urllib.parse import quote

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
OUTPUT = PROJECT_ROOT / (
    "storage/original-voices/emotion-pilots/final-8voices-natural-pause-v2-20260828"
)
SOURCES = {
    "nari_nseoa_v4": (
        PROJECT_ROOT
        / "storage/original-voices/emotion-pilots/"
        "nari-nseoa-natural-pause-refinement-v4-20260828/manifest.json",
        "39bc7a4ece641b6df206f1f2d691735b372b0d8177337f711c77f35d18444429",
    ),
    "expansion_v1": (
        PROJECT_ROOT
        / "storage/original-voices/emotion-pilots/"
        "final-8voices-natural-pause-expansion-v1-valid2-20260828/manifest.json",
        "3bbd452746a398ad4563b91bd15e0331bcebdce6498d6d6ec9abb15356c1d80a",
    ),
    "expansion_v2": (
        PROJECT_ROOT
        / "storage/original-voices/emotion-pilots/"
        "final-8voices-natural-pause-expansion-v2-valid-20260828/manifest.json",
        "eedf2179ab30d31501f0522f2f13337da1e7a5d1b2fc6c2439dedade3ca23dda",
    ),
    "expansion_v3": (
        PROJECT_ROOT
        / "storage/original-voices/emotion-pilots/"
        "final-8voices-natural-pause-expansion-v3-20260828/manifest.json",
        "209d4c762895fb4414af1724bf849d92438a237a314910ad66c9e6a066d5a26f",
    ),
    "expansion_pure_silence": (
        PROJECT_ROOT
        / "storage/original-voices/emotion-pilots/"
        "final-8voices-natural-pause-expansion-v4-pure-silence-20260828/manifest.json",
        "3e69da6c3f0abf2b4a9b8659596b21f56d0e7ea9a5417f863f4b9cffbbfd55f4",
    ),
}
AUDIT = PROJECT_ROOT / (
    "storage/original-voices/emotion-validations/"
    "punctuation-pause-audit-r10-final4-20260828/audit.json"
)
VOICE_ORDER = ("nari", "nseoa", "nyuna", "njia", "nminjun", "njihoon", "ndoyoon", "nharam")
EMOTIONS = ("normal", "happy", "sad", "angry")
DISPLAY_NAMES = {
    "nari": "아리", "nseoa": "서아", "nyuna": "유나", "njia": "지아",
    "nminjun": "민준", "njihoon": "지훈", "ndoyoon": "도윤", "nharam": "하람",
}


def load_module(path: Path, name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"모듈을 불러올 수 없습니다: {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


GEN = load_module(
    PROJECT_ROOT / "scripts/generate-natural-pause-pilot.py",
    "final_natural_pause_generator_helpers",
)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def relative_url(page: Path, target: Path) -> str:
    relative = Path(os.path.relpath(target, page.parent)).as_posix()
    return "/".join(quote(part) for part in relative.split("/"))


def classify_collision(score: float) -> str:
    if score >= 0.90:
        return "exclude"
    if score >= 0.86:
        return "warning"
    return "passed"


def write_page(
    artifacts: list[dict[str, Any]], collisions: list[dict[str, Any]]
) -> Path:
    page = OUTPUT / "listen.html"
    sections = []
    for voice_id in VOICE_ORDER:
        cards = []
        for item in (row for row in artifacts if row["voice_id"] == voice_id):
            audio = relative_url(page, Path(item["after_path"]))
            pauses = item["boundary_validation"]
            pause = (
                "해당 없음"
                if not pauses
                else " · ".join(f"{row['actual_pause_ms']:.3f}ms" for row in pauses)
            )
            source_note = (
                "아리·서아 승인 v4 참조"
                if item["source_revision"] == "nari_nseoa_v4"
                else item["source_revision"]
            )
            rate = item["rate_validation"]
            rate_warning = ""
            if not rate["passed"]:
                rate_warning = (
                    f"<p class='warning rate-warning' data-warning-slot='"
                    f"{voice_id}:{item['emotion']}'>속도 직접 청취 권장 · 실제 감속 "
                    f"{rate['slowdown_ratio'] * 100:.2f}% · 목표 "
                    f"{rate['minimum'] * 100:.2f}~{rate['maximum'] * 100:.2f}%</p>"
                )
            cards.append(
                f"<article data-slot='{voice_id}:{item['emotion']}'>"
                f"<h3>{item['emotion']}</h3><p class='script'>{html.escape(item['text'])}</p>"
                f"<p class='metric'>발화율 "
                f"{item['after_metrics']['syllables_per_active_second']:.2f}"
                f" 음절/초 · 감속 {item['rate_validation']['slowdown_ratio'] * 100:.2f}% · "
                f"identity {item['speaker_similarity_r10']:.3f}</p>"
                f"{rate_warning}"
                f"<p class='pause'>문장 휴지 {pause} · {html.escape(source_note)}</p>"
                f"<audio controls preload='metadata' src='{audio}'></audio></article>"
            )
        sections.append(
            f"<section><h2>{DISPLAY_NAMES[voice_id]}</h2><div class='grid'>"
            + "".join(cards)
            + "</div></section>"
        )
    collision_warnings = [row for row in collisions if row["status"] == "warning"]
    collision_items = "".join(
        f"<li data-collision-warning='{row['emotion']}:{row['left']}:{row['right']}'>"
        f"{row['emotion']} {DISPLAY_NAMES[row['left']]}↔{DISPLAY_NAMES[row['right']]} · "
        f"유사도 {row['similarity']:.6f} · 직접 비교 청취 권장</li>"
        for row in collision_warnings
    )
    collision_section = (
        "<aside class='warning collision-warnings'><h2>화자 충돌 청취 경고</h2><ul>"
        + collision_items
        + "</ul></aside>"
    )
    page.write_text(
        """<!doctype html><html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>최종 8화자 자연 발화</title>
<style>body{font-family:system-ui;background:#0f172a;color:#f8fafc;
max-width:1320px;margin:auto;padding:24px}
section{border-top:1px solid #334155;padding:12px 0}
.grid{display:grid;grid-template-columns:repeat(2,1fr);gap:12px}
article{background:#1e293b;border:1px solid #475569;border-radius:14px;padding:14px}
.script{color:#dbeafe;line-height:1.6}.metric{color:#fbbf24}
.pause{color:#a7f3d0}audio{width:100%}
.warning{color:#fde68a;background:#78350f;border:1px solid #f59e0b;border-radius:10px;padding:9px}
.collision-warnings{margin:16px 0}.collision-warnings h2{margin-top:0}
@media(max-width:850px){.grid{grid-template-columns:1fr}}</style>
</head><body><h1>최종 8화자 × 4감정 자연 발화</h1>
<p>제품/레지스트리에는 아직 연결하지 않은 청취 후보입니다.</p>"""
        + collision_section
        + "".join(sections)
        + """<script>document.querySelectorAll('audio').forEach(a=>a.addEventListener('play',()=>
document.querySelectorAll('audio').forEach(b=>{if(a!==b)b.pause()})))</script></body></html>""",
        encoding="utf-8",
    )
    return page


def build() -> Path:
    OUTPUT.mkdir(parents=True, exist_ok=True)
    manifests = {}
    for name, (path, expected) in SOURCES.items():
        if sha256(path) != expected:
            raise RuntimeError(f"source manifest hash가 변경되었습니다: {name}")
        manifests[name] = json.loads(path.read_text(encoding="utf-8"))
    audit = json.loads(AUDIT.read_text(encoding="utf-8"))
    audit_slots = {(row["voice_id"], row["emotion"]): row for row in audit["slots"]}
    source_slots = {
        name: {(row["voice_id"], row["emotion"]): row for row in data["artifacts"]}
        for name, data in manifests.items()
    }
    selection = {}
    for voice_id in ("nari", "nseoa"):
        for emotion in EMOTIONS:
            selection[(voice_id, emotion)] = "nari_nseoa_v4"
    for voice_id in VOICE_ORDER[2:]:
        for emotion in EMOTIONS:
            selection[(voice_id, emotion)] = "expansion_pure_silence"

    from services.ai.app.tts.speaker_identity import SpeakerIdentityVerifier

    verifier = SpeakerIdentityVerifier(PROJECT_ROOT / "vendor/GPT-SoVITS", device="cpu")
    artifacts = []
    embeddings = {}
    protected = {}
    for voice_id in VOICE_ORDER:
        for emotion in EMOTIONS:
            revision = selection[(voice_id, emotion)]
            source = source_slots[revision][(voice_id, emotion)]
            audit_slot = audit_slots[(voice_id, emotion)]
            after_path = Path(source.get("refined_path", source.get("after_path")))
            after_hash = source.get("refined_sha256", source.get("after_sha256"))
            r10_path = Path(audit_slot["audio_path"])
            protected[str(after_path)] = after_hash
            before_metrics = GEN.speech_metrics(r10_path, audit_slot["exact_synthesis_text"])
            after_metrics = GEN.speech_metrics(after_path, audit_slot["exact_synthesis_text"])
            slowdown = 1 - (
                after_metrics["syllables_per_active_second"]
                / before_metrics["syllables_per_active_second"]
            )
            minimum, maximum = ((0.15, 0.22) if emotion == "happy" else (0.08, 0.15))
            before_embedding = verifier.embedding(r10_path)
            after_embedding = verifier.embedding(after_path)
            embeddings[(voice_id, emotion)] = after_embedding
            identity = float(verifier.similarity(before_embedding, after_embedding))
            boundaries = source["boundary_validation"]
            artifacts.append(
                {
                    "voice_id": voice_id,
                    "display_name": DISPLAY_NAMES[voice_id],
                    "emotion": emotion,
                    "text": audit_slot["exact_synthesis_text"],
                    "r10_path": str(r10_path),
                    "r10_sha256": audit_slot["audio_sha256"],
                    "after_path": str(after_path),
                    "after_sha256": after_hash,
                    "source_revision": revision,
                    "source_manifest_sha256": SOURCES[revision][1],
                    "join": source["join"],
                    "boundary_validation": boundaries,
                    "before_metrics": before_metrics,
                    "after_metrics": after_metrics,
                    "rate_validation": {
                        "slowdown_ratio": round(slowdown, 6),
                        "minimum": minimum,
                        "maximum": maximum,
                        "passed": minimum <= slowdown <= maximum,
                    },
                    "speaker_similarity_r10": round(identity, 6),
                    "speaker_identity_status": GEN.classify_identity(
                        identity, {"fail_below": 0.82, "review_below": 0.86}
                    ),
                }
            )
    collisions = []
    for emotion in EMOTIONS:
        for left, right in combinations(VOICE_ORDER, 2):
            score = float(
                verifier.similarity(
                    embeddings[(left, emotion)], embeddings[(right, emotion)]
                )
            )
            collisions.append(
                {
                    "emotion": emotion,
                    "left": left,
                    "right": right,
                    "similarity": round(score, 6),
                    "status": classify_collision(score),
                }
            )
    emotion_separation = []
    for voice_id in VOICE_ORDER:
        for left, right in combinations(EMOTIONS, 2):
            score = float(
                verifier.similarity(
                    embeddings[(voice_id, left)], embeddings[(voice_id, right)]
                )
            )
            emotion_separation.append(
                {
                    "voice_id": voice_id,
                    "left": left,
                    "right": right,
                    "similarity": round(score, 6),
                    "same_speaker_floor_passed": score >= 0.82,
                }
            )
    protected_after = {path: sha256(Path(path)) for path in protected}
    if protected != protected_after:
        raise RuntimeError("선택 source WAV hash가 변경되었습니다.")
    page = write_page(artifacts, collisions)
    manifest = {
        "schema_version": 1,
        "run_id": OUTPUT.name,
        "passed": all(row["speaker_identity_status"] != "failed" for row in artifacts)
        and all(row["same_speaker_floor_passed"] for row in emotion_separation)
        and not any(row["status"] == "exclude" for row in collisions),
        "rate_gate_all_passed": all(row["rate_validation"]["passed"] for row in artifacts),
        "registry_connected": False,
        "product_code_modified": False,
        "source_manifests": {
            name: {"path": str(path), "sha256": expected}
            for name, (path, expected) in SOURCES.items()
        },
        "protected_hashes_before": protected,
        "protected_hashes_after": protected_after,
        "artifacts": artifacts,
        "emotion_separation": emotion_separation,
        "collisions": collisions,
        "listen_page": str(page),
        "notes": [
            "nari/nseoa are hash references to approved natural-pause refinement v4.",
            "Rate warnings remain after at most two evidence-based targeted "
            "improvements and are not hidden.",
            "Long-sentence drift uses full multi-sentence normal identity. "
            "Short-segment ERes2Net is not calibrated to the full-utterance threshold.",
        ],
    }
    output = OUTPUT / "manifest.json"
    output.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    report = OUTPUT / "comparison.md"
    warnings = [row for row in artifacts if not row["rate_validation"]["passed"]]
    collision_warnings = [row for row in collisions if row["status"] != "passed"]
    report.write_text(
        "# 최종 8화자 자연 발화 검증\n\n"
        f"- 속도 경고: {len(warnings)}개\n"
        f"- 충돌 경고/제외: {len(collision_warnings)}개\n"
        f"- 정체성 최저: {min(row['speaker_similarity_r10'] for row in artifacts):.6f}\n"
        "- 감정 내 화자 일관성 최저: "
        f"{min(row['similarity'] for row in emotion_separation):.6f}\n\n"
        "## 속도 경고\n\n"
        + "\n".join(
            f"- {row['voice_id']}/{row['emotion']}: "
            f"{row['rate_validation']['slowdown_ratio'] * 100:.2f}%"
            for row in warnings
        )
        + "\n\n## 충돌 경고\n\n"
        + (
            "\n".join(
                f"- {row['emotion']} {row['left']}↔{row['right']}: "
                f"{row['similarity']:.6f} ({row['status']})"
                for row in collision_warnings
            )
            or "- 없음"
        )
        + "\n",
        encoding="utf-8",
    )
    return output


if __name__ == "__main__":
    print(build())
