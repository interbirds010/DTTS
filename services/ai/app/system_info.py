from __future__ import annotations

import platform
import sys
from typing import Any


def collect_system_info() -> dict[str, Any]:
    """Return diagnostics without making CUDA a server startup requirement."""

    info: dict[str, Any] = {
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "torch_installed": False,
        "cuda_available": False,
        "gpu": None,
    }

    try:
        import torch
    except ImportError:
        return info

    info.update(
        torch_installed=True,
        torch_version=torch.__version__,
        torch_cuda_version=torch.version.cuda,
        cuda_available=torch.cuda.is_available(),
    )

    if torch.cuda.is_available():
        props = torch.cuda.get_device_properties(0)
        info["gpu"] = {
            "name": props.name,
            "vram_gb": round(props.total_memory / 1024**3, 2),
            "compute_capability": f"{props.major}.{props.minor}",
        }

    return info
