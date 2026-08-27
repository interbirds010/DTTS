import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from services.ai.app.chatterbox_install import (
    MODEL_FILES,
    ChatterboxInstallManager,
    ChatterboxInstallStatus,
)
from services.ai.app.main import app


def make_manager(tmp_path: Path) -> ChatterboxInstallManager:
    project_root = tmp_path / "project"
    user_profile = tmp_path / "user"
    project_root.mkdir()
    (project_root / "vendor" / "Chatterbox").mkdir(parents=True)
    (project_root / "vendor" / "Chatterbox" / "pyproject.toml").write_text("")
    conda = user_profile / "miniforge3" / "Scripts" / "conda.exe"
    conda.parent.mkdir(parents=True)
    conda.write_bytes(b"")
    manager = ChatterboxInstallManager(project_root, user_profile=user_profile)
    manager._probe_nvidia_gpu = lambda: ("NVIDIA Test GPU", 8.0)  # type: ignore[method-assign]
    return manager


def make_installed(manager: ChatterboxInstallManager) -> None:
    manager.environment_python.parent.mkdir(parents=True)
    manager.environment_python.write_bytes(b"")
    snapshot = (
        manager.model_cache / "hub" / "models--ResembleAI--chatterbox" / "snapshots" / "revision"
    )
    snapshot.mkdir(parents=True)
    for name in MODEL_FILES:
        (snapshot / name).write_bytes(b"model")


def test_diagnostics_block_insufficient_gpu_and_disk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager = make_manager(tmp_path)
    manager._probe_nvidia_gpu = lambda: ("NVIDIA Small GPU", 4.0)  # type: ignore[method-assign]
    monkeypatch.setattr(
        "services.ai.app.chatterbox_install.shutil.disk_usage",
        lambda _: SimpleNamespace(free=8 * 1024**3),
    )
    monkeypatch.setattr("services.ai.app.chatterbox_install.platform.system", lambda: "Windows")

    status = manager.status()

    assert status.state == "blocked"
    assert status.installable is False
    assert status.gpu_vram_gb == 4.0
    assert any("최소 5.5GiB" in blocker for blocker in status.blockers)
    assert any("최소 12GiB" in blocker for blocker in status.blockers)


def test_diagnostics_allows_missing_source_when_git_is_available(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager = make_manager(tmp_path)
    (manager.vendor_root / "pyproject.toml").unlink()
    manager.vendor_root.rmdir()
    monkeypatch.setattr(
        "services.ai.app.chatterbox_install.shutil.disk_usage",
        lambda _: SimpleNamespace(free=20 * 1024**3),
    )
    monkeypatch.setattr(
        "services.ai.app.chatterbox_install.shutil.which",
        lambda command: "C:/Program Files/Git/cmd/git.exe" if command == "git" else None,
    )
    monkeypatch.setattr("services.ai.app.chatterbox_install.platform.system", lambda: "Windows")

    status = manager.status()

    assert status.state == "available"
    assert status.installable is True
    assert not any("공식 소스" in blocker for blocker in status.blockers)


def test_diagnostics_blocks_when_source_and_git_are_both_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager = make_manager(tmp_path)
    (manager.vendor_root / "pyproject.toml").unlink()
    manager.vendor_root.rmdir()
    monkeypatch.setattr(
        "services.ai.app.chatterbox_install.shutil.disk_usage",
        lambda _: SimpleNamespace(free=20 * 1024**3),
    )
    monkeypatch.setattr(
        "services.ai.app.chatterbox_install.shutil.which", lambda _: None
    )
    monkeypatch.setattr("services.ai.app.chatterbox_install.platform.system", lambda: "Windows")

    status = manager.status()

    assert status.state == "blocked"
    assert status.installable is False
    assert any("Git for Windows" in blocker for blocker in status.blockers)


def test_setup_script_pins_official_chatterbox_without_destructive_recovery() -> None:
    project_root = Path(__file__).resolve().parents[3]
    script = (project_root / "scripts" / "setup-chatterbox.ps1").read_text(encoding="utf-8")

    assert "https://github.com/resemble-ai/chatterbox.git" in script
    assert "5de7a54aa4e5e2baadb0182dde554908b48b85c2" in script
    assert "checkout --detach $ChatterboxRevision" in script
    assert "Remove-Item -LiteralPath $ChatterboxRoot" not in script


def test_installed_environment_and_legacy_cache_override_disk_blocker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager = make_manager(tmp_path)
    make_installed(manager)
    monkeypatch.setattr(
        "services.ai.app.chatterbox_install.shutil.disk_usage",
        lambda _: SimpleNamespace(free=1 * 1024**3),
    )
    monkeypatch.setattr("services.ai.app.chatterbox_install.platform.system", lambda: "Windows")

    status = manager.status()

    assert status.state == "installed"
    assert status.installed is True
    assert status.progress == 100
    assert status.blockers == []


def test_install_launches_exact_powershell_command_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[list[str], dict[str, object]]] = []

    class RunningProcess:
        def poll(self) -> None:
            return None

    def popen(command: list[str], **kwargs: object) -> RunningProcess:
        calls.append((command, kwargs))
        return RunningProcess()

    manager = make_manager(tmp_path)
    manager._popen = popen  # type: ignore[assignment]
    monkeypatch.setattr(
        "services.ai.app.chatterbox_install.shutil.disk_usage",
        lambda _: SimpleNamespace(free=20 * 1024**3),
    )
    monkeypatch.setattr("services.ai.app.chatterbox_install.platform.system", lambda: "Windows")

    first = manager.install()
    second = manager.install()

    assert first.state == "installing"
    assert second.state == "installing"
    assert len(calls) == 1
    command, kwargs = calls[0]
    assert command[:7] == [
        "powershell.exe",
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(manager.project_root / "scripts" / "setup-chatterbox.ps1"),
        "-StatePath",
    ]
    assert command[7] == str(manager.state_path)
    assert kwargs["shell"] is False
    assert kwargs["stderr"] == subprocess.STDOUT
    saved = json.loads(manager.state_path.read_text(encoding="utf-8"))
    assert saved["status"] == "installing"


