"""로컬 GPT-SoVITS V2Pro zero-shot 개인 음성 등록 파이프라인."""

from __future__ import annotations

import argparse
import difflib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
import wave
from array import array
from contextlib import suppress
from datetime import datetime, timezone
from math import sqrt
from pathlib import Path
from sys import byteorder
from uuid import uuid4

import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[3]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from services.ai.app.tts.speaker_identity import (  # noqa: E402
    MANUAL_REVIEW_MIN_SPEAKER_SIMILARITY,
    SpeakerIdentityVerifier,
    required_speaker_similarity,
)

RECORDING_SIMILARITY_THRESHOLD = 0.90
MODEL_SIMILARITY_THRESHOLD = 0.92
MIN_REFERENCE_SECONDS = 5.0
MAX_REFERENCE_SECONDS = 10.0
VALIDATION_TEXTS = (
    "바람이 잔잔한 아침에는 창가에서 따뜻한 차를 마십니다.",
    "새로운 안내를 처음부터 마지막까지 차분하고 또렷하게 읽겠습니다.",
    "오늘 준비한 이야기가 편안하게 들렸다면 이제 목소리 등록을 마칩니다.",
)
IDENTITY_CANDIDATE_SEEDS = (137_541, 246_813)


class ModelQualityError(RuntimeError):
    pass


class TrainingCleanupError(RuntimeError):
    pass


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def atomic_json(path: Path, data: dict) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def normalized_letters(text: str) -> str:
    return "".join(re.findall(r"[가-힣A-Za-z0-9]", text)).lower()


def similarity(expected: str, recognized: str) -> float:
    return difflib.SequenceMatcher(
        None,
        normalized_letters(expected),
        normalized_letters(recognized),
    ).ratio()


def normalized_words(text: str) -> list[str]:
    return [normalized_letters(word) for word in text.split() if normalized_letters(word)]


def boundary_words_match(expected: str, recognized: str) -> bool:
    expected_words = normalized_words(expected)
    recognized_words = normalized_words(recognized)
    return bool(
        expected_words
        and recognized_words
        and expected_words[0] == recognized_words[0]
        and expected_words[-1] == recognized_words[-1]
    )


def speaker_review_outcome(score: float, automatic_threshold: float) -> str:
    """화자 유사도를 자동 통과, 사용자 검토, 차단으로 구분합니다."""
    if score >= automatic_threshold:
        return "automatic"
    if score >= MANUAL_REVIEW_MIN_SPEAKER_SIMILARITY:
        return "manual_review"
    return "blocked"


def select_identity_candidate(results: list[dict]) -> dict:
    """모든 시험 문장의 발음·경계를 통과한 후보 중 최저 화자 점수가 높은 항목을 고릅니다."""
    eligible = [
        item
        for item in results
        if item["pronunciation_score"] >= MODEL_SIMILARITY_THRESHOLD
        and item["boundary_words_match"]
        and item.get("all_prompts_checked", True)
    ]
    if not eligible:
        raise ModelQualityError(
            "기준 음성 후보 모두 여러 시험 문장의 발음·첫말·끝말 기준에 미달했습니다."
        )
    return max(eligible, key=lambda item: item["speaker_similarity"])


def summarize_candidate_probes(probes: list[dict]) -> dict[str, float | bool]:
    """여러 문장 결과를 가장 약한 발음·화자 점수와 전체 경계 통과 여부로 요약합니다."""
    if not probes:
        raise ValueError("후보 시험 결과가 없습니다.")
    return {
        "pronunciation_score": min(item["pronunciation_score"] for item in probes),
        "speaker_similarity": min(item["speaker_similarity"] for item in probes),
        "boundary_words_match": all(item["boundary_words_match"] for item in probes),
    }


def quality_ranked_auxiliary_indexes(
    ranked_candidates: list[dict], primary_index: int, limit: int = 2
) -> list[int]:
    """음향·발음 품질 순위를 유지하면서 primary와 다른 보조 녹음을 고릅니다."""
    return [
        clip["index"]
        for clip in ranked_candidates
        if clip["index"] != primary_index
    ][:limit]


def inspect_wav_quality(path: Path) -> dict[str, float]:
    """기준 음성 선별용 길이·무음·클리핑·음량 지표를 계산합니다."""
    with wave.open(str(path), "rb") as source:
        if source.getcomptype() != "NONE" or source.getsampwidth() != 2:
            raise RuntimeError(f"16-bit PCM WAV가 아닙니다: {path.name}")
        if source.getnchannels() != 1:
            raise RuntimeError(f"모노 WAV가 아닙니다: {path.name}")
        sample_rate = source.getframerate()
        frame_count = source.getnframes()
        samples = array("h")
        samples.frombytes(source.readframes(frame_count))
    if byteorder == "big":
        samples.byteswap()
    if not samples or not sample_rate:
        raise RuntimeError(f"비어 있는 WAV입니다: {path.name}")

    absolute = [abs(sample) for sample in samples]
    peak = max(absolute)
    rms = sqrt(sum(sample * sample for sample in samples) / len(samples))
    activity_threshold = max(180.0, min(1_200.0, peak * 0.08))
    active_ratio = sum(value >= activity_threshold for value in absolute) / len(absolute)
    clipped_ratio = sum(value >= 32_760 for value in absolute) / len(absolute)
    return {
        "duration_seconds": frame_count / sample_rate,
        "peak_ratio": peak / 32_767,
        "rms_ratio": rms / 32_767,
        "active_ratio": active_ratio,
        "clipped_ratio": clipped_ratio,
    }


