# ruff: noqa: E501

from __future__ import annotations

import argparse
import csv
import ctypes
import hashlib
import importlib.util
import json
import math
import os
import sys
import time
import wave
from datetime import datetime, timezone
from html import escape
from pathlib import Path
from typing import Any

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

DEFAULT_CONFIG = (
    PROJECT_ROOT / "services" / "ai" / "config" / "original-voices-new-character-poc-v1.json"
)
DEFAULT_OUTPUT_ROOT = PROJECT_ROOT / "storage" / "original-voices" / "new-character-poc"
STYLE_ROOT = PROJECT_ROOT / "apps" / "web" / "public" / "dtts-original-voices" / "v1" / "styles"
PILOT_SCRIPT = PROJECT_ROOT / "scripts" / "generate-original-voice-pilot-candidates.py"
PROMPTS_ROOT = (PROJECT_ROOT / "services" / "ai" / "prompts").resolve()
PUBLIC_VOICE_ROOT = (
    PROJECT_ROOT / "apps" / "web" / "public" / "dtts-original-voices"
).resolve()
PINNED_REVISION = "724fb5abbf5502583fb520898d45929e62f02c0b"
PRESETS = {f"F{index}" for index in range(1, 6)} | {f"M{index}" for index in range(1, 6)}
EXPECTED_CHARACTER_IDS = (
    "male-shortform",
    "male-cinematic",
    "female-shortform",
    "female-cinematic",
)
EXISTING_VOICES = (
    ("nari", "아리"),
    ("nseoa", "서아"),
    ("nyuna", "유나"),
    ("njia", "지아"),
    ("nminjun", "민준"),
    ("njihoon", "지훈"),
    ("ndoyoon", "도윤"),
    ("nharam", "하람"),
)


class PocConfigError(ValueError):
    pass


def load_pilot_module() -> Any:
    spec = importlib.util.spec_from_file_location("dtts_original_voice_pilot", PILOT_SCRIPT)
    if spec is None or spec.loader is None:
        raise RuntimeError("기존 Supertonic 후보 생성 모듈을 읽을 수 없습니다.")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _finite_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _validate_weights(weights: Any, location: str, allow_extrapolation: bool) -> None:
    if not isinstance(weights, dict) or not 2 <= len(weights) <= 4:
        raise PocConfigError(f"{location}은 2~4개 preset을 혼합해야 합니다.")
    if not set(weights).issubset(PRESETS):
        raise PocConfigError(f"{location}에 알 수 없는 preset이 있습니다.")
    lower, upper = (-0.35, 1.35) if allow_extrapolation else (0.05, 0.8)
    if not all(_finite_number(value) and lower <= value <= upper for value in weights.values()):
        raise PocConfigError(f"{location} 가중치는 {lower}~{upper} 범위여야 합니다.")
    if abs(sum(weights.values()) - 1.0) > 1e-6:
        raise PocConfigError(f"{location} 가중치 합은 1이어야 합니다.")


