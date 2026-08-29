from __future__ import annotations

import importlib.util
import wave
from pathlib import Path

import pytest


def load_module():
    path = (
        Path(__file__).resolve().parents[3]
        / "scripts"
        / "evaluate-chatterbox-female-style-poc.py"
    )
    spec = importlib.util.spec_from_file_location("chatterbox_female_style_poc", path)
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
    with pytest.raises(module.FemaleStylePocError):
        module.prepare_run_directory(tmp_path, "../escape")


def test_shift_candidates_keep_tempo_and_use_shifted_formants() -> None:
    module = load_module()
    assert [item["semitones"] for item in module.CANDIDATES] == [2.0, 3.0, 4.0, 5.0]
    assert module.pitch_factor(12) == pytest.approx(2.0)
    for candidate in module.CANDIDATES:
        filter_value = module.rubberband_filter(candidate["semitones"])
        assert "tempo=1.0" in filter_value
        assert "formant=shifted" in filter_value
        assert "pitchq=quality" in filter_value


def test_inspect_wav_accepts_valid_pcm16_mono_24khz(tmp_path: Path) -> None:
    module = load_module()
    path = tmp_path / "voice.wav"
    samples = b"\x00\x10" * 24_000
    with wave.open(str(path), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(24_000)
        output.writeframes(samples)
    assert module.inspect_wav(path)["quality_passed"] is True


def test_peak_gain_only_attenuates_to_minus_one_dbfs() -> None:
    module = load_module()
    assert module.linear_peak_gain(1.0) == pytest.approx(10 ** (-1 / 20))
    assert module.linear_peak_gain(0.8) == 1.0


def test_f03_and_f04_high_tension_are_forced_to_safe_peak() -> None:
    module = load_module()
    source = Path(module.__file__).read_text(encoding="utf-8")
    assert 'candidate["id"] in {"f03", "f04"}' in source
    assert 'script_id == "high-tension"' in source


def test_poc_uses_only_bundled_synthetic_reference_and_never_registers() -> None:
    module = load_module()
    source = Path(module.__file__).read_text(encoding="utf-8")
    assert "model.prepare_conditionals(str(reference_path)" in source
    assert '"reference_origin": "chatterbox-bundled-synthetic-only"' in source
    assert '"external_reference_used": False' in source
    assert '"registered": False' in source
    assert len(module.CANDIDATES) == 4
    assert {item[0] for item in module.SCRIPTS} == {"neutral", "high-tension", "stability"}