def reference_rank(clip: dict, metrics: dict[str, float]) -> tuple[float, float, float]:
    """ASR 정확도를 우선하고 클리핑·과도한 무음과 목표 길이를 보조 평가합니다."""
    asr_score = float(clip.get("quality_score") or 0.0)
    duration = metrics["duration_seconds"]
    acoustic_penalty = metrics["clipped_ratio"] * 20 + max(
        0.0, 0.25 - metrics["active_ratio"]
    )
    return (asr_score - acoustic_penalty, -abs(duration - 7.5), metrics["rms_ratio"])


class Pipeline:
    def __init__(self, project_root: Path, session_dir: Path, prompts_dir: Path) -> None:
        self.project_root = project_root.resolve()
        self.engine_root = self.project_root / "vendor" / "GPT-SoVITS"
        self.session_dir = session_dir.resolve()
        self.prompts_dir = prompts_dir.resolve()
        self.state_path = self.session_dir / "session.json"
        self.state = json.loads(self.state_path.read_text(encoding="utf-8"))
        self.exp_name = self.state["session_id"].replace("training-", "dtts_")
        self.exp_dir = self.engine_root / "logs" / self.exp_name
        self.models_dir = self.session_dir / "models"
        self.log_path = self.session_dir / "training.log"
        self.engine_was_running = False
        self.engine_restarted = False
        self.pending_voice_dir: Path | None = None
        self.voice_engine = self.state.get("engine", "gpt-sovits")

    def update(self, status: str, label: str, progress: int, **values: object) -> None:
        self.state.update(
            status=status, stage_label=label, progress=progress, updated_at=now(), **values
        )
        atomic_json(self.state_path, self.state)

    def run_command(self, name: str, args: list[str], env: dict[str, str] | None = None) -> None:
        with self.log_path.open("a", encoding="utf-8") as log:
            log.write(f"\n[{now()}] {name}\n")
            log.flush()
            completed = subprocess.run(
                args,
                cwd=self.engine_root,
                env=env,
                stdout=log,
                stderr=subprocess.STDOUT,
                text=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        if completed.returncode != 0:
            raise RuntimeError(
                f"{name} 단계가 종료 코드 {completed.returncode}로 실패했습니다. "
                "training.log를 확인해 주세요."
            )

    def base_env(self) -> dict[str, str]:
        env = os.environ.copy()
        python_paths = [
            str(self.engine_root / "GPT_SoVITS"),
            str(self.engine_root),
        ]
        if env.get("PYTHONPATH"):
            python_paths.append(env["PYTHONPATH"])
        env.update(
            PYTHONUTF8="1",
            PYTHONIOENCODING="utf-8",
            PYTHONPATH=os.pathsep.join(python_paths),
            _CUDA_VISIBLE_DEVICES="0",
            CUDA_VISIBLE_DEVICES="0",
            i_part="0",
            all_parts="1",
            is_half="False",
        )
        return env

    def stop_engine(self) -> None:
        try:
            urllib.request.urlopen("http://127.0.0.1:9880/openapi.json", timeout=2).read(1)
            self.engine_was_running = True
        except (OSError, urllib.error.URLError):
            return
        with suppress(OSError, urllib.error.URLError):
            urllib.request.urlopen("http://127.0.0.1:9880/control?command=exit", timeout=2).read()
        deadline = time.time() + 20
        while time.time() < deadline:
            try:
                urllib.request.urlopen("http://127.0.0.1:9880/openapi.json", timeout=1)
            except (OSError, urllib.error.URLError):
                return
            time.sleep(0.5)
        raise RuntimeError("음성 생성 엔진을 학습 모드로 전환하지 못했습니다.")

    def restart_engine(self) -> None:
        if not self.engine_was_running or self.engine_restarted:
            return
        log_dir = self.project_root / "storage" / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        out = (log_dir / f"gpt-sovits-training-restart-{stamp}.out.log").open("ab")
        err = (log_dir / f"gpt-sovits-training-restart-{stamp}.err.log").open("ab")
        process = subprocess.Popen(
            [
                os.sys.executable,
                "api_v2.py",
                "-a",
                "127.0.0.1",
                "-p",
                "9880",
                "-c",
                "GPT_SoVITS/configs/tts_infer.yaml",
            ],
            cwd=self.engine_root,
            env={**os.environ, "is_half": "False", "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"},
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=err,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self._update_runner_pid(process.pid)
        deadline = time.time() + 180
        while time.time() < deadline:
            try:
                urllib.request.urlopen("http://127.0.0.1:9880/openapi.json", timeout=2)
                self.engine_restarted = True
                return
            except (OSError, urllib.error.URLError):
                time.sleep(1)
        raise RuntimeError("학습 후 음성 생성 엔진을 다시 시작하지 못했습니다.")

    @staticmethod
    def _transcribe(recognizer: object, audio_path: Path) -> str:
        segments, _ = recognizer.transcribe(
            str(audio_path),
            language="ko",
            beam_size=5,
            vad_filter=True,
        )
        return " ".join(segment.text.strip() for segment in segments).strip()

    def validate_recordings(self) -> bool:
        self.update("validating_recordings", "녹음 문장과 실제 발음을 확인하고 있습니다.", 73)
        try:
            from faster_whisper import WhisperModel
        except ImportError as exc:
            raise RuntimeError("녹음 품질 검사 도구를 찾지 못했습니다.") from exc

        recognizer = WhisperModel("small", device="cpu", compute_type="int8")
        failed: list[int] = []
        for clip in self.state["clips"]:
            clip["quality_status"] = "checking"
            clip["quality_message"] = "발음을 확인하고 있습니다."
            atomic_json(self.state_path, self.state)
            audio_path = self.session_dir / "clips" / f"{clip['index']:02d}.wav"
            recognized = self._transcribe(recognizer, audio_path)
            score = similarity(clip["prompt_text"], recognized)
            clip["recognized_text"] = recognized
            clip["quality_score"] = round(score, 4)
            if score >= RECORDING_SIMILARITY_THRESHOLD:
                clip["quality_status"] = "ready"
                clip["quality_message"] = f"발음 확인 완료 ({round(score * 100)}%)"
            else:
                failed.append(clip["index"])
                clip["recorded"] = False
                clip["duration_seconds"] = None
                clip["quality_status"] = "retry"
                clip["quality_message"] = (
                    f"안내 문장과 다르게 들립니다 ({round(score * 100)}%). 다시 녹음해 주세요."
                )

        if not failed:
            atomic_json(self.state_path, self.state)
            return True

        self.state["total_duration_seconds"] = round(
            sum(clip.get("duration_seconds") or 0 for clip in self.state["clips"]), 3
        )
        numbers = ", ".join(str(index + 1) for index in failed)
        self.update(
            "recording",
            f"{numbers}번 문장을 다시 녹음해 주세요.",
            min(70, round(70 * self.state["total_duration_seconds"] / 24.0)),
            worker_pid=None,
            error=(
                f"{numbers}번 녹음의 발음이 안내 문장과 충분히 일치하지 않았습니다. "
                "조용한 곳에서 마이크를 가까이 두고 해당 문장만 다시 녹음해 주세요."
            ),
        )
        return False

    def _update_runner_pid(self, pid: int) -> None:
        path = self.project_root / "storage" / "run" / "dtts-processes.json"
        if not path.is_file():
            return
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            for service in data.get("services", []):
                if service.get("name") == "GPT-SoVITS":
                    service["pid"] = pid
                    service["started_at"] = now()
            atomic_json(path, data)
        except (OSError, ValueError):
            return

    def prepare_dataset(self) -> Path:
        self.update("preparing", "녹음을 학습 데이터로 분석하고 있습니다.", 75)
        clips_dir = self.session_dir / "clips"
        list_path = self.session_dir / "dataset.list"
        lines = []
        for clip in self.state["clips"]:
            audio = clips_dir / f"{clip['index']:02d}.wav"
            if not audio.is_file():
                raise RuntimeError(f"{clip['index'] + 1}번 녹음이 없습니다.")
            lines.append(f"{audio}|dtts_personal|ko|{clip['prompt_text']}")
        list_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        self.exp_dir.mkdir(parents=True, exist_ok=True)
        env = self.base_env()
        env.update(
            inp_text=str(list_path),
            inp_wav_dir=str(clips_dir),
            exp_name=self.exp_name,
            opt_dir=str(self.exp_dir),
            bert_pretrained_dir=str(
                self.engine_root / "GPT_SoVITS/pretrained_models/chinese-roberta-wwm-ext-large"
            ),
        )
        text_output = self.exp_dir / "2-name2text.txt"
        if not text_output.is_file():
            self.run_command(
                "텍스트·BERT 특징 추출",
                [os.sys.executable, "-s", "GPT_SoVITS/prepare_datasets/1-get-text.py"],
                env,
            )
            fragment = self.exp_dir / "2-name2text-0.txt"
            if not fragment.is_file():
                raise RuntimeError("텍스트 특징 파일이 생성되지 않았습니다.")
            os.replace(fragment, text_output)

        env.update(
            cnhubert_base_dir=str(
                self.engine_root / "GPT_SoVITS/pretrained_models/chinese-hubert-base"
            ),
            sv_path=str(
                self.engine_root
                / "GPT_SoVITS/pretrained_models/sv/pretrained_eres2netv2w24s4ep4.ckpt"
            ),
        )
        hubert_dir = self.exp_dir / "4-cnhubert"
        if not hubert_dir.is_dir() or len(list(hubert_dir.glob("*.pt"))) < len(self.state["clips"]):
            self.run_command(
                "음성 특징 추출",
                [os.sys.executable, "-s", "GPT_SoVITS/prepare_datasets/2-get-hubert-wav32k.py"],
                env,
            )

        semantic_output = self.exp_dir / "6-name2semantic.tsv"
        if not semantic_output.is_file():
            env.update(
                pretrained_s2G=str(
                    self.engine_root / "GPT_SoVITS/pretrained_models/gsv-v4-pretrained/s2Gv4.pth"
                ),
                s2config_path=str(self.engine_root / "GPT_SoVITS/configs/s2.json"),
            )
            self.run_command(
                "의미 토큰 추출",
                [os.sys.executable, "-s", "GPT_SoVITS/prepare_datasets/3-get-semantic.py"],
                env,
            )
            fragment = self.exp_dir / "6-name2semantic-0.tsv"
            if not fragment.is_file():
                raise RuntimeError("의미 토큰 파일이 생성되지 않았습니다.")
            semantic_output.write_text(
                "item_name\tsemantic_audio\n" + fragment.read_text(encoding="utf-8").strip() + "\n",
                encoding="utf-8",
            )
            fragment.unlink()
        return list_path

    def train_models(self) -> tuple[Path, Path]:
        self.models_dir.mkdir(parents=True, exist_ok=True)
        sovits_candidates = list(self.models_dir.glob("*.pth"))
        if sovits_candidates:
            sovits_weights = max(sovits_candidates, key=lambda path: path.stat().st_mtime)
        else:
            sovits_config = json.loads(
                (self.engine_root / "GPT_SoVITS/configs/s2.json").read_text(encoding="utf-8")
            )
            sovits_config["train"].update(
                fp16_run=False,
                batch_size=1,
                epochs=4,
                text_low_lr_rate=0.4,
                pretrained_s2G=str(
                    self.engine_root / "GPT_SoVITS/pretrained_models/gsv-v4-pretrained/s2Gv4.pth"
                ),
                pretrained_s2D="",
                if_save_latest=True,
                if_save_every_weights=True,
                save_every_epoch=4,
                gpu_numbers="0",
                grad_ckpt=True,
                lora_rank=32,
            )
            sovits_config["model"]["version"] = "v4"
            sovits_config["data"]["exp_dir"] = str(self.exp_dir)
            sovits_config.update(
                s2_ckpt_dir=str(self.exp_dir),
                save_weight_dir=str(self.models_dir),
                name=self.exp_name,
                version="v4",
            )
            sovits_config_path = self.session_dir / "s2-v4.json"
            sovits_config_path.write_text(
                json.dumps(sovits_config, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            self.update("training_sovits", "목소리의 음색을 학습하고 있습니다.", 82)
            self.run_command(
                "SoVITS V4 LoRA 학습",
                [
                    os.sys.executable,
                    "-s",
                    "GPT_SoVITS/s2_train_v3_lora.py",
                    "--config",
                    str(sovits_config_path),
                ],
                self.base_env(),
            )
            sovits_weights = max(
                self.models_dir.glob("*.pth"), key=lambda path: path.stat().st_mtime
            )

        gpt_candidates = list(self.models_dir.glob("*.ckpt"))
        if gpt_candidates:
            gpt_weights = max(gpt_candidates, key=lambda path: path.stat().st_mtime)
        else:
            gpt_config = yaml.safe_load(
                (self.engine_root / "GPT_SoVITS/configs/s1longer-v2.yaml").read_text(
                    encoding="utf-8"
                )
            )
            gpt_config["train"].update(
                epochs=8,
                batch_size=1,
                precision="32",
                save_every_n_epoch=8,
                if_save_every_weights=True,
                if_save_latest=True,
                if_dpo=False,
                half_weights_save_dir=str(self.models_dir),
                exp_name=self.exp_name,
            )
            # Windows에서 여러 DataLoader worker를 spawn하면 단일 GPU 학습 시작 직전에
            # 0xC0000005로 종료되는 경우가 있으므로 로컬 학습은 메인 프로세스로 고정합니다.
            gpt_config["data"]["num_workers"] = 0
            gpt_config.update(
                pretrained_s1=str(self.engine_root / "GPT_SoVITS/pretrained_models/s1v3.ckpt"),
                train_semantic_path=str(self.exp_dir / "6-name2semantic.tsv"),
                train_phoneme_path=str(self.exp_dir / "2-name2text.txt"),
                output_dir=str(self.exp_dir / "logs_s1_v4"),
            )
            gpt_config_path = self.session_dir / "s1-v4.yaml"
            gpt_config_path.write_text(
                yaml.safe_dump(gpt_config, allow_unicode=True, sort_keys=False), encoding="utf-8"
            )
            self.update("training_gpt", "말투와 발음 흐름을 학습하고 있습니다.", 91)
            self.run_command(
                "GPT 학습",
                [
                    os.sys.executable,
                    "-s",
                    "GPT_SoVITS/s1_train.py",
                    "--config_file",
                    str(gpt_config_path),
                ],
                self.base_env(),
            )
            gpt_weights = max(self.models_dir.glob("*.ckpt"), key=lambda path: path.stat().st_mtime)
        gpt_weights = gpt_weights.resolve()
        sovits_weights = sovits_weights.resolve()
        try:
            self.cleanup_training_intermediates(gpt_weights, sovits_weights)
        except (OSError, TrainingCleanupError) as exc:
            self._append_training_log(f"중간 학습 파일 자동 정리를 건너뜁니다: {exc}")
        return gpt_weights, sovits_weights

    def cleanup_training_intermediates(
        self, gpt_weights: Path, sovits_weights: Path
    ) -> bool:
        """최종 모델 두 개가 보존된 경우에만 재생성 가능한 엔진 학습 폴더를 정리합니다."""
        final_models = ((gpt_weights, ".ckpt"), (sovits_weights, ".pth"))
        models_root = self.models_dir.resolve()
        if models_root.parent != self.session_dir:
            raise TrainingCleanupError("최종 모델 폴더가 세션 경계를 벗어났습니다.")
        for model_path, suffix in final_models:
            resolved_model = model_path.resolve()
            if (
                resolved_model.parent != models_root
                or resolved_model.suffix.lower() != suffix
                or not resolved_model.is_file()
                or model_path.is_symlink()
                or resolved_model.stat().st_size <= 0
            ):
                return False

        logs_root = (self.engine_root / "logs").resolve()
        intermediate_dir = self.exp_dir.resolve()
        expected_name = self.state["session_id"].replace("training-", "dtts_", 1)
        if (
            not self.state["session_id"].startswith("training-")
            or not self.state["session_id"][9:].isalnum()
            or intermediate_dir.parent != logs_root
            or intermediate_dir.name != expected_name
        ):
            raise TrainingCleanupError("중간 학습 폴더 경로가 허용된 세션 경계와 다릅니다.")
        if not intermediate_dir.exists():
            return False
        if not intermediate_dir.is_dir() or intermediate_dir.is_symlink():
            raise TrainingCleanupError("중간 학습 경로가 안전한 일반 폴더가 아닙니다.")

        removed_bytes = sum(
            path.stat().st_size
            for path in intermediate_dir.rglob("*")
            if path.is_file() and not path.is_symlink()
        )
        shutil.rmtree(intermediate_dir)
        atomic_json(
            self.session_dir / "training-cleanup.json",
            {
                "policy": "final-models-preserved-v1",
                "removed_engine_log_dir": f"logs/{expected_name}",
                "removed_bytes": removed_bytes,
                "preserved_models": [
                    gpt_weights.resolve().relative_to(self.session_dir).as_posix(),
                    sovits_weights.resolve().relative_to(self.session_dir).as_posix(),
                ],
                "cleaned_at": now(),
            },
        )
        self._append_training_log(
            f"재생성 가능한 중간 학습 파일 {removed_bytes}바이트를 자동 정리했습니다."
        )
        return True

    def _append_training_log(self, message: str) -> None:
        with self.log_path.open("a", encoding="utf-8") as log:
            log.write(f"\n[{now()}] {message}\n")

    def select_references(self, limit: int | None = 3) -> list[dict]:
        ranked: list[tuple[tuple[float, float, float], dict]] = []
        for clip in self.state["clips"]:
            audio_path = self.session_dir / "clips" / f"{clip['index']:02d}.wav"
            metrics = inspect_wav_quality(audio_path)
            clip["reference_metrics"] = {
                key: round(value, 5) for key, value in metrics.items()
            }
            if not MIN_REFERENCE_SECONDS <= metrics["duration_seconds"] <= MAX_REFERENCE_SECONDS:
                continue
            if metrics["clipped_ratio"] > 0.001 or metrics["active_ratio"] < 0.20:
                continue
            ranked.append((reference_rank(clip, metrics), clip))
        if not ranked:
            raise RuntimeError(
                "기준 음성으로 사용할 5초에서 10초 사이의 깨끗한 녹음이 없습니다."
            )
        ranked.sort(key=lambda item: item[0], reverse=True)
        clips = [clip for _, clip in ranked]
        return clips if limit is None else clips[:limit]

    def _voice_metadata(self, inference_seed: int | None = None) -> dict:
        is_chatterbox = self.voice_engine == "chatterbox-multilingual-v3"
        return {
            "display_name": self.state["display_name"],
            "description": (
                "약 30초 안내 녹음으로 등록한 Chatterbox Multilingual V3 목소리"
                if is_chatterbox
                else "약 30초 안내 녹음에서 선별한 로컬 zero-shot 목소리"
            ),
            "language": "ko",
            "gender": None,
            "tags": [
                "내 목소리",
                "제로샷",
                "로컬",
                *(["Chatterbox V3"] if is_chatterbox else []),
            ],
            "is_custom": True,
            "created_at": now(),
            "training_kind": (
                "chatterbox_zero_shot_v3" if is_chatterbox else "zero_shot_v2pro"
            ),
            "engine": self.voice_engine,
            "model_family": None if is_chatterbox else "v2pro",
            "quality_verified": False,
            "user_approved": False,
            "gpt_weights_path": None,
            "sovits_weights_path": None,
            "inference_seed": inference_seed,
        }

    def _write_profile(
        self,
        target: Path,
        reference: dict,
        auxiliaries: list[dict],
        inference_seed: int | None = None,
    ) -> None:
        target.mkdir(parents=True)
        atomic_json(target / "voice.json", self._voice_metadata(inference_seed))
        for emotion in ("normal", "happy", "sad", "angry"):
            emotion_dir = target / emotion
            emotion_dir.mkdir()
            shutil.copy2(
                self.session_dir / "clips" / f"{reference['index']:02d}.wav",
                emotion_dir / "reference.wav",
            )
            auxiliary_files = []
            for aux_index, clip in enumerate(auxiliaries, 1):
                filename = f"auxiliary-{aux_index}.wav"
                shutil.copy2(
                    self.session_dir / "clips" / f"{clip['index']:02d}.wav",
                    emotion_dir / filename,
                )
                auxiliary_files.append(filename)
            atomic_json(
                emotion_dir / "prompt.json",
                {
                    "prompt_text": reference["prompt_text"],
                    "prompt_lang": "ko",
                    "reference_file": "reference.wav",
                    "auxiliary_files": auxiliary_files,
                    "source_ids": [self.state["session_id"]],
                },
            )

    @staticmethod
    def _request_audio(voice_id: str, text: str) -> bytes:
        request = urllib.request.Request(
            "http://127.0.0.1:8001/api/tts",
            data=json.dumps(
                {
                    "text": text,
                    "voice_id": voice_id,
                    "emotion_id": "normal",
                    "emotion_strength": 0.7,
                    "speed": 1.0,
                },
                ensure_ascii=False,
            ).encode("utf-8"),
            headers={"Content-Type": "application/json; charset=utf-8"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=240) as response:
                return response.read()
        except (OSError, urllib.error.URLError) as exc:
            raise RuntimeError("등록 결과 시험 음성을 생성하지 못했습니다.") from exc

    def register(
        self, verifier: SpeakerIdentityVerifier
    ) -> tuple[str, list, float, float, list[dict]]:
        self.update("registering", "여러 문장에서 안정적인 기준 음성을 비교하고 있습니다.", 94)
        candidates = self.select_references(limit=None)
        clip_embeddings = {
            clip["index"]: verifier.embedding(
                self.session_dir / "clips" / f"{clip['index']:02d}.wav"
            )
            for clip in candidates
        }
        reference_embeddings = list(clip_embeddings.values())
        consistency = verifier.consistency(reference_embeddings)
        threshold = required_speaker_similarity(consistency)
        candidate_dir = self.session_dir / "candidate-validations"
        candidate_dir.mkdir(exist_ok=True)
        quarantine_dir = self.session_dir / "quarantine"
        quarantine_dir.mkdir(exist_ok=True)
        base_id = f"custom-zero-shot-{uuid4().hex[:12]}"
        self.state["candidate_voice_prefix"] = base_id
        atomic_json(self.state_path, self.state)
        try:
            from faster_whisper import WhisperModel
        except ImportError as exc:
            raise RuntimeError("후보 음성 발음 검사 도구를 찾지 못했습니다.") from exc
        recognizer = WhisperModel("small", device="cpu", compute_type="int8")
        results = []
        profiles: dict[tuple[int, int], Path] = {}
        selection_path = self.session_dir / "candidate-selection.json"
        for clip in candidates:
            candidate_auxiliary_indexes = quality_ranked_auxiliary_indexes(
                candidates, clip["index"]
            )
            candidate_auxiliaries = [
                next(item for item in candidates if item["index"] == index)
                for index in candidate_auxiliary_indexes
            ]
            for inference_seed in IDENTITY_CANDIDATE_SEEDS:
                voice_id = base_id
                target = self.prompts_dir / "voices" / voice_id
                self._write_profile(
                    target,
                    clip,
                    candidate_auxiliaries,
                    inference_seed=inference_seed,
                )
                validation_results = []
                for validation_index, expected_text in enumerate(VALIDATION_TEXTS):
                    if validation_index > 0:
                        first = validation_results[0]
                        if (
                            first["pronunciation_score"] < MODEL_SIMILARITY_THRESHOLD
                            or not first["boundary_words_match"]
                            or first["speaker_similarity"]
                            < MANUAL_REVIEW_MIN_SPEAKER_SIMILARITY
                        ):
                            break
                    audio_path = candidate_dir / (
                        f"candidate-{clip['index']:02d}-seed-{inference_seed}"
                        f"-text-{validation_index + 1:02d}.wav"
                    )
                    audio_path.write_bytes(self._request_audio(voice_id, expected_text))
                    recognized = self._transcribe(recognizer, audio_path)
                    pronunciation_score = similarity(expected_text, recognized)
                    boundaries_match = boundary_words_match(expected_text, recognized)
                    output_embedding = verifier.embedding(audio_path)
                    score = verifier.average_similarity(
                        output_embedding, reference_embeddings
                    )
                    validation_results.append(
                        {
                            "expected_text": expected_text,
                            "recognized_text": recognized,
                            "pronunciation_score": round(pronunciation_score, 4),
                            "speaker_similarity": round(score, 4),
                            "boundary_words_match": boundaries_match,
                            "audio_file": str(audio_path.relative_to(self.session_dir)),
                        }
                    )
                summary = summarize_candidate_probes(validation_results)
                results.append(
                    {
                        "reference_index": clip["index"],
                        "auxiliary_indexes": candidate_auxiliary_indexes,
                        "seed": inference_seed,
                        "voice_id": voice_id,
                        "speaker_similarity": round(float(summary["speaker_similarity"]), 4),
                        "pronunciation_score": round(
                            float(summary["pronunciation_score"]), 4
                        ),
                        "boundary_words_match": bool(summary["boundary_words_match"]),
                        "all_prompts_checked": len(validation_results)
                        == len(VALIDATION_TEXTS),
                        "validation_results": validation_results,
                        "selected": False,
                    }
                )
                atomic_json(
                    selection_path,
                    {
                        "recording_consistency": round(consistency, 4),
                        "speaker_similarity_threshold": round(threshold, 4),
                        "results": results,
                        "selected_reference_indexes": [],
                        "checked_at": now(),
                    },
                )
                preserved_profile = (
                    quarantine_dir
                    / f"{base_id}-candidate-{clip['index']}-seed-{inference_seed}"
                )
                os.replace(target, preserved_profile)
                profiles[(clip["index"], inference_seed)] = preserved_profile

        atomic_json(
            selection_path,
            {
                "recording_consistency": round(consistency, 4),
                "speaker_similarity_threshold": round(threshold, 4),
                "results": results,
                "selected_reference_indexes": [],
                "checked_at": now(),
            },
        )
        best = select_identity_candidate(results)
        best["selected"] = True
        primary_index = best["reference_index"]
        winning_seed = best["seed"]
        auxiliary_indexes = best["auxiliary_indexes"]
        selected = [
            next(clip for clip in candidates if clip["index"] == index)
            for index in [primary_index, *auxiliary_indexes]
        ]
        selected_target = self.prompts_dir / "voices" / base_id
        os.replace(profiles[(primary_index, winning_seed)], selected_target)
        atomic_json(
            selection_path,
            {
                "recording_consistency": round(consistency, 4),
                "speaker_similarity_threshold": round(threshold, 4),
                "results": results,
                "selected_reference_indexes": [clip["index"] for clip in selected],
                "selected_seed": winning_seed,
                "checked_at": now(),
            },
        )
        self.pending_voice_dir = selected_target
        voice_id = selected_target.name
        self.state["voice_id"] = voice_id
        self.state["selected_reference_indexes"] = [clip["index"] for clip in selected]
        self.state["recording_speaker_consistency"] = round(consistency, 4)
        self.state["candidate_speaker_similarity"] = best["speaker_similarity"]
        self.state["inference_seed"] = winning_seed
        atomic_json(self.state_path, self.state)
        if speaker_review_outcome(best["speaker_similarity"], threshold) == "blocked":
            raise ModelQualityError(
                "시험 음성이 원본 목소리와 충분히 닮지 않았습니다 "
                f"({round(best['speaker_similarity'] * 100)}%, "
                f"사용자 검토 하한 {round(MANUAL_REVIEW_MIN_SPEAKER_SIMILARITY * 100)}%)."
            )
        return (
            voice_id,
            reference_embeddings,
            consistency,
            threshold,
            best["validation_results"],
        )

    def validate_model(
        self,
        voice_id: str,
        verifier: SpeakerIdentityVerifier,
        reference_embeddings: list,
        recording_consistency: float,
        speaker_threshold: float,
        precomputed_results: list[dict] | None = None,
    ) -> bool:
        self.update("validating_model", "시험 문장의 발음과 목소리 유사도를 확인하고 있습니다.", 97)
        results = []
        if precomputed_results is not None:
            for index, result in enumerate(precomputed_results):
                validation_path = self.session_dir / (
                    "validation.wav" if index == 0 else f"validation-{index + 1}.wav"
                )
                shutil.copy2(self.session_dir / result["audio_file"], validation_path)
                results.append(
                    {
                        "expected_text": result["expected_text"],
                        "recognized_text": result["recognized_text"],
                        "score": result["pronunciation_score"],
                        "pronunciation_score": result["pronunciation_score"],
                        "speaker_similarity": result["speaker_similarity"],
                        "boundary_words_match": result["boundary_words_match"],
                        "audio_file": validation_path.name,
                    }
                )
        else:
            try:
                from faster_whisper import WhisperModel
            except ImportError as exc:
                raise RuntimeError("등록 결과 품질 검사 도구를 찾지 못했습니다.") from exc
            recognizer = WhisperModel("small", device="cpu", compute_type="int8")
            for index, expected_text in enumerate(VALIDATION_TEXTS):
                audio = self._request_audio(voice_id, expected_text)
                validation_path = self.session_dir / (
                    "validation.wav" if index == 0 else f"validation-{index + 1}.wav"
                )
                validation_path.write_bytes(audio)
                recognized = self._transcribe(recognizer, validation_path)
                score = similarity(expected_text, recognized)
                boundaries_match = boundary_words_match(expected_text, recognized)
                speaker_score = verifier.average_similarity(
                    verifier.embedding(validation_path), reference_embeddings
                )
                results.append(
                    {
                        "expected_text": expected_text,
                        "recognized_text": recognized,
                        "score": round(score, 4),
                        "pronunciation_score": round(score, 4),
                        "speaker_similarity": round(speaker_score, 4),
                        "boundary_words_match": boundaries_match,
                        "audio_file": validation_path.name,
                    }
                )

        scores = [result["score"] for result in results]
        speaker_scores = [result["speaker_similarity"] for result in results]
        pronunciation_verified = all(
            result["score"] >= MODEL_SIMILARITY_THRESHOLD
            and result["boundary_words_match"]
            for result in results
        )
        minimum_speaker_similarity = min(speaker_scores)
        verified = pronunciation_verified and minimum_speaker_similarity >= speaker_threshold
        manual_review_eligible = (
            pronunciation_verified
            and speaker_review_outcome(minimum_speaker_similarity, speaker_threshold)
            == "manual_review"
        )
        quality_path = self.session_dir / "quality.json"
        quality = {
            "verified": verified,
            "score": round(min(scores), 4),
            "quality_score": round(min(scores), 4),
            "pronunciation_score": round(min(scores), 4),
            "speaker_similarity": round(min(speaker_scores), 4),
            "average_score": round(sum(scores) / len(scores), 4),
            "threshold": MODEL_SIMILARITY_THRESHOLD,
            "pronunciation_threshold": MODEL_SIMILARITY_THRESHOLD,
            "speaker_similarity_threshold": round(speaker_threshold, 4),
            "manual_review_minimum": MANUAL_REVIEW_MIN_SPEAKER_SIMILARITY,
            "manual_review_eligible": manual_review_eligible,
            "reference_quality_verified": True,
            "recording_speaker_consistency": round(recording_consistency, 4),
            "results": results,
            "checked_at": now(),
        }
        atomic_json(quality_path, quality)
        if not verified and not manual_review_eligible:
            raise ModelQualityError(
                "등록 결과가 발음·문장 경계 또는 화자 유사도 기준에 미달했습니다 "
                f"(발음 최저 {round(min(scores) * 100)}%, "
                f"화자 유사도 최저 {round(min(speaker_scores) * 100)}%)."
            )

        assert self.pending_voice_dir is not None
        voice_path = self.pending_voice_dir / "voice.json"
        voice = json.loads(voice_path.read_text(encoding="utf-8"))
        voice["quality_verified"] = verified
        voice["manual_review_eligible"] = manual_review_eligible
        voice["quality_score"] = round(min(scores), 4)
        voice["pronunciation_score"] = round(min(scores), 4)
        voice["speaker_similarity"] = round(min(speaker_scores), 4)
        voice["speaker_similarity_threshold"] = round(speaker_threshold, 4)
        voice["quality_checked_at"] = quality["checked_at"]
        atomic_json(voice_path, voice)
        self.state["pronunciation_score"] = round(min(scores), 4)
        self.state["speaker_similarity"] = round(min(speaker_scores), 4)
        self.state["speaker_similarity_threshold"] = round(speaker_threshold, 4)
        self.state["manual_review_required"] = manual_review_eligible
        self.state["review_warning"] = (
            "자동 화자 유사도 기준보다 조금 낮습니다. 시험 음성을 처음부터 끝까지 "
            "직접 듣고 본인 목소리와 품질을 확인한 뒤에만 등록해 주세요."
            if manual_review_eligible
            else None
        )
        atomic_json(self.state_path, self.state)
        return manual_review_eligible

    def quarantine_pending_voice(self) -> None:
        quarantine_dir = self.session_dir / "quarantine"
        quarantine_dir.mkdir(exist_ok=True)
        candidates = []
        if self.pending_voice_dir and self.pending_voice_dir.is_dir():
            candidates.append(self.pending_voice_dir)
        prefix = self.state.get("candidate_voice_prefix")
        if prefix:
            exact = self.prompts_dir / "voices" / prefix
            if exact.is_dir():
                candidates.append(exact)
            candidates.extend(
                path
                for path in (self.prompts_dir / "voices").glob(f"{prefix}-candidate-*")
                if path.is_dir()
            )
        for source in dict.fromkeys(candidates):
            target = quarantine_dir / source.name
            if target.exists():
                target = quarantine_dir / f"{source.name}-{uuid4().hex[:6]}"
            os.replace(source, target)
        self.pending_voice_dir = None

    def execute(self) -> None:
        try:
            if not self.validate_recordings():
                return
            verifier = SpeakerIdentityVerifier(self.engine_root, device="cpu")
            (
                voice_id,
                references,
                consistency,
                speaker_threshold,
                candidate_results,
            ) = self.register(verifier)
            manual_review_required = self.validate_model(
                voice_id,
                verifier,
                references,
                consistency,
                speaker_threshold,
                candidate_results,
            )
            self.update(
                "pending_review",
                (
                    "자동 기준 경계 구간입니다. 시험 음성을 듣고 직접 승인해 주세요."
                    if manual_review_required
                    else "시험 음성을 듣고 목소리 등록을 승인해 주세요."
                ),
                99,
                voice_id=voice_id,
                worker_pid=None,
                error=None,
                pronunciation_score=self.state.get("pronunciation_score"),
                speaker_similarity=self.state.get("speaker_similarity"),
                speaker_similarity_threshold=self.state.get("speaker_similarity_threshold"),
                manual_review_required=manual_review_required,
                review_warning=self.state.get("review_warning"),
            )
            self.pending_voice_dir = None
        except Exception as exc:
            self.quarantine_pending_voice()
            if isinstance(exc, ModelQualityError):
                self.update(
                    "failed",
                    "생성된 시험 음성이 품질 기준을 통과하지 못했습니다.",
                    self.state.get("progress", 0),
                    worker_pid=None,
                    error=str(exc),
                    voice_id=None,
                )
                return
            self.update(
                "failed",
                "목소리 등록에 실패했습니다.",
                self.state.get("progress", 0),
                worker_pid=None,
                error=str(exc),
            )
            raise
        finally:
            pass


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project-root", type=Path, required=True)
    parser.add_argument("--session-dir", type=Path, required=True)
    parser.add_argument("--prompts-dir", type=Path, required=True)
    args = parser.parse_args()
    Pipeline(args.project_root, args.session_dir, args.prompts_dir).execute()


if __name__ == "__main__":
    main()
