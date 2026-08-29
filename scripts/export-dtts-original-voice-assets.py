from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
FINAL_MANIFEST = PROJECT_ROOT / (
    "storage/original-voices/emotion-pilots/"
    "final-8voices-natural-pause-v2-20260828/manifest.json"
)
OUTPUT = PROJECT_ROOT / "apps/web/public/dtts-original-voices/v1"
MODEL_REPO = "Supertone/supertonic-3"
MODEL_ID = "supertonic-3"
MODEL_REVISION = "724fb5abbf5502583fb520898d45929e62f02c0b"
VOICE_ORDER = ("nari", "nseoa", "nyuna", "njia", "nminjun", "njihoon", "ndoyoon", "nharam")
EMOTIONS = ("normal", "happy", "sad", "angry")
STYLE_STABILITY_OVERRIDES = {
    # 사용자 검청에서 외삽 스타일의 모음 갈라짐이 확인되어 기본 F2 범위로 복원합니다.
    # 감정별 속도·억양·에너지·후처리는 그대로 유지합니다.
    "nari": {"ttl_weights": {"F2": 1.0}, "dp_weights": {"F2": 1.0}},
}
VOICE_METADATA = {
    "nari": ("아리", "female", "맑고 귀여우며 친근한 중고음의 성인 여성 음성"),
    "nseoa": ("서아", "female", "따뜻하고 편안하며 자연스러운 중음의 성인 여성 음성"),
    "nyuna": ("유나", "female", "활발하고 선명하며 에너지 높은 고음의 성인 여성 음성"),
    "njia": ("지아", "female", "차분하고 신뢰감 있으며 세련된 중저음의 성인 여성 음성"),
    "nminjun": ("민준", "male", "친근하고 깔끔하며 자연스러운 중음의 성인 남성 음성"),
    "njihoon": ("지훈", "male", "묵직하고 단단하며 안정적인 중저음의 성인 남성 음성"),
    "ndoyoon": ("도윤", "male", "활발하고 장난기 있으며 캐주얼한 중고음의 성인 남성 음성"),
    "nharam": ("하람", "male", "따뜻하고 부드러우며 여유로운 저음의 성인 남성 음성"),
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
    "canonical_style_export_helpers",
)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def owner_manifest(audio_path: Path) -> Path:
    for parent in audio_path.resolve().parents:
        candidate = parent / "manifest.json"
        if candidate.is_file():
            return candidate
        if parent == PROJECT_ROOT:
            break
    raise RuntimeError(f"owner manifest를 찾지 못했습니다: {audio_path}")


def matching_artifact(
    manifest: dict[str, Any], audio_path: Path, voice_id: str, emotion: str
) -> dict[str, Any]:
    target = audio_path.resolve()
    for artifact in manifest.get("artifacts", []):
        artifact_voice = artifact.get("voice_id")
        artifact_emotion = artifact.get("emotion", artifact.get("emotion_id"))
        paths = [
            artifact.get("refined_path"),
            artifact.get("after_path"),
            artifact.get("path"),
        ]
        if (
            artifact_voice == voice_id
            and artifact_emotion == emotion
            and any(value and Path(value).resolve() == target for value in paths)
        ):
            return artifact
    raise RuntimeError(f"owner artifact를 찾지 못했습니다: {voice_id}/{emotion}")


