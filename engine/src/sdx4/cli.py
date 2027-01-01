"""Command line: ``sdx4 upscale``, ``sdx4 models``, ``sdx4 serve``."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from pydantic import ValidationError

from . import __version__, image_io, models
from .errors import Cancelled, EngineError
from .settings import UpscaleSettings


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="sdx4", description="Upscale images on this computer.")
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command", required=True)

    up = commands.add_parser("upscale", help="upscale images or folders of images")
    up.add_argument("inputs", nargs="+", type=Path)
    up.add_argument("-o", "--output", type=Path, default=Path("upscaled"), help="output folder")
    up.add_argument("-m", "--model", help="model id (default: sdx4, Stable Diffusion)")
    up.add_argument("--fast", action="store_true", help="use Real-ESRGAN instead of diffusion")
    up.add_argument("-s", "--scale", type=int, choices=(2, 3, 4))
    up.add_argument("-f", "--format", choices=("png", "jpg", "webp"))
    up.add_argument("--quality", type=int, help="JPG and WebP quality, 50-100")
    up.add_argument("--tile", type=int, help="tile size in pixels (default: automatic)")
    up.add_argument("--device", choices=("auto", "cpu"))
    up.add_argument("--precision", choices=("auto", "full"))
    up.add_argument("--faces", dest="restore_faces", action="store_true", default=None)
    up.add_argument("--face-strength", type=float, help="0 to 1")
    up.add_argument("--blend", type=float, help="share of the original to mix back in, 0 to 1")
    up.add_argument("--steps", type=int, help="diffusion steps")
    up.add_argument("--guidance", type=float, help="how strongly to follow the prompt")
    up.add_argument("--noise-level", type=int, help="higher invents more detail")
    up.add_argument("--prompt")
    up.add_argument("--negative-prompt")
    up.add_argument("--seed", type=int)
    up.add_argument("--strip-metadata", dest="keep_metadata", action="store_false", default=None)
    up.add_argument("-v", "--verbose", action="store_true")

    mo = commands.add_parser("models", help="list, download or remove models")
    actions = mo.add_subparsers(dest="action", required=True)
    actions.add_parser("list")
    for name in ("download", "remove"):
        actions.add_parser(name).add_argument("ids", nargs="+")

    commands.add_parser("serve", help="run as the desktop app's engine (JSON over stdio)")
    return parser


def _bar(label: str, fraction: float, detail: str = "") -> None:
    if sys.stderr.isatty():
        filled = int(fraction * 30)
        bar = "#" * filled + "-" * (30 - filled)
        sys.stderr.write(f"\r{label[:32]:32} [{bar}] {fraction:4.0%} {detail}\033[K")
        sys.stderr.flush()


def _end_bar() -> None:
    if sys.stderr.isatty():
        sys.stderr.write("\r\033[K")


def _download(model_id: str) -> None:
    spec = models.get_model(model_id)
    if spec.installed:
        return
    print(f"Downloading {spec.name} ({spec.size / 1e6:.0f} MB, {spec.license})", file=sys.stderr)
    models.download(spec, lambda done, total: _bar(spec.name, done / (total or spec.size)))
    _end_bar()


def _expand(inputs: list[Path]) -> list[Path]:
    files: list[Path] = []
    for path in inputs:
        if path.is_dir():
            files += sorted(
                p for p in path.iterdir() if p.suffix.lower() in image_io.INPUT_SUFFIXES
            )
        else:
            files.append(path)
    return files


def _upscale(args: argparse.Namespace) -> int:
    from .pipeline import Hooks, Upscaler

    if args.fast:
        args.model = args.model or "realesrgan-x4plus"
    chosen = {
        key: value
        for key in UpscaleSettings.model_fields
        if (value := getattr(args, key, None)) is not None
    }
    settings = UpscaleSettings(**chosen)
    files = _expand(args.inputs)
    if not files:
        raise EngineError("No images found.")
    _download(settings.model)
    if settings.restore_faces:
        _download(models.FACE_MODEL)

    upscaler, failed = Upscaler(), 0
    for path in files:
        hooks = Hooks(
            progress=lambda fraction, tile, tiles, step, steps, name=path.name: _bar(
                name, fraction, f"tile {tile}/{tiles}"
            ),
            notice=lambda text: print(f"\n{text}", file=sys.stderr),
        )
        try:
            source = image_io.load(path)
            pixels = upscaler.upscale(source, settings, hooks=hooks)
            pixels = image_io.blend_original(source, pixels, settings.blend)
            target = image_io.output_path(
                args.output, path, settings.scale, settings.format, settings.blend
            )
            image_io.save(
                image_io.to_pil(source, pixels),
                target,
                settings.format,
                source,
                settings.quality,
                settings.keep_metadata,
            )
        except (EngineError, OSError) as exc:
            _end_bar()
            print(f"{path}: {exc}", file=sys.stderr)
            failed += 1
            continue
        _end_bar()
        print(target)
    return 1 if failed else 0


def _models(args: argparse.Namespace) -> int:
    if args.action == "list":
        for spec in models.CATALOGUE.values():
            state = "installed" if spec.installed else f"{spec.size / 1e6:.0f} MB"
            print(f"{spec.id:26}{spec.mode:6}{state:12}{spec.description}")
        return 0
    for model_id in args.ids:
        if args.action == "download":
            _download(model_id)
        else:
            models.remove(models.get_model(model_id))
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "serve":
        from .service import main as serve

        serve()
        return 0
    logging.basicConfig(
        level=logging.INFO if getattr(args, "verbose", False) else logging.WARNING,
        format="%(message)s",
    )
    try:
        return _upscale(args) if args.command == "upscale" else _models(args)
    except ValidationError as exc:
        error = exc.errors()[0]
        print(f"error: {error['loc'][0]}: {error['msg']}", file=sys.stderr)
        return 2
    except EngineError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except (KeyboardInterrupt, Cancelled):
        print("\nCancelled", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
