from __future__ import annotations

import argparse
from pathlib import Path

import librosa
import torch
import torch.nn.functional as functional
from transformers import AutoFeatureExtractor, WavLMForXVector


MODEL_ID = "microsoft/wavlm-base-plus-sv"
SAMPLE_RATE = 16_000
WINDOW_SECONDS = 6


def audio_windows(path: Path, *, multiple: bool) -> list[torch.Tensor]:
    waveform, _ = librosa.load(path, sr=SAMPLE_RATE, mono=True)
    window_size = SAMPLE_RATE * WINDOW_SECONDS
    if len(waveform) < SAMPLE_RATE:
        return []
    if not multiple or len(waveform) <= window_size:
        return [torch.from_numpy(waveform)]
    return [
        torch.from_numpy(waveform[start : start + window_size])
        for start in range(0, len(waveform) - window_size + 1, window_size)
    ]


def embedding(
    waveform: torch.Tensor,
    extractor: AutoFeatureExtractor,
    model: WavLMForXVector,
    device: torch.device,
) -> torch.Tensor:
    inputs = extractor(
        waveform.numpy(),
        sampling_rate=SAMPLE_RATE,
        return_tensors="pt",
        padding=True,
    )
    with torch.inference_mode():
        result = model(**{key: value.to(device) for key, value in inputs.items()})
    return functional.normalize(result.embeddings.cpu(), dim=-1)[0]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("target", type=Path)
    parser.add_argument("voices", type=Path)
    args = parser.parse_args()

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    extractor = AutoFeatureExtractor.from_pretrained(MODEL_ID)
    model = WavLMForXVector.from_pretrained(MODEL_ID).to(device).eval()

    target_embeddings = [
        embedding(window, extractor, model, device)
        for window in audio_windows(args.target, multiple=True)
    ]
    if not target_embeddings:
        raise ValueError("Target audio is too short.")

    results: list[tuple[str, float, int]] = []
    for voice_dir in sorted(path for path in args.voices.iterdir() if path.is_dir()):
        references = sorted(voice_dir.glob("*/reference.wav"))
        reference_embeddings = [
            embedding(window, extractor, model, device)
            for reference in references
            for window in audio_windows(reference, multiple=False)
        ]
        if not reference_embeddings:
            continue
        scores = [
            float(torch.dot(target, reference))
            for target in target_embeddings
            for reference in reference_embeddings
        ]
        results.append((voice_dir.name, sum(scores) / len(scores), len(reference_embeddings)))

    for voice, score, references in sorted(results, key=lambda item: item[1], reverse=True):
        print(f"{voice}\t{score:.6f}\t{references}")


if __name__ == "__main__":
    main()