def resolve_recipe(
    audio_path: Path, voice_id: str, emotion: str
) -> tuple[dict[str, Any], list[float], list[dict[str, str]]]:
    current = audio_path.resolve()
    final_speeds = None
    provenance = []
    visited = set()
    while current not in visited:
        visited.add(current)
        manifest_path = owner_manifest(current)
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        artifact = matching_artifact(manifest, current, voice_id, emotion)
        provenance.append(
            {
                "manifest_sha256": sha256(manifest_path),
                "run_id": manifest.get("run_id", manifest_path.parent.name),
                "audio_sha256": sha256(current),
                "config_sha256": manifest.get("config_sha256"),
            }
        )
        if final_speeds is None and artifact.get("new_sentence_speeds"):
            final_speeds = [float(value) for value in artifact["new_sentence_speeds"]]
        if artifact.get("recipe"):
            recipe = json.loads(json.dumps(artifact["recipe"]))
            if final_speeds is None:
                final_speeds = [float(value) for value in recipe["sentence_speeds"]]
            return recipe, final_speeds, provenance
        next_path = artifact.get("current_path") or artifact.get("before_path")
        if not next_path:
            break
        current = Path(next_path).resolve()
    raise RuntimeError(f"최종 synthesis recipe를 resolve하지 못했습니다: {voice_id}/{emotion}")


def expanded_base_speeds(base: list[float], count: int) -> list[float]:
    if len(base) == count:
        return base
    if len(base) == 1:
        return base * count
    if count == 1:
        return [sum(base) / len(base)]
    if count == 3 and len(base) == 2:
        return [base[0], base[0], base[1]]
    raise RuntimeError("base/final sentence speed 개수가 호환되지 않습니다.")


def tensor_json(array: Any) -> dict[str, Any]:
    return {
        "data": array.astype("float32").tolist(),
        "dims": list(array.shape),
        "type": "float32",
    }


