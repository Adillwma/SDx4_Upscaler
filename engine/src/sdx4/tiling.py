"""Tile planning and blending.

This is the only place that decides where tiles go. Everything is planned in
source pixels and multiplied by the (integer) model scale for the output, so
input and output positions cannot drift apart.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class Span:
    start: int
    stop: int

    @property
    def size(self) -> int:
        return self.stop - self.start


@dataclass(frozen=True)
class Tile:
    index: int
    row: int
    col: int
    y: Span
    x: Span


def plan_axis(length: int, tile: int, overlap: int) -> list[Span]:
    """Cover ``length`` pixels with equally sized spans that never leave the image.

    Neighbouring spans share at least ``overlap`` pixels. Spare overlap is
    spread evenly instead of being dumped on the last tile.
    """
    if length < 1 or tile < 1:
        raise ValueError("length and tile must be positive")
    if not 0 <= overlap <= tile // 2:
        raise ValueError("overlap must be between 0 and half the tile size")
    if length <= tile:
        return [Span(0, length)]
    step = tile - overlap
    last = length - tile
    gaps = -(-last // step)
    return [Span(s, s + tile) for s in (i * last // gaps for i in range(gaps + 1))]


def axis_weights(spans: list[Span], overlap: int) -> list[np.ndarray]:
    """Blend weights per span. They sum to one at every pixel of the axis.

    Each seam is a linear ramp, ``overlap`` pixels wide, centred in the region
    the two tiles really share, so the least reliable tile edges count least.
    """
    weights = [np.ones(s.size, dtype=np.float64) for s in spans]
    for i in range(len(spans) - 1):
        left, right = spans[i], spans[i + 1]
        shared = left.stop - right.start
        ramp = min(overlap, shared)
        begin = right.start + (shared - ramp) // 2
        rise = (np.arange(ramp) + 0.5) / ramp if ramp else np.empty(0)
        offset = begin - left.start
        weights[i][offset : offset + ramp] *= 1 - rise
        weights[i][offset + ramp :] = 0
        offset = begin - right.start
        weights[i + 1][:offset] = 0
        weights[i + 1][offset : offset + ramp] *= rise
    total = np.zeros(spans[-1].stop, dtype=np.float64)
    for span, weight in zip(spans, weights, strict=True):
        total[span.start : span.stop] += weight
    return [
        (w / total[s.start : s.stop]).astype(np.float32)
        for s, w in zip(spans, weights, strict=True)
    ]


class TilePlan:
    def __init__(self, width: int, height: int, tile: int, overlap: int):
        self.width, self.height = width, height
        self.tile, self.overlap = tile, overlap
        self.columns = plan_axis(width, tile, overlap)
        self.rows = plan_axis(height, tile, overlap)

    def __len__(self) -> int:
        return len(self.columns) * len(self.rows)

    def __iter__(self) -> Iterator[Tile]:
        index = 0
        for r, y in enumerate(self.rows):
            for c, x in enumerate(self.columns):
                yield Tile(index, r, c, y, x)
                index += 1


def _scaled(spans: list[Span], scale: int) -> list[Span]:
    return [Span(s.start * scale, s.stop * scale) for s in spans]


class Blender:
    """Blends tiles, given in plan order, into an 8-bit image.

    Only one row of tiles is held as floats. Finished lines are written to the
    8-bit result as soon as no later tile can touch them.
    """

    def __init__(self, plan: TilePlan, scale: int):
        self.scale = scale
        self.columns = _scaled(plan.columns, scale)
        self.rows = _scaled(plan.rows, scale)
        self._wx = axis_weights(self.columns, plan.overlap * scale)
        self._wy = axis_weights(self.rows, plan.overlap * scale)
        self.result = np.empty((plan.height * scale, plan.width * scale, 3), dtype=np.uint8)
        self._band = np.zeros((self.rows[0].size, plan.width * scale, 3), dtype=np.float32)
        self._row = 0

    def add(self, tile: Tile, pixels: np.ndarray) -> None:
        y, x = self.rows[tile.row], self.columns[tile.col]
        if pixels.shape != (y.size, x.size, 3):
            raise ValueError(f"tile is {pixels.shape}, expected {(y.size, x.size, 3)}")
        if tile.row != self._row:
            self._advance(tile.row)
        weight = self._wy[tile.row][:, None, None] * self._wx[tile.col][None, :, None]
        self._band[:, x.start : x.stop] += pixels * weight

    def _flush(self, start: int, stop: int) -> None:
        band = self._band[: stop - start]
        np.clip(band, 0, 1, out=band)
        self.result[start:stop] = (band * 255 + 0.5).astype(np.uint8)

    def _advance(self, row: int) -> None:
        old, new = self.rows[self._row], self.rows[row]
        done = new.start - old.start
        self._flush(old.start, new.start)
        keep = self._band[done:].copy()
        self._band[: len(keep)] = keep
        self._band[len(keep) :] = 0
        self._row = row

    def finish(self) -> np.ndarray:
        last = self.rows[self._row]
        self._flush(last.start, last.stop)
        return self.result


def upscale_tiled(
    image: np.ndarray,
    scale: int,
    tile: int,
    overlap: int,
    run: Callable[[np.ndarray, Tile], np.ndarray],
    on_tile: Callable[[Tile, int, np.ndarray], None] | None = None,
) -> np.ndarray:
    """Upscale an ``HxWx3`` 8-bit image tile by tile with ``run``."""
    height, width = image.shape[:2]
    plan = TilePlan(width, height, tile, overlap)
    blender = Blender(plan, scale)
    for t in plan:
        source = image[t.y.start : t.y.stop, t.x.start : t.x.stop].astype(np.float32) / 255
        pixels = run(source, t)
        blender.add(t, pixels)
        if on_tile:
            on_tile(t, len(plan), pixels)
    return blender.finish()
