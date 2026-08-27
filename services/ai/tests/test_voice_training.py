import base64
import json
import wave
from io import BytesIO
from pathlib import Path
from struct import pack

import pytest

from services.ai.app.tts.voice_training import (
    TRAINING_PROMPTS,
    TrainingClipCreate,
    TrainingSessionCreate,
    VoiceTrainingError,
    VoiceTrainingManager,
)
from services.ai.tests.wav_factory import make_wav


def manager(tmp_path: Path) -> VoiceTrainingManager:
    engine_python = tmp_path / "python.exe"
    engine_python.write_bytes(b"")
    return VoiceTrainingManager(
        training_dir=tmp_path / "training",
        project_root=tmp_path,
        engine_python=engine_python,
        prompts_dir=tmp_path / "prompts",
    )


def test_guided_registration_requires_consent_and_creates_prompts(tmp_path: Path) -> None:
    training = manager(tmp_path)
    with pytest.raises(VoiceTrainingError, match="사용 허가"):
        training.create(TrainingSessionCreate(display_name="내 목소리", consent_confirmed=False))

    session = training.create(
        TrainingSessionCreate(display_name="내 목소리", consent_confirmed=True)
    )

    assert session.status == "recording"
    assert [clip.prompt_text for clip in session.clips] == TRAINING_PROMPTS
    assert len(TRAINING_PROMPTS) == 4
    assert session.minimum_duration_seconds == 24
    assert len(training.list()) == 1


def test_guided_training_saves_clips_and_enforces_clean_speech_duration(tmp_path: Path) -> None:
    training = manager(tmp_path)
    session = training.create(
        TrainingSessionCreate(display_name="내 목소리", consent_confirmed=True)
    )
    five_seconds = TrainingClipCreate(
        audio_base64=base64.b64encode(make_wav(frame_count=120_000)).decode("ascii")
    )
    for index in range(len(TRAINING_PROMPTS)):
        session = training.save_clip(session.session_id, index, five_seconds)

    assert session.total_duration_seconds == 20
    assert all(clip.recorded for clip in session.clips)
    with pytest.raises(VoiceTrainingError, match="24초"):
        training.start(session.session_id)

    eight_seconds = TrainingClipCreate(
        audio_base64=base64.b64encode(make_wav(frame_count=192_000)).decode("ascii")
    )
    session = training.save_clip(session.session_id, 0, eight_seconds)
    assert session.total_duration_seconds == 23


def test_guided_training_trims_silence_and_normalizes_saved_clip(tmp_path: Path) -> None:
    training = manager(tmp_path)
    session = training.create(
        TrainingSessionCreate(display_name="내 목소리", consent_confirmed=True)
    )
    sample_rate = 24_000
    samples = [0] * sample_rate + [1_000] * (sample_rate * 4) + [0] * sample_rate
    output = BytesIO()
    with wave.open(output, "wb") as wav_file:
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(sample_rate)
        wav_file.writeframes(b"".join(pack("<h", sample) for sample in samples))

    session = training.save_clip(
        session.session_id,
        0,
        TrainingClipCreate(audio_base64=base64.b64encode(output.getvalue()).decode("ascii")),
    )

    assert session.clips[0].duration_seconds == pytest.approx(4.3, abs=0.03)
    assert session.clips[0].quality_status == "unchecked"
    saved = tmp_path / "training" / session.session_id / "clips" / "00.wav"
    with wave.open(str(saved), "rb") as wav_file:
        saved_samples = wav_file.readframes(wav_file.getnframes())
        assert wav_file.getnframes() == pytest.approx(sample_rate * 4.3, abs=2)
    assert max(abs(value) for value in memoryview(saved_samples).cast("h")) >= 3_700


def test_guided_training_rejects_short_clip(tmp_path: Path) -> None:
    training = manager(tmp_path)
    session = training.create(
        TrainingSessionCreate(display_name="내 목소리", consent_confirmed=True)
    )
    request = TrainingClipCreate(
        audio_base64=base64.b64encode(make_wav(frame_count=48_000)).decode("ascii")
    )
    with pytest.raises(VoiceTrainingError, match="4초에서 15초"):
        training.save_clip(session.session_id, 0, request)


