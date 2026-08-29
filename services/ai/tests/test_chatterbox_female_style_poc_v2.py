from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest


def load_module():
    path = (
        Path(__file__).resolve().parents[3]
        / "scripts"
        / "evaluate-chatterbox-female-style-poc-v2.py"
    )
    spec = importlib.util.spec_from_file_location("chatterbox_female_style_poc_v2", path)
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
    with pytest.raises(module.BASE.FemaleStylePocError):
        module.prepare_run_directory(tmp_path, "../escape")


def test_candidates_independently_control_formant_pitch_and_range() -> None:
    module = load_module()
    assert [item["formant_ratio"] for item in module.CANDIDATES] == [1.18, 1.22, 1.26, 1.30]
    assert [item["pitch_median_hz"] for item in module.CANDIDATES] == [205.0, 220.0, 235.0, 245.0]
    assert [item["pitch_range_factor"] for item in module.CANDIDATES] == [1.05, 1.08, 1.12, 1.15]
    for candidate in module.CANDIDATES:
        parameters = module.change_gender_parameters(candidate)
        assert parameters[-1] == 1.0
        assert parameters[2:5] == (
            candidate["formant_ratio"],
            candidate["pitch_median_hz"],
            candidate["pitch_range_factor"],
        )


def test_v2_uses_praat_and_forbids_rubberband_and_registration() -> None:
    module = load_module()
    source = Path(module.__file__).read_text(encoding="utf-8")
    assert 'call(source_sound, "Change gender"' in source
    assert '"rubberband_used": False' in source
    assert '"external_reference_used": False' in source
    assert '"registered": False' in source
    assert len(module.CANDIDATES) == 4
    assert {item[0] for item in module.SCRIPTS} == {"neutral", "high-tension", "stability"}
