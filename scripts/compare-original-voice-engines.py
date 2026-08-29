from __future__ import annotations

import argparse
import ctypes
import hashlib
import html
import importlib.util
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import wave
from array import array
from datetime import datetime, timezone
from pathlib import Path
from types import ModuleType
from typing import Any

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = PROJECT_ROOT / "services" / "ai" / "config" / "original-voices-emotions-v1.json"
DEFAULT_OUTPUT_ROOT = PROJECT_ROOT / "storage" / "original-voices" / "engine-comparisons"
API_URL = "http://127.0.0.1:8001/api/tts"
STATUS_URL = "http://127.0.0.1:8001/api/tts/status"
VOICE_IDS = ("nari", "nseoa", "nyuna", "njia", "nminjun", "njihoon", "ndoyoon", "nharam")
EMOTIONS = ("normal", "happy", "sad", "angry")
TEST_SEGMENTS = (
    "안녕하세요. 오늘도 편안한 목소리로 새로운 이야기를 들려드리겠습니다.",
    "끝까지 함께해 주셔서 고맙습니다. 남은 시간도 따뜻하고 평온하게 보내세요.",
)
SINGLE_THREAD_CASES = (
    ("nyuna", "happy", "여고음"),
    ("njia", "sad", "여저음"),
    ("ndoyoon", "angry", "남고음"),
    ("njihoon", "normal", "남저음"),
)
RUN_ID_PATTERN = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$")


class ComparisonError(RuntimeError):
    pass


def load_script(path: Path, name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ComparisonError(f"스크립트를 불러올 수 없습니다: {path}")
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


class FileTime(ctypes.Structure):
    _fields_ = [("low", ctypes.c_ulong), ("high", ctypes.c_ulong)]


def _filetime_seconds(value: FileTime) -> float:
    return ((value.high << 32) | value.low) / 10_000_000


def process_snapshot(pids: list[int]) -> dict[str, float | int]:
    if os.name != "nt":
        return {"rss_bytes": 0, "cpu_seconds": 0.0, "readable_processes": 0}
    kernel32 = ctypes.windll.kernel32
    psapi = ctypes.windll.psapi
    rss = 0
    cpu = 0.0
    readable = 0
    for pid in set(pids):
        handle = kernel32.OpenProcess(0x1010, False, pid)
        if not handle:
            continue
        try:
            counters = ProcessMemoryCounters()
            counters.cb = ctypes.sizeof(counters)
            if psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
                rss += int(counters.WorkingSetSize)
                readable += 1
            created, exited, kernel, user = FileTime(), FileTime(), FileTime(), FileTime()
            if kernel32.GetProcessTimes(
                handle,
                ctypes.byref(created),
                ctypes.byref(exited),
                ctypes.byref(kernel),
                ctypes.byref(user),
            ):
                cpu += _filetime_seconds(kernel) + _filetime_seconds(user)
        finally:
            kernel32.CloseHandle(handle)
    return {"rss_bytes": rss, "cpu_seconds": round(cpu, 6), "readable_processes": readable}


def gpu_snapshot() -> dict[str, Any] | None:
    try:
        completed = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=index,name,memory.used,utilization.gpu",
                "--format=csv,noheader,nounits",
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError):
        return None
    devices = []
    for line in completed.stdout.splitlines():
        pieces = [piece.strip() for piece in line.split(",")]
        if len(pieces) != 4:
            continue
        try:
            devices.append(
                {
                    "index": int(pieces[0]),
                    "name": pieces[1],
                    "memory_used_mib": int(pieces[2]),
                    "utilization_percent": int(pieces[3]),
                }
            )
        except ValueError:
            continue
    if not devices:
        return None
    return {
        "devices": devices,
        "total_memory_used_mib": sum(item["memory_used_mib"] for item in devices),
        "maximum_utilization_percent": max(item["utilization_percent"] for item in devices),
    }


