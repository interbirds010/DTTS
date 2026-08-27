from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

GIB = 1024**3
MINIMUM_VRAM_GB = 5.5
REQUIRED_FREE_DISK_GB = 12.0
ESTIMATED_DOWNLOAD_GB = 5.8
MODEL_FILES = (
    "ve.pt",
    "t3_mtl23ls_v3.safetensors",
    "s3gen.pt",
    "grapheme_mtl_merged_expanded_v1.json",
    "conds.pt",
    "Cangjie5_TC.json",
)


class ChatterboxInstallStatus(BaseModel):
    engine: str = "chatterbox-multilingual-v3"
    display_name: str = "Chatterbox Multilingual V3"
    state: Literal["blocked", "available", "installing", "installed", "failed"]
    installed: bool
    installable: bool
    progress: int = Field(ge=0, le=100)
    stage_label: str
    estimated_download_gb: float = ESTIMATED_DOWNLOAD_GB
    required_free_disk_gb: float = REQUIRED_FREE_DISK_GB
    free_disk_gb: float
    minimum_vram_gb: float = MINIMUM_VRAM_GB
    gpu_name: str | None
    gpu_vram_gb: float | None
    blockers: list[str]
    requires_engine_switch: bool = True
    error: str | None = None


class ChatterboxInstallManager:
    """Chatterbox 선택 설치의 진단, 단일 실행과 진행 상태를 관리합니다."""

    def __init__(
        self,
        project_root: Path,
        *,
        user_profile: Path | None = None,
        popen: Callable[..., subprocess.Popen[bytes]] = subprocess.Popen,
    ) -> None:
        self.project_root = project_root.resolve()
        self.user_profile = user_profile or Path.home()
        self.run_dir = self.project_root / "storage" / "run"
        self.log_dir = self.project_root / "storage" / "logs"
        self.state_path = self.run_dir / "chatterbox-install.json"
        self.log_path = self.log_dir / "chatterbox-install.log"
        self.conda_path = self.user_profile / "miniforge3" / "Scripts" / "conda.exe"
        self.environment_python = (
            self.user_profile / "miniforge3" / "envs" / "dtts-chatterbox" / "python.exe"
        )
        self.vendor_root = self.project_root / "vendor" / "Chatterbox"
        self.model_cache = self.project_root / "storage" / "models" / "chatterbox" / "huggingface"
        self._popen = popen
        self._process: subprocess.Popen[bytes] | None = None
        self._lock = threading.Lock()

    def status(self) -> ChatterboxInstallStatus:
        free_disk_gb = round(shutil.disk_usage(self.project_root).free / GIB, 2)
        gpu_name, gpu_vram_gb = self._probe_nvidia_gpu()
        saved = self._read_state()
        installed = self._is_installed(saved)
        blockers = self._diagnostic_blockers(free_disk_gb, gpu_vram_gb)

        if installed:
            state = "installed"
            progress = 100
            stage_label = "설치 완료"
            error = None
        elif self._installation_running(saved):
            state = "installing"
            progress = self._saved_progress(saved)
            stage_label = str(saved.get("stage_label") or "설치를 준비하고 있습니다")
            error = None
        elif saved.get("status") == "failed":
            state = "failed"
            progress = self._saved_progress(saved)
            stage_label = str(saved.get("stage_label") or "설치 실패")
            error = str(saved.get("error") or "Chatterbox 설치에 실패했습니다.")
        elif saved.get("status") == "installing":
            state = "failed"
            progress = self._saved_progress(saved)
            stage_label = "설치 중단"
            error = "Chatterbox 설치 프로세스가 예기치 않게 종료되었습니다. 다시 시도해 주세요."
        elif blockers:
            state = "blocked"
            progress = 0
            stage_label = "설치 조건 확인 필요"
            error = None
        else:
            state = "available"
            progress = 0
            stage_label = "설치 가능"
            error = None

        return ChatterboxInstallStatus(
            state=state,
            installed=installed,
            installable=not installed and not blockers and state != "installing",
            progress=progress,
            stage_label=stage_label,
            free_disk_gb=free_disk_gb,
            gpu_name=gpu_name,
            gpu_vram_gb=gpu_vram_gb,
            blockers=[] if installed else blockers,
            error=error,
        )

    def install(self) -> ChatterboxInstallStatus:
        with self._lock:
            current = self.status()
            if current.installed or current.state == "installing" or not current.installable:
                return current

            script_path = self.project_root / "scripts" / "setup-chatterbox.ps1"
            self.run_dir.mkdir(parents=True, exist_ok=True)
            self.log_dir.mkdir(parents=True, exist_ok=True)
            self._write_state(
                {
                    "status": "installing",
                    "progress": 1,
                    "stage_label": "설치 프로세스를 시작하고 있습니다",
                    "error": None,
                }
            )
            command = [
                "powershell.exe",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(script_path),
                "-StatePath",
                str(self.state_path),
            ]
            environment = os.environ.copy()
            environment.update(PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
            try:
                with self.log_path.open("ab") as log_file:
                    self._process = self._popen(
                        command,
                        cwd=self.project_root,
                        env=environment,
                        stdin=subprocess.DEVNULL,
                        stdout=log_file,
                        stderr=subprocess.STDOUT,
                        shell=False,
                    )
            except OSError as exc:
                self._write_state(
                    {
                        "status": "failed",
                        "progress": 0,
                        "stage_label": "설치 프로세스 시작 실패",
                        "error": f"PowerShell 설치 프로세스를 시작하지 못했습니다: {exc}",
                    }
                )
            return self.status()

    def _diagnostic_blockers(self, free_disk_gb: float, gpu_vram_gb: float | None) -> list[str]:
        blockers: list[str] = []
        if platform.system() != "Windows":
            blockers.append("Chatterbox PC 고품질 엔진은 Windows에서만 설치할 수 있습니다.")
        if not self.conda_path.is_file():
            blockers.append("Miniforge를 찾지 못했습니다. Miniforge를 먼저 설치해 주세요.")
        if not (self.vendor_root / "pyproject.toml").is_file() and not shutil.which("git"):
            blockers.append(
                "Chatterbox 공식 소스가 없고 Git도 찾지 못했습니다. "
                "Git for Windows를 먼저 설치해 주세요."
            )
        if gpu_vram_gb is None:
            blockers.append("호환되는 NVIDIA GPU를 찾지 못했습니다.")
        elif gpu_vram_gb < MINIMUM_VRAM_GB:
            blockers.append(
                f"GPU 메모리가 {gpu_vram_gb:.1f}GiB입니다. "
                f"최소 {MINIMUM_VRAM_GB:.1f}GiB가 필요합니다."
            )
        if free_disk_gb < REQUIRED_FREE_DISK_GB:
            blockers.append(
                f"프로젝트 드라이브 여유 공간이 {free_disk_gb:.1f}GiB입니다. "
                f"신규 설치에는 최소 {REQUIRED_FREE_DISK_GB:.0f}GiB가 필요합니다."
            )
        return blockers

    def _probe_nvidia_gpu(self) -> tuple[str | None, float | None]:
        try:
            result = subprocess.run(
                [
                    "nvidia-smi",
                    "--query-gpu=name,memory.total",
                    "--format=csv,noheader,nounits",
                ],
                check=True,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=5,
                shell=False,
            )
        except (OSError, subprocess.SubprocessError):
            return None, None
        first_line = next((line.strip() for line in result.stdout.splitlines() if line.strip()), "")
        try:
            name, memory_mib = (part.strip() for part in first_line.rsplit(",", 1))
            return name, round(float(memory_mib) / 1024, 2)
        except (TypeError, ValueError):
            return None, None

    def _is_installed(self, saved: dict[str, object] | None = None) -> bool:
        if not self.environment_python.is_file():
            return False
        has_models = any(self._snapshot_has_models(root) for root in self._model_roots())
        if not has_models:
            return False
        completion_marker = (
            self.project_root / "storage" / "models" / "chatterbox" / "install.complete.json"
        )
        if completion_marker.is_file():
            return True
        return not saved or saved.get("status") not in {"installing", "failed"}

    def _model_roots(self) -> tuple[Path, ...]:
        return (
            self.model_cache / "hub" / "models--ResembleAI--chatterbox" / "snapshots",
            self.model_cache / "models--ResembleAI--chatterbox" / "snapshots",
            self.user_profile
            / ".cache"
            / "huggingface"
            / "hub"
            / "models--ResembleAI--chatterbox"
            / "snapshots",
        )

    @staticmethod
    def _snapshot_has_models(root: Path) -> bool:
        if not root.is_dir():
            return False
        return any(
            all((snapshot / name).is_file() for name in MODEL_FILES) for snapshot in root.iterdir()
        )

    def _installation_running(self, saved: dict[str, object]) -> bool:
        if self._process is not None:
            if self._process.poll() is None:
                return True
            self._process = None
        if saved.get("status") != "installing":
            return False
        pid = saved.get("pid")
        if not isinstance(pid, int) or pid <= 0:
            return False
        return self._pid_is_running(pid)

    @staticmethod
    def _pid_is_running(pid: int) -> bool:
        if sys.platform == "win32":
            import ctypes

            process_query_limited_information = 0x1000
            still_active = 259
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(process_query_limited_information, False, pid)
            if not handle:
                return False
            try:
                exit_code = ctypes.c_ulong()
                return bool(kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code))) and (
                    exit_code.value == still_active
                )
            finally:
                kernel32.CloseHandle(handle)
        try:
            os.kill(pid, 0)
        except OSError:
            return False
        return True

    def _read_state(self) -> dict[str, object]:
        try:
            content = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return content if isinstance(content, dict) else {}

    def _write_state(self, state: dict[str, object]) -> None:
        self.run_dir.mkdir(parents=True, exist_ok=True)
        temporary = self.state_path.with_suffix(f".{os.getpid()}.tmp")
        temporary.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(self.state_path)

    @staticmethod
    def _saved_progress(saved: dict[str, object]) -> int:
        progress = saved.get("progress", 0)
        if isinstance(progress, bool) or not isinstance(progress, int | float):
            return 0
        return max(0, min(100, int(progress)))
