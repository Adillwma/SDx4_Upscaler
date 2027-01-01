"""The Stable Diffusion x4 upscaler."""

from __future__ import annotations

import logging
import secrets

import numpy as np
import torch

from ..device import free_memory, largest_tile
from ..errors import EngineError
from ..models import VARIANT, snapshot_path
from . import Backend

log = logging.getLogger(__name__)

MULTIPLE = 8  # the UNet halves its input three times
GIB = 1 << 30


class DiffusionBackend(Backend):
    def __init__(self, spec, device, half):
        super().__init__(spec, device)
        from diffusers import StableDiffusionUpscalePipeline

        # Half precision on a CPU is slower, not faster.
        dtype = torch.float16 if half and device.type != "cpu" else torch.float32
        self.pipe = StableDiffusionUpscalePipeline.from_pretrained(
            snapshot_path(spec), dtype=dtype, variant=VARIANT, local_files_only=True
        )
        self.pipe.set_progress_bar_config(disable=True)
        # The decoder overflows at half precision, which shows up as black tiles.
        self.pipe.vae.register_to_config(force_upcast=True)
        self.offloaded = device.type == "cuda" and free_memory(device) < 7 * GIB
        if self.offloaded:
            log.info("Little GPU memory is free: keeping idle parts of the model in RAM")
            self.pipe.enable_model_cpu_offload()
        else:
            self.pipe.to(device)
        self.settings = None
        self.noise: torch.Tensor | None = None
        self.seed = 0

    def auto_tile(self) -> int:
        if self.device.type == "cpu":
            return 128
        # Trained on 128 px inputs (512 px outputs); much larger tiles lose coherence.
        return largest_tile(200_000, free_memory(self.device), (256, 192, 128, 64))

    def overlap(self, tile: int) -> int:
        return max(16, tile // 4)

    def begin(self, width, height, settings):
        self.settings = settings
        self.seed = secrets.randbits(32) if settings.seed is None else settings.seed
        # One noise field for the whole image: neighbouring tiles start from the
        # same noise where they overlap, so they agree on the detail they invent.
        generator = torch.Generator("cpu").manual_seed(self.seed)
        channels = self.pipe.vae.config.latent_channels
        padded = (1, channels, height + MULTIPLE, width + MULTIPLE)
        self.noise = torch.randn(padded, generator=generator)

    def run(self, pixels, tile, on_step):
        s, noise = self.settings, self.noise
        assert s is not None and noise is not None, "begin() was not called"
        height, width = pixels.shape[:2]
        pad_h, pad_w = -height % MULTIPLE, -width % MULTIPLE
        padded = np.pad(pixels, ((0, pad_h), (0, pad_w), (0, 0)), mode="edge")
        latents = noise[
            :, :, tile.y.start : tile.y.stop + pad_h, tile.x.start : tile.x.stop + pad_w
        ].to(self.device, self.pipe.unet.dtype)

        result = self.pipe(
            prompt=s.prompt,
            negative_prompt=s.negative_prompt,
            image=padded[None],
            num_inference_steps=s.steps,
            guidance_scale=s.guidance,
            noise_level=s.noise_level,
            latents=latents.contiguous(),
            generator=torch.Generator("cpu").manual_seed(self.seed),
            callback=lambda step, _t, _l: on_step(step + 1, s.steps),
            callback_steps=1,
            output_type="np",
        ).images[0]
        if not np.isfinite(result).all():
            raise EngineError("The model produced invalid pixels. Set precision to Full and retry.")
        return result[: height * self.scale, : width * self.scale].astype(np.float32)
