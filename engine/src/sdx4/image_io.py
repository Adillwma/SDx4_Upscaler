"""Reading and writing images without losing transparency, colour or metadata."""

from __future__ import annotations

import io
import os
import tempfile
from dataclasses import dataclass, replace
from pathlib import Path

import cv2
import numpy as np
import psutil
from PIL import Image, ImageCms, ImageOps

from .errors import EngineError

# The app checks sizes itself (see check_size); Pillow's limit would otherwise
# refuse to reopen the app's own large results.
Image.MAX_IMAGE_PIXELS = None

INPUT_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff", ".gif"}
# Pillow goes by content, not by name. Keep disguised files away from its other parsers.
INPUT_FORMATS = ("PNG", "JPEG", "WEBP", "BMP", "TIFF", "GIF")
MAX_INPUT_PIXELS = 400_000_000
MAX_SIDE = {"jpg": 65_500, "webp": 16_383, "png": 1_000_000}
ORIENTATION_TAG = 0x0112


@dataclass
class SourceImage:
    rgb: np.ndarray
    alpha: np.ndarray | None = None
    gray: bool = False
    icc: bytes | None = None
    exif: bytes | None = None
    dpi: tuple[float, float] | None = None

    @property
    def size(self) -> tuple[int, int]:
        return self.rgb.shape[1], self.rgb.shape[0]

    def crop(self, x: int, y: int, w: int, h: int) -> SourceImage:
        part = np.s_[y : y + h, x : x + w]
        return replace(
            self, rgb=self.rgb[part], alpha=None if self.alpha is None else self.alpha[part]
        )


def _open(path: str | Path) -> Image.Image:
    try:
        image = Image.open(path, formats=INPUT_FORMATS)
    except FileNotFoundError:
        raise EngineError(f"{Path(path).name} could not be found.") from None
    except Exception as exc:
        raise EngineError(f"{Path(path).name} is not an image this app can read.") from exc
    if image.width * image.height > MAX_INPUT_PIXELS:
        raise EngineError(f"{Path(path).name} is too large to open.")
    return image


def _to_srgb(image: Image.Image, icc: bytes) -> Image.Image | None:
    try:
        return ImageCms.profileToProfile(
            image,
            ImageCms.ImageCmsProfile(io.BytesIO(icc)),
            ImageCms.createProfile("sRGB"),
            outputMode="RGB",
        )
    except ImageCms.PyCMSError:
        return None


def image_size(path: str | Path) -> tuple[int, int]:
    """Displayed size, read from the header only."""
    with _open(path) as image:
        turned = image.getexif().get(ORIENTATION_TAG, 1) in (5, 6, 7, 8)
        return (image.height, image.width) if turned else image.size


def load(path: str | Path) -> SourceImage:
    with _open(path) as image:
        try:
            image.load()
        except Exception as exc:
            raise EngineError(f"{Path(path).name} is damaged or incomplete.") from exc
        icc = image.info.get("icc_profile")
        dpi = image.info.get("dpi")
        image = ImageOps.exif_transpose(image)
        exif = image.getexif().tobytes() or None

        if image.mode.startswith("I"):
            values = np.asarray(image).astype(np.int64)
            if values.max(initial=0) > 255 or image.mode.startswith("I;16"):
                values = values // 257
            image = Image.fromarray(np.clip(values, 0, 255).astype(np.uint8))
        elif image.mode == "F":
            name = Path(path).name
            raise EngineError(f"{name} uses floating point pixels, which aren't supported.")

        alpha = None
        if image.has_transparency_data:
            image = image.convert("LA" if image.mode in ("L", "LA", "La") else "RGBA")
            alpha = np.array(image.getchannel("A"))
            if alpha.min() == 255:
                alpha = None
            image = image.convert("L" if image.mode == "LA" else "RGB")
        gray = image.mode in ("L", "1")
        if image.mode not in ("RGB", "L", "1"):
            converted = _to_srgb(image, icc) if icc and image.mode in ("CMYK", "LAB") else None
            if image.mode in ("CMYK", "LAB", "YCbCr", "HSV"):
                icc = None  # the profile described the original colour space
            image = converted or image.convert("RGB")
        rgb = np.array(image.convert("RGB"))
    return SourceImage(rgb, alpha, gray, icc, exif, dpi)


