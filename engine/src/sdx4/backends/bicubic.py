from __future__ import annotations

import numpy as np
from PIL import Image

from . import Backend


class BicubicBackend(Backend):
    def auto_tile(self) -> int:
        return 256

    def run(self, pixels, tile, on_step):
        size = (pixels.shape[1] * self.scale, pixels.shape[0] * self.scale)
        channels = [
            np.asarray(Image.fromarray(pixels[:, :, c]).resize(size, Image.Resampling.BICUBIC))
            for c in range(3)
        ]
        on_step(1, 1)
        return np.stack(channels, axis=2)
