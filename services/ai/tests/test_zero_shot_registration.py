import wave
from pathlib import Path

import pytest

from services.ai.app.tts.speaker_identity import required_speaker_similarity
from services.ai.scripts.train_personal_voice import (
    MANUAL_REVIEW_MIN_SPEAKER_SIMILARITY,
    Pipeline,
    boundary_words_match,
    inspect_wav_quality,
    quality_ranked_auxiliary_indexes,
    reference_rank,
    select_identity_candidate,
    similarity,
    speaker_review_outcome,
    summarize_candidate_probes,
)
from services.ai.tests.wav_factory import make_wav


def test_chatterbox_registration_profile_records_real_engine(tmp_path: Path) -> None:
    project_root = tmp_path / "project"
    session_dir = project_root / "storage" / "voice-training" / "training-chatterbox"
    prompts_dir = project_root / "services" / "ai" / "prompts"
    session_dir.mkdir(parents=True)
    prompts_dir.mkdir(parents=True)
    (session_dir / "session.json").write_text(
        '{"session_id":"training-chatterbox","display_name":"내 목소리",'
        '"engine":"chatterbox-multilingual-v3","clips":[]}',
        encoding="utf-8",
    )

    metadata = Pipeline(project_root, session_dir, prompts_dir)._voice_metadata(137_541)

    assert metadata["engine"] == "chatterbox-multilingual-v3"
    assert metadata["training_kind"] == "chatterbox_zero_shot_v3"
    assert metadata["model_family"] is None
    assert metadata["inference_seed"] == 137_541


def test_validation_requires_exact_first_and_last_words() -> None:
    expected = "새로운 안내를 처음부터 마지막까지 또렷하게 읽겠습니다."

    assert similarity(expected, "새로운 안내를 처음부터 마지막까지 또렷하게 읽겠습니다") == 1
    assert boundary_words_match(expected, "새로운 안내를 처음부터 마지막까지 또렷하게 읽겠습니다")
    assert not boundary_words_match(expected, "안내를 처음부터 마지막까지 또렷하게 읽겠습니다")
    assert not boundary_words_match(expected, "새로운 안내를 처음부터 마지막까지 또렷하게 읽어요")


def test_reference_quality_inspection_and_ranking(tmp_path: Path) -> None:
    good_path = tmp_path / "good.wav"
    short_path = tmp_path / "short.wav"
    good_path.write_bytes(make_wav(frame_count=168_000))
    short_path.write_bytes(make_wav(frame_count=120_000))

    good = inspect_wav_quality(good_path)
    short = inspect_wav_quality(short_path)

    assert good["duration_seconds"] == 7
    assert short["duration_seconds"] == 5
    assert good["clipped_ratio"] == 0
    assert reference_rank({"quality_score": 0.98}, good) > reference_rank(
        {"quality_score": 0.91}, short
    )
    with wave.open(str(good_path), "rb") as source:
        assert source.getsampwidth() == 2


def test_speaker_threshold_is_absolute_and_relative() -> None:
    assert required_speaker_similarity(0.90) == 0.75
    assert required_speaker_similarity(0.95) == pytest.approx(0.77)
    assert required_speaker_similarity(0.60) == 0.75


def test_speaker_similarity_boundary_requires_explicit_user_review() -> None:
    assert speaker_review_outcome(0.75, 0.75) == "automatic"
    assert speaker_review_outcome(0.73, 0.75) == "manual_review"
    assert (
        speaker_review_outcome(MANUAL_REVIEW_MIN_SPEAKER_SIMILARITY, 0.75)
        == "manual_review"
    )
    assert speaker_review_outcome(0.6999, 0.75) == "blocked"


def test_candidate_selection_requires_pronunciation_then_prefers_identity() -> None:
    selected = select_identity_candidate(
        [
            {
                "reference_index": 0,
                "pronunciation_score": 0.91,
                "boundary_words_match": True,
                "speaker_similarity": 0.95,
            },
            {
                "reference_index": 2,
                "pronunciation_score": 1.0,
                "boundary_words_match": True,
                "speaker_similarity": 0.99,
                "all_prompts_checked": False,
            },
            {
                "reference_index": 3,
                "pronunciation_score": 0.96,
                "boundary_words_match": True,
                "speaker_similarity": 0.79,
            },
            {
                "reference_index": 1,
                "pronunciation_score": 0.99,
                "boundary_words_match": False,
                "speaker_similarity": 0.88,
            },
        ]
    )

    assert selected["reference_index"] == 3


def test_candidate_probe_summary_uses_weakest_sentence() -> None:
    summary = summarize_candidate_probes(
        [
            {
                "pronunciation_score": 1.0,
                "speaker_similarity": 0.82,
                "boundary_words_match": True,
            },
            {
                "pronunciation_score": 0.96,
                "speaker_similarity": 0.76,
                "boundary_words_match": False,
            },
        ]
    )

    assert summary == {
        "pronunciation_score": 0.96,
        "speaker_similarity": 0.76,
        "boundary_words_match": False,
    }


def test_auxiliary_selection_keeps_reference_quality_order() -> None:
    ranked = [{"index": 0}, {"index": 3}, {"index": 1}, {"index": 2}]

    assert quality_ranked_auxiliary_indexes(ranked, primary_index=3) == [0, 1]
    assert quality_ranked_auxiliary_indexes(ranked, primary_index=0) == [3, 1]
