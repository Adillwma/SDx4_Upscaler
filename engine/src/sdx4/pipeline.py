"""Upscaling one image from start to finish."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np
import torch

from .backends import Backend, load_backend
from .control import JobControl
from .device import is_out_of_memory, pick_device, release_memory
from .errors import EngineError
from .image_io import SourceImage, check_size, resize
from .models import FACE_MODEL, get_model
from .settings import UpscaleSettings
from .tiling import Tile, TilePlan, upscale_tiled

log = logging.getLogger(__name__)


@dataclass
class Hooks:
    """Progress callbacks. ``fraction`` runs from 0 to 1 over the whole image."""

    stage: Callable[[str], None] = lambda _stage: None
    progress: Callable[[float, int, int, int, int], None] = lambda *_: None
    working: Callable[[Tile], None] = lambda _tile: None  # a tile is about to start
    tile: Callable[[Tile, np.ndarray], None] = lambda *_: None
    notice: Callable[[str], None] = lambda _text: None


@dataclass
class Upscaler:
    """Keeps the models loaded between images and between jobs."""

    _backend: Backend | None = None
    _backend_key: tuple = ()
    _faces: object | None = None
    _faces_key: tuple = ()
    device: torch.device = field(default_factory=lambda: torch.device("cpu"))

    def release(self) -> None:
        self._backend, self._backend_key = None, ()
        self._faces, self._faces_key = None, ()
        release_memory()

    def backend(self, settings: UpscaleSettings) -> Backend:
        self.device = pick_device(settings.device)
        half = settings.precision == "auto" and self.device.type != "cpu"
        key = (settings.model, str(self.device), half)
        if key != self._backend_key:
            self.release()
            try:
                self._backend = load_backend(get_model(settings.model), self.device, half)
            except Exception as exc:
                if is_out_of_memory(exc):
                    raise EngineError("There isn't enough free memory to load this model.") from exc
                raise
            self._backend_key = key
        assert self._backend is not None
        return self._backend

    def _face_restorer(self):
        from .faces import FaceRestorer

        if self._faces_key != (str(self.device),):
            self._faces = FaceRestorer(get_model(FACE_MODEL), self.device)
            self._faces_key = (str(self.device),)
        return self._faces

    def upscale(
        self,
        source: SourceImage,
        settings: UpscaleSettings,
        control: JobControl | None = None,
        hooks: Hooks | None = None,
    ) -> np.ndarray:
        """Returns the upscaled 8-bit RGB pixels."""
        control, hooks = control or JobControl(), hooks or Hooks()
        width, height = source.size
        check_size(width, height, get_model(settings.model).scale, settings.scale, settings.format)
        if settings.restore_faces and not get_model(FACE_MODEL).installed:
            raise EngineError("Face restoration needs the GFPGAN model. Download it first.")
        control.check()
        hooks.stage("loading")
        backend = self.backend(settings)
        control.check()
        hooks.stage("upscaling")
        result = self._run_tiles(backend, source.rgb, settings, control, hooks)
        result = resize(result, (width * settings.scale, height * settings.scale))
        if settings.restore_faces:
            hooks.stage("faces")
            result = self._restore_faces(source.rgb, result, settings, control)
        return result

    def _run_tiles(self, backend, rgb, settings, control, hooks) -> np.ndarray:
        height, width = rgb.shape[:2]
        tile_size = settings.tile or backend.auto_tile()
        while True:
            overlap = min(backend.overlap(tile_size), tile_size // 2)
            total = len(TilePlan(width, height, tile_size, overlap))
            log.info("%d tiles of up to %d px, overlap %d px", total, tile_size, overlap)

            def run(pixels: np.ndarray, tile: Tile, total: int = total) -> np.ndarray:
                control.check()
                hooks.working(tile)

                def on_step(step: int, steps: int) -> None:
                    fraction = (tile.index + step / steps) / total
                    hooks.progress(fraction, tile.index + 1, total, step, steps)
                    control.check()

                return backend.run(pixels, tile, on_step)

            failed = False
            try:
                hooks.progress(0, 1, total, 0, 1)
                backend.begin(width, height, settings)
                return upscale_tiled(
                    rgb, backend.scale, tile_size, overlap, run, lambda t, _n, px: hooks.tile(t, px)
                )
            except Exception as exc:
                if not is_out_of_memory(exc):
                    raise
                failed = True
            # Retry outside the except block: the traceback keeps tensors alive.
            if failed:
                release_memory()
                # A tile larger than the image is the same as one of the image's size.
                smaller = min(tile_size, max(width, height)) // 2 // 8 * 8
                if smaller < backend.smallest_tile:
                    raise EngineError(
                        "There isn't enough memory, even with the smallest tiles. "
                        "Close other apps, or pick a smaller model."
                    )
                hooks.notice(f"Ran out of memory. Retrying with {smaller} px tiles.")
                tile_size = smaller

    def _restore_faces(self, rgb, result, settings, control) -> np.ndarray:
        from .faces import detect_faces

        faces = detect_faces(rgb) * settings.scale
        log.info("%d faces found", len(faces))
        if len(faces) == 0 or settings.face_strength == 0:
            return result
        restorer = self._face_restorer()
        result = np.array(result)  # resize() may return a read-only view
        for landmarks in faces:
            control.check()
            restorer.apply(result, landmarks, settings.face_strength)
        return result
