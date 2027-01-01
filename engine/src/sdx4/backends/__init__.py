"""Model backends. Each one upscales a single tile; tiling lives elsewhere."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable

import numpy as np
import torch

from ..errors import EngineError
from ..models import ModelSpec
from ..settings import UpscaleSettings
from ..tiling import Tile

StepCallback = Callable[[int, int], None]


class Backend(ABC):
    """``begin`` is called once per image, then ``run`` once per tile."""

    def __init__(self, spec: ModelSpec, device: torch.device):
        self.spec = spec
        self.device = device
        self.scale = spec.scale

    @abstractmethod
    def auto_tile(self) -> int: ...

    @property
    def smallest_tile(self) -> int:
        return 64

    def overlap(self, tile: int) -> int:
        return max(16, tile // 16)

    def begin(self, width: int, height: int, settings: UpscaleSettings) -> None:
        del width, height, settings

    @abstractmethod
    def run(self, pixels: np.ndarray, tile: Tile, on_step: StepCallback) -> np.ndarray: ...


def load_backend(spec: ModelSpec, device: torch.device, half: bool) -> Backend:
    if not spec.installed:
        raise EngineError(f"{spec.name} hasn't been downloaded yet.")
    if spec.mode == "fast":
        from .fast import FastBackend

        return FastBackend(spec, device, half)
    if spec.mode == "best":
        from .diffusion import DiffusionBackend

        return DiffusionBackend(spec, device, half)
    if spec.mode == "test":
        from .bicubic import BicubicBackend

        return BicubicBackend(spec, device)
    raise EngineError(f"{spec.name} can't upscale images.")
