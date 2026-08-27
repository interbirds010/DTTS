"""GPT-SoVITS의 ERes2NetV2를 이용한 로컬 화자 동일성 검사."""

from __future__ import annotations

from itertools import combinations
from pathlib import Path

MANUAL_REVIEW_MIN_SPEAKER_SIMILARITY = 0.70


class SpeakerIdentityError(RuntimeError):
    """화자 임베딩을 계산할 수 없을 때 발생합니다."""


class SpeakerIdentityVerifier:
    """한 번 로드한 ERes2NetV2 모델로 WAV 화자 임베딩을 계산합니다."""

    def __init__(self, engine_root: Path, device: str = "cpu") -> None:
        self.engine_root = engine_root.resolve()
        self.device = device
        try:
            import sys

            import torch

            eres2net_dir = self.engine_root / "GPT_SoVITS" / "eres2net"
            if str(eres2net_dir) not in sys.path:
                sys.path.insert(0, str(eres2net_dir))
            from ERes2NetV2 import ERes2NetV2

            checkpoint = (
                self.engine_root
                / "GPT_SoVITS/pretrained_models/sv/pretrained_eres2netv2w24s4ep4.ckpt"
            )
            if not checkpoint.is_file():
                raise SpeakerIdentityError("화자 동일성 검사 모델 파일을 찾을 수 없습니다.")
            state = torch.load(checkpoint, map_location="cpu", weights_only=False)
            model = ERes2NetV2(baseWidth=24, scale=4, expansion=4)
            model.load_state_dict(state)
            self._torch = torch
            self._model = model.eval().to(device)
        except SpeakerIdentityError:
            raise
        except Exception as exc:
            raise SpeakerIdentityError("화자 동일성 검사 모델을 불러오지 못했습니다.") from exc

    def embedding(self, wav_path: Path):
        """WAV를 16kHz 모노로 변환해 정규화된 화자 임베딩을 반환합니다."""
        try:
            import kaldi as Kaldi
            import torchaudio

            waveform, sample_rate = torchaudio.load(str(wav_path))
            waveform = waveform.mean(dim=0, keepdim=True)
            if sample_rate != 16_000:
                waveform = torchaudio.functional.resample(waveform, sample_rate, 16_000)
            waveform = waveform.to(self.device)
            with self._torch.no_grad():
                features = self._torch.stack(
                    [
                        Kaldi.fbank(
                            channel.unsqueeze(0),
                            num_mel_bins=80,
                            sample_frequency=16_000,
                            dither=0,
                        )
                        for channel in waveform
                    ]
                )
                value = self._model.forward3(features).reshape(-1).float()
                return self._torch.nn.functional.normalize(value, dim=0).cpu()
        except Exception as exc:
            raise SpeakerIdentityError(
                f"'{wav_path.name}'에서 화자 특징을 계산하지 못했습니다."
            ) from exc

    def similarity(self, first, second) -> float:
        return float(self._torch.nn.functional.cosine_similarity(first, second, dim=0).item())

    def average_similarity(self, candidate, references: list) -> float:
        if not references:
            raise SpeakerIdentityError("비교할 원본 녹음이 없습니다.")
        return sum(self.similarity(candidate, item) for item in references) / len(references)

    def consistency(self, references: list) -> float:
        pairs = list(combinations(references, 2))
        if not pairs:
            raise SpeakerIdentityError("화자 일관성 검사에는 원본 녹음이 두 개 이상 필요합니다.")
        return sum(self.similarity(first, second) for first, second in pairs) / len(pairs)


def required_speaker_similarity(recording_consistency: float) -> float:
    """원본 일관성보다 최대 0.18 낮되 절대 0.75 아래로 허용하지 않습니다."""
    return min(0.90, max(0.75, recording_consistency - 0.18))
