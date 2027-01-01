import numpy as np
import pytest

from sdx4.tiling import TilePlan, axis_weights, plan_axis, upscale_tiled


@pytest.mark.parametrize("tile,overlap", [(128, 16), (192, 32), (512, 32), (64, 32), (128, 0)])
def test_every_length_is_covered_in_bounds_with_enough_overlap(tile, overlap):
    for length in range(1, 4200):
        spans = plan_axis(length, tile, overlap)
        assert spans[0].start == 0 and spans[-1].stop == length
        assert all(s.size == min(tile, length) for s in spans)
        for a, b in zip(spans, spans[1:], strict=False):
            assert b.start > a.start
            assert a.stop - b.start >= overlap


@pytest.mark.parametrize("tile,overlap", [(128, 16), (64, 32), (128, 0)])
def test_weights_sum_to_one_everywhere(tile, overlap):
    for length in range(1, 1500):
        spans = plan_axis(length, tile, overlap)
        total = np.zeros(length)
        for span, weight in zip(spans, axis_weights(spans, overlap), strict=True):
            assert weight.min() >= 0
            total[span.start : span.stop] += weight
        np.testing.assert_allclose(total, 1, atol=1e-5)


def nearest(scale):
    return lambda tile, _: tile.repeat(scale, 0).repeat(scale, 1)


# Includes the sizes that came out with black strips, shifted tiles or a crash
# in v0.9.1: 4032 wide, 800, 1600, 2048, and one side of 120 or less.
@pytest.mark.parametrize(
    "size",
    [(4032, 40), (800, 600), (1600, 90), (2048, 130), (100, 300), (120, 130), (1, 1), (129, 128)],
)
@pytest.mark.parametrize("tile,overlap", [(128, 16), (64, 32)])
def test_tiled_result_equals_untiled(size, tile, overlap):
    width, height = size
    image = np.random.default_rng(0).integers(0, 256, (height, width, 3), dtype=np.uint8)
    result = upscale_tiled(image, 4, tile, overlap, nearest(4))
    np.testing.assert_array_equal(result, image.repeat(4, 0).repeat(4, 1))


def test_seams_are_feathered():
    """Two tiles that disagree must fade into each other without a step."""
    image = np.zeros((64, 112, 3), dtype=np.uint8)
    result = upscale_tiled(
        image, 1, 64, 16, lambda t, tile: np.full_like(t, 0.2 if tile.col == 0 else 0.8)
    )
    line = result[32, :, 0].astype(int)
    assert line[0] == 51 and line[-1] == 204
    assert np.abs(np.diff(line)).max() <= 11


def test_plan_order_and_count():
    plan = TilePlan(300, 200, 128, 16)
    tiles = list(plan)
    assert len(tiles) == len(plan) == 6
    assert [t.index for t in tiles] == list(range(6))


def test_rejects_wrong_tile_shape():
    with pytest.raises(ValueError, match="expected"):
        upscale_tiled(np.zeros((8, 8, 3), np.uint8), 4, 64, 8, lambda t, _: t)
