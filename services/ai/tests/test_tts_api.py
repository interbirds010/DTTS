
import base64
import json

from fastapi.testclient import TestClient

from services.ai.app.main import app
from services.ai.app.tts.dependencies import get_tts_service
from services.ai.app.tts.errors import EngineConnectionError
from services.ai.app.tts.models import TtsRequest
from services.ai.app.tts.prompts import PromptRegistry
from services.ai.app.tts.voice_training import (
    TrainingSessionCreate,
    VoiceTrainingManager,
)
from services.ai.tests.wav_factory import make_wav


class RecordingService:
    def __init__(self) -> None:
        self.request: TtsRequest | None = None

    async def synthesize(self, request: TtsRequest) -> bytes:
        self.request = request
        return make_wav()

    async def engine_ready(self) -> bool:
        return True


class OfflineService:
    async def synthesize(self, request: TtsRequest) -> bytes:
        del request
        raise EngineConnectionError("engine offline")

    async def engine_ready(self) -> bool:
        return False


def test_tts_returns_wav_and_forwards_controls() -> None:
    service = RecordingService()
    app.dependency_overrides[get_tts_service] = lambda: service
    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/tts",
                json={
                    "text": " 반갑습니다. ",
                    "voice_id": "nari",
                    "emotion_id": "happy",
                    "emotion_strength": 1.0,
                    "speed": 1.25,
                },
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.headers["content-type"] == "audio/wav"
    assert response.headers["x-tts-emotion"] == "happy"
    assert response.headers["x-tts-voice"] == "nari"
    assert response.content.startswith(b"RIFF")
    assert service.request is not None
    assert service.request.text == "반갑습니다."
    assert service.request.voice_id == "nari"
    assert service.request.emotion_strength == 1.0
    assert service.request.speed == 1.25


def test_tts_normalizes_custom_voice_emotion() -> None:
    service = RecordingService()
    app.dependency_overrides[get_tts_service] = lambda: service
    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/tts",
                json={
                    "text": "개인 목소리 문장입니다.",
                    "voice_id": "custom-my-voice",
                    "emotion_id": "angry",
                },
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.headers["x-tts-emotion"] == "normal"
    assert service.request is not None
    assert service.request.emotion_id.value == "normal"


def test_tts_rejects_invalid_inputs() -> None:
    with TestClient(app) as client:
        blank = client.post("/api/tts", json={"text": "  "})
        speed = client.post("/api/tts", json={"text": "문장", "speed": 2.1})
        emotion = client.post("/api/tts", json={"text": "문장", "emotion_id": "excited"})
        strength = client.post("/api/tts", json={"text": "문장", "emotion_strength": 1.1})

    assert blank.status_code == 422
    assert speed.status_code == 422
    assert emotion.status_code == 422
    assert strength.status_code == 422


def test_tts_maps_engine_connection_error_to_503() -> None:
    app.dependency_overrides[get_tts_service] = lambda: OfflineService()
    try:
        with TestClient(app) as client:
            response = client.post("/api/tts", json={"text": "문장"})
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 503
    assert response.json()["detail"] == "engine offline"


def test_status_reports_ready_default_voice() -> None:
    app.dependency_overrides[get_tts_service] = lambda: RecordingService()
    try:
        with TestClient(app) as client:
            response = client.get("/api/tts/status")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    body = response.json()
    assert body["ready"] is True
    assert body["engine_ready"] is True
    assert body["prompts_ready"] is True
    assert body["default_voice_id"] == "nari"
    assert [
        voice_id
        for voice_id in body["available_voices"]
        if not voice_id.startswith("custom-")
    ] == [
        "nari",
        "ndoyoon",
        "nharam",
        "njia",
        "njihoon",
        "nminjun",
        "nseoa",
        "ntaeo",
        "nyuna",
    ]
    assert set(body["configured_emotions"]) == {"normal", "happy", "sad", "angry"}
    assert body["missing_emotions"] == []


def test_voices_lists_character_metadata() -> None:
    with TestClient(app) as client:
        response = client.get("/api/voices")

    assert response.status_code == 200
    voices = response.json()
    assert [
        voice["voice_id"]
        for voice in voices
        if not voice["voice_id"].startswith("custom-")
    ] == [
        "nari",
        "ndoyoon",
        "nharam",
        "njia",
        "njihoon",
        "nminjun",
        "nseoa",
        "ntaeo",
        "nyuna",
    ]

    by_id = {voice["voice_id"]: voice for voice in voices}
    assert by_id["nari"]["display_name"] == "아리"
    assert by_id["nari"]["gender"] == "female"
    assert {"dtts-original", "DTTS 오리지널"} <= set(by_id["nari"]["tags"])
    assert "신규" not in by_id["nari"]["tags"]

    for voice in voices:
        assert voice["language"] == "ko"
        assert voice["configured_emotions"] == [
            "normal",
            "happy",
            "sad",
            "angry",
        ]
        assert voice["missing_emotions"] == []


