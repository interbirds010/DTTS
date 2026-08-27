class TtsError(Exception):
    """Base exception for expected TTS failures."""


class PromptNotReadyError(TtsError):
    pass


class EngineConnectionError(TtsError):
    pass


class EngineResponseError(TtsError):
    pass
