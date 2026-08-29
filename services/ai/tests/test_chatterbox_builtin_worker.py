from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import MethodType

from services.ai.tests.wav_factory import make_wav


def load_worker_module():
    path = Path(__file__).resolve().parents[1] / "scripts" / "chatterbox_worker.py"
    spec = importlib.util.spec_from_file_location("chatterbox_worker_builtin_test", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_builtin_request_restores_pristine_conditions_every_time(tmp_path: Path) -> None:
    worker = load_worker_module()
    loaded: list[tuple[Path, str]] = []

    class Conditions:
        def __init__(self, sequence: int) -> None:
            self.sequence = sequence

        def to(self, device: str):
            assert device == "cuda"
            return self

    class ConditionsType:
        @staticmethod
        def load(path: Path, map_location: str):
            loaded.append((path, map_location))
            return Conditions(len(loaded))

    class Model:
        conds = Conditions(0)

        def prepare_conditionals(self, *_args, **_kwargs) -> None:
            raise AssertionError("builtin voice must not prepare a reference")

    runtime = worker.ChatterboxRuntime.__new__(worker.ChatterboxRuntime)
    runtime.model = Model()
    runtime.conditionals_type = ConditionsType
    runtime.builtin_conditionals_path = tmp_path / "conds.pt"

    def generate_phrase(self, _text: str, **_controls) -> bytes:
        assert self.model.conds.sequence == len(loaded)
        return make_wav()

    runtime._generate_phrase = MethodType(generate_phrase, runtime)
    payload = {
        "text": "태오의 밝은 목소리입니다.",
        "conditioning_mode": "builtin",
        "seed": 246814,
        "exaggeration": 0.9,
        "cfg_weight": 0.45,
        "temperature": 0.85,
    }

    runtime.synthesize(payload)
    runtime.model.conds = Conditions(99)
    runtime.synthesize(payload)

    assert loaded == [
        (runtime.builtin_conditionals_path, "cuda"),
        (runtime.builtin_conditionals_path, "cuda"),
    ]
    assert runtime.model.conds.sequence == 2
