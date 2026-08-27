from __future__ import annotations

import argparse
import importlib.util
import json
import zipfile
from pathlib import Path

import torch

SLOT_NAMES = ("reference.wav", "auxiliary-1.wav", "auxiliary-2.wav")


def load_speaker_tools(script_dir: Path):
    module_path = script_dir / "compare-speaker-embeddings.py"
    spec = importlib.util.spec_from_file_location("speaker_compare", module_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not load speaker comparison tools: {module_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_transcripts(label_root: Path) -> dict[str, str]:
    transcripts: dict[str, str] = {}
    for archive_path in sorted(label_root.glob("TL_*.zip")):
        with zipfile.ZipFile(archive_path) as archive:
            for entry in archive.infolist():
                if not entry.filename.lower().endswith(".json"):
                    continue
                items = json.loads(archive.read(entry).decode("utf-8-sig"))
                for item in items:
                    for sentence in item.get("sentences", []):
                        piece = sentence.get("voice_piece", {})
                        filename = str(piece.get("filename", ""))
                        text = str(piece.get("tr", "")).strip()
                        if filename and text:
                            transcripts[filename] = text
    return transcripts


def load_emotion_transcripts(archive_path: Path) -> dict[str, str]:
    transcripts: dict[str, str] = {}
    with zipfile.ZipFile(archive_path) as archive:
        for entry in archive.infolist():
            if "/txt/" not in entry.filename or not entry.filename.lower().endswith(".txt"):
                continue
            text = archive.read(entry).decode("utf-8-sig").strip()
            if text:
                transcripts[Path(entry.filename).stem] = text
    return transcripts


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Keep emotion prompts close to each voice's normal identity reference."
    )
    parser.add_argument("voices", type=Path)
    parser.add_argument("label_root", type=Path)
    parser.add_argument("--emotion-zip", type=Path)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()

    tools = load_speaker_tools(Path(__file__).resolve().parent)
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    extractor = tools.AutoFeatureExtractor.from_pretrained(tools.MODEL_ID)
    model = tools.WavLMForXVector.from_pretrained(tools.MODEL_ID).to(device).eval()
    transcripts = load_transcripts(args.label_root) if args.apply else {}
    if args.apply and args.emotion_zip:
        transcripts.update(load_emotion_transcripts(args.emotion_zip))

    def embed(path: Path) -> torch.Tensor:
        windows = tools.audio_windows(path, multiple=False)
        if not windows:
            raise ValueError(f"Audio is too short: {path}")
        return tools.embedding(windows[0], extractor, model, device)

    print("voice\temotion\tselected\tsimilarity\tchanged")
    for voice_dir in sorted(path for path in args.voices.iterdir() if path.is_dir()):
        anchor_path = voice_dir / "normal" / "reference.wav"
        if not anchor_path.is_file():
            continue
        anchor = embed(anchor_path)

        for emotion_dir in sorted(path for path in voice_dir.iterdir() if path.is_dir()):
            if emotion_dir.name == "normal":
                continue
            slots = [emotion_dir / name for name in SLOT_NAMES]
            if not all(path.is_file() for path in slots):
                continue
            scored = sorted(
                ((float(torch.dot(anchor, embed(path))), path) for path in slots),
                key=lambda item: item[0],
                reverse=True,
            )
            selected_score, selected_path = scored[0]
            changed = selected_path.name != "reference.wav"
            print(
                f"{voice_dir.name}\t{emotion_dir.name}\t{selected_path.name}"
                f"\t{selected_score:.4f}\t{'yes' if changed else 'no'}"
            )
            if not args.apply or not changed:
                continue

            config_path = emotion_dir / "prompt.json"
            config = json.loads(config_path.read_text(encoding="utf-8-sig"))
            source_ids = list(config.get("source_ids", []))
            if len(source_ids) != len(SLOT_NAMES):
                print(f"skip\t{voice_dir.name}/{emotion_dir.name}\tinvalid source_ids")
                continue

            source_by_name = dict(zip(SLOT_NAMES, source_ids, strict=True))
            selected_source = source_by_name[selected_path.name]
            selected_text = transcripts.get(selected_source)
            if not selected_text:
                print(f"skip\t{voice_dir.name}/{emotion_dir.name}\tmissing transcript")
                continue

            audio_by_name = {path.name: path.read_bytes() for path in slots}
            ordered_names = [path.name for _, path in scored]
            for destination_name, source_name in zip(SLOT_NAMES, ordered_names, strict=True):
                (emotion_dir / destination_name).write_bytes(audio_by_name[source_name])
            config["source_ids"] = [source_by_name[name] for name in ordered_names]
            config["prompt_text"] = selected_text
            config_path.write_text(
                json.dumps(config, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )


if __name__ == "__main__":
    main()
