from __future__ import annotations

import importlib.util
import wave
from pathlib import Path

import pytest


def load_module():
    path = (
        Path(__file__).resolve().parents[3] / "scripts" / "evaluate-chatterbox-builtin-style-poc.py"
    )
    spec = importlib.util.spec_from_file_location("chatterbox_builtin_style_poc", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_prepare_run_directory_is_isolated_and_never_overwrites(tmp_path: Path) -> None:
    module = load_module()
    run = module.prepare_run_directory(tmp_path, "candidate")
    assert run == tmp_path / "candidate"
    (run / "keep.txt").write_text("사용자 결과", encoding="utf-8")
    with pytest.raises(FileExistsError):
        module.prepare_run_directory(tmp_path, "candidate")
    with pytest.raises(module.BuiltinStylePocError):
        module.prepare_run_directory(tmp_path, "../escape")


def test_inspect_wav_accepts_valid_pcm16_mono(tmp_path: Path) -> None:
    module = load_module()
    path = tmp_path / "voice.wav"
    samples = b"\x00\x10" * 24_000
    with wave.open(str(path), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(24_000)
        output.writeframes(samples)
    result = module.inspect_wav(path)
    assert result["duration_seconds"] == 1.0
    assert result["quality_passed"] is True


def test_poc_declares_one_builtin_identity_without_reference() -> None:
    module = load_module()
    assert len(module.DELIVERIES) == 3
    assert {item[0] for item in module.SCRIPTS} == {"neutral", "high-tension"}
    source = Path(module.__file__).read_text(encoding="utf-8")
    assert "prepare_conditionals" not in source
    assert '"reference_audio_used": False' in source