def test_pending_review_requires_quality_check_before_approval(tmp_path: Path) -> None:
    training = manager(tmp_path)
    session = training.create(
        TrainingSessionCreate(display_name="내 목소리", consent_confirmed=True)
    )
    session.status = "pending_review"
    session.voice_id = "custom-zero-shot-test"
    training._save(session)
    voice_dir = tmp_path / "prompts" / "voices" / session.voice_id
    voice_dir.mkdir(parents=True)
    (voice_dir / "voice.json").write_text(
        '{"display_name":"내 목소리","training_kind":"zero_shot_v2pro",'
        '"quality_verified":false,"user_approved":false}',
        encoding="utf-8",
    )
    with pytest.raises(VoiceTrainingError, match="품질 검사"):
        training.approve(session.session_id)

    (voice_dir / "voice.json").write_text(
        '{"display_name":"내 목소리","training_kind":"zero_shot_v2pro",'
        '"quality_verified":true,"pronunciation_score":0.96,'
        '"speaker_similarity":0.81,"user_approved":false}',
        encoding="utf-8",
    )
    approved = training.approve(session.session_id)

    assert approved.status == "ready"
    assert '"user_approved": true' in (voice_dir / "voice.json").read_text(encoding="utf-8")


def test_approved_chatterbox_profile_keeps_v3_engine_metadata(tmp_path: Path) -> None:
    training = manager(tmp_path)
    session = training.create(
        TrainingSessionCreate(
            display_name="Chatterbox 목소리",
            consent_confirmed=True,
            engine="chatterbox-multilingual-v3",
        )
    )
    session.status = "pending_review"
    session.voice_id = "custom-chatterbox-test"
    training._save(session)
    voice_dir = tmp_path / "prompts" / "voices" / session.voice_id
    voice_dir.mkdir(parents=True)
    (voice_dir / "voice.json").write_text(
        json.dumps(
            {
                "display_name": "Chatterbox 목소리",
                "training_kind": "chatterbox_zero_shot_v3",
                "engine": "chatterbox-multilingual-v3",
                "quality_verified": True,
                "pronunciation_score": 0.96,
                "speaker_similarity": 0.81,
                "user_approved": False,
            }
        ),
        encoding="utf-8",
    )

    approved = training.approve(session.session_id)
    metadata = json.loads((voice_dir / "voice.json").read_text(encoding="utf-8"))

    assert approved.status == "ready"
    assert approved.engine == "chatterbox-multilingual-v3"
    assert metadata["engine"] == "chatterbox-multilingual-v3"
    assert metadata["training_kind"] == "chatterbox_zero_shot_v3"
    assert metadata["user_approved"] is True


def test_boundary_similarity_requires_valid_quality_report_and_user_approval(
    tmp_path: Path,
) -> None:
    training = manager(tmp_path)
    session = training.create(
        TrainingSessionCreate(display_name="경계 목소리", consent_confirmed=True)
    )
    session.status = "pending_review"
    session.voice_id = "custom-zero-shot-boundary"
    session.speaker_similarity = 0.73
    session.speaker_similarity_threshold = 0.75
    session.manual_review_required = True
    training._save(session)
    voice_dir = tmp_path / "prompts" / "voices" / session.voice_id
    voice_dir.mkdir(parents=True)
    voice_path = voice_dir / "voice.json"
    voice_path.write_text(
        '{"display_name":"경계 목소리","training_kind":"zero_shot_v2pro",'
        '"quality_verified":false,"manual_review_eligible":true,'
        '"pronunciation_score":0.96,"speaker_similarity":0.73,"user_approved":false}',
        encoding="utf-8",
    )
    quality_path = tmp_path / "training" / session.session_id / "quality.json"
    quality_path.write_text(
        '{"verified":false,"manual_review_eligible":true,'
        '"reference_quality_verified":true,"results":['
        '{"pronunciation_score":0.96,"speaker_similarity":0.73,'
        '"boundary_words_match":true},'
        '{"pronunciation_score":0.97,"speaker_similarity":0.74,'
        '"boundary_words_match":true},'
        '{"pronunciation_score":0.95,"speaker_similarity":0.72,'
        '"boundary_words_match":true}]}',
        encoding="utf-8",
    )

    approved = training.approve(session.session_id)

    metadata = voice_path.read_text(encoding="utf-8")
    assert approved.status == "ready"
    assert '"quality_verified": false' in metadata
    assert '"manual_review_approved_at":' in metadata