def test_custom_voice_api_registers_and_deletes_local_voice(tmp_path) -> None:
    previous_registry = app.state.prompt_registry
    previous_training_manager = app.state.voice_training_manager
    app.state.prompt_registry = PromptRegistry(tmp_path)
    app.state.voice_training_manager = VoiceTrainingManager(
        training_dir=tmp_path / "training",
        project_root=tmp_path,
        engine_python=tmp_path / "python.exe",
        prompts_dir=tmp_path,
    )
    try:
        with TestClient(app) as client:
            created = client.post(
                "/api/voices/custom",
                json={
                    "display_name": "테스트 목소리",
                    "prompt_text": "이 문장을 정확하게 읽었습니다.",
                    "audio_base64": base64.b64encode(
                        make_wav(frame_count=72_000)
                    ).decode("ascii"),
                    "consent_confirmed": True,
                },
            )
            voice_id = created.json()["voice"]["voice_id"]
            listed = client.get("/api/voices")
            deleted = client.delete(f"/api/voices/custom/{voice_id}")
    finally:
        app.state.prompt_registry = previous_registry
        app.state.voice_training_manager = previous_training_manager

    assert created.status_code == 201
    assert created.json()["duration_seconds"] == 3.0
    assert created.json()["voice"]["is_custom"] is True
    assert [voice["voice_id"] for voice in listed.json()] == [voice_id]
    assert deleted.status_code == 204


def test_custom_voice_api_deletes_linked_zero_shot_session(tmp_path) -> None:
    previous_registry = app.state.prompt_registry
    previous_training_manager = app.state.voice_training_manager
    registry = PromptRegistry(tmp_path / "prompts")
    training = VoiceTrainingManager(
        training_dir=tmp_path / "training",
        project_root=tmp_path,
        engine_python=tmp_path / "python.exe",
        prompts_dir=tmp_path / "prompts",
    )
    session = training.create(
        TrainingSessionCreate(display_name="삭제할 목소리", consent_confirmed=True)
    )
    session.status = "ready"
    session.voice_id = "custom-zero-shot-28fdac42a0f3"
    training._save(session)
    voice_dir = tmp_path / "prompts" / "voices" / session.voice_id
    voice_dir.mkdir(parents=True)
    (voice_dir / "voice.json").write_text(
        '{"display_name":"삭제할 목소리","is_custom":true,'
        '"training_kind":"zero_shot_v2pro","quality_verified":true,'
        '"user_approved":true}',
        encoding="utf-8",
    )
    app.state.prompt_registry = registry
    app.state.voice_training_manager = training
    try:
        with TestClient(app) as client:
            deleted = client.delete(f"/api/voices/custom/{session.voice_id}")
    finally:
        app.state.prompt_registry = previous_registry
        app.state.voice_training_manager = previous_training_manager

    assert deleted.status_code == 204
    assert not voice_dir.exists()
    assert not (tmp_path / "training" / session.session_id).exists()


def test_custom_voice_api_updates_only_display_name_atomically(tmp_path) -> None:
    previous_registry = app.state.prompt_registry
    app.state.prompt_registry = PromptRegistry(tmp_path)
    try:
        with TestClient(app) as client:
            created = client.post(
                "/api/voices/custom",
                json={
                    "display_name": "변경 전",
                    "prompt_text": "이 문장을 정확하게 읽었습니다.",
                    "audio_base64": base64.b64encode(
                        make_wav(frame_count=72_000)
                    ).decode("ascii"),
                    "consent_confirmed": True,
                },
            )
            voice_id = created.json()["voice"]["voice_id"]
            metadata_path = tmp_path / "voices" / voice_id / "voice.json"
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
            metadata["future_metadata"] = {"preserved": True}
            metadata_path.write_text(json.dumps(metadata), encoding="utf-8")

            updated = client.patch(
                f"/api/voices/custom/{voice_id}", json={"display_name": "  변경 후  "}
            )
    finally:
        app.state.prompt_registry = previous_registry

    saved = json.loads(metadata_path.read_text(encoding="utf-8"))
    assert updated.status_code == 200
    assert updated.json()["voice_id"] == voice_id
    assert updated.json()["display_name"] == "변경 후"
    assert saved["display_name"] == "변경 후"
    assert saved["future_metadata"] == {"preserved": True}
    assert not list(metadata_path.parent.glob(".voice.json.*.tmp"))


def test_custom_voice_api_rejects_invalid_name_and_builtin_update(tmp_path) -> None:
    previous_registry = app.state.prompt_registry
    registry = PromptRegistry(tmp_path)
    builtin_dir = tmp_path / "voices" / "builtin-voice"
    builtin_dir.mkdir(parents=True)
    (builtin_dir / "voice.json").write_text(
        '{"display_name":"기본 음성","is_custom":false}', encoding="utf-8"
    )
    app.state.prompt_registry = registry
    try:
        with TestClient(app) as client:
            empty = client.patch(
                "/api/voices/custom/custom-123456789abc", json={"display_name": "   "}
            )
            too_long = client.patch(
                "/api/voices/custom/custom-123456789abc",
                json={"display_name": "가" * 31},
            )
            builtin = client.patch(
                "/api/voices/custom/builtin-voice", json={"display_name": "새 이름"}
            )
    finally:
        app.state.prompt_registry = previous_registry

    assert empty.status_code == 422
    assert too_long.status_code == 422
    assert builtin.status_code == 400
    assert json.loads((builtin_dir / "voice.json").read_text(encoding="utf-8"))[
        "display_name"
    ] == "기본 음성"
