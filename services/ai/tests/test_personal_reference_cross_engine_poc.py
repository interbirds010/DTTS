from __future__ import annotations

import importlib.util
import wave
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = PROJECT_ROOT / "scripts" / "evaluate-personal-reference-cross-engine-poc.py"


def load_module():
    spec = importlib.util.spec_from_file_location("personal_reference_poc", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def write_wav(path: Path, seconds: float = 4.0) -> None:
    rate = 16_000
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as destination:
        destination.setnchannels(1)
        destination.setsampwidth(2)
        destination.setframerate(rate)
        frames = bytearray()
        for index in range(round(rate * seconds)):
            sample = 2000 if index % 20 < 10 else -2000
            frames.extend(int(sample).to_bytes(2, "little", signed=True))
        destination.writeframes(frames)


def test_run_directory_is_isolated_and_never_overwritten(tmp_path: Path) -> None:
    module = load_module()
    output = tmp_path / "personal-reference-poc"
    run = module.prepare_run_directory(output, "run-1")
    assert run.parent == output.resolve()
    (run / "sentinel.txt").write_text("keep", encoding="utf-8")
    with pytest.raises(FileExistsError):
        module.prepare_run_directory(output, "run-1")
    with pytest.raises(module.PersonalReferencePocError):
        module.prepare_run_directory(output, "../escape")


def test_reference_extraction_preserves_source_and_enforces_runtime_length(
    tmp_path: Path,
) -> None:
    module = load_module()
    source = tmp_path / "source.wav"
    destination = tmp_path / "reference.wav"
    write_wav(source, 8.0)
    original_hash = module.sha256(source)
    module.extract_reference(source, destination, 1.0, 5.0)
    metrics = module.inspect_wav(destination)
    assert metrics["duration_seconds"] == 4.0
    assert metrics["quality_passed"] is True
    assert module.sha256(source) == original_hash
    with pytest.raises(module.PersonalReferencePocError):
        module.extract_reference(source, tmp_path / "short.wav", 0.0, 2.0)


def test_transcript_normalization_ignores_spacing_and_punctuation() -> None:
    module = load_module()
    left = module.normalize_transcript("다이소에서 삼천 원짜리!")
    right = module.normalize_transcript("다이소에서 삼천원짜리")
    assert left == right