def load_config(path: Path) -> dict[str, Any]:
    try:
        config = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise PocConfigError(f"PoC 설정을 읽을 수 없습니다: {path}") from exc
    generator = config.get("generator")
    if not isinstance(generator, dict):
        raise PocConfigError("generator 설정이 필요합니다.")
    if generator.get("model") != "supertonic-3":
        raise PocConfigError("이 PoC는 설치된 Supertonic 3만 사용합니다.")
    if generator.get("model_revision") != PINNED_REVISION:
        raise PocConfigError("검증된 Supertonic 3 revision을 사용해야 합니다.")
    if generator.get("reference_audio_policy") != "no_external_or_personal_reference_audio":
        raise PocConfigError("외부 또는 개인 reference audio 사용 금지 정책이 필요합니다.")
    allow_extrapolation = generator.get("allow_style_extrapolation")
    if not isinstance(allow_extrapolation, bool):
        raise PocConfigError("allow_style_extrapolation은 boolean이어야 합니다.")
    comparison = config.get("comparison")
    if not isinstance(comparison, dict) or not str(comparison.get("neutral_script", "")).strip():
        raise PocConfigError("동일 중립 비교 문장이 필요합니다.")
    exclude = comparison.get("exclude_at_or_above")
    manual = comparison.get("manual_review_at_or_above")
    if not (_finite_number(exclude) and _finite_number(manual) and 0 < manual < exclude <= 1):
        raise PocConfigError("유사도 임계값이 올바르지 않습니다.")
    characters = config.get("characters")
    ids = tuple(item.get("id") for item in characters) if isinstance(characters, list) else ()
    if ids != EXPECTED_CHARACTER_IDS:
        raise PocConfigError("남성 2명과 여성 2명의 PoC 구성이 순서대로 필요합니다.")
    seen_candidates: set[str] = set()
    for character in characters:
        segments = character.get("style_segments")
        candidates = character.get("candidates")
        if not isinstance(segments, list) or not 2 <= len(segments) <= 4 or not all(segments):
            raise PocConfigError(f"{character['id']}의 스타일 대사는 2~4개 구간이어야 합니다.")
        if not isinstance(candidates, list) or not 4 <= len(candidates) <= 6:
            raise PocConfigError(f"{character['id']} 후보는 4~6개여야 합니다.")
        for candidate in candidates:
            candidate_id = f"{character['id']}/{candidate.get('id', '')}"
            if candidate_id in seen_candidates:
                raise PocConfigError(f"후보 ID가 중복됩니다: {candidate_id}")
            seen_candidates.add(candidate_id)
            _validate_weights(candidate.get("ttl_weights"), f"{candidate_id}/ttl", allow_extrapolation)
            _validate_weights(candidate.get("dp_weights"), f"{candidate_id}/dp", allow_extrapolation)
            rhythm = candidate.get("rhythm")
            processing = candidate.get("processing")
            if not isinstance(rhythm, dict) or not isinstance(processing, dict):
                raise PocConfigError(f"{candidate_id}의 리듬·음색 설정이 필요합니다.")
            if len(rhythm.get("speeds", [])) != len(segments):
                raise PocConfigError(f"{candidate_id}의 구간별 속도 수가 맞지 않습니다.")
            if len(rhythm.get("energy_db", [])) != len(segments):
                raise PocConfigError(f"{candidate_id}의 구간별 에너지 수가 맞지 않습니다.")
            if len(rhythm.get("pauses", [])) != len(segments) - 1:
                raise PocConfigError(f"{candidate_id}의 구간별 쉼 수가 맞지 않습니다.")
            if not all(0.85 <= value <= 1.25 for value in rhythm["speeds"]):
                raise PocConfigError(f"{candidate_id}의 속도가 안전 범위를 벗어났습니다.")
            if not all(0.05 <= value <= 0.25 for value in rhythm["pauses"]):
                raise PocConfigError(f"{candidate_id}의 쉼이 안전 범위를 벗어났습니다.")
            if not 0.9 <= processing.get("formant_ratio", 0) <= 1.1:
                raise PocConfigError(f"{candidate_id}의 포먼트가 안전 범위를 벗어났습니다.")
            if not 0 <= processing.get("breathiness", -1) <= 0.02:
                raise PocConfigError(f"{candidate_id}의 호흡감이 안전 범위를 벗어났습니다.")
            if not 0 <= processing.get("clarity", -1) <= 1:
                raise PocConfigError(f"{candidate_id}의 명료도가 안전 범위를 벗어났습니다.")
            if not 1 <= processing.get("drive", 0) <= 1.15:
                raise PocConfigError(f"{candidate_id}의 에너지가 안전 범위를 벗어났습니다.")
            for key in ("resonance_db", "low_db", "presence_db", "high_db"):
                if not -3 <= processing.get(key, 99) <= 3:
                    raise PocConfigError(f"{candidate_id}/{key}가 안전 범위를 벗어났습니다.")
    return config


