import json
from pathlib import Path

import pytest

from services.ai.scripts.train_personal_voice import Pipeline, TrainingCleanupError


def make_pipeline(tmp_path: Path) -> Pipeline:
    project_root = tmp_path / "project"
    session_dir = project_root / "storage" / "voice-training" / "training-abc123"
    prompts_dir = project_root / "services" / "ai" / "prompts"
    session_dir.mkdir(parents=True)
    prompts_dir.mkdir(parents=True)
    (session_dir / "session.json").write_text(
        json.dumps(
            {
                "session_id": "training-abc123",
                "display_name": "테스트 음성",
                "status": "training_gpt",
                "clips": [],
            }
        ),
        encoding="utf-8",
    )
    return Pipeline(project_root, session_dir, prompts_dir)


def add_preserved_session_artifacts(pipeline: Pipeline) -> tuple[Path, Path, list[Path]]:
    pipeline.models_dir.mkdir(parents=True)
    gpt = pipeline.models_dir / "final.ckpt"
    sovits = pipeline.models_dir / "final.pth"
    gpt.write_bytes(b"gpt-final")
    sovits.write_bytes(b"sovits-final")
    preserved = [
        pipeline.state_path,
        pipeline.session_dir / "clips" / "00.wav",
        pipeline.session_dir / "quality.json",
        pipeline.session_dir / "validation.wav",
        pipeline.log_path,
    ]
    preserved[1].parent.mkdir()
    for path in preserved[1:]:
        path.write_bytes(b"preserve")
    return gpt, sovits, preserved


def test_cleanup_removes_only_regenerable_engine_intermediates(tmp_path: Path) -> None:
    pipeline = make_pipeline(tmp_path)
    gpt, sovits, preserved = add_preserved_session_artifacts(pipeline)
    checkpoint = pipeline.exp_dir / "logs_s1_v4" / "ckpt" / "epoch=7.ckpt"
    checkpoint.parent.mkdir(parents=True)
    checkpoint.write_bytes(b"intermediate-gpt")
    generator = pipeline.exp_dir / "logs_s2_v4_lora_32" / "G_latest.pth"
    generator.parent.mkdir(parents=True)
    generator.write_bytes(b"intermediate-sovits")
    features = pipeline.exp_dir / "4-cnhubert" / "00.wav.pt"
    features.parent.mkdir(parents=True)
    features.write_bytes(b"features")

    cleaned = pipeline.cleanup_training_intermediates(gpt, sovits)

    assert cleaned is True
    assert not pipeline.exp_dir.exists()
    assert gpt.read_bytes() == b"gpt-final"
    assert sovits.read_bytes() == b"sovits-final"
    assert all(path.exists() for path in preserved)
    report = json.loads(
        (pipeline.session_dir / "training-cleanup.json").read_text(encoding="utf-8")
    )
    assert report["removed_engine_log_dir"] == "logs/dtts_abc123"
    assert report["removed_bytes"] == len(b"intermediate-gptintermediate-sovitsfeatures")
    assert report["preserved_models"] == ["models/final.ckpt", "models/final.pth"]


def test_cleanup_preserves_resume_checkpoints_until_both_final_models_exist(
    tmp_path: Path,
) -> None:
    pipeline = make_pipeline(tmp_path)
    pipeline.models_dir.mkdir(parents=True)
    sovits = pipeline.models_dir / "final.pth"
    sovits.write_bytes(b"sovits-final")
    missing_gpt = pipeline.models_dir / "final.ckpt"
    resumable = pipeline.exp_dir / "logs_s1_v4" / "ckpt" / "epoch=3.ckpt"
    resumable.parent.mkdir(parents=True)
    resumable.write_bytes(b"resume")

    cleaned = pipeline.cleanup_training_intermediates(missing_gpt, sovits)

    assert cleaned is False
    assert resumable.read_bytes() == b"resume"
    assert not (pipeline.session_dir / "training-cleanup.json").exists()


def test_cleanup_rejects_any_engine_log_path_outside_exact_session_directory(
    tmp_path: Path,
) -> None:
    pipeline = make_pipeline(tmp_path)
    gpt, sovits, _ = add_preserved_session_artifacts(pipeline)
    unrelated = pipeline.engine_root / "logs" / "dtts_someone_else"
    unrelated.mkdir(parents=True)
    (unrelated / "checkpoint.pth").write_bytes(b"do-not-delete")
    pipeline.exp_dir = unrelated

    with pytest.raises(TrainingCleanupError, match="세션 경계"):
        pipeline.cleanup_training_intermediates(gpt, sovits)

    assert (unrelated / "checkpoint.pth").read_bytes() == b"do-not-delete"
