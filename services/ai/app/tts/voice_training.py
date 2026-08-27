from __future__ import annotations

import base64
import binascii
import json
import os
import subprocess
import threading
import wave
from array import array
from datetime import datetime, timezone
from io import BytesIO
from math import sqrt
from pathlib import Path
from sys import byteorder
from typing import Annotated, Literal
from uuid import uuid4

from pydantic import BaseModel, Field, StringConstraints

from .speaker_identity import MANUAL_REVIEW_MIN_SPEAKER_SIMILARITY

TRAINING_PROMPTS = [
    "안녕하세요. 오늘은 제 목소리를 자연스럽게 등록하기 위해 천천히 또렷하게 읽고 있습니다.",
    "아침에는 창문을 열고 맑은 공기를 마시며, 오늘 해야 할 일을 차분하게 정리합니다.",
    "기쁜 소식을 들으면 저도 모르게 웃음이 나고, 가까운 사람에게 얼른 이야기하고 싶어집니다.",
    "예상과 다른 일이 생겨도 잠시 숨을 고른 뒤, 무엇부터 해결할지 하나씩 생각해 봅니다.",
]

MIN_CLIP_SECONDS = 4.0
MAX_CLIP_SECONDS = 15.0
# 네 문장에서 앞뒤 무음을 제외한 실제 발화가 약 30초가 되도록 잡습니다.
# 24초는 말이 빠른 사용자도 불필요하게 다시 녹음하지 않게 하는 하한입니다.
MIN_TOTAL_SECONDS = 24.0
MAX_TRAINING_AUDIO_BYTES = 20 * 1024 * 1024
MANUAL_REVIEW_MIN_PRONUNCIATION_SCORE = 0.92

TrainingStatus = Literal[
    "recording",
    "queued",
    "validating_recordings",
    "preparing",
    "training_sovits",
    "training_gpt",
    "validating_model",
    "registering",
    "pending_review",
    "ready",
    "failed",
]
ClipQualityStatus = Literal["unchecked", "checking", "ready", "retry"]


class TrainingSessionCreate(BaseModel):
    display_name: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=30)
    ]
    consent_confirmed: bool
    engine: Literal["gpt-sovits", "chatterbox-multilingual-v3"] = "gpt-sovits"


class TrainingClipCreate(BaseModel):
    audio_base64: str = Field(min_length=1, max_length=28_000_000)


class TrainingClip(BaseModel):
    index: int
    prompt_text: str
    duration_seconds: float | None = None
    recorded: bool = False
    quality_status: ClipQualityStatus = "unchecked"
    quality_message: str | None = None
    recognized_text: str | None = None
    quality_score: float | None = None


class TrainingSession(BaseModel):
    session_id: str
    display_name: str
    status: TrainingStatus = "recording"
    stage_label: str = "안내 문장을 녹음해 주세요."
    progress: int = 0
    clips: list[TrainingClip]
    total_duration_seconds: float = 0
    minimum_duration_seconds: float = MIN_TOTAL_SECONDS
    created_at: str
    updated_at: str
    voice_id: str | None = None
    worker_pid: int | None = None
    error: str | None = None
    pronunciation_score: float | None = None
    speaker_similarity: float | None = None
    speaker_similarity_threshold: float | None = None
    manual_review_required: bool = False
    review_warning: str | None = None
    engine: Literal["gpt-sovits", "chatterbox-multilingual-v3"] = "gpt-sovits"