@pytest.mark.parametrize(
    ("pronunciation_score", "speaker_similarity", "boundary_words_match"),
    [(0.91, 0.73, True), (0.96, 0.69, True), (0.96, 0.73, False)],
)
def test_manual_review_never_bypasses_pronunciation_identity_or_boundary_gate(
    tmp_path: Path,
    pronunciation_score: float,
    speaker_similarity: float,
    boundary_words_match: bool,
) -> None:
    training = manager(tmp_path)
    session = training.create(
        TrainingSessionCreate(display_name="차단 목소리", consent_confirmed=True)
    )
    session.status = "pending_review"
    session.voice_id = "custom-zero-shot-blocked"
    training._save(session)
    voice_dir = tmp_path / "prompts" / "voices" / session.voice_id
    voice_dir.mkdir(parents=True)
    (voice_dir / "voice.json").write_text(
        '{"display_name":"차단 목소리","training_kind":"zero_shot_v2pro",'
        '"quality_verified":false,"manual_review_eligible":true,'
        f'"pronunciation_score":{pronunciation_score},'
        f'"speaker_similarity":{speaker_similarity},"user_approved":false}}',
        encoding="utf-8",
    )
    quality_path = tmp_path / "training" / session.session_id / "quality.json"
    quality_path.write_text(
        '{"verified":false,"manual_review_eligible":true,'
        '"reference_quality_verified":true,"results":['
        f'{{"pronunciation_score":{pronunciation_score},'
        f'"speaker_similarity":{speaker_similarity},'
        f'"boundary_words_match":{str(boundary_words_match).lower()}}},'
        f'{{"pronunciation_score":{pronunciation_score},'
        f'"speaker_similarity":{speaker_similarity},'
        f'"boundary_words_match":{str(boundary_words_match).lower()}}},'
        f'{{"pronunciation_score":{pronunciation_score},'
        f'"speaker_similarity":{speaker_similarity},'
        f'"boundary_words_match":{str(boundary_words_match).lower()}}}]}}',
        encoding="utf-8",
    )

    with pytest.raises(VoiceTrainingError, match="품질 검사"):
        training.approve(session.session_id)


def test_validation_audio_is_only_available_for_reviewable_session(tmp_path: Path) -> None:
    training = manager(tmp_path)
    session = training.create(
        TrainingSessionCreate(display_name="내 목소리", consent_confirmed=True)
    )
    with pytest.raises(VoiceTrainingError, match="시험 음성"):
        training.validation_audio(session.session_id)

    session.status = "pending_review"
    training._save(session)
    expected = make_wav(frame_count=24_000)
    (tmp_path / "training" / session.session_id / "validation.wav").write_bytes(expected)

    assert training.validation_audio(session.session_id) == expected


def test_pending_review_can_be_revalidated_without_deleting_old_profile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    training = manager(tmp_path)
    session = training.create(
        TrainingSessionCreate(display_name="내 목소리", consent_confirmed=True)
    )
    session.status = "pending_review"
    session.voice_id = "custom-zero-shot-old"
    training._save(session)
    voice_dir = tmp_path / "prompts" / "voices" / session.voice_id
    voice_dir.mkdir(parents=True)
    (voice_dir / "voice.json").write_text(
        '{"display_name":"내 목소리","training_kind":"zero_shot_v4",'
        '"quality_verified":true,"user_approved":false}',
        encoding="utf-8",
    )
    session_dir = tmp_path / "training" / session.session_id
    (session_dir / "quality.json").write_text('{"score":0.96}', encoding="utf-8")

    monkeypatch.setattr(training, "start", lambda session_id: training.get(session_id))
    queued = training.revalidate(session.session_id)

    assert queued.status == "failed"
    assert queued.voice_id is None
    assert not voice_dir.exists()
    quarantined = list(
        (tmp_path / "training" / session.session_id / "quarantine").glob(
            "custom-zero-shot-old-before-revalidation-*"
        )
    )
    assert len(quarantined) == 1
    assert (quarantined[0] / "voice.json").is_file()
    archived_quality = list(
        (session_dir / "revalidation-archive").glob("*/quality.json")
    )
    assert len(archived_quality) == 1
