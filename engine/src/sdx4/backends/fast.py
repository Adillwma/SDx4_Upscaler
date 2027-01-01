"""Single-pass super-resolution networks, loaded through Spandrel."""

from __future__ import annotations

import numpy as np
import torch
from spandrel import ImageModelDescriptor, ModelLoader

from ..device import free_memory, largest_tile
from ..errors import EngineError
from . import Backend

# Peak working memory per input pixel at full precision, measured and rounded up.
BYTES_PER_PIXEL = {"ESRGAN": 14_000, "Compact": 4_000}


class FastBackend(Backend):
    def __init__(self, spec, device, half):
        super().__init__(spec, device)
        model = ModelLoader(device="cpu").load_from_file(spec.path)
        if not isinstance(model, ImageModelDescriptor) or model.input_channels != 3:
            raise EngineError(f"{spec.name} isn't an RGB upscaling model.")
        self.half = half and model.supports_half
        self.scale = model.scale
        self.model = model.to(device).eval()
        if self.half:
            self.model.half()

    def auto_tile(self) -> int:
        cost = BYTES_PER_PIXEL.get(self.model.architecture.id, 20_000)
        tile = largest_tile(cost // (2 if self.half else 1), free_memory(self.device))
        # On a CPU big tiles are no faster and make progress and cancelling sluggish.
        return min(tile, 256) if self.device.type == "cpu" else tile

    @torch.inference_mode()
    def run(self, pixels, tile, on_step):
        x = torch.from_numpy(pixels).permute(2, 0, 1)[None].to(self.device)
        y = self.model(x.half() if self.half else x)
        result = y[0].permute(1, 2, 0).float().cpu().numpy()
        if not np.isfinite(result).all():
            raise EngineError("The model produced invalid pixels. Set precision to Full and retry.")
        on_step(1, 1)
        return result
