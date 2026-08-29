from __future__ import annotations

import argparse
import hashlib
import html
import importlib.util
import json
import os
import re
import sys
import wave
from array import array
from datetime import datetime, timezone
from itertools import combinations, product
from pathlib import Path
from types import ModuleType
from typing import Any
from urllib.parse import quote

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = PROJECT_ROOT / "services" / "ai" / "config" / "original-voices-emotions-v1.json"
DEFAULT_APPROVAL_MAP = (
    PROJECT_ROOT
    / "storage"
    / "original-voices"
    / "selections"
    / "final-8voices-emotions-v1-map.json"
)
DEFAULT_OUTPUT_ROOT = PROJECT_ROOT / "storage" / "original-voices" / "generalization-validations"
VOICE_IDS = ("nari", "nseoa", "nyuna", "njia", "nminjun", "njihoon", "ndoyoon", "nharam")
EMOTIONS = ("normal", "happy", "sad", "angry")
TEST_SETS = {
    "short-ko": (
        "안녕하세요.",
        "곧 이야기를 시작할게요.",
    ),
    "normal-ko": (
        "창문으로 들어온 햇살이 방 안을 포근하게 밝혀 주었습니다.",
        "오늘도 서두르지 말고, 편안한 마음으로 이야기를 이어가 볼까요?",
    ),
    "long-ko": (
        "이른 아침 작은 마을에는 잔잔한 바람이 불고, 골목마다 따뜻한 빛이 천천히 번졌습니다.",
        "사람들은 서로 인사를 나누며 하루를 준비했고, "
        "멀리서 들려오는 새소리가 고요한 풍경을 채웠습니다.",
        "잠시 걸음을 멈추고 주변을 바라보니 평범했던 순간에도 기억하고 싶은 장면이 참 많았습니다.",
        "이제 남은 이야기도 차분히 정리하면서, "
        "오늘의 시간이 오래도록 좋은 기억으로 남기를 바랍니다.",
    ),
    "mixed-ko-en": (
        "안녕하세요. 오늘은 DTTS Studio에서 AI Voice와 Story 기능을 함께 살펴보겠습니다.",
        "마지막에는 Save 버튼을 누르고, Preview 화면에서 결과를 편안하게 확인해 주세요.",
    ),
}
IDENTITY_FAIL_BELOW = 0.82
IDENTITY_REVIEW_BELOW = 0.86
COLLISION_WARN_AT = 0.86
COLLISION_EXCLUDE_AT = 0.90
RUN_ID_PATTERN = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$")


class GeneralizationError(RuntimeError):
    pass


