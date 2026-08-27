from typing import cast

from fastapi import Request

from .service import TtsService


def get_tts_service(request: Request) -> TtsService:
    return cast(TtsService, request.app.state.tts_service)
