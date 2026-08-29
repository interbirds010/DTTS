from __future__ import annotations

import argparse
import html
import importlib.util
import json
import math
import os
import sys
from datetime import datetime, timezone
from itertools import combinations
from pathlib import Path
from types import ModuleType
from typing import Any
from urllib.parse import quote

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = PROJECT_ROOT / "services" / "ai" / "config" / "final-8voices-emotion-v4.json"
DEFAULT_OUTPUT_ROOT = PROJECT_ROOT / "storage" / "original-voices" / "emotion-pilots"
EMOTIONS = ("normal", "happy", "sad", "angry")
GENERATED_EMOTIONS = EMOTIONS[1:]


class ExpansionError(RuntimeError):
    pass


def load_module(path: Path, name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ExpansionError(f"스크립트를 불러올 수 없습니다: {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


V4 = load_module(PROJECT_ROOT / "scripts" / "generate-nseoa-emotion-pilot-v4.py", "emotion_v4_base")
PILOT = V4.PILOT
LEGACY = V4.LEGACY
COMPARE = V4.COMPARE


def resolve_project_path(value: str) -> Path:
    return LEGACY.resolve_project_path(value)


def sha256_file(path: Path) -> str:
    return LEGACY.sha256_file(path)


def load_config(path: Path) -> dict[str, Any]:
    config = json.loads(path.read_text(encoding="utf-8-sig"))
    if isinstance(config.get("extends"), str):
        base_path = resolve_project_path(config["extends"])
        base = load_config(base_path)

        def merge(target: dict[str, Any], updates: dict[str, Any]) -> None:
            for key, value in updates.items():
                if isinstance(value, dict) and isinstance(target.get(key), dict):
                    merge(target[key], value)
                else:
                    target[key] = value

        merge(base, config.get("overrides", {}))
        base["config_lineage"] = {
            "base_path": str(base_path),
            "base_sha256": sha256_file(base_path),
            "overlay_path": str(path.resolve()),
            "overlay_sha256": sha256_file(path.resolve()),
        }
        config = base
    if config.get("schema_version") != 1 or len(config.get("voices", {})) != 8:
        raise ExpansionError("정확히 8명인 v4 확장 설정이 필요합니다.")
    if config["generator"]["model_revision"] != "724fb5abbf5502583fb520898d45929e62f02c0b":
        raise ExpansionError("승인된 Python Supertonic revision이 아닙니다.")
    for key, hash_key in (
        ("approved_manifest", "approved_manifest_sha256"),
        ("nseoa_v4_manifest", "nseoa_v4_manifest_sha256"),
    ):
        path_value = resolve_project_path(config["source"][key])
        if not path_value.is_file() or sha256_file(path_value) != config["source"][hash_key]:
            raise ExpansionError(f"보호된 source가 변경되었습니다: {key}")
    for group in ("custom", "controlled"):
        if tuple(config["comparisons"][group]) != GENERATED_EMOTIONS:
            raise ExpansionError(f"{group} 감정 순서가 올바르지 않습니다.")
        for phrases in config["comparisons"][group].values():
            if len(phrases) != 2 or not all(text[-1] in ".!?" for text in phrases):
                raise ExpansionError("모든 합성 입력은 완결 문장 2개여야 합니다.")
    for profile in config["emotion_profiles"].values():
        if max(abs(value) for value in profile["pitch_contour_semitones"]) > 0.4:
            raise ExpansionError("연속 피치 곡선이 ±0.4 semitone을 넘었습니다.")
        if profile["anchor_ratio"] < 0.90:
            raise ExpansionError("화자 identity anchor가 0.90 미만입니다.")
    correction = config.get("correction")
    if correction:
        base_run = resolve_project_path(correction["base_run_manifest"])
        if sha256_file(base_run) != correction["base_run_manifest_sha256"]:
            raise ExpansionError("보정 기준 run manifest가 변경되었습니다.")
    return config


def approved_voices(config: dict[str, Any]) -> dict[str, dict[str, Any]]:
    manifest_path = resolve_project_path(config["source"]["approved_manifest"])
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    root = manifest_path.parent
    rows = {}
    for artifact in manifest["artifacts"]:
        if artifact["emotion_id"] != "normal":
            continue
        voice_id = artifact["voice_id"]
        wav_path = (root / artifact["relative_path"]).resolve()
        if sha256_file(wav_path) != artifact["sha256"]:
            raise ExpansionError(f"승인 normal hash가 변경되었습니다: {voice_id}")
        rows[voice_id] = {**artifact, "wav_path": wav_path}
    if set(rows) != set(config["voices"]):
        raise ExpansionError("승인 manifest의 8명과 설정이 일치하지 않습니다.")
    return rows


def emotion_recipe(base: dict[str, Any], profile: dict[str, Any], gender: str) -> dict[str, Any]:
    anchor = profile["anchor_ratio"]
    style_delta = profile[f"{gender}_style_delta"]

    def anchored(weights: dict[str, float]) -> dict[str, float]:
        result = {key: value * anchor for key, value in weights.items()}
        for key, value in style_delta.items():
            result[key] = result.get(key, 0.0) + value
        return result

    processing = dict(base["processing"])
    for key, delta in profile["processing_delta"].items():
        processing[key] += delta
    base_speed = float(base["speed"])
    return {
        **profile,
        "ttl_weights": anchored(base["ttl_weights"]),
        "dp_weights": anchored(base["dp_weights"]),
        "sentence_speeds": [base_speed * ratio for ratio in profile["speed_ratios"]],
        "processing": processing,
    }


def source_recipe(artifact: dict[str, Any]) -> dict[str, Any]:
    identity = artifact["identity_parameters"]
    return {
        "ttl_weights": identity["ttl_weights"],
        "dp_weights": identity["dp_weights"],
        "processing": identity["processing"],
        "speed": artifact["emotion_parameters"]["rhythm"]["speed"],
    }


def merge_recipe(recipe: dict[str, Any], updates: dict[str, Any]) -> None:
    for key, value in updates.items():
        if isinstance(value, dict) and isinstance(recipe.get(key), dict):
            merge_recipe(recipe[key], value)
        else:
            recipe[key] = value


def classify_collision(score: float, thresholds: dict[str, float]) -> str:
    if score >= thresholds["exclude_at"]:
        return "excluded"
    if score >= thresholds["warning_at"]:
        return "warning"
    return "passed"


def generated_wav_validation(path: Path) -> dict[str, Any]:
    result = COMPARE.inspect_wav(path)
    issues = list(result["issues"])
    if result["duration_seconds"] < 1.0:
        issues.append("duration_too_short")
    if result["peak"] >= 0.99:
        issues.append("clipping_risk")
    if result["rms"] < 0.008:
        issues.append("too_quiet")
    if result["leading_silence_seconds"] < 0.01:
        issues.append("leading_boundary_too_tight")
    if result["trailing_silence_seconds"] < 0.02:
        issues.append("trailing_boundary_too_tight")
    return {**result, "issues": issues, "passed": not issues}


def sentence_boundary_metrics(
    path: Path, boundary_sample: int, thresholds: dict[str, float]
) -> dict[str, Any]:
    waveform, rate = LEGACY.load_audio(path)
    span = round(rate * 0.65)
    guard = round(rate * 0.04)
    left = waveform[max(0, boundary_sample - guard - span) : boundary_sample - guard]
    right = waveform[boundary_sample + guard : boundary_sample + guard + span]
    left_rms = V4.active_rms(left, rate)
    right_rms = V4.active_rms(right, rate)
    rms_jump = abs(20 * math.log10(max(left_rms, 1e-8) / max(right_rms, 1e-8)))
    left_f0 = LEGACY.estimate_f0(left, rate)
    right_f0 = LEGACY.estimate_f0(right, rate)
    f0_jump = 99.0
    if len(left_f0) >= 5 and len(right_f0) >= 5:
        f0_jump = abs(12 * math.log2(float(np.median(left_f0)) / float(np.median(right_f0))))
    issues = []
    if rms_jump > thresholds["rms_jump_db_max"]:
        issues.append("sentence_boundary_rms_jump")
    if f0_jump > thresholds["f0_jump_semitones_max"]:
        issues.append("sentence_boundary_f0_jump")
    return {
        "passed": not issues,
        "rms_jump_db": round(rms_jump, 6),
        "f0_jump_semitones": round(f0_jump, 6),
        "issues": issues,
    }


def utterance_continuity_metrics(
    path: Path, boundary_sample: int, thresholds: dict[str, float]
) -> dict[str, Any]:
    relaxed_boundary = {
        **thresholds,
        "boundary_peak_jump_max": 2.0,
        "boundary_rms_ratio_max": 1_000_000.0,
    }
    result = V4.continuity_metrics(path, boundary_sample, relaxed_boundary)
    result["boundary_checks_delegated"] = "sentence_boundary"
    return result


def single_sentence_dropout_metrics(path: Path, thresholds: dict[str, float]) -> dict[str, Any]:
    waveform, rate = LEGACY.load_audio(path)
    frame = max(1, round(rate * 0.01))
    frame_rms = np.asarray(
        [
            np.sqrt(np.mean(waveform[start : start + frame] ** 2))
            for start in range(0, len(waveform) - frame + 1, frame)
        ]
    )
    silent = frame_rms < max(0.001, float(np.sqrt(np.mean(waveform**2))) * 0.05)
    voiced = np.flatnonzero(~silent)
    runs = []
    if len(voiced):
        first, last = int(voiced[0]), int(voiced[-1])
        start = None
        for index, value in enumerate(silent[first : last + 1], start=first):
            if value and start is None:
                start = index
            if not value and start is not None:
                runs.append((start * 10, (index - start) * 10))
                start = None
        if start is not None:
            runs.append((start * 10, (last + 1 - start) * 10))
    allowed_min = thresholds["allowed_unvoiced_ms_min"]
    allowed_max = thresholds["allowed_unvoiced_ms_max"]
    minimum_dropout = thresholds["word_like_dropout_ms_min"]
    unexpected = [item for item in runs if item[1] >= minimum_dropout and item[1] > allowed_max]
    return {
        "passed": not unexpected,
        "internal_unvoiced_runs_ms": runs,
        "allowed_unvoiced_range_ms": [allowed_min, allowed_max],
        "word_like_internal_dropout_count": len(unexpected),
        "unexpected_dropout_runs_ms": unexpected,
        "issues": ["word_like_internal_energy_dropout"] if unexpected else [],
        "sentence_boundary": "not_applicable_single_complete_sentence",
    }


def relative_url(page: Path, target: Path) -> str:
    relative = Path(os.path.relpath(target, page.parent)).as_posix()
    return "/".join(quote(piece) for piece in relative.split("/"))


def write_html(
    path: Path,
    config: dict[str, Any],
    normals: dict[str, Path],
    audio: dict[str, dict[str, dict[str, Path]]],
    identity: list[dict[str, Any]],
) -> None:
    scores = {(row["voice_id"], row["comparison"], row["emotion"]): row for row in identity}

    def card(voice_id: str, group: str, emotion: str) -> str:
        target = normals[voice_id] if emotion == "normal" else audio[voice_id][group][emotion]
        score = (
            "승인 원본"
            if emotion == "normal"
            else (
                f"유사도 {scores[(voice_id, group, emotion)]['similarity']:.3f} · "
                f"{scores[(voice_id, group, emotion)]['status']}"
            )
        )
        url = html.escape(relative_url(path, target), quote=True)
        return (
            f'<article><h3>{emotion}</h3><audio controls preload="none" src="{url}"></audio>'
            f"<small>{score}</small></article>"
        )

    custom = []
    controlled = []
    for voice_id, voice in config["voices"].items():
        custom_cards = "".join(card(voice_id, "custom", emotion) for emotion in EMOTIONS)
        controlled_cards = "".join(card(voice_id, "controlled", emotion) for emotion in EMOTIONS)
        custom.append(
            f"<section><h2>{voice['display_name']}</h2>"
            f'<div class="grid">{custom_cards}</div></section>'
        )
        controlled.append(
            f'<section><h2>{voice["display_name"]}</h2><div class="grid">'
            f"{controlled_cards}</div></section>"
        )
    path.write_text(
        """<!doctype html><html lang=ko><head><meta charset=utf-8>
<meta name=viewport content='width=device-width,initial-scale=1'><title>DTTS 8명 감정 v4</title>
<style>:root{color-scheme:dark;font-family:system-ui;background:#0f172a;color:#f8fafc}
body{max-width:1240px;margin:auto;padding:28px}section{border-top:1px solid #334155;padding:12px 0}
.grid{display:grid;grid-template-columns:repeat(4,1fr);gap:12px}article{background:#1e293b;
border:1px solid #475569;border-radius:14px;padding:14px}audio{width:100%}small{display:block;
color:#94a3b8;margin-top:7px}summary{cursor:pointer;font-size:1.4rem;font-weight:700;padding:18px 0}
@media(max-width:900px){.grid{grid-template-columns:1fr 1fr}}</style></head><body>
<h1>DTTS 최종 8명 · 감정 v4</h1><p>먼저 감정별 맞춤 대사 32개를 들어보세요.
normal은 승인 원본이고 서아는 승인된 v4 final2를 그대로 참조합니다.</p>"""
        + "".join(custom)
        + "<details><summary>동일 중립 대사 controlled 비교 열기</summary>"
        + "".join(controlled)
        + """</details><script>document.querySelectorAll('audio').forEach(a=>
a.addEventListener('play',()=>document.querySelectorAll('audio').forEach(b=>
{if(a!==b)b.pause()})))</script></body></html>""",
        encoding="utf-8",
    )


def generate(config_path: Path, output_root: Path, run_id: str) -> Path:
    config_path = config_path.resolve()
    config = load_config(config_path)
    run_dir = LEGACY.prepare_run_directory(output_root, run_id)
    approved = approved_voices(config)
    nseoa_manifest_path = resolve_project_path(config["source"]["nseoa_v4_manifest"])
    nseoa_manifest = json.loads(nseoa_manifest_path.read_text(encoding="utf-8"))
    correction = config.get("correction")
    base_run_manifest = None
    base_run_manifest_path = None
    if correction:
        base_run_manifest_path = resolve_project_path(correction["base_run_manifest"])
        base_run_manifest = json.loads(base_run_manifest_path.read_text(encoding="utf-8"))
    protected = {
        resolve_project_path(config["source"]["approved_manifest"]),
        nseoa_manifest_path,
        *(item["wav_path"] for item in approved.values()),
    }
    for paths in nseoa_manifest["audio"].values():
        protected.update(Path(path).resolve() for path in paths.values())
    if base_run_manifest is not None and base_run_manifest_path is not None:
        protected.add(base_run_manifest_path)
        for groups in base_run_manifest["audio"].values():
            for paths in groups.values():
                protected.update(Path(path).resolve() for path in paths.values())
    before = {str(path): sha256_file(path) for path in protected}

    from supertonic import TTS, Style
    from supertonic import __version__ as sdk_version
    from supertonic.config import get_model_revision

    settings = config["generator"]
    if get_model_revision(settings["model"]) != settings["model_revision"]:
        raise ExpansionError("Supertonic model revision이 다릅니다.")
    tts = TTS(model=settings["model"])
    presets = {name: tts.get_voice_style(name) for name in sorted(PILOT.PRESETS)}
    normals = {voice_id: item["wav_path"] for voice_id, item in approved.items()}
    audio: dict[str, dict[str, dict[str, Path]]] = {
        voice_id: {"custom": {}, "controlled": {}} for voice_id in config["voices"]
    }
    if base_run_manifest is not None:
        audio = {
            voice_id: {
                group: {emotion: Path(path).resolve() for emotion, path in paths.items()}
                for group, paths in groups.items()
            }
            for voice_id, groups in base_run_manifest["audio"].items()
        }
    artifacts = []
    for voice_id, voice in config["voices"].items():
        if voice.get("reuse_v4"):
            for group, paths in nseoa_manifest["audio"].items():
                audio[voice_id][group] = {
                    emotion: Path(path).resolve() for emotion, path in paths.items()
                }
            continue
        base = source_recipe(approved[voice_id])
        for group in ("custom", "controlled"):
            for emotion in GENERATED_EMOTIONS:
                if correction and emotion not in correction["regenerate"].get(voice_id, {}).get(
                    group, []
                ):
                    continue
                profile = json.loads(json.dumps(config["emotion_profiles"][emotion]))
                overrides = (
                    correction.get("recipe_overrides", {})
                    .get(voice_id, {})
                    .get(group, {})
                    .get(emotion, {})
                    if correction
                    else {}
                )
                merge_recipe(profile, overrides)
                if abs(profile.get("global_pitch_shift_semitones", 0.0)) > 0.4:
                    raise ExpansionError("전체 파형 피치 보정이 ±0.4 semitone을 넘었습니다.")
                if max(abs(value) for value in profile.get("sentence_pitch_shifts", [0.0])) > 0.4:
                    raise ExpansionError("완결 문장 피치 보정이 ±0.4 semitone을 넘었습니다.")
                recipe = emotion_recipe(base, profile, voice["gender"])
                phrases = (
                    correction.get("text_overrides", {})
                    .get(voice_id, {})
                    .get(group, {})
                    .get(emotion, config["comparisons"][group][emotion])
                    if correction
                    else config["comparisons"][group][emotion]
                )
                style = PILOT.blend_style(
                    presets, recipe["ttl_weights"], recipe["dp_weights"], Style
                )
                waveform, join_info = V4.synthesize_two_sentences(
                    tts,
                    style,
                    phrases,
                    recipe,
                    settings,
                    f"{voice_id}:{group}:{emotion}",
                    config["join"],
                )
                waveform = LEGACY.pitch_shift(
                    waveform,
                    tts.sample_rate,
                    recipe.get("global_pitch_shift_semitones", 0.0),
                )
                waveform = PILOT.apply_character_processing(
                    waveform, tts.sample_rate, recipe["processing"]
                )
                waveform = LEGACY.apply_dynamic_compression(waveform, recipe["compression_drive"])
                waveform = LEGACY.apply_global_energy_shape(
                    waveform,
                    recipe["energy_curve_db"],
                    round(tts.sample_rate * recipe["fade_in_seconds"]),
                    round(tts.sample_rate * recipe["fade_out_seconds"]),
                    recipe["target_peak"],
                )
                hard_pre = round(tts.sample_rate * recipe.get("hard_edge_silence_pre_seconds", 0.0))
                hard_post = round(
                    tts.sample_rate * recipe.get("hard_edge_silence_post_seconds", 0.0)
                )
                if hard_pre:
                    waveform[:hard_pre] = 0
                if hard_post:
                    waveform[-hard_post:] = 0
                destination = run_dir / voice_id / group / emotion / "reference.wav"
                LEGACY.write_wav(destination, waveform, tts.sample_rate)
                audio[voice_id][group][emotion] = destination
                artifacts.append(
                    {
                        "voice_id": voice_id,
                        "comparison": group,
                        "emotion": emotion,
                        "path": str(destination),
                        "sha256": sha256_file(destination),
                        "wav": generated_wav_validation(destination),
                        "join": join_info,
                        "continuity": (
                            single_sentence_dropout_metrics(
                                destination,
                                config["single_sentence_dropout_thresholds"],
                            )
                            if join_info.get("single_complete_sentence")
                            else (
                                utterance_continuity_metrics(
                                    destination,
                                    join_info["boundary_sample"],
                                    config["continuity_thresholds"],
                                )
                                if join_info.get("single_utterance")
                                else V4.continuity_metrics(
                                    destination,
                                    join_info["boundary_sample"],
                                    config["continuity_thresholds"],
                                )
                            )
                        ),
                        "sentence_boundary": (
                            {
                                "applicable": False,
                                "passed": True,
                                "reason": "single_complete_sentence",
                            }
                            if join_info.get("single_complete_sentence")
                            else sentence_boundary_metrics(
                                destination,
                                join_info["boundary_sample"],
                                config.get(
                                    "sentence_boundary_thresholds",
                                    {
                                        "rms_jump_db_max": 3.0,
                                        "f0_jump_semitones_max": 2.5,
                                    },
                                ),
                            )
                        ),
                        "recipe": recipe,
                    }
                )

    from services.ai.app.tts.speaker_identity import SpeakerIdentityVerifier

    verifier = SpeakerIdentityVerifier(PROJECT_ROOT / "vendor" / "GPT-SoVITS", device="cpu")
    embeddings: dict[tuple[str, str, str], Any] = {}
    normal_embeddings = {voice_id: verifier.embedding(path) for voice_id, path in normals.items()}
    identity = []
    for voice_id in config["voices"]:
        for group in ("custom", "controlled"):
            for emotion in GENERATED_EMOTIONS:
                path = audio[voice_id][group][emotion]
                key = (voice_id, group, emotion)
                embeddings[key] = verifier.embedding(path)
                score = float(verifier.similarity(normal_embeddings[voice_id], embeddings[key]))
                identity.append(
                    {
                        "voice_id": voice_id,
                        "comparison": group,
                        "emotion": emotion,
                        "similarity": round(score, 6),
                        "status": LEGACY.classify_identity(score, config["identity_thresholds"]),
                    }
                )

    acoustics = {}
    targets = []
    pairwise = []
    for voice_id in config["voices"]:
        rows = {
            "normal": LEGACY.acoustic_metrics(normals[voice_id], config["approved_normal_text"])
        }
        for emotion in GENERATED_EMOTIONS:
            rows[emotion] = LEGACY.acoustic_metrics(
                audio[voice_id]["controlled"][emotion], config["approved_normal_text"]
            )
            check = LEGACY.target_checks(
                emotion,
                rows["normal"],
                rows[emotion],
                config["acoustic_targets"][emotion],
            )
            targets.append({"voice_id": voice_id, **check})
        acoustics[voice_id] = rows
        for left, right in combinations(EMOTIONS, 2):
            result = LEGACY.pairwise_features(rows[left], rows[right], config["pairwise_minimums"])
            pairwise.append({"voice_id": voice_id, "left": left, "right": right, **result})

    collisions = []
    conditions = [("normal", "normal")]
    conditions += [
        (group, emotion) for group in ("custom", "controlled") for emotion in GENERATED_EMOTIONS
    ]
    for group, emotion in conditions:
        for left, right in combinations(config["voices"], 2):
            left_embedding = (
                normal_embeddings[left]
                if emotion == "normal"
                else embeddings[(left, group, emotion)]
            )
            right_embedding = (
                normal_embeddings[right]
                if emotion == "normal"
                else embeddings[(right, group, emotion)]
            )
            score = float(verifier.similarity(left_embedding, right_embedding))
            collisions.append(
                {
                    "comparison": group,
                    "emotion": emotion,
                    "left": left,
                    "right": right,
                    "similarity": round(score, 6),
                    "status": classify_collision(score, config["collision_thresholds"]),
                }
            )

    after = {str(path): sha256_file(path) for path in protected}
    if before != after:
        raise ExpansionError("보호된 승인 자산이 변경되었습니다.")
    nseoa_artifacts_ok = all(
        item["wav"]["passed"] and item["continuity"]["passed"]
        for item in nseoa_manifest["artifacts"]
    )
    final_artifacts = {}
    if base_run_manifest is not None:
        final_artifacts = {
            (item["voice_id"], item["comparison"], item["emotion"]): item
            for item in base_run_manifest.get(
                "final_artifact_validation", base_run_manifest["artifacts"]
            )
        }
    final_artifacts.update(
        {(item["voice_id"], item["comparison"], item["emotion"]): item for item in artifacts}
    )
    passed = (
        all(
            item["wav"]["passed"]
            and item["continuity"]["passed"]
            and item.get("sentence_boundary", {"passed": True})["passed"]
            for item in final_artifacts.values()
        )
        and nseoa_artifacts_ok
        and all(row["status"] != "failed" for row in identity)
        and all(row["passed"] for row in targets)
        and all(row["passed"] for row in pairwise)
        and all(row["status"] != "excluded" for row in collisions)
    )
    validation_slots = correction.get("validate_slots") if correction else None
    corrected_keys = (
        {
            (voice_id, comparison, emotion)
            for voice_id, groups in validation_slots.items()
            for comparison, emotions in groups.items()
            for emotion in emotions
        }
        if validation_slots
        else {(item["voice_id"], item["comparison"], item["emotion"]) for item in artifacts}
    )
    scoped_artifacts = [item for key, item in final_artifacts.items() if key in corrected_keys]
    correction_scope_passed = (
        bool(correction)
        and all(
            item["wav"]["passed"]
            and item["continuity"]["passed"]
            and item.get("sentence_boundary", {"passed": True})["passed"]
            for item in scoped_artifacts
        )
        and all(
            row["status"] != "failed"
            for row in identity
            if (row["voice_id"], row["comparison"], row["emotion"]) in corrected_keys
        )
        and all(row["passed"] for row in pairwise)
        and all(row["status"] != "excluded" for row in collisions)
        and before == after
    )
    manifest = {
        "schema_version": 1,
        "run_id": run_id,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "passed": passed,
        "correction_scope_passed": correction_scope_passed,
        "registry_connected": False,
        "normal_reused_read_only": True,
        "nseoa_v4_reused_read_only": True,
        "generator": {**settings, "sdk_version": sdk_version, "sequential": True},
        "provenance": {
            **config["source"],
            "config_path": str(config_path),
            "config_sha256": sha256_file(config_path),
            "protected_hashes_before": before,
            "protected_hashes_after": after,
        },
        "counts": {
            "custom_slots": 32,
            "controlled_generated_slots": 24,
            "normal_references": 8,
            "new_wavs": len(artifacts),
            "reused_base_run_wavs": 42 - len(artifacts) if correction else 0,
            "reused_nseoa_emotion_wavs": 6,
        },
        "normal_audio": {voice_id: str(path) for voice_id, path in normals.items()},
        "audio": {
            voice_id: {
                group: {emotion: str(path) for emotion, path in paths.items()}
                for group, paths in groups.items()
            }
            for voice_id, groups in audio.items()
        },
        "artifacts": artifacts,
        "final_artifact_validation": list(final_artifacts.values()),
        "identity": identity,
        "controlled_acoustic_metrics": acoustics,
        "acoustic_targets": targets,
        "pairwise_differences": pairwise,
        "collisions": collisions,
        "notes": [
            "8개 승인 normal은 외부 원본을 직접 참조하며 복사·수정·재합성하지 않았습니다.",
            "서아 custom/controlled 6개는 승인된 v4 final2 자산을 그대로 참조합니다.",
            "나머지 7명은 완결 문장 단위 합성, 약 30ms equal-power crossfade와 "
            "zero-crossing 근접 정렬을 적용했습니다.",
            "별도 감정 분류 모델은 설치하거나 사용하지 않았습니다.",
            "보정 run은 r1 실패 항목만 재생성하고 나머지 r1 파일을 읽기 전용 참조합니다."
            if correction
            else "초기 확장 run입니다.",
        ],
    }
    manifest_path = run_dir / "manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    write_html(run_dir / "listen.html", config, normals, audio, identity)
    warnings = sum(row["status"] == "warning" for row in collisions)
    reviews = sum(row["status"] == "manual_review" for row in identity)
    (run_dir / "comparison.md").write_text(
        f"# DTTS 최종 8명 감정 v4\n\n- 전체 통과: **{'예' if passed else '아니오'}**\n"
        f"- identity review: {reviews}\n- collision warning: {warnings}\n"
        f"- 새 WAV: {len(artifacts)}\n",
        encoding="utf-8",
    )
    return manifest_path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="DTTS 최종 8명 감정 v4를 생성·검증합니다.")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--output-root", type=Path, default=DEFAULT_OUTPUT_ROOT)
    parser.add_argument(
        "--run-id", default=datetime.now(timezone.utc).strftime("final-8voices-v4-%Y%m%d-%H%M%S")
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        manifest_path = generate(args.config, args.output_root, args.run_id)
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (FileExistsError, ExpansionError, OSError, RuntimeError, ValueError) as exc:
        print(f"8명 감정 v4 실패: {exc}", file=sys.stderr)
        return 2
    print(f"8명 감정 v4 완료: {manifest_path}")
    return 0 if manifest["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