class ResourceMonitor:
    def __init__(self, pids: list[int], interval: float = 0.2) -> None:
        self.pids = pids
        self.interval = interval
        self.before = process_snapshot(pids)
        self.after = self.before
        self.peak_rss = int(self.before["rss_bytes"])
        self.gpu_before = gpu_snapshot()
        self.gpu_peak_memory = self.gpu_before["total_memory_used_mib"] if self.gpu_before else None
        self.gpu_peak_utilization = (
            self.gpu_before["maximum_utilization_percent"] if self.gpu_before else None
        )
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._sample, daemon=True)

    def _sample(self) -> None:
        while not self._stop.wait(self.interval):
            snap = process_snapshot(self.pids)
            self.peak_rss = max(self.peak_rss, int(snap["rss_bytes"]))
            gpu = gpu_snapshot()
            if gpu:
                memory = gpu["total_memory_used_mib"]
                utilization = gpu["maximum_utilization_percent"]
                self.gpu_peak_memory = max(self.gpu_peak_memory or memory, memory)
                self.gpu_peak_utilization = max(
                    self.gpu_peak_utilization or utilization, utilization
                )

    def __enter__(self) -> ResourceMonitor:
        self.started = time.perf_counter()
        self._thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self.wall_seconds = time.perf_counter() - self.started
        self._stop.set()
        self._thread.join(timeout=3)
        self.after = process_snapshot(self.pids)
        self.peak_rss = max(self.peak_rss, int(self.after["rss_bytes"]))
        self.gpu_after = gpu_snapshot()
        if self.gpu_after:
            self.gpu_peak_memory = max(
                self.gpu_peak_memory or 0, self.gpu_after["total_memory_used_mib"]
            )
            self.gpu_peak_utilization = max(
                self.gpu_peak_utilization or 0,
                self.gpu_after["maximum_utilization_percent"],
            )

    def result(self) -> dict[str, Any]:
        before_rss = int(self.before["rss_bytes"])
        after_rss = int(self.after["rss_bytes"])
        return {
            "wall_seconds": round(self.wall_seconds, 6),
            "process_cpu_seconds": round(
                float(self.after["cpu_seconds"]) - float(self.before["cpu_seconds"]), 6
            ),
            "rss_before_bytes": before_rss,
            "rss_after_bytes": after_rss,
            "rss_peak_bytes": self.peak_rss,
            "rss_peak_increase_bytes": max(0, self.peak_rss - before_rss),
            "processes_requested": self.pids,
            "processes_readable": int(self.after["readable_processes"]),
            "gpu_system_wide": {
                "before": self.gpu_before,
                "after": self.gpu_after,
                "peak_memory_used_mib": self.gpu_peak_memory,
                "peak_utilization_percent": self.gpu_peak_utilization,
                "process_attribution": False,
            },
        }


def port_pid(port: int) -> int | None:
    command = (
        f"$c=Get-NetTCPConnection -State Listen -LocalPort {port} "
        "-ErrorAction SilentlyContinue | Select-Object -First 1; if($c){$c.OwningProcess}"
    )
    try:
        output = subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command", command],
            check=True,
            capture_output=True,
            text=True,
            timeout=10,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout.strip()
        return int(output) if output else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def inspect_wav(path: Path) -> dict[str, Any]:
    raw = path.read_bytes()
    issues: list[str] = []
    if len(raw) < 12 or raw[:4] != b"RIFF" or raw[8:12] != b"WAVE":
        raise ComparisonError(f"RIFF/WAVE 파일이 아닙니다: {path}")
    try:
        with wave.open(str(path), "rb") as source:
            channels = source.getnchannels()
            width = source.getsampwidth()
            rate = source.getframerate()
            frames_count = source.getnframes()
            compression = source.getcomptype()
            frames = source.readframes(frames_count)
    except wave.Error as exc:
        raise ComparisonError(f"WAV를 읽을 수 없습니다: {path}") from exc
    if compression != "NONE":
        issues.append("비압축 PCM이 아님")
    if width != 2:
        issues.append("16-bit PCM이 아님")
    if channels not in (1, 2):
        issues.append("모노/스테레오가 아님")
    if not 16_000 <= rate <= 48_000:
        issues.append("샘플레이트 범위 이탈")
    duration = frames_count / rate if rate else 0
    if not 0.5 <= duration <= 60:
        issues.append("길이 범위 이탈")
    samples = array("h")
    if width == 2:
        samples.frombytes(frames)
    mono = [abs(value) for value in samples]
    peak = max(mono, default=0) / 32768
    rms = (
        math.sqrt(sum(value * value for value in samples) / len(samples)) / 32768 if samples else 0
    )
    if peak < 0.01:
        issues.append("피크가 너무 낮음")
    if rms < 0.003:
        issues.append("RMS가 너무 낮음")
    threshold = 64
    active = [index for index, value in enumerate(mono) if value >= threshold]
    samples_per_second = rate * channels
    leading = active[0] / samples_per_second if active and samples_per_second else duration
    trailing = (
        (len(mono) - active[-1] - 1) / samples_per_second
        if active and samples_per_second
        else duration
    )
    if leading > 0.75:
        issues.append("앞 무음이 0.75초 초과")
    if trailing > 0.75:
        issues.append("뒤 무음이 0.75초 초과")
    return {
        "riff_wave": True,
        "pcm": compression == "NONE",
        "channels": channels,
        "sample_width_bytes": width,
        "sample_rate_hz": rate,
        "frame_count": frames_count,
        "duration_seconds": round(duration, 6),
        "peak": round(peak, 8),
        "rms": round(rms, 8),
        "leading_silence_seconds": round(leading, 6),
        "trailing_silence_seconds": round(trailing, 6),
        "issues": issues,
        "passed": not issues,
    }