def classify_similarity(score: float, comparison: dict[str, Any]) -> str:
    if score >= comparison["exclude_at_or_above"]:
        return "exclude"
    if score >= comparison["manual_review_at_or_above"]:
        return "manual_review"
    return "distinct"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _directory_size(path: Path) -> int:
    if not path.exists():
        return 0
    return sum(item.stat().st_size for item in path.rglob("*") if item.is_file())


def _process_memory_bytes() -> tuple[int, int]:
    if os.name != "nt":
        return 0, 0

    class ProcessMemoryCounters(ctypes.Structure):
        _fields_ = [
            ("cb", ctypes.c_ulong),
            ("PageFaultCount", ctypes.c_ulong),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
        ]

    counters = ProcessMemoryCounters()
    counters.cb = ctypes.sizeof(counters)
    get_current_process = ctypes.windll.kernel32.GetCurrentProcess
    get_current_process.restype = ctypes.c_void_p
    get_memory_info = ctypes.windll.psapi.GetProcessMemoryInfo
    get_memory_info.argtypes = (
        ctypes.c_void_p,
        ctypes.POINTER(ProcessMemoryCounters),
        ctypes.c_ulong,
    )
    get_memory_info.restype = ctypes.c_int
    handle = get_current_process()
    if not get_memory_info(handle, ctypes.byref(counters), counters.cb):
        return 0, 0
    return int(counters.WorkingSetSize), int(counters.PeakWorkingSetSize)


def _write_wav(path: Path, waveform: np.ndarray, sample_rate: int) -> None:
    import soundfile as sf

    path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(path), np.asarray(waveform, dtype=np.float32), sample_rate, subtype="PCM_16")


def _wav_metrics(path: Path) -> dict[str, Any]:
    import soundfile as sf

    waveform, sample_rate = sf.read(str(path), dtype="float32", always_2d=False)
    mono = np.asarray(waveform, dtype=np.float64).reshape(-1)
    peak = float(np.max(np.abs(mono))) if len(mono) else 0.0
    rms = float(np.sqrt(np.mean(mono * mono))) if len(mono) else 0.0
    with wave.open(str(path), "rb") as source:
        duration = source.getnframes() / source.getframerate()
        channels = source.getnchannels()
        width = source.getsampwidth()
    return {
        "bytes": path.stat().st_size,
        "duration_seconds": round(duration, 6),
        "sample_rate_hz": int(sample_rate),
        "channels": channels,
        "sample_width_bytes": width,
        "peak": round(peak, 8),
        "rms": round(rms, 8),
        "quality_passed": channels == 1 and width == 2 and 0.01 <= peak < 1 and rms >= 0.003,
        "sha256": _sha256(path),
    }


def _style_from_export(path: Path, style_factory: Any) -> tuple[Any, dict[str, float]]:
    payload = json.loads(path.read_text(encoding="utf-8-sig"))
    ttl = np.asarray(payload["style_ttl"]["data"], dtype=np.float32)
    dp = np.asarray(payload["style_dp"]["data"], dtype=np.float32)
    processing = payload.get("recipe", {}).get("processing", {})
    return style_factory(ttl, dp), {
        "formant_ratio": float(processing.get("formant_ratio", 1.0)),
        "resonance_db": float(processing.get("resonance_db", 0.0)),
        "low_db": float(processing.get("low_db", 0.0)),
        "presence_db": float(processing.get("presence_db", 0.0)),
        "high_db": float(processing.get("high_db", 0.0)),
    }


