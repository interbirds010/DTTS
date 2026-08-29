from __future__ import annotations

import importlib.util
import json
import sys
import wave
from pathlib import Path
from types import ModuleType

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[3]


def load_script() -> ModuleType:
    path = PROJECT_ROOT / "scripts" / "validate-original-voice-final-set.py"
    spec = importlib.util.spec_from_file_location("original_voice_final_set", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


validator = load_script()


def write_silent_wav(path: Path) -> None:
    with wave.open(str(path), "wb") as target:
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(16_000)
        target.writeframes(b"\0\0" * 160)


def write_mapping(tmp_path: Path) -> tuple[Path, dict[str, Path]]:
    paths: dict[str, Path] = {}
    for voice_id in validator.ORIGINAL_VOICE_IDS:
        wav_path = tmp_path / f"{voice_id}.wav"
        write_silent_wav(wav_path)
        paths[voice_id] = wav_path
    mapping_path = tmp_path / "mapping.json"
    mapping_path.write_text(
        json.dumps({voice_id: path.name for voice_id, path in paths.items()}), encoding="utf-8"
    )
    return mapping_path, paths


@pytest.mark.parametrize(
    ("score", "expected"),
    [
        (0.859999, "passed"),
        (0.86, "manual_review"),
        (0.899999, "manual_review"),
        (0.90, "excluded"),
    ],
)
def test_similarity_threshold_boundaries(score: float, expected: str) -> None:
    assert validator.classify_similarity(score) == expected


def test_mapping_requires_exactly_ten_spec_voice_ids(tmp_path: Path) -> None:
    mapping_path, _ = write_mapping(tmp_path)
    mapping = json.loads(mapping_path.read_text(encoding="utf-8"))
    mapping.pop("ntori")
    mapping["unknown"] = "unknown.wav"
    mapping_path.write_text(json.dumps(mapping), encoding="utf-8")

    with pytest.raises(validator.FinalSetValidationError, match="10개"):
        validator.load_voice_mapping(mapping_path)


def test_duplicate_json_voice_id_is_rejected(tmp_path: Path) -> None:
    mapping_path = tmp_path / "duplicate.json"
    mapping_path.write_text('{"nari":"a.wav","nari":"b.wav"}', encoding="utf-8")

    with pytest.raises(validator.FinalSetValidationError, match="중복"):
        validator.load_voice_mapping(mapping_path)


def test_all_45_pairs_are_written_and_exclusion_fails_overall(tmp_path: Path) -> None:
    mapping_path, original_paths = write_mapping(tmp_path)
    before = {voice_id: path.read_bytes() for voice_id, path in original_paths.items()}

    class FakeVerifier:
        @staticmethod
        def embedding(wav_path: Path) -> str:
            return wav_path.stem

        @staticmethod
        def similarity(left: str, right: str) -> float:
            pair = frozenset((left, right))
            if pair == frozenset(("nari", "nseoa")):
                return 0.90
            if pair == frozenset(("nminjun", "ndoyoon")):
                return 0.86
            return 0.40

    manifest_path = validator.validate_final_set(
        mapping_path, tmp_path / "results", "threshold-run", FakeVerifier()
    )
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    assert manifest["passed"] is False
    assert manifest["summary"] == {
        "total_pairs": 45,
        "excluded": 1,
        "manual_review": 1,
        "passed": 43,
    }
    assert len(manifest["pairs"]) == 45
    assert (manifest_path.parent / "comparison.md").is_file()
    assert {voice_id: path.read_bytes() for voice_id, path in original_paths.items()} == before


def test_run_directory_never_overwrites_existing_result(tmp_path: Path) -> None:
    run_dir = validator.prepare_run_directory(tmp_path, "keep-run")
    (run_dir / "keep.txt").write_text("보존", encoding="utf-8")

    with pytest.raises(FileExistsError, match="덮어쓸 수 없습니다"):
        validator.prepare_run_directory(tmp_path, "keep-run")