def test_failed_install_can_be_restarted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    manager = make_manager(tmp_path)
    manager._write_state(
        {"status": "failed", "progress": 38, "stage_label": "설치 실패", "error": "오류"}
    )
    monkeypatch.setattr(
        "services.ai.app.chatterbox_install.shutil.disk_usage",
        lambda _: SimpleNamespace(free=20 * 1024**3),
    )
    monkeypatch.setattr("services.ai.app.chatterbox_install.platform.system", lambda: "Windows")

    status = manager.status()

    assert status.state == "failed"
    assert status.installable is True
    assert status.error == "오류"


def test_downloaded_models_are_not_installed_before_verification(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager = make_manager(tmp_path)
    make_installed(manager)
    manager._write_state(
        {
            "status": "failed",
            "progress": 96,
            "stage_label": "설치 결과를 확인하고 있습니다",
            "error": "import 실패",
        }
    )
    monkeypatch.setattr(
        "services.ai.app.chatterbox_install.shutil.disk_usage",
        lambda _: SimpleNamespace(free=20 * 1024**3),
    )
    monkeypatch.setattr("services.ai.app.chatterbox_install.platform.system", lambda: "Windows")

    status = manager.status()

    assert status.state == "failed"
    assert status.installed is False
    assert status.installable is True


def test_chatterbox_api_uses_shared_response_contract() -> None:
    expected = ChatterboxInstallStatus(
        state="available",
        installed=False,
        installable=True,
        progress=0,
        stage_label="설치 가능",
        free_disk_gb=20,
        gpu_name="NVIDIA Test GPU",
        gpu_vram_gb=8,
        blockers=[],
    )

    class StubManager:
        def status(self) -> ChatterboxInstallStatus:
            return expected

        def install(self) -> ChatterboxInstallStatus:
            return expected

    original = app.state.chatterbox_install_manager
    app.state.chatterbox_install_manager = StubManager()
    try:
        with TestClient(app) as client:
            get_response = client.get("/api/system/chatterbox")
            post_response = client.post("/api/system/chatterbox/install")
    finally:
        app.state.chatterbox_install_manager = original

    assert get_response.status_code == 200
    assert post_response.status_code == 200
    assert get_response.json() == post_response.json()
    assert get_response.json()["engine"] == "chatterbox-multilingual-v3"