def prepare_run_directory(output_root: Path, run_id: str) -> Path:
    if not RUN_ID_PATTERN.fullmatch(run_id):
        raise ComparisonError("run-id는 안전한 파일명이어야 합니다.")
    root = output_root.resolve()
    run_dir = (root / run_id).resolve()
    if run_dir.parent != root:
        raise ComparisonError("run-id가 출력 루트를 벗어났습니다.")
    if run_dir.exists() and any(run_dir.iterdir()):
        raise FileExistsError(f"기존 비교 run을 덮어쓸 수 없습니다: {run_dir}")
    run_dir.mkdir(parents=True, exist_ok=True)
    return run_dir


def request_json(url: str, timeout: float = 10) -> dict[str, Any]:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            value = json.loads(response.read().decode("utf-8"))
    except (OSError, urllib.error.URLError, json.JSONDecodeError) as exc:
        raise ComparisonError(f"API 상태를 확인할 수 없습니다: {url}") from exc
    if not isinstance(value, dict):
        raise ComparisonError("API 상태 응답이 JSON 객체가 아닙니다.")
    return value


def request_tts(url: str, payload: dict[str, Any], timeout: float) -> bytes:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        url, data=body, headers={"Content-Type": "application/json"}, method="POST"
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = response.read()
            content_type = response.headers.get("Content-Type", "")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise ComparisonError(f"TTS API {exc.code}: {detail}") from exc
    except (OSError, urllib.error.URLError) as exc:
        raise ComparisonError("TTS API 호출에 실패했습니다.") from exc
    if "audio/wav" not in content_type or not data.startswith(b"RIFF"):
        raise ComparisonError("TTS API가 RIFF WAV를 반환하지 않았습니다.")
    return data


def extract_browser_revision() -> str | None:
    path = PROJECT_ROOT / "apps" / "web" / "app" / "utils" / "quick-tts.client.ts"
    match = re.search(r"MODEL_REVISION\s*=\s*'([0-9a-f]+)'", path.read_text(encoding="utf-8"))
    return match.group(1) if match else None


def add_derived_metrics(metrics: dict[str, Any], duration: float) -> dict[str, Any]:
    metrics["audio_duration_seconds"] = round(duration, 6)
    metrics["rtf"] = round(metrics["wall_seconds"] / duration, 6) if duration else None
    return metrics


