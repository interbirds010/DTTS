from enum import Enum
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints, model_validator


class EmotionId(str, Enum):
    NORMAL = "normal"
    HAPPY = "happy"
    SAD = "sad"
    ANGRY = "angry"


TtsText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
VoiceId = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=64,
        pattern=r"^[a-z0-9][a-z0-9_-]*$",
    ),
]


class TtsRequest(BaseModel):
    text: TtsText
    voice_id: VoiceId = "nari"
    emotion_id: EmotionId = EmotionId.NORMAL
    emotion_strength: float = Field(default=0.7, ge=0.0, le=1.0)
    speed: float = Field(default=1.0, ge=0.5, le=2.0)

    @model_validator(mode="after")
    def normalize_custom_voice_emotion(self) -> "TtsRequest":
        if self.voice_id.startswith("custom-"):
            self.emotion_id = EmotionId.NORMAL
        return self


class PromptConfig(BaseModel):
    prompt_text: str = ""
    prompt_lang: str = "ko"
    reference_file: str = "reference.wav"
    auxiliary_files: list[str] = Field(default_factory=list)
    source_ids: list[str] = Field(default_factory=list)


class ChatterboxEmotionProfile(BaseModel):
    inference_seed: int = Field(ge=0, le=4_294_967_295)
    exaggeration: float = Field(ge=0.0, le=2.0)
    cfg_weight: float = Field(ge=0.0, le=1.0)
    temperature: float = Field(ge=0.05, le=2.0)
    speed_multiplier: float = Field(default=1.0, ge=0.5, le=2.0)


class VoiceConfig(BaseModel):
    display_name: str
    description: str = ""
    language: str = "ko"
    gender: str | None = None
    tags: list[str] = Field(default_factory=list)
    is_custom: bool = False
    created_at: str | None = None
    training_kind: str | None = None
    engine: Literal["gpt-sovits", "chatterbox-multilingual-v3"] | None = None
    conditioning_mode: Literal["reference", "builtin"] = "reference"
    supported_emotions: list[EmotionId] | None = None
    chatterbox_exaggeration: float | None = Field(default=None, ge=0.0, le=2.0)
    chatterbox_cfg_weight: float | None = Field(default=None, ge=0.0, le=1.0)
    chatterbox_temperature: float | None = Field(default=None, ge=0.05, le=2.0)
    chatterbox_emotion_profiles: dict[EmotionId, ChatterboxEmotionProfile] = Field(
        default_factory=dict
    )
    model_family: Literal["v2", "v2pro", "v2pro_plus", "v4"] | None = None
    quality_verified: bool | None = None
    quality_score: float | None = None
    pronunciation_score: float | None = None
    speaker_similarity: float | None = None
    quality_checked_at: str | None = None
    user_approved: bool | None = None
    manual_review_eligible: bool | None = None
    manual_review_approved_at: str | None = None
    speaker_similarity_threshold: float | None = None
    gpt_weights_path: str | None = None
    sovits_weights_path: str | None = None
    inference_seed: int | None = Field(default=None, ge=0, le=4_294_967_295)


class VoiceSummary(BaseModel):
    voice_id: str
    display_name: str
    description: str
    language: str
    gender: str | None
    tags: list[str]
    configured_emotions: list[EmotionId]
    missing_emotions: list[EmotionId]
    is_custom: bool = False
    created_at: str | None = None
    training_kind: str | None = None
    engine: Literal["gpt-sovits", "chatterbox-multilingual-v3"] = "gpt-sovits"
    quality_verified: bool | None = None
    quality_score: float | None = None
    pronunciation_score: float | None = None
    speaker_similarity: float | None = None


class CustomVoiceCreate(BaseModel):
    display_name: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=30)
    ]
    prompt_text: TtsText
    audio_base64: str = Field(min_length=1, max_length=16_000_000)
    consent_confirmed: bool


class CustomVoiceUpdate(BaseModel):
    display_name: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=30)
    ]


class CustomVoiceResult(BaseModel):
    voice: VoiceSummary
    duration_seconds: float
    storage: str = "local"


class PromptReference(BaseModel):
    voice_id: str
    emotion_id: EmotionId
    audio_path: str | None
    identity_audio_path: str | None = None
    auxiliary_audio_paths: list[str] = Field(default_factory=list)
    prompt_text: str
    prompt_lang: str
    is_custom: bool = False
    engine: Literal["gpt-sovits", "chatterbox-multilingual-v3"] = "gpt-sovits"
    conditioning_mode: Literal["reference", "builtin"] = "reference"
    chatterbox_exaggeration: float | None = Field(default=None, ge=0.0, le=2.0)
    chatterbox_cfg_weight: float | None = Field(default=None, ge=0.0, le=1.0)
    chatterbox_temperature: float | None = Field(default=None, ge=0.05, le=2.0)
    chatterbox_speed_multiplier: float = Field(default=1.0, ge=0.5, le=2.0)
    model_family: Literal["v2", "v2pro", "v2pro_plus", "v4"] | None = None
    gpt_weights_path: str | None = None
    sovits_weights_path: str | None = None
    inference_seed: int | None = Field(default=None, ge=0, le=4_294_967_295)


class TtsStatus(BaseModel):
    engine: str
    engine_url: str
    ready: bool
    engine_ready: bool
    prompts_ready: bool
    default_voice_id: str
    available_voices: list[str]
    configured_emotions: list[EmotionId]
    missing_emotions: list[EmotionId]
