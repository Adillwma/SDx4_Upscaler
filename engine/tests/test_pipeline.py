import numpy as np
import pytest
import torch

from sdx4 import pipeline
from sdx4.backends.bicubic import BicubicBackend
from sdx4.control import JobControl
from sdx4.errors import Cancelled, EngineError
from sdx4.image_io import SourceImage
from sdx4.models import get_model
from sdx4.pipeline import Hooks, Upscaler
from sdx4.settings import UpscaleSettings


def source(width=500, height=300):
    y, x = np.mgrid[0:height, 0:width]
    rgb = np.stack([x % 256, y % 256, (x + y) % 256], axis=2).astype(np.uint8)
    return SourceImage(rgb)


def settings(**options):
    return UpscaleSettings(model="bicubic", **options)


@pytest.mark.parametrize("scale", [2, 3, 4])
def test_output_scale(scale):
    assert Upscaler().upscale(source(), settings(scale=scale)).shape == (
        300 * scale,
        500 * scale,
        3,
    )


def test_progress_rises_from_zero_to_one():
    seen = []
    Upscaler().upscale(
        source(), settings(tile=128), hooks=Hooks(progress=lambda f, *_: seen.append(f))
    )
    assert seen[0] == 0 and seen[-1] == 1 and seen == sorted(seen)


def test_cancel_stops_at_the_next_tile():
    control, tiles = JobControl(), []

    def on_tile(tile, _):
        tiles.append(tile)
        control.cancel()

    with pytest.raises(Cancelled):
        Upscaler().upscale(source(), settings(tile=128), control, Hooks(tile=on_tile))
    assert len(tiles) == 1


class LimitedMemory(BicubicBackend):
    limit = 200

    def run(self, pixels, tile, on_step):
        if max(pixels.shape) > self.limit:
            raise torch.OutOfMemoryError("CUDA out of memory")
        return super().run(pixels, tile, on_step)


def test_out_of_memory_retries_with_smaller_tiles(monkeypatch):
    monkeypatch.setattr(
        pipeline, "load_backend", lambda spec, device, half: LimitedMemory(spec, device)
    )
    notices = []
    result = Upscaler().upscale(source(), settings(tile=512), hooks=Hooks(notice=notices.append))
    assert result.shape == (1200, 2000, 3)
    assert len(notices) == 2 and "120 px" in notices[-1]


def test_out_of_memory_gives_up_with_an_explanation(monkeypatch):
    monkeypatch.setattr(LimitedMemory, "limit", 10)
    monkeypatch.setattr(
        pipeline, "load_backend", lambda spec, device, half: LimitedMemory(spec, device)
    )
    with pytest.raises(EngineError, match="enough memory"):
        Upscaler().upscale(source(), settings())


def test_missing_models_are_reported():
    with pytest.raises(EngineError, match="hasn't been downloaded"):
        Upscaler().upscale(source(), UpscaleSettings())
    with pytest.raises(EngineError, match="Download it first"):
        Upscaler().upscale(source(), settings(restore_faces=True))


def test_stable_diffusion_is_the_default():
    assert get_model(UpscaleSettings().model).mode == "best"


@pytest.mark.weights
def test_real_model_matches_bicubic_layout():
    """Detail may differ; position and brightness must not."""
    image = source(300, 200)
    image.rgb[:] = 60
    image.rgb[50:150, 100:250] = 200
    fast = Upscaler().upscale(image, UpscaleSettings(model="realesr-general-x4v3", tile=128))
    plain = Upscaler().upscale(image, settings())
    assert np.abs(fast.astype(int) - plain).mean() < 5