def check_size(width: int, height: int, model_scale: int, scale: int, fmt: str) -> None:
    """Fail before the work starts, not after an hour of it."""
    limit = MAX_SIDE[fmt]
    if max(width, height) * scale > limit:
        raise EngineError(
            f"The result would be {width * scale} x {height * scale} pixels, but {fmt.upper()} "
            f"files can't exceed {limit} on a side. Choose PNG or a smaller scale."
        )
    needed = width * height * model_scale**2 * 3 * 2
    available = psutil.virtual_memory().available
    if needed > available:
        raise EngineError(
            f"This image needs about {needed / 1e9:.1f} GB of free memory and "
            f"{available / 1e9:.1f} GB is available. Close other apps or upscale a smaller image."
        )


def resize(pixels: np.ndarray, size: tuple[int, int]) -> np.ndarray:
    if (pixels.shape[1], pixels.shape[0]) == size:
        return pixels
    return np.asarray(Image.fromarray(pixels).resize(size, Image.Resampling.LANCZOS))


def blend_original(source: SourceImage, pixels: np.ndarray, amount: float) -> np.ndarray:
    """Mix the plainly enlarged original back into an upscaled image."""
    if amount <= 0:
        return pixels
    original = resize(source.rgb, (pixels.shape[1], pixels.shape[0]))
    return cv2.addWeighted(original, amount, pixels, 1 - amount, 0)


def to_pil(source: SourceImage, rgb: np.ndarray) -> Image.Image:
    """Rebuild an image from upscaled pixels and the source's other channels."""
    image = Image.fromarray(rgb)
    if source.gray:
        image = image.convert("L")
    if source.alpha is not None:
        image.putalpha(Image.fromarray(resize(source.alpha, image.size)))
    return image


def output_path(folder: Path, source: Path, scale: int, fmt: str, blend: float = 0) -> Path:
    """A file name that never replaces an existing file."""
    base = f"{source.stem}_x{scale}"
    if blend > 0:
        base += f"_blend{round(blend * 100)}"
    path = folder / f"{base}.{fmt}"
    number = 2
    while path.exists():
        path = folder / f"{base} ({number}).{fmt}"
        number += 1
    return path


def save(
    image: Image.Image,
    path: Path,
    fmt: str,
    source: SourceImage,
    quality: int = 95,
    keep_metadata: bool = True,
) -> None:
    options: dict = {}
    if source.icc:
        options["icc_profile"] = source.icc
    if keep_metadata:
        if source.exif:
            options["exif"] = source.exif
        if source.dpi and fmt != "webp":
            options["dpi"] = source.dpi
    if fmt == "jpg":
        if image.mode in ("LA", "RGBA"):
            flat = Image.new("RGB", image.size, "white")
            flat.paste(image, mask=image.getchannel("A"))
            image = flat.convert("L") if source.gray else flat
        options |= {"quality": quality, "subsampling": 0 if quality >= 90 else 2}
    elif fmt == "webp":
        options |= {"quality": quality}
        if image.mode in ("L", "LA"):
            image = image.convert("RGB" if image.mode == "L" else "RGBA")
            options.pop("icc_profile", None)  # a grey profile is invalid on RGB data
    else:
        options |= {"compress_level": 4}

    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=".sdx4-", suffix=".part")
    try:
        with os.fdopen(handle, "wb") as file:
            image.save(file, {"jpg": "JPEG", "webp": "WEBP", "png": "PNG"}[fmt], **options)
        if os.name == "posix":
            umask = os.umask(0)
            os.umask(umask)
            os.chmod(temporary, 0o666 & ~umask)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def encode(image: Image.Image, quality: int = 88) -> tuple[str, bytes]:
    """Encode for display in the app. Returns (mime type, data)."""
    buffer = io.BytesIO()
    icc = {"icc_profile": image.info["icc_profile"]} if image.info.get("icc_profile") else {}
    if image.mode in ("RGBA", "LA"):
        image.convert("RGBA").save(buffer, "WEBP", quality=quality, method=2)
        return "image/webp", buffer.getvalue()
    image.save(buffer, "JPEG", quality=quality, **icc)
    return "image/jpeg", buffer.getvalue()