def _extended_processing(
    waveform: np.ndarray,
    sample_rate: int,
    settings: dict[str, float],
    pilot: Any,
    rng: np.random.Generator,
) -> np.ndarray:
    base_settings = {
        key: settings[key]
        for key in ("formant_ratio", "resonance_db", "low_db", "presence_db", "high_db")
    }
    processed = pilot.apply_character_processing(waveform, sample_rate, base_settings).astype(np.float64)
    clarity = float(settings.get("clarity", 0.0))
    if clarity:
        smoothed = np.convolve(processed, np.ones(9) / 9, mode="same")
        processed += (processed - smoothed) * (0.12 * clarity)
    breathiness = float(settings.get("breathiness", 0.0))
    if breathiness:
        noise = rng.standard_normal(len(processed))
        noise = np.concatenate(([0.0], np.diff(noise)))
        window = max(16, round(sample_rate * 0.012))
        envelope = np.convolve(np.abs(processed), np.ones(window) / window, mode="same")
        processed += noise * envelope * breathiness
    drive = float(settings.get("drive", 1.0))
    if drive > 1:
        processed = np.tanh(processed * drive) / math.tanh(drive)
    fade_samples = min(len(processed), round(sample_rate * settings.get("terminal_fade_seconds", 0.06)))
    if fade_samples > 1:
        processed[-fade_samples:] *= np.linspace(1.0, 0.0, fade_samples)
    peak = float(np.max(np.abs(processed))) if len(processed) else 0.0
    if peak < 1e-8:
        raise ValueError("후처리 결과가 무음입니다.")
    return np.asarray(processed * (0.82 / peak), dtype=np.float32)


def _synthesize(
    tts: Any,
    style: Any,
    text: str,
    speed: float,
    steps: int,
    language: str,
    seed: int,
) -> np.ndarray:
    np.random.seed(seed)
    waveform, _ = tts.synthesize(
        text,
        voice_style=style,
        total_steps=steps,
        speed=speed,
        silence_duration=0.0,
        lang=language,
    )
    return np.asarray(waveform, dtype=np.float32).reshape(-1)


def _candidate_audio(
    tts: Any,
    style: Any,
    character: dict[str, Any],
    candidate: dict[str, Any],
    config: dict[str, Any],
    pilot: Any,
    namespace: str,
) -> tuple[np.ndarray, np.ndarray]:
    generator = config["generator"]
    seed = int(generator["seed"])
    neutral_seed = pilot.stable_numpy_seed(seed, namespace, "neutral")
    neutral_raw = _synthesize(
        tts,
        style,
        config["comparison"]["neutral_script"],
        1.0,
        generator["steps"],
        generator["language"],
        neutral_seed,
    )
    neutral = _extended_processing(
        neutral_raw,
        tts.sample_rate,
        candidate["processing"],
        pilot,
        np.random.default_rng(neutral_seed),
    )
    chunks: list[np.ndarray] = []
    rhythm = candidate["rhythm"]
    for index, segment in enumerate(character["style_segments"]):
        segment_seed = pilot.stable_numpy_seed(seed, namespace, f"style:{index}")
        raw = _synthesize(
            tts,
            style,
            segment,
            rhythm["speeds"][index],
            generator["steps"],
            generator["language"],
            segment_seed,
        )
        processed = _extended_processing(
            raw,
            tts.sample_rate,
            candidate["processing"],
            pilot,
            np.random.default_rng(segment_seed),
        )
        processed *= 10 ** (rhythm["energy_db"][index] / 20)
        chunks.append(processed)
        if index < len(character["style_segments"]) - 1:
            chunks.append(np.zeros(round(tts.sample_rate * rhythm["pauses"][index]), dtype=np.float32))
    character_audio = np.concatenate(chunks)
    character_audio *= 0.82 / (np.max(np.abs(character_audio)) or 1.0)
    return neutral, character_audio


