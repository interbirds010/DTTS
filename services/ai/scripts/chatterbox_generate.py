"""Chatterbox Multilingual V3의 한국어 zero-shot 음성을 독립 생성합니다."""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import time
from datetime import datetime, timezone
from pathlib import Path


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--text", action="append", required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--device", choices=("cuda", "cpu"), default="cuda")
    parser.add_argument("--seed", type=int, default=246_813)
    parser.add_argument("--exaggeration", type=float, default=0.5)
    parser.add_argument("--cfg-weight", type=float, default=0.5)
    parser.add_argument("--temperature", type=float, default=0.8)
    parser.add_argument("--speed", type=float, default=1.0)
    return parser.parse_args()


def set_seed(torch: object, seed: int) -> None:
    random.seed(seed)
    torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)


def main() -> int:
    args = parse_args()
    reference = args.reference.resolve()
    output_dir = args.output_dir.resolve()
    if not reference.is_file():
        raise FileNotFoundError(f"기준 음성을 찾지 못했습니다: {reference}")
    if not 0.0 <= args.exaggeration <= 2.0:
        raise ValueError("exaggeration은 0.0에서 2.0 사이여야 합니다.")
    if not 0.0 <= args.cfg_weight <= 1.0:
        raise ValueError("cfg-weight는 0.0에서 1.0 사이여야 합니다.")
    if not 0.5 <= args.speed <= 2.0:
        raise ValueError("speed는 0.5에서 2.0 사이여야 합니다.")

    import librosa
    import torch
    import torchaudio
    from chatterbox.mtl_tts import ChatterboxMultilingualTTS

    if args.device == "cuda" and not torch.cuda.is_available():
        raise RuntimeError("CUDA를 사용할 수 없어 Chatterbox GPU 시험을 시작하지 않았습니다.")

    output_dir.mkdir(parents=True, exist_ok=True)
    set_seed(torch, args.seed)
    if args.device == "cuda":
        torch.cuda.empty_cache()
        torch.cuda.reset_peak_memory_stats()

    started = time.perf_counter()
    model = ChatterboxMultilingualTTS.from_pretrained(device=args.device, t3_model="v3")
    model_loaded = time.perf_counter()
    model.prepare_conditionals(str(reference), exaggeration=args.exaggeration)
    conditioned = time.perf_counter()

    outputs = []
    for index, text in enumerate(args.text, start=1):
        set_seed(torch, args.seed + index - 1)
        item_started = time.perf_counter()
        wav = model.generate(
            text,
            language_id="ko",
            exaggeration=args.exaggeration,
            cfg_weight=args.cfg_weight,
            temperature=args.temperature,
        )
        if args.speed != 1.0:
            stretched = librosa.effects.time_stretch(
                wav.squeeze(0).detach().cpu().numpy(), rate=args.speed
            )
            wav = torch.from_numpy(stretched).unsqueeze(0)
        output_path = output_dir / f"chatterbox-{index}.wav"
        torchaudio.save(
            str(output_path),
            wav,
            model.sr,
            encoding="PCM_S",
            bits_per_sample=16,
        )
        item_finished = time.perf_counter()
        outputs.append(
            {
                "text": text,
                "audio_file": str(output_path),
                "sha256": sha256(output_path),
                "duration_seconds": round(wav.shape[-1] / model.sr, 4),
                "generation_seconds": round(item_finished - item_started, 3),
            }
        )

    finished = time.perf_counter()
    report = {
        "model": "Chatterbox Multilingual V3",
        "reference": str(reference),
        "reference_sha256": sha256(reference),
        "device": args.device,
        "seed": args.seed,
        "exaggeration": args.exaggeration,
        "cfg_weight": args.cfg_weight,
        "temperature": args.temperature,
        "speed": args.speed,
        "model_load_seconds": round(model_loaded - started, 3),
        "conditioning_seconds": round(conditioned - model_loaded, 3),
        "total_seconds": round(finished - started, 3),
        "cuda_peak_memory_mb": (
            round(torch.cuda.max_memory_allocated() / 1024 / 1024, 1)
            if args.device == "cuda"
            else 0.0
        ),
        "outputs": outputs,
        "checked_at": datetime.now(timezone.utc).isoformat(),
    }
    report_path = output_dir / "generation.json"
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