def synthesize_supertonic_item(
    tts: Any,
    pilot: ModuleType,
    emotion_generator: ModuleType,
    style_factory: Any,
    preset_styles: dict[str, Any],
    item: dict[str, Any],
    generator: dict[str, Any],
) -> np.ndarray:
    style = pilot.blend_style(preset_styles, item["ttl_weights"], item["dp_weights"], style_factory)
    waveform = pilot.synthesize_with_rhythm(
        tts,
        style,
        list(TEST_SEGMENTS),
        item["rhythm"],
        generator["steps"],
        generator["language"],
        generator["seed"],
        f"engine-comparison:{item['voice_id']}:{item['emotion_id']}",
    )
    waveform = pilot.apply_character_processing(waveform, tts.sample_rate, item["processing"])
    return emotion_generator.apply_emotion_dynamics(waveform, item["emotion_dynamics"])


def write_wav(path: Path, waveform: np.ndarray, sample_rate: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    clipped = np.clip(np.asarray(waveform).reshape(-1), -1, 1)
    pcm = (clipped * 32767).astype("<i2")
    with wave.open(str(path), "wb") as target:
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(sample_rate)
        target.writeframes(pcm.tobytes())


def summarize_metrics(items: list[dict[str, Any]]) -> dict[str, Any]:
    if not items:
        return {}
    return {
        "count": len(items),
        "total_wall_seconds": round(sum(item["metrics"]["wall_seconds"] for item in items), 6),
        "mean_wall_seconds": round(
            sum(item["metrics"]["wall_seconds"] for item in items) / len(items), 6
        ),
        "mean_rtf": round(sum(item["metrics"]["rtf"] for item in items) / len(items), 6),
        "median_rtf": round(sorted(item["metrics"]["rtf"] for item in items)[len(items) // 2], 6),
        "maximum_rss_peak_increase_bytes": max(
            item["metrics"]["rss_peak_increase_bytes"] for item in items
        ),
        "quality_passed": sum(item["wav"]["passed"] for item in items),
    }


def write_html(run_dir: Path, artifacts: list[dict[str, Any]]) -> Path:
    by_key = {(item["voice_id"], item["emotion_id"], item["engine"]): item for item in artifacts}
    cards = []
    labels = {"normal": "일반", "happy": "기쁨", "sad": "슬픔", "angry": "화남"}
    for voice_id in VOICE_IDS:
        rows = []
        display_name = by_key[(voice_id, "normal", "A-supertonic")]["display_name"]
        for emotion in EMOTIONS:
            cells = []
            for engine in ("A-supertonic", "B-gpt-sovits"):
                item = by_key[(voice_id, emotion, engine)]
                source = html.escape(item["relative_path"], quote=True)
                cells.append(
                    f'<div class="engine"><b>{html.escape(engine)}</b>'
                    f'<audio controls preload="none" src="{source}"></audio>'
                    f"<small>RTF {item['metrics']['rtf']:.3f}</small></div>"
                )
            rows.append(f'<div class="emotion"><h3>{labels[emotion]}</h3>{"".join(cells)}</div>')
        cards.append(
            f"<section><h2>{html.escape(display_name)} <small>{voice_id}</small></h2>"
            f"{''.join(rows)}</section>"
        )
    path = run_dir / "listen.html"
    path.write_text(
        """<!doctype html><html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>DTTS 엔진 A/B 비교</title>
<style>:root{color-scheme:dark;font-family:system-ui;background:#0f172a;color:#f8fafc}
body{max-width:1300px;margin:auto;padding:24px}section{background:#1e293b;border:1px solid #334155;
border-radius:16px;padding:18px;margin:16px 0}.emotion{display:grid;
grid-template-columns:100px 1fr 1fr;
gap:12px;align-items:center;border-top:1px solid #334155;padding:12px 0}.engine{background:#0f172a;
border-radius:10px;padding:10px}.engine b,.engine small{display:block}audio{width:100%;margin:6px 0}
small{color:#94a3b8}@media(max-width:700px){.emotion{grid-template-columns:1fr}
.engine b{display:block}}</style>
</head><body><h1>동일 문장 · 엔진 A/B 비교</h1><p>두 엔진은 같은 두 문장을 읽습니다.
다른 음성을 재생하면 기존 재생은 멈춥니다.</p>"""
        + "".join(cards)
        + """<script>document.querySelectorAll('audio').forEach(a=>a.addEventListener('play',()=>
document.querySelectorAll('audio').forEach(b=>{if(a!==b)b.pause()})));</script></body></html>""",
        encoding="utf-8",
    )
    return path


def write_markdown(run_dir: Path, manifest: dict[str, Any]) -> None:
    a = manifest["summary"]["A-supertonic"]
    b = manifest["summary"]["B-gpt-sovits"]
    single = manifest["single_thread_probe"]["summary"]
    lines = [
        "# DTTS 동일 문장 엔진 A/B 비교",
        "",
        f"- 품질 전체 통과: **{'예' if manifest['passed'] else '아니오'}**",
        f"- A Supertonic: 평균 RTF **{a['mean_rtf']:.3f}**, "
        f"총 wall **{a['total_wall_seconds']:.2f}초**",
        f"- B GPT-SoVITS API: 평균 RTF **{b['mean_rtf']:.3f}**, "
        f"총 wall **{b['total_wall_seconds']:.2f}초**",
        f"- Supertonic 1-thread 대표 4개: 평균 RTF **{single['mean_rtf']:.3f}**",
        "",
        "> 1-thread 값은 Python native ONNX Runtime 측정이며 "
        "브라우저 WASM과 동일한 성능이 아닙니다.",
        "",
        "| 화자 | 감정 | A RTF | B RTF | A 품질 | B 품질 |",
        "| --- | --- | ---: | ---: | --- | --- |",
    ]
    by_key = {
        (item["voice_id"], item["emotion_id"], item["engine"]): item
        for item in manifest["artifacts"]
    }
    for voice_id in VOICE_IDS:
        for emotion in EMOTIONS:
            left = by_key[(voice_id, emotion, "A-supertonic")]
            right = by_key[(voice_id, emotion, "B-gpt-sovits")]
            lines.append(
                f"| {voice_id} | {emotion} | {left['metrics']['rtf']:.3f} | "
                f"{right['metrics']['rtf']:.3f} | "
                f"{'통과' if left['wav']['passed'] else '실패'} | "
                f"{'통과' if right['wav']['passed'] else '실패'} |"
            )
    (run_dir / "comparison.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def run_single_thread_worker(config_path: Path, report_path: Path) -> int:
    emotion_generator = load_script(
        PROJECT_ROOT / "scripts" / "generate-original-voice-emotions.py", "emotion_generator_st"
    )
    pilot = emotion_generator.load_pilot_module()
    config, _, plan = emotion_generator.build_generation_plan(config_path)
    by_key = {(item["voice_id"], item["emotion_id"]): item for item in plan}
    from supertonic import TTS, Style

    with ResourceMonitor([os.getpid()]) as init_monitor:
        tts = TTS(
            model=config["generator"]["model"],
            intra_op_num_threads=1,
            inter_op_num_threads=1,
        )
        preset_styles = {name: tts.get_voice_style(name) for name in sorted(pilot.PRESETS)}
    rows = []
    for voice_id, emotion, register in SINGLE_THREAD_CASES:
        item = by_key[(voice_id, emotion)]
        with ResourceMonitor([os.getpid()]) as monitor:
            waveform = synthesize_supertonic_item(
                tts,
                pilot,
                emotion_generator,
                Style,
                preset_styles,
                item,
                config["generator"],
            )
        duration = len(waveform) / tts.sample_rate
        rows.append(
            {
                "voice_id": voice_id,
                "emotion_id": emotion,
                "register": register,
                "metrics": add_derived_metrics(monitor.result(), duration),
            }
        )
    report_path.write_text(
        json.dumps(
            {
                "threads": {"intra_op": 1, "inter_op": 1},
                "cold_init": init_monitor.result(),
                "items": rows,
                "summary": summarize_metrics(
                    [{"metrics": row["metrics"], "wav": {"passed": True}} for row in rows]
                ),
                "browser_wasm_approximation_only": True,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return 0


def run_comparison(config_path: Path, output_root: Path, run_id: str, timeout: float) -> Path:
    run_dir = prepare_run_directory(output_root, run_id)
    emotion_generator = load_script(
        PROJECT_ROOT / "scripts" / "generate-original-voice-emotions.py",
        "emotion_generator_compare",
    )
    pilot = emotion_generator.load_pilot_module()
    config, selection_path, plan = emotion_generator.build_generation_plan(config_path)
    by_key = {(item["voice_id"], item["emotion_id"]): item for item in plan}
    status = request_json(STATUS_URL)
    missing = [
        voice_id for voice_id in VOICE_IDS if voice_id not in status.get("available_voices", [])
    ]
    if not status.get("ready") or missing:
        raise ComparisonError(f"8001 TTS 준비 상태 또는 화자가 부족합니다: {missing}")
    api_pids = [pid for pid in (port_pid(8001), port_pid(9880)) if pid is not None]
    if not api_pids:
        raise ComparisonError("8001/9880 서비스 PID를 확인할 수 없습니다.")

    from supertonic import TTS, Style
    from supertonic import __version__ as sdk_version
    from supertonic.config import get_model_revision

    generator = config["generator"]
    if get_model_revision(generator["model"]) != generator["model_revision"]:
        raise ComparisonError("Supertonic revision이 생성 recipe와 다릅니다.")
    with ResourceMonitor([os.getpid()]) as init_monitor:
        tts = TTS(model=generator["model"])
        preset_styles = {name: tts.get_voice_style(name) for name in sorted(pilot.PRESETS)}

    artifacts: list[dict[str, Any]] = []
    for voice_id in VOICE_IDS:
        for emotion in EMOTIONS:
            item = by_key[(voice_id, emotion)]
            destination = run_dir / "A-supertonic" / voice_id / emotion / "comparison.wav"
            with ResourceMonitor([os.getpid()]) as monitor:
                waveform = synthesize_supertonic_item(
                    tts,
                    pilot,
                    emotion_generator,
                    Style,
                    preset_styles,
                    item,
                    generator,
                )
                write_wav(destination, waveform, tts.sample_rate)
            wav = inspect_wav(destination)
            artifacts.append(
                {
                    "engine": "A-supertonic",
                    "voice_id": voice_id,
                    "display_name": item["display_name"],
                    "emotion_id": emotion,
                    "relative_path": destination.relative_to(run_dir).as_posix(),
                    "sha256": sha256_file(destination),
                    "wav": wav,
                    "metrics": add_derived_metrics(monitor.result(), wav["duration_seconds"]),
                    "recipe": {
                        "ttl_weights": item["ttl_weights"],
                        "dp_weights": item["dp_weights"],
                        "rhythm": item["rhythm"],
                        "processing": item["processing"],
                        "emotion_dynamics": item["emotion_dynamics"],
                    },
                }
            )

    text = " ".join(TEST_SEGMENTS)
    for voice_id in VOICE_IDS:
        for emotion in EMOTIONS:
            item = by_key[(voice_id, emotion)]
            destination = run_dir / "B-gpt-sovits" / voice_id / emotion / "comparison.wav"
            payload = {
                "text": text,
                "voice_id": voice_id,
                "emotion_id": emotion,
                "emotion_strength": 0.7,
                "speed": 1.0,
            }
            with ResourceMonitor(api_pids) as monitor:
                audio = request_tts(API_URL, payload, timeout)
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(audio)
            wav = inspect_wav(destination)
            artifacts.append(
                {
                    "engine": "B-gpt-sovits",
                    "voice_id": voice_id,
                    "display_name": item["display_name"],
                    "emotion_id": emotion,
                    "relative_path": destination.relative_to(run_dir).as_posix(),
                    "sha256": sha256_file(destination),
                    "wav": wav,
                    "metrics": add_derived_metrics(monitor.result(), wav["duration_seconds"]),
                    "request": payload,
                }
            )

    with tempfile.TemporaryDirectory(prefix="dtts-single-thread-") as temp_dir:
        report_path = Path(temp_dir) / "report.json"
        completed = subprocess.run(
            [
                sys.executable,
                str(Path(__file__).resolve()),
                "--single-thread-worker",
                "--config",
                str(config_path),
                "--worker-report",
                str(report_path),
            ],
            cwd=PROJECT_ROOT,
            timeout=timeout * 4,
            check=False,
        )
        if completed.returncode != 0 or not report_path.is_file():
            raise ComparisonError("Supertonic 1-thread 대표 측정에 실패했습니다.")
        single_thread = json.loads(report_path.read_text(encoding="utf-8"))

    a_items = [item for item in artifacts if item["engine"] == "A-supertonic"]
    b_items = [item for item in artifacts if item["engine"] == "B-gpt-sovits"]
    quality_passed = all(item["wav"]["passed"] for item in artifacts)
    browser_revision = extract_browser_revision()
    manifest = {
        "schema_version": 1,
        "run_id": run_id,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "passed": quality_passed and len(artifacts) == 64,
        "test_text": {"segments": list(TEST_SEGMENTS), "joined_for_api": text},
        "engines": {
            "A-supertonic": {
                "sdk_version": sdk_version,
                "model": generator["model"],
                "model_revision": generator["model_revision"],
                "execution": "Python SDK CPU, default native ORT threads, sequential",
                "cold_init": init_monitor.result(),
            },
            "B-gpt-sovits": {
                "api_url": API_URL,
                "status_before": status,
                "service_pids": api_pids,
                "cold_init": {
                    "measured": False,
                    "reason": "기존 8001/9880 서비스를 재시작하지 않아 이미 warm 상태임",
                },
                "execution": "existing HTTP service, sequential",
            },
        },
        "source": {
            "config_path": str(config_path.resolve()),
            "config_sha256": sha256_file(config_path.resolve()),
            "selection_path": str(selection_path),
            "selection_sha256": sha256_file(selection_path),
        },
        "notes": [
            "두 문장 입력에서는 synthesize_with_rhythm의 cadence 분기가 첫 간격에 "
            "적용되지 않아 cadence 값이 실제 파형에 영향을 주지 않습니다.",
            f"Python source revision {generator['model_revision']}과 브라우저 ONNX "
            f"revision {browser_revision}은 서로 다릅니다.",
            "GPU 수치는 nvidia-smi의 시스템 전체 순간값이며 해당 프로세스만의 "
            "사용량으로 귀속할 수 없습니다.",
            "GPT-SoVITS cold init은 실행 중 서비스를 보호하기 위해 측정하지 않았습니다.",
            "1-thread Python native ORT 결과는 브라우저 WASM의 저사양 근사 "
            "참고값이며 동일 성능을 의미하지 않습니다.",
        ],
        "summary": {
            "total_wavs": len(artifacts),
            "quality_passed": sum(item["wav"]["passed"] for item in artifacts),
            "quality_failed": sum(not item["wav"]["passed"] for item in artifacts),
            "A-supertonic": summarize_metrics(a_items),
            "B-gpt-sovits": summarize_metrics(b_items),
        },
        "single_thread_probe": single_thread,
        "artifacts": artifacts,
    }
    manifest_path = run_dir / "manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    write_markdown(run_dir, manifest)
    write_html(run_dir, artifacts)
    return manifest_path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="동일 문장으로 Supertonic과 GPT-SoVITS를 비교합니다."
    )
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--output-root", type=Path, default=DEFAULT_OUTPUT_ROOT)
    parser.add_argument(
        "--run-id", default=datetime.now(timezone.utc).strftime("engine-ab-%Y%m%d-%H%M%S")
    )
    parser.add_argument("--timeout", type=float, default=300)
    parser.add_argument("--single-thread-worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--worker-report", type=Path, help=argparse.SUPPRESS)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        if args.single_thread_worker:
            if args.worker_report is None:
                raise ComparisonError("worker report 경로가 필요합니다.")
            return run_single_thread_worker(args.config, args.worker_report)
        manifest_path = run_comparison(args.config, args.output_root, args.run_id, args.timeout)
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (ComparisonError, FileExistsError, OSError, RuntimeError, ValueError) as exc:
        print(f"엔진 비교 실패: {exc}", file=sys.stderr)
        return 2
    print(f"엔진 비교 완료: {manifest_path}")
    return 0 if manifest["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
