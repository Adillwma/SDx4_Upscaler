"""The engine process behind the desktop app.

Speaks JSON, one message per line: requests on stdin, replies and events on
stdout. See docs/protocol.md. Everything else that gets printed goes to stderr.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import shutil
import sys
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, TextIO

import numpy as np
import psutil
from PIL import Image
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from . import __version__, image_io, models
from .control import JobControl
from .errors import Cancelled, EngineError
from .settings import AppSettings, UpscaleSettings, cache_dir, load_settings, save_settings

log = logging.getLogger(__name__)

PROXY_SIDE = 1600
REGION_MAX = 384


class Params(BaseModel):
    model_config = ConfigDict(extra="forbid")


class JobItem(Params):
    id: str
    path: str


class JobParams(Params):
    items: list[JobItem] = Field(min_length=1)
    output_dir: str = Field(min_length=1)
    settings: UpscaleSettings


class BlendItem(JobItem):
    master: str


class BlendParams(Params):
    items: list[BlendItem] = Field(min_length=1)
    output_dir: str = Field(min_length=1)
    settings: UpscaleSettings


class TestParams(Params):
    path: str
    x: int = Field(ge=0)
    y: int = Field(ge=0)
    width: int = Field(ge=8, le=REGION_MAX)
    height: int = Field(ge=8, le=REGION_MAX)
    settings: UpscaleSettings


class PathParams(Params):
    path: str


class ViewParams(Params):
    path: str
    x: float
    y: float
    width: float = Field(gt=0)
    height: float = Field(gt=0)
    out_width: int = Field(ge=1, le=4096)
    out_height: int = Field(ge=1, le=4096)


class ModelParams(Params):
    id: str


class ScanParams(Params):
    paths: list[str]


class NoParams(Params):
    pass


def data_url(image: Image.Image, quality: int = 88) -> str:
    mime, data = image_io.encode(image, quality)
    return f"data:{mime};base64,{base64.b64encode(data).decode()}"


class ImageCache:
    """The few images being looked at, decoded and ready to crop."""

    def __init__(self, limit: int = 2):
        self._limit = limit
        self._lock = threading.Lock()
        self._images: OrderedDict[tuple, Image.Image] = OrderedDict()

    def get(self, path: str) -> Image.Image:
        try:
            stat = os.stat(path)
        except OSError:
            raise EngineError(f"{Path(path).name} could not be found.") from None
        key = (path, stat.st_mtime_ns, stat.st_size)
        with self._lock:
            if key in self._images:
                self._images.move_to_end(key)
                return self._images[key]
            while len(self._images) >= self._limit:
                self._images.popitem(last=False)
            source = image_io.load(path)
            image = image_io.to_pil(source, source.rgb)
            if source.icc:
                image.info["icc_profile"] = source.icc
            self._images[key] = image
            return image


class Masters:
    """Results without any blending, kept so that the blend can still be changed.

    Only needed when the saved file itself is blended. They live in a folder per
    engine process; what a killed engine left behind is removed by a later one.
    """

    KEEP_SECONDS = 12 * 3600

    def __init__(self) -> None:
        self._root = cache_dir() / "masters"
        self._folder = self._root / str(os.getpid())
        self._count = 0
        for old in self._root.glob("*"):
            try:
                alive = old.name.isdigit() and psutil.pid_exists(int(old.name))
                if not alive and time.time() - old.stat().st_mtime > self.KEEP_SECONDS:
                    shutil.rmtree(old, ignore_errors=True)
            except OSError:
                pass

    def add(self, source: image_io.SourceImage, pixels: np.ndarray) -> Path | None:
        self._count += 1
        path = self._folder / f"{self._count}.png"
        try:
            image_io.save(image_io.to_pil(source, pixels), path, "png", source)
        except OSError:
            log.warning("no room to keep the unblended result", exc_info=True)
            return None
        return path

    def clear(self) -> None:
        shutil.rmtree(self._folder, ignore_errors=True)


class Service:
    def __init__(self, output: TextIO):
        self._output = output
        self._write_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._control: JobControl | None = None
        self._downloads: dict[str, threading.Event] = {}
        self._cache = ImageCache()
        self._masters = Masters()
        self._views = ThreadPoolExecutor(2, "view")
        # One worker: models are not thread safe and share the GPU.
        self._worker = ThreadPoolExecutor(1, "job")
        self._upscaler: Any = None
        self._methods: dict[str, tuple[type[Params], Callable, bool]] = {
            # name: (parameters, handler, answered from the view pool)
            "hello": (NoParams, self.hello, True),
            "device": (NoParams, self.device, True),
            "settings.get": (NoParams, lambda _: load_settings().model_dump(), False),
            "settings.set": (NoParams, self.set_settings, False),
            "models.list": (NoParams, self.list_models, False),
            "models.download": (ModelParams, self.download_model, False),
            "models.cancel": (ModelParams, self.cancel_download, False),
            "models.remove": (ModelParams, self.remove_model, False),
            "files.scan": (ScanParams, self.scan, True),
            "image.open": (PathParams, self.open_image, True),
            "image.view": (ViewParams, self.view_image, True),
            "job.start": (JobParams, self.start_job, False),
            "job.blend": (BlendParams, self.start_blend, False),
            "job.test": (TestParams, self.start_test, False),
            "job.pause": (NoParams, lambda _: self._signal("pause"), False),
            "job.resume": (NoParams, lambda _: self._signal("resume"), False),
            "job.cancel": (NoParams, lambda _: self._signal("cancel"), False),
        }

    # Messages

    def _write(self, message: dict) -> None:
        line = json.dumps(message, ensure_ascii=False, separators=(",", ":"))
        with self._write_lock:
            self._output.write(line + "\n")
            self._output.flush()

    def emit(self, event: str, **data: Any) -> None:
        self._write({"event": event, "data": data})

    def serve(self, lines: TextIO) -> None:
        for line in lines:
            if line.strip():
                self.handle(line)
        # stdin closed: the app is gone, so stop whatever is running.
        self._signal("cancel")
        for stop in list(self._downloads.values()):
            stop.set()
        self._views.shutdown(wait=False, cancel_futures=True)
        self._worker.shutdown(wait=True, cancel_futures=True)
        self._masters.clear()

    def handle(self, line: str) -> None:
        request_id = None
        try:
            request = json.loads(line)
            request_id = request.get("id")
            schema, handler, pooled = self._methods[request["method"]]
            raw = request.get("params") or {}
            params = raw if request["method"] == "settings.set" else schema.model_validate(raw)
        except (ValueError, KeyError, AttributeError, TypeError) as exc:
            log.warning("bad request: %s", exc)
            self._write({"id": request_id, "error": _message(exc)})
            return
        if pooled:
            self._views.submit(self._answer, request_id, handler, params)
        else:
            self._answer(request_id, handler, params)

    def _answer(self, request_id: Any, handler: Callable, params: Any) -> None:
        try:
            reply = {"id": request_id, "result": handler(params)}
        except Exception as exc:
            if not isinstance(exc, (EngineError, ValidationError)):
                log.exception("request failed")
            reply = {"id": request_id, "error": _message(exc)}
        self._write(reply)

    # General

    def hello(self, _: NoParams) -> dict:
        return {"version": __version__}

    def device(self, _: NoParams) -> dict:
        from .device import describe, pick_device  # slow: imports PyTorch

        return describe(pick_device())

    def set_settings(self, raw: dict) -> dict:
        settings = AppSettings.model_validate(raw)
        save_settings(settings)
        return settings.model_dump()

    # Models

    def list_models(self, _: NoParams) -> list[dict]:
        return [
            {
                "id": m.id,
                "name": m.name,
                "mode": m.mode,
                "description": m.description,
                "license": m.license,
                "homepage": m.homepage,
                "size": m.size,
                "installed": m.installed,
                "downloading": m.id in self._downloads,
            }
            for m in models.CATALOGUE.values()
        ]

    def download_model(self, params: ModelParams) -> None:
        spec = models.get_model(params.id)
        with self._state_lock:
            if spec.id in self._downloads:
                return
            stop = self._downloads[spec.id] = threading.Event()
        threading.Thread(target=self._download, args=(spec, stop), daemon=True).start()

    def _download(self, spec: models.ModelSpec, stop: threading.Event) -> None:
        last = 0.0

        def progress(done: int, total: int | None) -> None:
            nonlocal last
            if time.monotonic() - last > 0.1:
                last = time.monotonic()
                self.emit("model.progress", id=spec.id, done=done, total=total)

        event, data = "model.ready", {}
        try:
            models.download(spec, progress, stop)
        except Cancelled:
            event = "model.cancelled"
        except Exception as exc:
            log.exception("download failed")
            event, data = "model.failed", {"error": _message(exc)}
        self._downloads.pop(spec.id, None)
        self.emit(event, id=spec.id, **data)

    def cancel_download(self, params: ModelParams) -> None:
        if stop := self._downloads.get(params.id):
            stop.set()

    def remove_model(self, params: ModelParams) -> None:
        if self._control:
            raise EngineError("Wait for the current job to finish before removing a model.")
        if self._upscaler:
            self._upscaler.release()
        models.remove(models.get_model(params.id))

    # Images

    def scan(self, params: ScanParams) -> dict:
        """Expand folders and describe every image; say which files were skipped."""
        images, skipped = [], []
        for given in params.paths:
            path = Path(given)
            if path.is_dir():
                found = sorted(
                    p
                    for p in path.iterdir()
                    if p.is_file()
                    and p.suffix.lower() in image_io.INPUT_SUFFIXES
                    and not p.name.startswith(".")
                )
            else:
                found = [path]
            for file in found:
                try:
                    width, height = image_io.image_size(file)
                    images.append(
                        {
                            "path": str(file),
                            "name": file.name,
                            "width": width,
                            "height": height,
                            "bytes": file.stat().st_size,
                        }
                    )
                except (EngineError, OSError) as exc:
                    skipped.append({"name": file.name, "error": _message(exc)})
        return {"images": images, "skipped": skipped}

    def open_image(self, params: PathParams) -> dict:
        image = self._cache.get(params.path)
        small = image.copy() if max(image.size) <= PROXY_SIDE else None
        if small is None:
            ratio = PROXY_SIDE / max(image.size)
            size = (max(1, round(image.width * ratio)), max(1, round(image.height * ratio)))
            small = image.resize(size, Image.Resampling.LANCZOS, reducing_gap=2)
        if icc := image.info.get("icc_profile"):
            small.info["icc_profile"] = icc
        return {"width": image.width, "height": image.height, "image": data_url(small)}

    def view_image(self, params: ViewParams) -> dict:
        """Part of an image at screen resolution, for zooming in."""
        image = self._cache.get(params.path)
        x0 = min(max(params.x, 0), image.width - 1)
        y0 = min(max(params.y, 0), image.height - 1)
        x1 = min(max(params.x + params.width, x0 + 1), image.width)
        y1 = min(max(params.y + params.height, y0 + 1), image.height)
        part = image.resize(
            (params.out_width, params.out_height),
            Image.Resampling.BICUBIC,
            box=(x0, y0, x1, y1),
            reducing_gap=2,
        )
        if icc := image.info.get("icc_profile"):
            part.info["icc_profile"] = icc
        return {"image": data_url(part, 92)}

    # Jobs

    def _signal(self, name: str) -> None:
        if control := self._control:
            getattr(control, name)()

    def _begin(self, work: Callable, params: Any) -> None:
        with self._state_lock:
            if self._control:
                raise EngineError("Another job is still running.")
            control = self._control = JobControl()
        self._worker.submit(self._run, work, params, control)

    def start_job(self, params: JobParams) -> None:
        models.get_model(params.settings.model)
        self._begin(self._batch, params)

    def start_blend(self, params: BlendParams) -> None:
        self._begin(self._blend, params)

    def start_test(self, params: TestParams) -> None:
        models.get_model(params.settings.model)
        self._begin(self._test, params)

    def _run(self, work: Callable, params: Any, control: JobControl) -> None:
        event: tuple[str, dict]
        try:
            if self._upscaler is None:
                from .pipeline import Upscaler

                self._upscaler = Upscaler()
            event = work(params, control)
        except Exception as exc:
            log.exception("job failed")
            event = ("job.failed", {"error": _message(exc)})
        finally:
            self._control = None
        self.emit(event[0], **event[1])

    def _output_folder(self, given: str) -> Path:
        folder = Path(given).expanduser()
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise EngineError(f"The output folder can't be used: {exc.strerror}.") from exc
        return folder

    def _blend(self, params: BlendParams, control: JobControl) -> tuple[str, dict]:
        """Save finished images again with another blend, without upscaling them again."""
        folder = self._output_folder(params.output_dir)
        done = failed = 0
        for item in params.items:
            try:
                control.check()
                source, master = image_io.load(item.path), image_io.load(item.master)
                (w, h), (mw, mh) = source.size, master.size
                scale = round(mw / w)
                if (w * scale, h * scale) != (mw, mh):
                    raise EngineError("The original image has changed. Upscale it again.")
                settings = params.settings.model_copy(update={"scale": scale})
                target = self._save(item.path, source, master.rgb, folder, settings)
            except Cancelled:
                return "job.finished", {"done": done, "failed": failed, "cancelled": True}
            except Exception as exc:
                if not isinstance(exc, EngineError):
                    log.exception("%s failed", item.path)
                failed += 1
                self.emit("item.blend_failed", id=item.id, error=_message(exc))
                continue
            done += 1
            self.emit("item.blended", id=item.id, output=str(target), blend=params.settings.blend)
        return "job.finished", {"done": done, "failed": failed, "cancelled": False}

    def _batch(self, params: JobParams, control: JobControl) -> tuple[str, dict]:
        from .pipeline import Hooks

        folder = self._output_folder(params.output_dir)
        done = failed = 0
        cancelled = False
        for item in params.items:
            started = time.monotonic()
            try:
                control.check()
                self.emit("item.started", id=item.id)
                source = image_io.load(item.path)
                hooks = Hooks(
                    stage=lambda stage, i=item.id: self.emit("item.stage", id=i, stage=stage),
                    progress=self._progress(item.id),
                    working=self._working(item.id),
                    tile=self._tile(item.id, source.size),
                    notice=lambda text, i=item.id: self.emit("item.notice", id=i, text=text),
                )
                pixels = self._upscaler.upscale(source, params.settings, control, hooks)
                self.emit("item.stage", id=item.id, stage="saving")
                blend = params.settings.blend
                target = self._save(item.path, source, pixels, folder, params.settings)
                master = self._masters.add(source, pixels) if blend > 0 else target
            except Cancelled:
                cancelled = True
                self.emit("item.cancelled", id=item.id)
                break
            except Exception as exc:
                if not isinstance(exc, EngineError):
                    log.exception("%s failed", item.path)
                failed += 1
                self.emit("item.failed", id=item.id, error=_message(exc))
                continue
            done += 1
            self.emit(
                "item.finished",
                id=item.id,
                output=str(target),
                master=str(master) if master else None,
                blend=blend,
                width=pixels.shape[1],
                height=pixels.shape[0],
                seconds=round(time.monotonic() - started, 1),
            )
        return "job.finished", {"done": done, "failed": failed, "cancelled": cancelled}

    def _save(self, path, source, pixels, folder: Path, settings: UpscaleSettings) -> Path:
        target = image_io.output_path(
            folder, Path(path), settings.scale, settings.format, settings.blend
        )
        pixels = image_io.blend_original(source, pixels, settings.blend)
        try:
            image_io.save(
                image_io.to_pil(source, pixels),
                target,
                settings.format,
                source,
                settings.quality,
                settings.keep_metadata,
            )
        except OSError as exc:
            raise EngineError(f"The result could not be saved: {exc.strerror or exc}.") from exc
        return target

    def _progress(self, item_id: str) -> Callable:
        last = 0.0

        def report(fraction: float, tile: int, tiles: int, step: int, steps: int) -> None:
            nonlocal last
            now = time.monotonic()
            if fraction in (0, 1) or now - last > 0.1:
                last = now
                self.emit(
                    "item.progress",
                    id=item_id,
                    fraction=round(fraction, 4),
                    tile=tile,
                    tiles=tiles,
                    step=step,
                    steps=steps,
                )

        return report

    def _working(self, item_id: str) -> Callable:
        return lambda tile: self.emit(
            "item.working",
            id=item_id,
            x=tile.x.start,
            y=tile.y.start,
            width=tile.x.size,
            height=tile.y.size,
        )

    def _tile(self, item_id: str, size: tuple[int, int]) -> Callable:
        ratio = min(1.0, PROXY_SIDE / max(size))

        def report(tile, pixels: np.ndarray) -> None:
            out = (max(1, round(tile.x.size * ratio)), max(1, round(tile.y.size * ratio)))
            # Small sources benefit from showing more of the new detail.
            zoom = min(2.0, 512 / max(out)) if max(out) < 512 else 1
            out = (max(1, round(out[0] * zoom)), max(1, round(out[1] * zoom)))
            image = Image.fromarray((pixels.clip(0, 1) * 255 + 0.5).astype(np.uint8))
            image = image.resize(out, Image.Resampling.BILINEAR, reducing_gap=1.5)
            self.emit(
                "item.tile",
                id=item_id,
                x=tile.x.start,
                y=tile.y.start,
                width=tile.x.size,
                height=tile.y.size,
                image=data_url(image, 80),
            )

        return report

    def _test(self, params: TestParams, control: JobControl) -> tuple[str, dict]:
        from .pipeline import Hooks

        try:
            source = image_io.load(params.path)
            width, height = source.size
            x, y = min(params.x, width - 1), min(params.y, height - 1)
            w, h = min(params.width, width - x), min(params.height, height - y)
            # Include some surroundings so the edges look as they will in the full run.
            margin = 16
            x0, y0 = max(0, x - margin), max(0, y - margin)
            x1, y1 = min(width, x + w + margin), min(height, y + h + margin)
            part = source.crop(x0, y0, x1 - x0, y1 - y0)
            hooks = Hooks(progress=self._progress("test"))
            pixels = self._upscaler.upscale(part, params.settings, control, hooks)
        except Cancelled:
            return "test.cancelled", {}
        except EngineError as exc:
            return "test.failed", {"error": str(exc)}
        s = params.settings.scale
        image = image_io.to_pil(part, pixels)
        image = image.crop(((x - x0) * s, (y - y0) * s, (x - x0 + w) * s, (y - y0 + h) * s))
        if source.icc:
            image.info["icc_profile"] = source.icc
        return "test.finished", {
            "x": x,
            "y": y,
            "width": w,
            "height": h,
            "image": data_url(image, 95),
        }


def _message(exc: BaseException) -> str:
    if isinstance(exc, EngineError):
        return str(exc)
    if isinstance(exc, ValidationError):
        error = exc.errors()[0]
        return f"{'.'.join(map(str, error['loc']))}: {error['msg']}"
    return f"{type(exc).__name__}: {exc}"


def main() -> None:
    # Keep the real stdout for messages and point everything else at stderr, so a
    # library that prints can't corrupt the stream.
    output = os.fdopen(os.dup(1), "w", encoding="utf-8", newline="\n")
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    lines = os.fdopen(os.dup(0), "r", encoding="utf-8", newline="\n")
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    Service(output).serve(lines)
    output.flush()
    os._exit(0)  # don't wait for a download that can't be interrupted
