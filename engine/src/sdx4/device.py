"""Choosing a device, and a tile size that fits its free memory."""

from __future__ import annotations

import gc

import psutil
import torch

TILE_SIZES = (1024, 768, 512, 384, 256, 192, 128, 64)


def pick_device(preference: str = "auto") -> torch.device:
    if preference != "cpu":
        if torch.cuda.is_available():
            return torch.device("cuda")
        if torch.backends.mps.is_available():
            return torch.device("mps")
    return torch.device("cpu")


def free_memory(device: torch.device) -> int:
    if device.type == "cuda":
        free, _ = torch.cuda.mem_get_info(device)
        # Memory PyTorch holds but isn't using can be reused by the next tile.
        cached = torch.cuda.memory_reserved(device) - torch.cuda.memory_allocated(device)
        return free + cached
    return psutil.virtual_memory().available


def describe(device: torch.device) -> dict:
    if device.type == "cuda":
        info = torch.cuda.get_device_properties(device)
        return {"type": "cuda", "name": info.name, "memory": info.total_memory}
    name = "Apple GPU" if device.type == "mps" else "CPU"
    return {"type": device.type, "name": name, "memory": psutil.virtual_memory().total}


def largest_tile(bytes_per_pixel: int, free: int, choices: tuple[int, ...] = TILE_SIZES) -> int:
    """The largest tile expected to use at most 70% of the free memory."""
    for tile in choices:
        if tile * tile * bytes_per_pixel <= free * 0.7:
            return tile
    return choices[-1]


def release_memory() -> None:
    gc.collect()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()
    if torch.backends.mps.is_available():
        torch.mps.empty_cache()


def is_out_of_memory(exc: BaseException) -> bool:
    if isinstance(exc, (torch.OutOfMemoryError, MemoryError)):
        return True
    text = str(exc).lower()
    return isinstance(exc, RuntimeError) and (
        "out of memory" in text or "can't allocate memory" in text or "not enough memory" in text
    )
