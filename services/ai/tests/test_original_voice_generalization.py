from __future__ import annotations

import importlib.util
import sys
import wave
from pathlib import Path
from types import ModuleType

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[3]


def load_script() -> ModuleType:
    path = PROJECT_ROOT / "scripts" / "validate-original-voice-generalization.py"
    spec = importlib.util.spec_from_file_location("voice_generalization", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


validator = load_script()


@pytest.mark.parametrize(
    ("score", "expected"),
    [(0.819999, "failed"), (0.82, "manual_review"), (0.859999, "manual_review"), (0.86, "passed")],
)
def test_identity_boundaries(score: float, expected: str) -> None:
    assert validator.classify_identity(score) == expected


@pytest.mark.parametrize(
    ("score", "expected"),
    [
        (0.859999, "passed"),
        (0.86, "manual_review"),
        (0.899999, "manual_review"),
        (0.90, "excluded"),
    ],
)
def test_collision_boundaries(score: float, expected: str) -> None:
    assert validator.classify_collision(score) == expected


def write_wav(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as target:
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(16_000)
        target.writeframes(b"\0\0" * 16_000)


def test_external_layout_requires_exact_128_files(tmp_path: Path) -> None:
    for test_id, voice_id, emotion in __import__("itertools").product(
        validator.TEST_SETS, validator.VOICE_IDS, validator.EMOTIONS
    ):
        write_wav(tmp_path / test_id / voice_id / f"{emotion}.wav")
    paths = validator.expected_input_paths(tmp_path)
    assert len(paths) == 128

    next(iter(paths.values())).unlink()
    with pytest.raises(validator.GeneralizationError, match="1개 부족"):
        validator.expected_input_paths(tmp_path)


def test_test_set_covers_short_normal_long_and_mixed() -> None:
    assert tuple(validator.TEST_SETS) == (
        "short-ko",
        "normal-ko",
        "long-ko",
        "mixed-ko-en",
    )
    assert len(validator.TEST_SETS["long-ko"]) == 4