def _html_page(manifest: dict[str, Any]) -> str:
    baseline_cards = "".join(
        f"<article class='baseline'><h3>{escape(item['display_name'])}</h3>"
        f"<audio controls preload='none' src='{escape(item['audio'])}'></audio></article>"
        for item in manifest["existing_voices"]
    )
    character_sections: list[str] = []
    for character in manifest["characters"]:
        cards: list[str] = []
        for candidate in character["candidates"]:
            status_label = {
                "exclude": "0.90 이상 · 제외 권고",
                "manual_review": "0.86–0.90 · 직접 청취",
                "distinct": "0.86 미만 · 수치상 구분 양호",
            }[candidate["review_status"]]
            score_rows = "".join(
                f"<span>{escape(score['display_name'])} {score['score']:.3f}</span>"
                for score in candidate["existing_voice_scores"]
            )
            closest_new = candidate.get("closest_new_candidate")
            closest_new_text = (
                f"<p class='closest'>가장 가까운 신규 후보: "
                f"{escape(closest_new['display_name'])} {closest_new['score']:.3f}</p>"
                if isinstance(closest_new, dict)
                else ""
            )
            cards.append(
                f"<article class='candidate {candidate['review_status']}'>"
                f"<div class='card-head'><h3>{escape(candidate['candidate_name'])}</h3>"
                f"<strong>{escape(status_label)}</strong></div>"
                f"<p class='closest'>가장 가까운 기존 음성: {escape(candidate['closest_existing']['display_name'])} "
                f"{candidate['closest_existing']['score']:.3f}</p>"
                f"{closest_new_text}"
                f"<label>동일 중립 문장</label><p>{escape(manifest['neutral_script'])}</p>"
                f"<audio controls preload='none' src='{escape(candidate['neutral_audio'])}'></audio>"
                f"<label>캐릭터 대사</label><p>{escape(character['style_script'])}</p>"
                f"<audio controls preload='none' src='{escape(candidate['character_audio'])}'></audio>"
                f"<details><summary>기존 8명 전체 유사도</summary><div class='scores'>{score_rows}</div></details>"
                f"</article>"
            )
        character_sections.append(
            f"<section><div class='section-title'><div><h2>{escape(character['display_name'])}</h2>"
            f"<p>{escape(character['description'])}</p></div><span>{len(cards)}개 후보</span></div>"
            f"<div class='grid'>{''.join(cards)}</div></section>"
        )
    return f"""<!doctype html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>DTTS 신규 Original Voice PoC</title><style>
:root{{--bg:#f3f6fb;--card:#fff;--line:#dce4f0;--text:#172033;--muted:#667085;--blue:#356ae6}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--text);font-family:system-ui,-apple-system,"Noto Sans KR",sans-serif}}
main{{max-width:1280px;margin:auto;padding:32px 20px 80px}}header,section{{margin-bottom:34px}}h1{{margin:0 0 10px;font-size:30px}}h2,h3,p{{margin-top:0}}
.notice{{background:#eef4ff;border:1px solid #c9dafd;border-radius:16px;padding:16px 18px;line-height:1.65}}.notice strong{{color:#214ea8}}
.baselines,.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(270px,1fr));gap:14px}}.baseline,.candidate{{background:var(--card);border:1px solid var(--line);border-radius:16px;padding:16px;box-shadow:0 4px 14px #1f3b6d0c}}
.baseline h3{{font-size:15px;margin-bottom:10px}}audio{{width:100%;height:38px}}.section-title{{display:flex;align-items:end;justify-content:space-between;gap:12px;margin-bottom:14px}}.section-title p{{color:var(--muted);margin-bottom:0}}
.section-title span{{white-space:nowrap;color:var(--muted);font-size:13px}}.card-head{{display:flex;justify-content:space-between;gap:10px;align-items:start}}.card-head h3{{font-size:17px}}.card-head strong{{font-size:11px;border-radius:999px;padding:5px 8px;background:#edf3ff;color:#2857bd;white-space:nowrap}}
.candidate.exclude{{border-color:#f1b9b9}}.candidate.exclude .card-head strong{{background:#fff0f0;color:#a42c2c}}.candidate.manual_review{{border-color:#f0d18b}}.candidate.manual_review .card-head strong{{background:#fff8e6;color:#8a5a00}}
.candidate label{{display:block;margin-top:14px;font-size:12px;font-weight:700;color:#526078}}.candidate p{{font-size:14px;line-height:1.55;margin:5px 0 9px}}.candidate .closest{{color:#475467;font-size:13px}}
details{{margin-top:12px}}summary{{cursor:pointer;color:#475467;font-size:13px}}.scores{{display:grid;grid-template-columns:repeat(2,1fr);gap:5px;margin-top:9px;font-size:12px;color:#667085}}
@media(max-width:600px){{main{{padding:22px 12px 56px}}h1{{font-size:24px}}.section-title{{align-items:start;flex-direction:column}}.card-head{{flex-direction:column}}}}
</style></head><body><main><header><h1>DTTS 신규 Original Voice PoC</h1>
<div class="notice"><strong>제품과 Voice Registry에 연결되지 않은 실험 후보입니다.</strong><br>
외부 화자·개인 음성·YouTube 음성을 reference, embedding 원본, 학습 또는 cloning 입력으로 사용하지 않았습니다. 유사도는 품질 점수가 아니라 청취 우선순위 보조값입니다.</div></header>
<section><h2>기존 Original Voice 8명 · 동일 중립 문장</h2><p>{escape(manifest['neutral_script'])}</p><div class="baselines">{baseline_cards}</div></section>
{''.join(character_sections)}</main><script>
document.querySelectorAll('audio').forEach(player=>player.addEventListener('play',()=>document.querySelectorAll('audio').forEach(other=>{{if(other!==player)other.pause()}})))
</script></body></html>"""


