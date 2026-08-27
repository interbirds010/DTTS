"""OpenVoice V2 CPU 음색 변환을 독립 실행하는 A/B 검증용 도구."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
import wave
from pathlib import Path


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def inspect_wav(path: Path) -> dict[str, int | float]:
    with wave.open(str(path), "rb") as wav:
        frames = wav.getnframes()
        rate = wav.getframerate()
        return {
            "channels": wav.getnchannels(),
            "sample_width": wav.getsampwidth(),
            "sample_rate": rate,
            "frames": frames,
            "duration_seconds": round(frames / rate, 4) if rate else 0.0,
        }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project-root", type=Path, required=True)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--reference", type=Path, action="append", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--device", default="cpu", choices=("cpu",))
    parser.add_argument("--tau", type=float, default=0.3)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    project_root = args.project_root.resolve()
    openvoice_root = project_root / "vendor" / "OpenVoice"
    checkpoint_root = openvoice_root / "checkpoints_v2" / "converter"
    config_path = checkpoint_root / "config.json"
    checkpoint_path = checkpoint_root / "checkpoint.pth"
    source_path = args.source.resolve()
    reference_paths = [path.resolve() for path in args.reference]
    output_path = args.output.resolve()

    required = [config_path, checkpoint_path, source_path, *reference_paths]
    missing = [str(path) for path in required if not path.is_file()]
    if missing:
        raise FileNotFoundError("필수 파일을 찾지 못했습니다: " + ", ".join(missing))
    if not 0.0 <= args.tau <= 1.0:
        raise ValueError("tau는 0.0에서 1.0 사이여야 합니다.")

    sys.path.insert(0, str(openvoice_root))
    import torch
    from openvoice.api import OpenVoiceBaseClass, ToneColorConverter

    class ConverterWithoutWatermark(ToneColorConverter):
        """공식 변환기의 워터마크 의존성만 제외한 CPU A/B 어댑터."""

        def __init__(self, config: str, device: str) -> None:
            OpenVoiceBaseClass.__init__(self, config, device=device)
            self.watermark_model = None
            self.version = getattr(self.hps, "_version_", "v1")

    started = time.perf_counter()
    converter = ConverterWithoutWatermark(str(config_path), device=args.device)
    converter.load_ckpt(str(checkpoint_path))
    loaded_at = time.perf_counter()

    source_embedding = converter.extract_se([str(source_path)])
    target_embedding = converter.extract_se([str(path) for path in reference_paths])
    output_path.parent.mkdir(parents=True, exist_ok=True)
    converter.convert(
        audio_src_path=str(source_path),
        src_se=source_embedding,
        tgt_se=target_embedding,
        output_path=str(output_path),
        tau=args.tau,
        message="DTTS",
    )
    finished = time.perf_counter()

    result = {
        "device": args.device,
        "torch_cuda_available": torch.cuda.is_available(),
        "source": str(source_path),
        "references": [str(path) for path in reference_paths],
        "output": str(output_path),
        "checkpoint_sha256": sha256(checkpoint_path),
        "source_sha256": sha256(source_path),
        "output_sha256": sha256(output_path),
        "model_load_seconds": round(loaded_at - started, 3),
        "conversion_seconds": round(finished - loaded_at, 3),
        "total_seconds": round(finished - started, 3),
        "source_wav": inspect_wav(source_path),
        "output_wav": inspect_wav(output_path),
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