def apply_style_stability_override(
    recipe: dict[str, Any], voice_id: str
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    stable = json.loads(json.dumps(recipe))
    override = STYLE_STABILITY_OVERRIDES.get(voice_id)
    if override is None:
        return stable, None
    previous = {
        "ttl_weights": stable["ttl_weights"],
        "dp_weights": stable["dp_weights"],
    }
    stable["ttl_weights"] = override["ttl_weights"]
    stable["dp_weights"] = override["dp_weights"]
    return stable, {
        "revision": "nari-f2-safe-v1",
        "reason": "사용자 검청에서 확인된 외삽 custom style의 모음 발성 불안정 완화",
        "previous": previous,
        "selected": override,
        "scope": "voice_style_all_text",
    }


def export() -> Path:
    final = json.loads(FINAL_MANIFEST.read_text(encoding="utf-8"))
    slots = {(row["voice_id"], row["emotion"]): row for row in final["artifacts"]}
    if set(slots) != {(voice, emotion) for voice in VOICE_ORDER for emotion in EMOTIONS}:
        raise RuntimeError("최종 8×4 slot이 완전하지 않습니다.")

    from supertonic import TTS, Style
    from supertonic.config import get_model_revision

    if get_model_revision(MODEL_ID) != MODEL_REVISION:
        raise RuntimeError("설치된 Supertonic revision이 승인 revision과 다릅니다.")
    tts = TTS(model=MODEL_ID)
    presets = {name: tts.get_voice_style(name) for name in sorted(GEN.PILOT.PRESETS)}
    OUTPUT.mkdir(parents=True, exist_ok=True)
    style_entries = []
    for voice_id in VOICE_ORDER:
        for emotion in EMOTIONS:
            final_slot = slots[(voice_id, emotion)]
            recipe, final_speeds, provenance = resolve_recipe(
                Path(final_slot["after_path"]), voice_id, emotion
            )
            recipe, style_stability = apply_style_stability_override(recipe, voice_id)
            style = GEN.PILOT.blend_style(
                presets, recipe["ttl_weights"], recipe["dp_weights"], Style
            )
            base_speeds = [float(value) for value in recipe["sentence_speeds"]]
            expanded = expanded_base_speeds(base_speeds, len(final_speeds))
            boundaries = final_slot["boundary_validation"]
            pause_samples = (
                boundaries[0]["silence_end_sample"] - boundaries[0]["silence_start_sample"]
                if boundaries
                else {"normal": 8996, "happy": 6350, "sad": 13759, "angry": 6880}[emotion]
            )
            pause_ms = pause_samples * 1000 / 44100
            processing = json.loads(json.dumps(recipe["processing"]))
            style_document = {
                "schema_version": "dtts.original_voice_style.v1",
                "asset_version": "v1",
                "voice_id": voice_id,
                "display_name": VOICE_METADATA[voice_id][0],
                "gender": VOICE_METADATA[voice_id][1],
                "emotion": emotion,
                "model": {
                    "repo": MODEL_REPO,
                    "id": MODEL_ID,
                    "revision": MODEL_REVISION,
                },
                "style_ttl": tensor_json(style.ttl),
                "style_dp": tensor_json(style.dp),
                "recipe": {
                    "ttl_weights": recipe["ttl_weights"],
                    "dp_weights": recipe["dp_weights"],
                    "speed": {
                        "base_sentence_speeds": base_speeds,
                        "expanded_base_sentence_speeds": expanded,
                        "final_sentence_speeds": final_speeds,
                        "multipliers": [
                            round(actual / base, 9)
                            for actual, base in zip(final_speeds, expanded, strict=True)
                        ],
                    },
                    "processing": processing,
                    "prosody": {
                        "pitch_contour_semitones": recipe["pitch_contour_semitones"],
                        "energy_curve_db": recipe["energy_curve_db"],
                        "terminal_energy_db": recipe["energy_curve_db"][-1],
                        "compression_drive": recipe["compression_drive"],
                        "pre_silence_seconds": recipe["pre_silence_seconds"],
                        "post_silence_seconds": recipe["post_silence_seconds"],
                        "fade_in_seconds": recipe["fade_in_seconds"],
                        "fade_out_seconds": recipe["fade_out_seconds"],
                        "target_peak": recipe["target_peak"],
                    },
                    "sentence_pause": {
                        "samples": pause_samples,
                        "milliseconds": round(pause_ms, 6),
                        "sample_rate": 44100,
                        "placement": "between_complete_sentence_stems_only",
                    },
                    "synthesis": {
                        "steps": 10,
                        "language": "ko",
                        "internal_silence_duration": 0.0,
                        "complete_sentence_units": True,
                        "word_internal_splice": False,
                        "crossfade_samples": 0,
                        "dsp_order": "per_sentence_before_pure_silence_join",
                    },
                },
                "provenance": {
                    "final_manifest_sha256": sha256(FINAL_MANIFEST),
                    "final_wav_sha256": final_slot["after_sha256"],
                    "source_revision": final_slot["source_revision"],
                    "owner_chain": provenance,
                },
            }
            if style_stability is not None:
                style_document["provenance"]["style_stability"] = style_stability
            output = OUTPUT / "styles" / voice_id / f"{emotion}.json"
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(
                json.dumps(style_document, ensure_ascii=False, separators=(",", ":")),
                encoding="utf-8",
            )
            style_entries.append(
                {
                    "voice_id": voice_id,
                    "emotion": emotion,
                    "path": f"styles/{voice_id}/{emotion}.json",
                    "sha256": sha256(output),
                    "bytes": output.stat().st_size,
                }
            )
    manifest = {
        "schema_version": "dtts.original_voices.v1",
        "asset_version": "v1",
        "model": {"repo": MODEL_REPO, "id": MODEL_ID, "revision": MODEL_REVISION},
        "sample_rate": 44100,
        "voices": [
            {
                "id": voice_id,
                "display_name": VOICE_METADATA[voice_id][0],
                "gender": VOICE_METADATA[voice_id][1],
                "description": VOICE_METADATA[voice_id][2],
            }
            for voice_id in VOICE_ORDER
        ],
        "emotions": list(EMOTIONS),
        "styles": style_entries,
        "provenance": {
            "final_manifest_sha256": sha256(FINAL_MANIFEST),
            "source_manifest_hashes": {
                name: data["sha256"] for name, data in final["source_manifests"].items()
            },
        },
        "contains_audio": False,
        "contains_external_voice_data": False,
    }
    manifest_path = OUTPUT / "manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return manifest_path


if __name__ == "__main__":
    print(export())
