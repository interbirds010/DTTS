from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status

from .custom_voices import CustomVoiceError, CustomVoiceManager
from .dependencies import get_tts_service
from .errors import EngineConnectionError, EngineResponseError, PromptNotReadyError
from .models import (
    CustomVoiceCreate,
    CustomVoiceResult,
    CustomVoiceUpdate,
    TtsRequest,
    TtsStatus,
    VoiceId,
    VoiceSummary,
)
from .prompts import PromptRegistry
from .service import TtsService
from .voice_training import (
    TrainingClipCreate,
    TrainingSession,
    TrainingSessionCreate,
    VoiceTrainingError,
    VoiceTrainingManager,
)

router = APIRouter(prefix="/api", tags=["tts"])


@router.post(
    "/tts",
    response_class=Response,
    responses={
        200: {"content": {"audio/wav": {}}, "description": "Generated WAV audio"},
        503: {"description": "Emotion prompt or GPT-SoVITS is not ready"},
    },
)
async def synthesize(
    body: TtsRequest,
    service: Annotated[TtsService, Depends(get_tts_service)],
) -> Response:
    try:
        audio = await service.synthesize(body)
    except PromptNotReadyError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc
    except EngineConnectionError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc
    except EngineResponseError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc

    return Response(
        content=audio,
        media_type="audio/wav",
        headers={
            "Cache-Control": "no-store",
            "Content-Disposition": 'inline; filename="sentence.wav"',
            "X-TTS-Emotion": body.emotion_id.value,
            "X-TTS-Voice": body.voice_id,
        },
    )


@router.get("/voices", response_model=list[VoiceSummary])
def voices(request: Request) -> list[VoiceSummary]:
    registry: PromptRegistry = request.app.state.prompt_registry
    return registry.list_voices()


@router.post("/voices/custom", response_model=CustomVoiceResult, status_code=201)
def create_custom_voice(body: CustomVoiceCreate, request: Request) -> CustomVoiceResult:
    registry: PromptRegistry = request.app.state.prompt_registry
    try:
        voice, duration = CustomVoiceManager(registry).create(body)
    except CustomVoiceError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return CustomVoiceResult(voice=voice, duration_seconds=duration)


@router.delete("/voices/custom/{voice_id}", status_code=204)
def delete_custom_voice(voice_id: VoiceId, request: Request) -> Response:
    registry: PromptRegistry = request.app.state.prompt_registry
    try:
        training_manager = _training_manager(request)
        linked_session = training_manager.find_by_voice_id(voice_id)
        if linked_session:
            training_manager.delete(linked_session.session_id)
        else:
            CustomVoiceManager(registry).delete(voice_id)
    except (CustomVoiceError, VoiceTrainingError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return Response(status_code=204)


@router.patch("/voices/custom/{voice_id}", response_model=VoiceSummary)
def update_custom_voice(
    voice_id: VoiceId, body: CustomVoiceUpdate, request: Request
) -> VoiceSummary:
    registry: PromptRegistry = request.app.state.prompt_registry
    try:
        return CustomVoiceManager(registry).update_display_name(voice_id, body)
    except CustomVoiceError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


def _training_manager(request: Request) -> VoiceTrainingManager:
    return request.app.state.voice_training_manager


@router.post("/voice-training/sessions", response_model=TrainingSession, status_code=201)
def create_training_session(body: TrainingSessionCreate, request: Request) -> TrainingSession:
    try:
        return _training_manager(request).create(body)
    except VoiceTrainingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/voice-training/sessions", response_model=list[TrainingSession])
def list_training_sessions(request: Request) -> list[TrainingSession]:
    return _training_manager(request).list()


@router.get("/voice-training/sessions/{session_id}", response_model=TrainingSession)
def get_training_session(session_id: str, request: Request) -> TrainingSession:
    try:
        return _training_manager(request).get(session_id)
    except VoiceTrainingError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.put("/voice-training/sessions/{session_id}/clips/{index}", response_model=TrainingSession)
def save_training_clip(
    session_id: str, index: int, body: TrainingClipCreate, request: Request
) -> TrainingSession:
    try:
        return _training_manager(request).save_clip(session_id, index, body)
    except VoiceTrainingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/voice-training/sessions/{session_id}/start", response_model=TrainingSession)
def start_training(session_id: str, request: Request) -> TrainingSession:
    try:
        return _training_manager(request).start(session_id)
    except VoiceTrainingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/voice-training/sessions/{session_id}/validation-audio")
def get_training_validation_audio(session_id: str, request: Request) -> Response:
    try:
        audio = _training_manager(request).validation_audio(session_id)
    except VoiceTrainingError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return Response(
        content=audio,
        media_type="audio/wav",
        headers={"Cache-Control": "no-store", "Content-Disposition": "inline"},
    )


@router.post("/voice-training/sessions/{session_id}/approve", response_model=TrainingSession)
def approve_training_voice(session_id: str, request: Request) -> TrainingSession:
    try:
        return _training_manager(request).approve(session_id)
    except VoiceTrainingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/voice-training/sessions/{session_id}/revalidate", response_model=TrainingSession)
def revalidate_training_voice(session_id: str, request: Request) -> TrainingSession:
    try:
        return _training_manager(request).revalidate(session_id)
    except VoiceTrainingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/voice-training/sessions/{session_id}", status_code=204)
def delete_training_session(session_id: str, request: Request) -> Response:
    try:
        _training_manager(request).delete(session_id)
    except VoiceTrainingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return Response(status_code=204)


@router.get("/tts/status", response_model=TtsStatus)
async def tts_status(
    request: Request,
    service: Annotated[TtsService, Depends(get_tts_service)],
) -> TtsStatus:
    settings = request.app.state.settings
    configured, missing = request.app.state.prompt_registry.readiness(
        settings.tts_default_voice_id
    )
    available_voices = [
        voice.voice_id for voice in request.app.state.prompt_registry.list_voices()
    ]
    engine_ready = await service.engine_ready()
    prompts_ready = not missing
    return TtsStatus(
        engine="hybrid-gpt-sovits-chatterbox-v3",
        engine_url=settings.gpt_sovits_api_url,
        ready=engine_ready and prompts_ready,
        engine_ready=engine_ready,
        prompts_ready=prompts_ready,
        default_voice_id=settings.tts_default_voice_id,
        available_voices=available_voices,
        configured_emotions=configured,
        missing_emotions=missing,
    )
