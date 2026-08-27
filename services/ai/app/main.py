from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request

from .chatterbox_install import ChatterboxInstallManager, ChatterboxInstallStatus
from .config import get_settings
from .system_info import collect_system_info
from .tts.chatterbox_engine import (
    ChatterboxWorkerController,
    ChatterboxWorkerEngine,
    GptSovitsProcessController,
)
from .tts.engine import GptSovitsHttpEngine, HybridTtsEngine
from .tts.prompts import PromptRegistry
from .tts.router import router as tts_router
from .tts.service import TtsService
from .tts.voice_training import VoiceTrainingManager


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    # Phase 2에서 GPT-SoVITS 모델을 여기서 1회 로드합니다.
    yield


settings = get_settings()
app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
    lifespan=lifespan,
)
prompt_registry = PromptRegistry(settings.tts_prompts_dir)
tts_engine = GptSovitsHttpEngine(
    base_url=settings.gpt_sovits_api_url,
    timeout_seconds=settings.gpt_sovits_timeout_seconds,
)
project_root = settings.project_root.resolve()
chatterbox_url = "http://127.0.0.1:9881"
chatterbox_python = Path.home() / "miniforge3" / "envs" / "dtts-chatterbox" / "python.exe"
chatterbox_engine = ChatterboxWorkerEngine(chatterbox_url)
chatterbox_controller = ChatterboxWorkerController(
    base_url=chatterbox_url,
    project_root=project_root,
    python_path=chatterbox_python,
    runtime_dir=project_root / "storage" / "run",
    log_dir=project_root / "storage" / "logs",
)
gpt_sovits_controller = GptSovitsProcessController(
    base_url=settings.gpt_sovits_api_url,
    engine_python=settings.gpt_sovits_python,
    engine_root=project_root / "vendor" / "GPT-SoVITS",
    inference_config=project_root / "services" / "ai" / "config" / "gpt-sovits-v2pro.yaml",
    runtime_dir=project_root / "storage" / "run",
    log_dir=project_root / "storage" / "logs",
)
hybrid_tts_engine = HybridTtsEngine(
    gpt_sovits=tts_engine,
    chatterbox=chatterbox_engine,
    gpt_controller=gpt_sovits_controller,
    chatterbox_controller=chatterbox_controller,
    gpu_lock_path=project_root / "storage" / "run" / "gpu-inference.lock",
)
app.state.settings = settings
app.state.prompt_registry = prompt_registry
app.state.tts_service = TtsService(engine=hybrid_tts_engine, prompts=prompt_registry)
app.state.voice_training_manager = VoiceTrainingManager(
    training_dir=settings.voice_training_dir,
    project_root=settings.project_root,
    engine_python=settings.gpt_sovits_python,
    prompts_dir=settings.tts_prompts_dir,
)
app.state.chatterbox_install_manager = ChatterboxInstallManager(settings.project_root)
app.include_router(tts_router)


@app.get("/health", tags=["system"])
def health() -> dict[str, str]:
    return {"status": "ok", "service": "ai"}


@app.get("/api/system", tags=["system"])
def system() -> dict[str, object]:
    return collect_system_info()


@app.get(
    "/api/system/chatterbox",
    tags=["system"],
    response_model=ChatterboxInstallStatus,
)
def chatterbox_status(request: Request) -> ChatterboxInstallStatus:
    return request.app.state.chatterbox_install_manager.status()


@app.post(
    "/api/system/chatterbox/install",
    tags=["system"],
    response_model=ChatterboxInstallStatus,
)
def install_chatterbox(request: Request) -> ChatterboxInstallStatus:
    return request.app.state.chatterbox_install_manager.install()
