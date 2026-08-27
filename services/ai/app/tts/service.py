from .engine import TtsEngine
from .models import TtsRequest
from .prompts import PromptRegistry


class TtsService:
    def __init__(self, engine: TtsEngine, prompts: PromptRegistry) -> None:
        self._engine = engine
        self._prompts = prompts

    async def synthesize(self, request: TtsRequest) -> bytes:
        prompt = self._prompts.resolve(request.voice_id, request.emotion_id)
        return await self._engine.synthesize(request, prompt)

    async def engine_ready(self) -> bool:
        return await self._engine.healthcheck()