def load_script(path: Path, name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise GeneralizationError(f"스크립트를 불러올 수 없습니다: {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def classify_identity(score: float) -> str:
    if score < IDENTITY_FAIL_BELOW:
        return "failed"
    if score < IDENTITY_REVIEW_BELOW:
        return "manual_review"
    return "passed"


def classify_collision(score: float) -> str:
    if score >= COLLISION_EXCLUDE_AT:
        return "excluded"
    if score >= COLLISION_WARN_AT:
        return "manual_review"
    return "passed"


def prepare_run_directory(output_root: Path, run_id: str) -> Path:
    if not RUN_ID_PATTERN.fullmatch(run_id):
        raise GeneralizationError("run-id는 안전한 파일명이어야 합니다.")
    root = output_root.resolve()
    run_dir = (root / run_id).resolve()
    if run_dir.parent != root:
        raise GeneralizationError("run-id가 출력 루트를 벗어났습니다.")
    if run_dir.exists() and any(run_dir.iterdir()):
        raise FileExistsError(f"기존 검증 run을 덮어쓸 수 없습니다: {run_dir}")
    run_dir.mkdir(parents=True, exist_ok=True)
    return run_dir


def load_approval_map(path: Path) -> dict[str, dict[str, Path]]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise GeneralizationError(f"승인 감정 매핑을 읽을 수 없습니다: {path}") from exc
    voices = raw.get("voices") if isinstance(raw, dict) else None
    if not isinstance(voices, list) or len(voices) != 8:
        raise GeneralizationError("승인 감정 매핑에는 화자 8명이 필요합니다.")
    result: dict[str, dict[str, Path]] = {}
    for voice in voices:
        voice_id = voice.get("voice_id") if isinstance(voice, dict) else None
        emotions = voice.get("emotions") if isinstance(voice, dict) else None
        if voice_id not in VOICE_IDS or voice_id in result or not isinstance(emotions, dict):
            raise GeneralizationError("승인 감정 매핑의 voice_id가 올바르지 않습니다.")
        result[voice_id] = {}
        for emotion in EMOTIONS:
            value = emotions.get(emotion)
            if not isinstance(value, str):
                raise GeneralizationError(f"{voice_id}/{emotion} 승인 WAV가 없습니다.")
            candidate = Path(value)
            resolved = (
                (path.parent / candidate).resolve()
                if not candidate.is_absolute()
                else candidate.resolve()
            )
            if resolved.suffix.lower() != ".wav" or not resolved.is_file():
                raise GeneralizationError(f"승인 WAV를 찾을 수 없습니다: {resolved}")
            result[voice_id][emotion] = resolved
    if set(result) != set(VOICE_IDS):
        raise GeneralizationError("승인 감정 매핑은 최종 8명과 정확히 일치해야 합니다.")
    return result


def expected_input_paths(input_root: Path) -> dict[tuple[str, str, str], Path]:
    paths = {
        (test_id, voice_id, emotion): (input_root / test_id / voice_id / f"{emotion}.wav").resolve()
        for test_id, voice_id, emotion in product(TEST_SETS, VOICE_IDS, EMOTIONS)
    }
    missing = [str(path) for path in paths.values() if not path.is_file()]
    if missing:
        raise GeneralizationError(
            f"일반화 입력 WAV가 {len(missing)}개 부족합니다. 첫 경로: {missing[0]}"
        )
    if len(set(paths.values())) != 128:
        raise GeneralizationError("서로 다른 일반화 WAV 128개가 정확히 필요합니다.")
    return paths


def write_wav(path: Path, waveform: np.ndarray, sample_rate: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pcm = (np.clip(np.asarray(waveform).reshape(-1), -1, 1) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as target:
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(sample_rate)
        target.writeframes(pcm.tobytes())


def generate_python_inputs(config_path: Path, destination_root: Path) -> dict[str, Any]:
    generator_module = load_script(
        PROJECT_ROOT / "scripts" / "generate-original-voice-emotions.py",
        "generalization_emotion_generator",
    )
    pilot = generator_module.load_pilot_module()
    config, selection_path, plan = generator_module.build_generation_plan(config_path)
    by_key = {(item["voice_id"], item["emotion_id"]): item for item in plan}
    from supertonic import TTS, Style
    from supertonic import __version__ as sdk_version
    from supertonic.config import get_model_revision

    settings = config["generator"]
    if get_model_revision(settings["model"]) != settings["model_revision"]:
        raise GeneralizationError("Supertonic revision이 승인 recipe와 다릅니다.")
    started = datetime.now(timezone.utc)
    tts = TTS(model=settings["model"])
    preset_styles = {name: tts.get_voice_style(name) for name in sorted(pilot.PRESETS)}
    generated = 0
    for test_id, segments in TEST_SETS.items():
        for voice_id in VOICE_IDS:
            for emotion in EMOTIONS:
                item = by_key[(voice_id, emotion)]
                style = pilot.blend_style(
                    preset_styles, item["ttl_weights"], item["dp_weights"], Style
                )
                waveform = pilot.synthesize_with_rhythm(
                    tts,
                    style,
                    list(segments),
                    item["rhythm"],
                    settings["steps"],
                    settings["language"],
                    settings["seed"],
                    f"generalization:{test_id}:{voice_id}:{emotion}",
                )
                waveform = pilot.apply_character_processing(
                    waveform, tts.sample_rate, item["processing"]
                )
                waveform = generator_module.apply_emotion_dynamics(
                    waveform, item["emotion_dynamics"]
                )
                write_wav(
                    destination_root / test_id / voice_id / f"{emotion}.wav",
                    waveform,
                    tts.sample_rate,
                )
                generated += 1
                print(f"Supertonic 일반화 생성 {generated}/128", flush=True)
    return {
        "sdk": "supertonic",
        "sdk_version": sdk_version,
        "model": settings["model"],
        "model_revision": settings["model_revision"],
        "selection_path": str(selection_path),
        "config_path": str(config_path.resolve()),
        "started_at": started.isoformat(),
        "finished_at": datetime.now(timezone.utc).isoformat(),
        "sequential": True,
        "device": "cpu",
    }


def inspect_boundaries(path: Path, base: dict[str, Any]) -> dict[str, Any]:
    with wave.open(str(path), "rb") as source:
        rate = source.getframerate()
        channels = source.getnchannels()
        width = source.getsampwidth()
        frames = source.readframes(source.getnframes())
    issues = list(base["issues"])
    warnings: list[str] = []
    if width == 2:
        samples = array("h")
        samples.frombytes(frames)
        edge_count = max(channels, round(rate * channels * 0.01))
        edge_peak = (
            max(
                max((abs(value) for value in samples[:edge_count]), default=0),
                max((abs(value) for value in samples[-edge_count:]), default=0),
            )
            / 32768
        )
        if edge_peak > 0.02:
            issues.append("파일 경계 10ms 신호가 커서 첫말/끝말 잘림 가능")
        if base["leading_silence_seconds"] < 0.02:
            warnings.append("앞 여유 무음 20ms 미만")
        if base["trailing_silence_seconds"] < 0.02:
            warnings.append("뒤 여유 무음 20ms 미만")
    else:
        edge_peak = None
    return {
        **base,
        "edge_10ms_peak": round(edge_peak, 8) if edge_peak is not None else None,
        "issues": issues,
        "warnings": warnings,
        "passed": not issues,
    }


def make_long_chunks(source: Path, chunk_root: Path) -> list[Path]:
    with wave.open(str(source), "rb") as wav:
        channels = wav.getnchannels()
        width = wav.getsampwidth()
        rate = wav.getframerate()
        count = wav.getnframes()
        frames = wav.readframes(count)
    if channels != 1 or width != 2:
        raise GeneralizationError("긴 문장 drift 분석은 mono 16-bit PCM이 필요합니다.")
    samples = np.frombuffer(frames, dtype="<i2")
    outputs = []
    for index, chunk in enumerate(np.array_split(samples, 4), start=1):
        active = np.flatnonzero(np.abs(chunk.astype(np.int32)) >= 64)
        if not len(active):
            raise GeneralizationError(f"긴 문장 {index}구간이 무음입니다: {source}")
        padding = round(rate * 0.08)
        trimmed = chunk[max(0, active[0] - padding) : min(len(chunk), active[-1] + padding + 1)]
        destination = chunk_root / f"segment-{index}.wav"
        destination.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(destination), "wb") as target:
            target.setnchannels(1)
            target.setsampwidth(2)
            target.setframerate(rate)
            target.writeframes(trimmed.astype("<i2").tobytes())
        outputs.append(destination)
    return outputs


def relative_url(html_path: Path, wav_path: Path) -> str:
    relative = Path(os.path.relpath(wav_path, html_path.parent)).as_posix()
    return "/".join(quote(part) for part in relative.split("/"))


def write_listening_page(
    path: Path,
    inputs: dict[tuple[str, str, str], Path],
) -> None:
    emotion_labels = {"normal": "일반", "happy": "기쁨", "sad": "슬픔", "angry": "화남"}
    sections = []
    for voice_id in VOICE_IDS:
        tests = []
        for test_id in TEST_SETS:
            players = []
            for emotion in EMOTIONS:
                url = html.escape(
                    relative_url(path, inputs[(test_id, voice_id, emotion)]), quote=True
                )
                players.append(
                    f"<div><b>{emotion_labels[emotion]}</b>"
                    f'<audio controls preload="none" src="{url}"></audio></div>'
                )
            tests.append(
                f'<details open><summary>{test_id}</summary><div class="grid">'
                f"{''.join(players)}</div></details>"
            )
        sections.append(f"<section><h2>{voice_id}</h2>{''.join(tests)}</section>")
    path.write_text(
        """<!doctype html><html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>DTTS 일반화 검증</title>
<style>:root{color-scheme:dark;font-family:system-ui;background:#0f172a;color:#f8fafc}
body{max-width:1400px;margin:auto;padding:24px}section{background:#1e293b;border:1px solid #334155;
padding:18px;border-radius:16px;margin:16px 0}details{border-top:1px solid #475569;padding:12px 0}
summary{cursor:pointer;font-weight:700}.grid{display:grid;grid-template-columns:repeat(4,1fr);gap:10px}
.grid div{background:#0f172a;padding:10px;border-radius:10px}
audio{width:100%;display:block;margin-top:8px}
@media(max-width:850px){.grid{grid-template-columns:1fr 1fr}}</style></head><body>
<h1>최종 8명 · 새 텍스트 4종 · 감정 비교</h1>"""
        + "".join(sections)
        + """<script>document.querySelectorAll('audio').forEach(a=>a.addEventListener('play',()=>
document.querySelectorAll('audio').forEach(b=>{if(a!==b)b.pause()})));</script></body></html>""",
        encoding="utf-8",
    )


def status_counts(rows: list[dict[str, Any]]) -> dict[str, int]:
    statuses = ("failed", "excluded", "manual_review", "passed")
    return {status: sum(row["status"] == status for row in rows) for status in statuses}


def validate_inputs(
    input_root: Path,
    approval_map: Path,
    run_dir: Path,
    generation: dict[str, Any] | None,
) -> Path:
    compare_module = load_script(
        PROJECT_ROOT / "scripts" / "compare-original-voice-engines.py",
        "generalization_wav_inspection",
    )
    approvals = load_approval_map(approval_map.resolve())
    inputs = expected_input_paths(input_root.resolve())
    wav_rows = []
    for key, path in inputs.items():
        base = compare_module.inspect_wav(path)
        wav_rows.append(
            {
                "test_id": key[0],
                "voice_id": key[1],
                "emotion_id": key[2],
                "path": str(path),
                "sha256": sha256_file(path),
                **inspect_boundaries(path, base),
            }
        )

    from services.ai.app.tts.speaker_identity import SpeakerIdentityVerifier

    verifier = SpeakerIdentityVerifier(PROJECT_ROOT / "vendor" / "GPT-SoVITS", device="cpu")
    approval_embeddings = {
        (voice_id, emotion): verifier.embedding(approvals[voice_id][emotion])
        for voice_id, emotion in product(VOICE_IDS, EMOTIONS)
    }
    embeddings = {key: verifier.embedding(path) for key, path in inputs.items()}

    approval_rows = []
    for test_id, voice_id, emotion in product(TEST_SETS, VOICE_IDS, EMOTIONS):
        score = float(
            verifier.similarity(
                embeddings[(test_id, voice_id, emotion)],
                approval_embeddings[(voice_id, emotion)],
            )
        )
        approval_rows.append(
            {
                "test_id": test_id,
                "voice_id": voice_id,
                "emotion_id": emotion,
                "speaker_similarity": round(score, 6),
                "status": classify_identity(score),
            }
        )

    emotion_rows = []
    for test_id, voice_id in product(TEST_SETS, VOICE_IDS):
        for left, right in combinations(EMOTIONS, 2):
            score = float(
                verifier.similarity(
                    embeddings[(test_id, voice_id, left)],
                    embeddings[(test_id, voice_id, right)],
                )
            )
            emotion_rows.append(
                {
                    "test_id": test_id,
                    "voice_id": voice_id,
                    "left_emotion": left,
                    "right_emotion": right,
                    "speaker_similarity": round(score, 6),
                    "status": classify_identity(score),
                }
            )

    matched_collision_rows = []
    for test_id, emotion in product(TEST_SETS, EMOTIONS):
        for left, right in combinations(VOICE_IDS, 2):
            score = float(
                verifier.similarity(
                    embeddings[(test_id, left, emotion)], embeddings[(test_id, right, emotion)]
                )
            )
            matched_collision_rows.append(
                {
                    "test_id": test_id,
                    "emotion_id": emotion,
                    "left_voice_id": left,
                    "right_voice_id": right,
                    "speaker_similarity": round(score, 6),
                    "status": classify_collision(score),
                }
            )

    all_collision_rows = []
    conditions = [(test_id, emotion) for test_id, emotion in product(TEST_SETS, EMOTIONS)]
    for left, right in combinations(VOICE_IDS, 2):
        for left_condition, right_condition in product(conditions, repeat=2):
            score = float(
                verifier.similarity(
                    embeddings[(left_condition[0], left, left_condition[1])],
                    embeddings[(right_condition[0], right, right_condition[1])],
                )
            )
            all_collision_rows.append(
                {
                    "left_voice_id": left,
                    "left_test_id": left_condition[0],
                    "left_emotion_id": left_condition[1],
                    "right_voice_id": right,
                    "right_test_id": right_condition[0],
                    "right_emotion_id": right_condition[1],
                    "speaker_similarity": round(score, 6),
                    "status": classify_collision(score),
                }
            )

    drift_rows = []
    for voice_id, emotion in product(VOICE_IDS, EMOTIONS):
        source = inputs[("long-ko", voice_id, emotion)]
        chunks = make_long_chunks(source, run_dir / "analysis-chunks" / voice_id / emotion)
        chunk_embeddings = [verifier.embedding(path) for path in chunks]
        for index, (chunk_path, chunk_embedding) in enumerate(
            zip(chunks, chunk_embeddings, strict=True), start=1
        ):
            approval_score = float(
                verifier.similarity(chunk_embedding, approval_embeddings[(voice_id, emotion)])
            )
            first_score = float(verifier.similarity(chunk_embedding, chunk_embeddings[0]))
            worst = min(approval_score, first_score)
            drift_rows.append(
                {
                    "voice_id": voice_id,
                    "emotion_id": emotion,
                    "segment": index,
                    "path": str(chunk_path),
                    "approval_similarity": round(approval_score, 6),
                    "first_segment_similarity": round(first_score, 6),
                    "status": classify_identity(worst),
                }
            )

    summaries = {
        "wav": {
            "total": len(wav_rows),
            "failed": sum(not row["passed"] for row in wav_rows),
            "warnings": sum(bool(row["warnings"]) for row in wav_rows),
        },
        "approval_identity": {"total": len(approval_rows), **status_counts(approval_rows)},
        "internal_emotion_identity": {
            "total": len(emotion_rows),
            **status_counts(emotion_rows),
        },
        "matched_collision": {
            "total": len(matched_collision_rows),
            **status_counts(matched_collision_rows),
        },
        "all_condition_collision": {
            "total": len(all_collision_rows),
            **status_counts(all_collision_rows),
        },
        "long_drift": {"total": len(drift_rows), **status_counts(drift_rows)},
    }
    passed = (
        summaries["wav"]["failed"] == 0
        and summaries["approval_identity"]["failed"] == 0
        and summaries["internal_emotion_identity"]["failed"] == 0
        and summaries["matched_collision"]["excluded"] == 0
        and summaries["all_condition_collision"]["excluded"] == 0
        and summaries["long_drift"]["failed"] == 0
    )
    manifest = {
        "schema_version": 1,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "passed": passed,
        "thresholds": {
            "identity_fail_below": IDENTITY_FAIL_BELOW,
            "identity_manual_review_below": IDENTITY_REVIEW_BELOW,
            "collision_warning_at_or_above": COLLISION_WARN_AT,
            "collision_exclude_at_or_above": COLLISION_EXCLUDE_AT,
        },
        "test_sets": {key: list(value) for key, value in TEST_SETS.items()},
        "generation": generation,
        "input": {
            "root": str(input_root.resolve()),
            "layout": "<test_id>/<voice_id>/<emotion_id>.wav",
            "approval_mapping": str(approval_map.resolve()),
            "approval_mapping_sha256": sha256_file(approval_map.resolve()),
        },
        "notes": [
            "mixed-ko-en은 영어 ASR 모델 없이 WAV·길이·무음·경계 및 화자 "
            "임베딩만 검증하며 영어 발음 정확도를 주장하지 않습니다.",
            "긴 문장 drift는 완성 WAV를 시간상 같은 길이의 4구간으로 나누고 "
            "각 구간을 승인 WAV와 첫 구간에 비교합니다.",
            "matched collision은 8화자의 동일 테스트·감정 28쌍×16조건=448쌍입니다.",
            "all-condition collision은 서로 다른 텍스트·감정 조합까지 포함한 "
            "화자 간 7,168쌍입니다.",
            "브라우저 WASM 결과도 지정 레이아웃의 WAV 128개를 준비한 뒤 "
            "--input-root로 동일 검증할 수 있습니다.",
        ],
        "summary": summaries,
        "wav_files": wav_rows,
        "approval_identity": approval_rows,
        "internal_emotion_identity": emotion_rows,
        "matched_collision": matched_collision_rows,
        "all_condition_collision": all_collision_rows,
        "long_drift": drift_rows,
    }
    manifest_path = run_dir / "manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    warning_rows = []
    for title, rows in (
        ("승인 WAV 대비", approval_rows),
        ("감정 내부", emotion_rows),
        ("동일 조건 충돌", matched_collision_rows),
        ("전체 조건 충돌", all_collision_rows),
        ("긴 문장 drift", drift_rows),
    ):
        for row in rows:
            if row["status"] not in ("passed",):
                warning_rows.append(f"- {title}: `{json.dumps(row, ensure_ascii=False)}`")
    lines = [
        "# DTTS custom recipe 새 텍스트 일반화 검증",
        "",
        f"- 필수 기준 통과: **{'예' if passed else '아니오'}**",
        f"- WAV: {summaries['wav']}",
        f"- 승인 WAV 대비: {summaries['approval_identity']}",
        f"- 새 출력 내부 감정: {summaries['internal_emotion_identity']}",
        f"- 동일 조건 화자 충돌: {summaries['matched_collision']}",
        f"- 전체 조건 화자 충돌: {summaries['all_condition_collision']}",
        f"- 긴 문장 drift: {summaries['long_drift']}",
        "",
        "## 실패 및 직접 청취 항목",
        "",
        *(warning_rows or ["- 없음"]),
    ]
    (run_dir / "comparison.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    write_listening_page(run_dir / "listen.html", inputs)
    return manifest_path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="최종 8명 custom recipe의 새 텍스트 일반화 품질을 검증합니다."
    )
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--approval-map", type=Path, default=DEFAULT_APPROVAL_MAP)
    parser.add_argument("--output-root", type=Path, default=DEFAULT_OUTPUT_ROOT)
    parser.add_argument(
        "--run-id",
        default=datetime.now(timezone.utc).strftime("generalization-%Y%m%d-%H%M%S"),
    )
    parser.add_argument(
        "--input-root",
        type=Path,
        help="기존 Python/브라우저 WAV 루트. 생략하면 exact Python revision으로 생성합니다.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        run_dir = prepare_run_directory(args.output_root, args.run_id)
        if args.input_root is None:
            input_root = run_dir / "python-wavs"
            generation = generate_python_inputs(args.config.resolve(), input_root)
        else:
            input_root = args.input_root.resolve()
            generation = {
                "mode": "external-input",
                "source_root": str(input_root),
                "browser_wasm_compatible_layout": True,
            }
        manifest_path = validate_inputs(
            input_root, args.approval_map.resolve(), run_dir, generation
        )
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (FileExistsError, GeneralizationError, OSError, RuntimeError, ValueError) as exc:
        print(f"일반화 검증 실패: {exc}", file=sys.stderr)
        return 2
    print(f"일반화 검증 완료: {manifest_path}")
    return 0 if manifest["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