class VoiceTrainingError(ValueError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _score_at_least(value: object, minimum: float) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value >= minimum


def _atomic_write(path: Path, value: str) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(value, encoding="utf-8")
    os.replace(temporary, path)


def _prepare_clip(audio: bytes) -> tuple[bytes, float]:
    try:
        with wave.open(BytesIO(audio), "rb") as source:
            if source.getcomptype() != "NONE" or source.getsampwidth() != 2:
                raise VoiceTrainingError("16-bit PCM WAV 녹음만 사용할 수 있습니다.")
            if source.getnchannels() != 1:
                raise VoiceTrainingError("모노 WAV 녹음만 사용할 수 있습니다.")
            sample_rate = source.getframerate()
            if sample_rate < 16_000 or sample_rate > 48_000:
                raise VoiceTrainingError("샘플레이트는 16kHz에서 48kHz 사이여야 합니다.")
            frame_count = source.getnframes()
            duration = frame_count / sample_rate if sample_rate else 0
            samples = array("h")
            samples.frombytes(source.readframes(frame_count))
    except (EOFError, wave.Error, ZeroDivisionError) as exc:
        raise VoiceTrainingError("16-bit PCM WAV 녹음만 사용할 수 있습니다.") from exc
    if duration < MIN_CLIP_SECONDS or duration > MAX_CLIP_SECONDS:
        raise VoiceTrainingError("각 문장은 4초에서 15초 사이로 녹음해 주세요.")
    if byteorder == "big":
        samples.byteswap()
    if not samples or max(abs(sample) for sample in samples) < 64:
        raise VoiceTrainingError("음성이 없거나 녹음 음량이 너무 작습니다.")
    clipped = sum(abs(sample) >= 32_760 for sample in samples)
    if clipped / len(samples) > 0.01:
        raise VoiceTrainingError("소리가 심하게 찌그러진 녹음입니다. 입력 음량을 낮춰 주세요.")

    # 20ms 단위 에너지로 실제 발화 구간을 찾습니다. 고정 임계값만 쓰면
    # 조용한 마이크의 발화까지 무음으로 오인하므로 녹음 자체의 최대 RMS도 반영합니다.
    window_frames = max(1, round(sample_rate * 0.02))
    window_rms = [
        sqrt(
            sum(sample * sample for sample in samples[start : start + window_frames])
            / max(1, len(samples[start : start + window_frames]))
        )
        for start in range(0, len(samples), window_frames)
    ]
    activity_threshold = max(180.0, min(1_200.0, max(window_rms) * 0.08))
    active_windows = [index for index, rms in enumerate(window_rms) if rms >= activity_threshold]
    if not active_windows:
        raise VoiceTrainingError(
            "말소리를 찾지 못했습니다. 마이크를 가까이 두고 다시 녹음해 주세요."
        )

    padding_frames = round(sample_rate * 0.15)
    first_frame = max(0, active_windows[0] * window_frames - padding_frames)
    last_frame = min(
        len(samples),
        (active_windows[-1] + 1) * window_frames + padding_frames,
    )
    trimmed = samples[first_frame:last_frame]
    cleaned_duration = len(trimmed) / sample_rate
    if cleaned_duration < 3.0:
        raise VoiceTrainingError("실제 말소리가 3초보다 짧습니다. 안내 문장 전체를 읽어 주세요.")

    active_samples = [sample for sample in trimmed if abs(sample) >= activity_threshold]
    speech_rms = sqrt(sum(sample * sample for sample in active_samples) / len(active_samples))
    peak = max(abs(sample) for sample in trimmed)
    target_rms = 3_800.0
    peak_ceiling = 29_000.0
    gain = min(target_rms / speech_rms, peak_ceiling / peak, 4.0)
    normalized = array(
        "h",
        (max(-32768, min(32767, round(sample * gain))) for sample in trimmed),
    )
    if byteorder == "big":
        normalized.byteswap()

    output = BytesIO()
    with wave.open(output, "wb") as destination:
        destination.setnchannels(1)
        destination.setsampwidth(2)
        destination.setframerate(sample_rate)
        destination.writeframes(normalized.tobytes())
    return output.getvalue(), round(cleaned_duration, 3)


class VoiceTrainingManager:
    _lock = threading.Lock()

    def __init__(
        self,
        training_dir: Path,
        project_root: Path,
        engine_python: Path,
        prompts_dir: Path,
    ) -> None:
        self._training_dir = training_dir.resolve()
        self._project_root = project_root.resolve()
        self._engine_python = engine_python.resolve()
        self._prompts_dir = prompts_dir.resolve()

    def create(self, request: TrainingSessionCreate) -> TrainingSession:
        if not request.consent_confirmed:
            raise VoiceTrainingError("본인 음성 또는 사용 허가를 받은 음성인지 확인해 주세요.")
        self._training_dir.mkdir(parents=True, exist_ok=True)
        session_id = f"training-{uuid4().hex[:12]}"
        session_dir = self._training_dir / session_id
        (session_dir / "clips").mkdir(parents=True)
        now = _now()
        session = TrainingSession(
            session_id=session_id,
            display_name=request.display_name,
            clips=[
                TrainingClip(index=index, prompt_text=text)
                for index, text in enumerate(TRAINING_PROMPTS)
            ],
            created_at=now,
            updated_at=now,
            engine=request.engine,
        )
        self._save(session)
        return session

    def list(self) -> list[TrainingSession]:
        if not self._training_dir.is_dir():
            return []
        sessions = []
        for path in self._training_dir.glob("training-*/session.json"):
            try:
                sessions.append(
                    TrainingSession.model_validate_json(path.read_text(encoding="utf-8"))
                )
            except (OSError, ValueError):
                continue
        return sorted(sessions, key=lambda item: item.created_at, reverse=True)

    def get(self, session_id: str) -> TrainingSession:
        path = self._session_path(session_id)
        try:
            return TrainingSession.model_validate_json(path.read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise VoiceTrainingError("목소리 등록 작업을 찾을 수 없습니다.") from exc
        except (OSError, ValueError) as exc:
            raise VoiceTrainingError("목소리 등록 상태를 읽을 수 없습니다.") from exc

    def find_by_voice_id(self, voice_id: str) -> TrainingSession | None:
        """등록 프로필과 연결된 최신 학습 세션을 찾습니다."""
        return next((session for session in self.list() if session.voice_id == voice_id), None)

    def save_clip(
        self, session_id: str, index: int, request: TrainingClipCreate
    ) -> TrainingSession:
        session = self.get(session_id)
        if session.status != "recording":
            raise VoiceTrainingError("등록 검사를 시작한 뒤에는 녹음을 변경할 수 없습니다.")
        if index < 0 or index >= len(session.clips):
            raise VoiceTrainingError("녹음 문장 번호가 올바르지 않습니다.")
        try:
            audio = base64.b64decode(request.audio_base64, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise VoiceTrainingError("음성 파일 인코딩이 올바르지 않습니다.") from exc
        if len(audio) > MAX_TRAINING_AUDIO_BYTES:
            raise VoiceTrainingError("각 녹음 파일은 20MB 이하여야 합니다.")
        prepared_audio, duration = _prepare_clip(audio)
        session_dir = self._session_dir(session_id)
        (session_dir / "clips" / f"{index:02d}.wav").write_bytes(prepared_audio)
        session.clips[index].duration_seconds = duration
        session.clips[index].recorded = True
        session.clips[index].quality_status = "unchecked"
        session.clips[index].quality_message = "등록 전에 발음을 자동 확인합니다."
        session.clips[index].recognized_text = None
        session.clips[index].quality_score = None
        session.total_duration_seconds = round(
            sum(clip.duration_seconds or 0 for clip in session.clips), 3
        )
        session.progress = min(70, round(70 * session.total_duration_seconds / MIN_TOTAL_SECONDS))
        session.stage_label = (
            f"{sum(clip.recorded for clip in session.clips)}개 문장을 녹음했습니다."
        )
        if all(clip.recorded for clip in session.clips):
            session.error = None
        session.updated_at = _now()
        self._save(session)
        return session

    def start(self, session_id: str) -> TrainingSession:
        session = self.get(session_id)
        if session.status not in {"recording", "failed"}:
            raise VoiceTrainingError("이미 등록 검사를 시작한 작업입니다.")
        if not all(clip.recorded for clip in session.clips):
            raise VoiceTrainingError("안내 문장을 모두 녹음해 주세요.")
        if session.total_duration_seconds < MIN_TOTAL_SECONDS:
            raise VoiceTrainingError(
                f"앞뒤 무음을 제외한 실제 발화가 {MIN_TOTAL_SECONDS:.0f}초 이상이어야 합니다."
            )
        if not self._engine_python.is_file():
            raise VoiceTrainingError("개인 목소리 등록용 Python을 찾을 수 없습니다.")
        if session.engine == "chatterbox-multilingual-v3":
            chatterbox_python = (
                Path.home() / "miniforge3" / "envs" / "dtts-chatterbox" / "python.exe"
            )
            if not chatterbox_python.is_file():
                raise VoiceTrainingError(
                    "Chatterbox Multilingual V3가 설치되지 않았습니다. "
                    "선택 설치를 먼저 완료해 주세요."
                )
        active_statuses = {
            "queued",
            "validating_recordings",
            "preparing",
            "training_sovits",
            "training_gpt",
            "validating_model",
            "registering",
        }
        if any(
            item.session_id != session_id and item.status in active_statuses for item in self.list()
        ):
            raise VoiceTrainingError("다른 목소리를 등록하고 있습니다. 완료 후 다시 시도해 주세요.")
        if not self._lock.acquire(blocking=False):
            raise VoiceTrainingError("다른 목소리를 등록하고 있습니다. 완료 후 다시 시도해 주세요.")

        session.status = "queued"
        session.stage_label = "목소리 등록을 준비하고 있습니다."
        session.progress = 72
        session.worker_pid = None
        session.error = None
        session.updated_at = _now()
        self._save(session)
        thread = threading.Thread(target=self._run, args=(session_id,), daemon=True)
        thread.start()
        return session

    def delete(self, session_id: str) -> None:
        session = self.get(session_id)
        if session.status in {
            "queued",
            "validating_recordings",
            "preparing",
            "training_sovits",
            "training_gpt",
            "validating_model",
            "registering",
        }:
            raise VoiceTrainingError("등록 검사 중인 작업은 삭제할 수 없습니다.")
        import shutil

        if session.voice_id:
            voice_dir = (self._prompts_dir / "voices" / session.voice_id).resolve()
            voices_dir = (self._prompts_dir / "voices").resolve()
            if voices_dir in voice_dir.parents and voice_dir.is_dir():
                shutil.rmtree(voice_dir)
        shutil.rmtree(self._session_dir(session_id))

    def validation_audio(self, session_id: str) -> bytes:
        session = self.get(session_id)
        if session.status not in {"pending_review", "ready"}:
            raise VoiceTrainingError("아직 확인할 시험 음성이 없습니다.")
        path = self._session_dir(session_id) / "validation.wav"
        try:
            return path.read_bytes()
        except OSError as exc:
            raise VoiceTrainingError("시험 음성을 읽을 수 없습니다.") from exc

    def approve(self, session_id: str) -> TrainingSession:
        session = self.get(session_id)
        if session.status != "pending_review" or not session.voice_id:
            raise VoiceTrainingError("승인을 기다리는 목소리가 아닙니다.")
        voice_dir = (self._prompts_dir / "voices" / session.voice_id).resolve()
        voices_dir = (self._prompts_dir / "voices").resolve()
        if voices_dir not in voice_dir.parents:
            raise VoiceTrainingError("목소리 경로가 올바르지 않습니다.")
        voice_path = voice_dir / "voice.json"
        try:
            voice = json.loads(voice_path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as exc:
            raise VoiceTrainingError("목소리 정보를 읽을 수 없습니다.") from exc
        automatically_verified = voice.get("quality_verified") is True
        manually_reviewable = False
        if voice.get("manual_review_eligible") is True:
            quality_path = self._session_dir(session_id) / "quality.json"
            try:
                quality = json.loads(quality_path.read_text(encoding="utf-8-sig"))
            except (OSError, ValueError) as exc:
                raise VoiceTrainingError("수동 검토용 품질 정보를 읽을 수 없습니다.") from exc
            results = quality.get("results")
            manually_reviewable = bool(
                quality.get("manual_review_eligible") is True
                and quality.get("reference_quality_verified") is True
                and isinstance(results, list)
                and len(results) >= 3
                and _score_at_least(
                    voice.get("pronunciation_score"),
                    MANUAL_REVIEW_MIN_PRONUNCIATION_SCORE,
                )
                and _score_at_least(
                    voice.get("speaker_similarity"),
                    MANUAL_REVIEW_MIN_SPEAKER_SIMILARITY,
                )
                and all(
                    isinstance(result, dict)
                    and result.get("boundary_words_match") is True
                    and _score_at_least(
                        result.get("pronunciation_score"),
                        MANUAL_REVIEW_MIN_PRONUNCIATION_SCORE,
                    )
                    and _score_at_least(
                        result.get("speaker_similarity"),
                        MANUAL_REVIEW_MIN_SPEAKER_SIMILARITY,
                    )
                    for result in results
                )
            )
        if (
            voice.get("training_kind")
            not in {
                "zero_shot_v4",
                "zero_shot_v2pro",
                "zero_shot_v2pro_plus",
                "chatterbox_zero_shot_v3",
            }
            or not (automatically_verified or manually_reviewable)
            or voice.get("pronunciation_score") is None
            or voice.get("speaker_similarity") is None
        ):
            raise VoiceTrainingError("자동 품질 검사를 통과하지 않은 목소리입니다.")

        voice["user_approved"] = True
        voice["user_approved_at"] = _now()
        if manually_reviewable:
            voice["manual_review_approved_at"] = voice["user_approved_at"]
        _atomic_write(voice_path, json.dumps(voice, ensure_ascii=False, indent=2) + "\n")
        session.status = "ready"
        session.stage_label = "목소리 등록이 완료되었습니다."
        session.progress = 100
        session.error = None
        session.updated_at = _now()
        self._save(session)
        return session

    def revalidate(self, session_id: str) -> TrainingSession:
        """승인 전 프로필을 보존 격리하고 최신 품질 게이트로 다시 평가합니다."""
        session = self.get(session_id)
        if session.status != "pending_review" or not session.voice_id:
            raise VoiceTrainingError("승인을 기다리는 목소리만 다시 평가할 수 있습니다.")
        voice_dir = (self._prompts_dir / "voices" / session.voice_id).resolve()
        voices_dir = (self._prompts_dir / "voices").resolve()
        if voices_dir not in voice_dir.parents or not voice_dir.is_dir():
            raise VoiceTrainingError("다시 평가할 목소리 프로필을 찾을 수 없습니다.")
        try:
            voice = json.loads((voice_dir / "voice.json").read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as exc:
            raise VoiceTrainingError("다시 평가할 목소리 정보를 읽을 수 없습니다.") from exc
        if voice.get("user_approved") is True:
            raise VoiceTrainingError("이미 승인한 목소리는 다시 평가할 수 없습니다.")

        quarantine_dir = self._session_dir(session_id) / "quarantine"
        quarantine_dir.mkdir(exist_ok=True)
        suffix = datetime.now().strftime("%Y%m%d-%H%M%S")
        target = quarantine_dir / f"{voice_dir.name}-before-revalidation-{suffix}"
        os.replace(voice_dir, target)
        archive_dir = self._session_dir(session_id) / "revalidation-archive" / suffix
        archive_dir.mkdir(parents=True)
        import shutil

        for pattern in ("quality.json", "validation*.wav", "candidate-selection.json"):
            for artifact in self._session_dir(session_id).glob(pattern):
                if artifact.is_file():
                    shutil.copy2(artifact, archive_dir / artifact.name)
        session.status = "failed"
        session.stage_label = "최신 화자 동일성 기준으로 다시 평가합니다."
        session.voice_id = None
        session.pronunciation_score = None
        session.speaker_similarity = None
        session.error = None
        session.updated_at = _now()
        self._save(session)
        return self.start(session_id)

    def _run(self, session_id: str) -> None:
        try:
            script = self._project_root / "services" / "ai" / "scripts" / "train_personal_voice.py"
            process = subprocess.Popen(
                [
                    str(self._engine_python),
                    "-s",
                    str(script),
                    "--project-root",
                    str(self._project_root),
                    "--session-dir",
                    str(self._session_dir(session_id)),
                    "--prompts-dir",
                    str(self._prompts_dir),
                ],
                cwd=self._project_root / "vendor" / "GPT-SoVITS",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            session = self.get(session_id)
            session.worker_pid = process.pid
            session.updated_at = _now()
            self._save(session)
            return_code = process.wait()
            if return_code != 0:
                raise RuntimeError(
                    f"개인 목소리 등록 프로세스가 종료 코드 {return_code}로 끝났습니다."
                )
        except Exception as exc:
            try:
                session = self.get(session_id)
                if session.status not in {"recording", "failed"}:
                    session.status = "failed"
                    session.stage_label = "목소리 등록에 실패했습니다."
                    session.error = str(exc)
                    session.updated_at = _now()
                    self._save(session)
            except Exception:
                pass
        finally:
            self._lock.release()

    def _session_dir(self, session_id: str) -> Path:
        if not session_id.startswith("training-") or not session_id[9:].isalnum():
            raise VoiceTrainingError("목소리 등록 작업 ID가 올바르지 않습니다.")
        path = (self._training_dir / session_id).resolve()
        if self._training_dir not in path.parents:
            raise VoiceTrainingError("목소리 등록 작업 경로가 올바르지 않습니다.")
        return path

    def _session_path(self, session_id: str) -> Path:
        return self._session_dir(session_id) / "session.json"

    def _save(self, session: TrainingSession) -> None:
        _atomic_write(
            self._session_path(session.session_id),
            session.model_dump_json(indent=2) + "\n",
        )
