"""The model catalogue, and downloading models safely.

A model only counts as installed once its download has been verified, so an
interrupted download can simply be started again.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import httpx

from .errors import Cancelled, EngineError
from .settings import models_dir

# Half-precision weights: half the download, and no visible difference.
VARIANT = "fp16"

Progress = Callable[[int, int | None], None]


@dataclass(frozen=True)
class ModelSpec:
    id: str
    name: str
    mode: Literal["fast", "best", "face", "test"]
    description: str
    license: str
    homepage: str
    size: int
    scale: int = 4
    url: str | None = None
    sha256: str | None = None
    repo: str | None = None
    revision: str | None = None

    @property
    def path(self) -> Path:
        name = self.url.rsplit("/", 1)[1] if self.url else self.id
        return models_dir() / name

    @property
    def installed(self) -> bool:
        if self.mode == "test":
            return True
        if self.repo:
            return (self.path / "complete.json").is_file()
        return self.path.is_file()


_ESRGAN = "https://github.com/xinntao/Real-ESRGAN"

CATALOGUE = {
    spec.id: spec
    for spec in (
        ModelSpec(
            "sdx4",
            "Stable Diffusion x4",
            "best",
            "Invents the most convincing detail. Slow; an NVIDIA GPU is recommended.",
            "CreativeML Open RAIL++-M",
            "https://huggingface.co/stabilityai/stable-diffusion-x4-upscaler",
            1_740_000_000,
            repo="stabilityai/stable-diffusion-x4-upscaler",
            revision="572c99286543a273bfd17fac263db5a77be12c4c",
        ),
        ModelSpec(
            "realesrgan-x4plus",
            "Real-ESRGAN x4plus",
            "fast",
            "Good all-round choice for photos.",
            "BSD-3-Clause",
            _ESRGAN,
            67_040_989,
            url=f"{_ESRGAN}/releases/download/v0.1.0/RealESRGAN_x4plus.pth",
            sha256="4fa0d38905f75ac06eb49a7951b426670021be3018265fd191d2125df9d682f1",
        ),
        ModelSpec(
            "realesr-general-x4v3",
            "Real-ESRGAN General v3",
            "fast",
            "Smallest and quickest. Suits large batches and computers without a GPU.",
            "BSD-3-Clause",
            _ESRGAN,
            4_885_111,
            url=f"{_ESRGAN}/releases/download/v0.2.5.0/realesr-general-x4v3.pth",
            sha256="8dc7edb9ac80ccdc30c3a5dca6616509367f05fbc184ad95b731f05bece96292",
        ),
        ModelSpec(
            "realesrgan-x4plus-anime",
            "Real-ESRGAN Anime 6B",
            "fast",
            "For illustrations, line art and anime.",
            "BSD-3-Clause",
            _ESRGAN,
            17_938_799,
            url=f"{_ESRGAN}/releases/download/v0.2.2.4/RealESRGAN_x4plus_anime_6B.pth",
            sha256="f872d837d3c90ed2e05227bed711af5671a6fd1c9f7d7e91c911a61f155e99da",
        ),
        ModelSpec(
            "gfpgan-1.4",
            "GFPGAN v1.4",
            "face",
            "Restores faces after upscaling.",
            "Apache-2.0, with third-party parts under other terms",
            "https://github.com/TencentARC/GFPGAN",
            348_632_874,
            scale=1,
            url="https://github.com/TencentARC/GFPGAN/releases/download/v1.3.4/GFPGANv1.4.pth",
            sha256="e2cd4703ab14f4d01fd1383a8a8b266f9a5833dacee8e6a79d3bf21a1b6be5ad",
        ),
        ModelSpec(
            "bicubic",
            "Bicubic (no AI)",
            "test",
            "Plain resizing, for testing the app without a model.",
            "None",
            "",
            0,
        ),
    )
}

FACE_MODEL = "gfpgan-1.4"


def get_model(model_id: str) -> ModelSpec:
    try:
        return CATALOGUE[model_id]
    except KeyError:
        raise EngineError(f"There is no model called {model_id!r}.") from None


def _check_space(folder: Path, size: int) -> None:
    free = shutil.disk_usage(folder).free
    if free < size * 1.05:
        raise EngineError(
            f"The download needs {size / 1e9:.1f} GB and only {free / 1e9:.1f} GB is free on disk."
        )


def _download_file(spec: ModelSpec, progress: Progress, stop: threading.Event) -> None:
    assert spec.url
    target = spec.path
    partial = target.with_name(target.name + ".part")
    digest = hashlib.sha256()
    done = 0
    try:
        with (
            httpx.stream("GET", spec.url, follow_redirects=True, timeout=30) as response,
            open(partial, "wb") as file,
        ):
            response.raise_for_status()
            total = int(response.headers.get("content-length", spec.size))
            for chunk in response.iter_bytes(1 << 20):
                if stop.is_set():
                    raise Cancelled
                file.write(chunk)
                digest.update(chunk)
                done += len(chunk)
                progress(done, total)
        if digest.hexdigest() != spec.sha256:
            raise EngineError(f"The download of {spec.name} was corrupted. Please try again.")
        os.replace(partial, target)
    finally:
        partial.unlink(missing_ok=True)


def _folder_size(folder: Path) -> int:
    total = 0
    for root, _, files in os.walk(folder):
        for name in files:
            path = os.path.join(root, name)
            try:
                if not os.path.islink(path):
                    total += os.path.getsize(path)
            except OSError:
                pass  # temporary files come and go during a download
    return total


def _download_repo(spec: ModelSpec, progress: Progress, stop: threading.Event) -> None:
    from diffusers import StableDiffusionUpscalePipeline

    assert spec.repo
    spec.path.mkdir(parents=True, exist_ok=True)
    outcome: dict = {}

    def fetch() -> None:
        try:
            outcome["path"] = StableDiffusionUpscalePipeline.download(
                spec.repo,
                revision=spec.revision,
                cache_dir=spec.path,
                use_safetensors=True,
                variant=VARIANT,
            )
        except Exception as exc:
            outcome["error"] = exc

    # The library offers no way to interrupt a transfer, so cancelling leaves the
    # thread to end by itself. Finished files are reused by the next attempt.
    worker = threading.Thread(target=fetch, daemon=True)
    worker.start()
    while worker.is_alive():
        worker.join(0.5)
        if stop.is_set():
            raise Cancelled
        progress(min(_folder_size(spec.path), spec.size), spec.size)
    if "error" in outcome:
        raise outcome["error"]
    snapshot = Path(outcome["path"]).relative_to(spec.path)
    (spec.path / "complete.json").write_text(json.dumps({"snapshot": snapshot.as_posix()}))


def download(
    spec: ModelSpec, progress: Progress = lambda *_: None, stop: threading.Event | None = None
) -> None:
    if spec.installed:
        return
    stop = stop or threading.Event()
    try:
        models_dir().mkdir(parents=True, exist_ok=True)
        _check_space(models_dir(), spec.size)
        (_download_repo if spec.repo else _download_file)(spec, progress, stop)
    except (EngineError, Cancelled):
        raise
    except Exception as exc:
        raise EngineError(
            f"{spec.name} could not be downloaded. Check your internet connection and try again. "
            f"({type(exc).__name__}: {exc})"
        ) from exc


def snapshot_path(spec: ModelSpec) -> Path:
    marker = json.loads((spec.path / "complete.json").read_text())
    return spec.path / marker["snapshot"]


def remove(spec: ModelSpec) -> None:
    if spec.repo:
        shutil.rmtree(spec.path, ignore_errors=True)
    elif spec.url:
        spec.path.unlink(missing_ok=True)
