from __future__ import annotations

import platform
import sys

MIN_PYTHON = (3, 10)
MAX_PYTHON = (3, 11)
MIN_VRAM_GB = 5.5


def fail(message: str) -> None:
    print(f"[FAIL] {message}")


def main() -> int:
    print("DTTS Phase 1 environment verification")
    print(f"[INFO] OS: {platform.platform()}")
    print(f"[INFO] Python: {sys.version.split()[0]}")

    if not (MIN_PYTHON <= sys.version_info[:2] < MAX_PYTHON):
        fail("Python 3.10.x is required for the GPT-SoVITS environment.")
        return 1

    try:
        import torch
    except ImportError:
        fail("PyTorch is not installed. Run scripts/setup-ai.ps1 first.")
        return 1

    print(f"[INFO] PyTorch: {torch.__version__}")
    print(f"[INFO] PyTorch CUDA runtime: {torch.version.cuda}")

    if not torch.cuda.is_available():
        fail("torch.cuda.is_available() returned False.")
        return 1

    device = torch.device("cuda:0")
    props = torch.cuda.get_device_properties(device)
    vram_gb = props.total_memory / 1024**3
    print(f"[INFO] GPU: {props.name}")
    print(f"[INFO] VRAM: {vram_gb:.2f} GB")
    print(f"[INFO] Compute capability: {props.major}.{props.minor}")

    if vram_gb < MIN_VRAM_GB:
        fail(f"At least {MIN_VRAM_GB:.1f} GB VRAM is expected.")
        return 1

    # 실제 GPU 연산으로 드라이버/런타임/디바이스 조합을 확인합니다.
    left = torch.tensor([1.0, 2.0, 3.0], device=device)
    right = torch.tensor([4.0, 5.0, 6.0], device=device)
    result = torch.dot(left, right).item()
    if result != 32.0:
        fail(f"Unexpected CUDA calculation result: {result}")
        return 1

    allocated_mb = torch.cuda.memory_allocated(device) / 1024**2
    print(f"[INFO] Test allocation: {allocated_mb:.2f} MB")
    print("[PASS] CUDA verification passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