def generate(config_path: Path, output_root: Path, run_id: str) -> Path:
    started = time.perf_counter()
    config_path = config_path.resolve()
    config = load_config(config_path)
    output_root = output_root.resolve()
    run_dir = (output_root / run_id).resolve()
    if run_dir.parent != output_root:
        raise ValueError("run-id가 PoC 출력 경로를 벗어났습니다.")
    if run_dir == PROMPTS_ROOT or PROMPTS_ROOT in run_dir.parents:
        raise ValueError("PoC 후보를 제품 prompt 경로에 생성할 수 없습니다.")
    if run_dir == PUBLIC_VOICE_ROOT or PUBLIC_VOICE_ROOT in run_dir.parents:
        raise ValueError("PoC 후보를 제품 public voice 경로에 생성할 수 없습니다.")
    if run_dir.exists() and any(run_dir.iterdir()):
        raise FileExistsError(f"기존 PoC run을 덮어쓸 수 없습니다: {run_dir}")
    run_dir.mkdir(parents=True, exist_ok=True)

    pilot = load_pilot_module()
    from supertonic import TTS, Style
    from supertonic import __version__ as sdk_version
    from supertonic.config import get_model_revision

    from services.ai.app.tts.speaker_identity import SpeakerIdentityVerifier

    generator = config["generator"]
    if get_model_revision(generator["model"]) != generator["model_revision"]:
        raise RuntimeError("Supertonic 모델 revision이 PoC 설정과 다릅니다.")
    rss_before, max_rss = _process_memory_bytes()
    tts = TTS(model=generator["model"])
    presets = {preset: tts.get_voice_style(preset) for preset in sorted(PRESETS)}
    _, peak_rss = _process_memory_bytes()
    max_rss = max(max_rss, peak_rss)

    baseline_records: list[dict[str, Any]] = []
    neutral_paths: dict[str, Path] = {}
    for voice_id, display_name in EXISTING_VOICES:
        style, processing = _style_from_export(STYLE_ROOT / voice_id / "normal.json", Style)
        seed = pilot.stable_numpy_seed(generator["seed"], "existing", voice_id)
        raw = _synthesize(
            tts,
            style,
            config["comparison"]["neutral_script"],
            1.0,
            generator["steps"],
            generator["language"],
            seed,
        )
        waveform = pilot.apply_character_processing(raw, tts.sample_rate, processing)
        path = run_dir / "audio" / "existing" / f"{voice_id}-neutral.wav"
        _write_wav(path, waveform, tts.sample_rate)
        neutral_paths[f"existing:{voice_id}"] = path
        baseline_records.append(
            {
                "voice_id": voice_id,
                "display_name": display_name,
                "audio": path.relative_to(run_dir).as_posix(),
                "wav": _wav_metrics(path),
            }
        )

    candidate_records: list[dict[str, Any]] = []
    character_records: list[dict[str, Any]] = []
    for character in config["characters"]:
        character_candidates: list[dict[str, Any]] = []
        for candidate in character["candidates"]:
            key = f"{character['id']}:{candidate['id']}"
            style = pilot.blend_style(
                presets, candidate["ttl_weights"], candidate["dp_weights"], Style
            )
            neutral, character_audio = _candidate_audio(
                tts, style, character, candidate, config, pilot, key
            )
            neutral_path = run_dir / "audio" / character["id"] / f"{candidate['id']}-neutral.wav"
            character_path = run_dir / "audio" / character["id"] / f"{candidate['id']}-character.wav"
            _write_wav(neutral_path, neutral, tts.sample_rate)
            _write_wav(character_path, character_audio, tts.sample_rate)
            neutral_paths[f"candidate:{key}"] = neutral_path
            record = {
                "character_id": character["id"],
                "candidate_id": candidate["id"],
                "candidate_name": candidate["id"].replace("-", " ").title(),
                "neutral_audio": neutral_path.relative_to(run_dir).as_posix(),
                "character_audio": character_path.relative_to(run_dir).as_posix(),
                "neutral_wav": _wav_metrics(neutral_path),
                "character_wav": _wav_metrics(character_path),
                "ttl_weights": candidate["ttl_weights"],
                "dp_weights": candidate["dp_weights"],
                "rhythm": candidate["rhythm"],
                "processing": candidate["processing"],
            }
            candidate_records.append(record)
            character_candidates.append(record)
        character_records.append(
            {
                "character_id": character["id"],
                "display_name": character["display_name"],
                "description": character["description"],
                "style_script": " ".join(character["style_segments"]),
                "candidates": character_candidates,
            }
        )
        _, peak_rss = _process_memory_bytes()
        max_rss = max(max_rss, peak_rss)

    verifier_started = time.perf_counter()
    verifier = SpeakerIdentityVerifier(PROJECT_ROOT / "vendor" / "GPT-SoVITS", device="cpu")
    embeddings = {key: verifier.embedding(path) for key, path in neutral_paths.items()}
    verifier_seconds = time.perf_counter() - verifier_started
    _, peak_rss = _process_memory_bytes()
    max_rss = max(max_rss, peak_rss)

    comparison_rows: list[dict[str, Any]] = []
    for record in candidate_records:
        candidate_key = f"candidate:{record['character_id']}:{record['candidate_id']}"
        scores = []
        for voice_id, display_name in EXISTING_VOICES:
            score = float(verifier.similarity(embeddings[candidate_key], embeddings[f"existing:{voice_id}"]))
            scores.append({"voice_id": voice_id, "display_name": display_name, "score": round(score, 6)})
            comparison_rows.append(
                {
                    "character_id": record["character_id"],
                    "candidate_id": record["candidate_id"],
                    "existing_voice_id": voice_id,
                    "existing_display_name": display_name,
                    "speaker_similarity": round(score, 6),
                }
            )
        scores.sort(key=lambda item: item["score"], reverse=True)
        record["existing_voice_scores"] = scores
        record["closest_existing"] = scores[0]
        record["review_status"] = classify_similarity(scores[0]["score"], config["comparison"])

    pairwise_rows: list[dict[str, Any]] = []
    for left_index, left in enumerate(candidate_records):
        left_key = f"candidate:{left['character_id']}:{left['candidate_id']}"
        for right in candidate_records[left_index + 1 :]:
            right_key = f"candidate:{right['character_id']}:{right['candidate_id']}"
            score = float(verifier.similarity(embeddings[left_key], embeddings[right_key]))
            pairwise_rows.append(
                {
                    "left": left_key.removeprefix("candidate:"),
                    "right": right_key.removeprefix("candidate:"),
                    "speaker_similarity": round(score, 6),
                    "review_status": classify_similarity(score, config["comparison"]),
                }
            )

    with (run_dir / "candidate-vs-existing.csv").open("w", encoding="utf-8-sig", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=tuple(comparison_rows[0]))
        writer.writeheader()
        writer.writerows(comparison_rows)
    with (run_dir / "candidate-pairwise.csv").open("w", encoding="utf-8-sig", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=tuple(pairwise_rows[0]))
        writer.writeheader()
        writer.writerows(pairwise_rows)

    recommendations: dict[str, str | None] = {}
    for character in character_records:
        eligible = [
            item
            for item in character["candidates"]
            if item["neutral_wav"]["quality_passed"]
            and item["character_wav"]["quality_passed"]
            and item["review_status"] != "exclude"
        ]
        selected = min(eligible, key=lambda item: item["closest_existing"]["score"], default=None)
        recommendations[character["character_id"]] = selected["candidate_id"] if selected else None

    elapsed = time.perf_counter() - started
    cache_root = Path.home() / ".cache" / "supertonic3"
    manifest = {
        "schema_version": 1,
        "run_id": run_id,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "registry_connected": False,
        "normal_only": True,
        "input_policy": {
            "youtube_audio_used": False,
            "external_reference_audio_used": False,
            "personal_voice_used": False,
            "voice_cloning_used": False,
            "youtube_style_traits_used": True,
        },
        "model": {
            "name": generator["model"],
            "repo": generator["model_repo"],
            "revision": generator["model_revision"],
            "sdk_version": sdk_version,
            "existing_cache_bytes": _directory_size(cache_root),
            "new_model_bytes_downloaded": 0,
        },
        "style_space": {
            "ttl_shape": list(np.asarray(next(iter(presets.values())).ttl).shape),
            "dp_shape": list(np.asarray(next(iter(presets.values())).dp).shape),
            "preset_selection_only": False,
            "ttl_dp_independent_mixing": True,
            "style_extrapolation": generator["allow_style_extrapolation"],
            "post_processing_axes": [
                "formant_envelope",
                "resonance",
                "spectral_balance",
                "breathiness",
                "clarity",
                "energy_drive",
                "segment_rhythm",
                "terminal_fade",
            ],
        },
        "similarity": {
            "model": "ERes2NetV2",
            "device": "cpu",
            "thresholds": config["comparison"],
            "candidate_vs_existing_comparisons": len(comparison_rows),
            "candidate_pairwise_comparisons": len(pairwise_rows),
            "embedding_seconds": round(verifier_seconds, 3),
            "pairwise": pairwise_rows,
        },
        "resources": {
            "generation_and_analysis_seconds": round(elapsed, 3),
            "process_rss_before_bytes": rss_before,
            "observed_process_rss_max_bytes": max_rss,
            "additional_runtime_model_required": False,
        },
        "config": {"path": str(config_path), "sha256": _sha256(config_path)},
        "neutral_script": config["comparison"]["neutral_script"],
        "existing_voices": baseline_records,
        "characters": character_records,
        "provisional_recommendations": recommendations,
        "recommendation_policy": "기술 품질 통과 및 기존 8명 최대 유사도 0.90 미만 중 최저값. 최종 선택은 직접 청취가 우선입니다.",
    }
    manifest_path = run_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    listen_path = run_dir / "listen.html"
    listen_path.write_text(_html_page(manifest), encoding="utf-8")
    return manifest_path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="신규 DTTS Original Voice 4종 normal PoC 후보를 생성합니다.")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--output-root", type=Path, default=DEFAULT_OUTPUT_ROOT)
    parser.add_argument("--run-id", default=datetime.now().strftime("new-4voices-v1-%Y%m%d-%H%M%S"))
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        manifest = generate(args.config, args.output_root, args.run_id)
    except (FileExistsError, OSError, PocConfigError, RuntimeError, ValueError) as exc:
        print(f"신규 Original Voice PoC 생성 실패: {exc}", file=sys.stderr)
        return 1
    print(f"신규 Original Voice PoC 생성 완료: {manifest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
