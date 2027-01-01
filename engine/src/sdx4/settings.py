"""Validated settings, stored in the user's own config folder."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Literal

import platformdirs
from pydantic import BaseModel, ConfigDict, Field, ValidationError

APP = "SDx4"
DEFAULT_MODEL = "sdx4"


def config_dir() -> Path:
    return Path(os.environ.get("SDX4_CONFIG_DIR") or platformdirs.user_config_dir(APP, False))


def cache_dir() -> Path:
    return Path(os.environ.get("SDX4_CACHE_DIR") or platformdirs.user_cache_dir(APP, False))


def models_dir() -> Path:
    data = platformdirs.user_data_dir(APP, False)
    return Path(os.environ.get("SDX4_MODELS_DIR") or Path(data) / "models")


class UpscaleSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: str = DEFAULT_MODEL
    scale: Literal[2, 3, 4] = 4
    device: Literal["auto", "cpu"] = "auto"
    precision: Literal["auto", "full"] = "auto"
    tile: int | None = Field(None, ge=64, le=2048, description="None picks from free memory")

    restore_faces: bool = False
    face_strength: float = Field(0.6, ge=0, le=1)

    blend: float = Field(0, ge=0, le=1, description="share of the original in the saved image")

    steps: int = Field(30, ge=4, le=150)
    guidance: float = Field(0, ge=0, le=20)
    noise_level: int = Field(20, ge=0, le=350)
    prompt: str = Field("", max_length=2000)
    negative_prompt: str = Field("", max_length=2000)
    seed: int | None = Field(None, ge=0, le=2**32 - 1)

    format: Literal["png", "jpg", "webp"] = "png"
    quality: int = Field(95, ge=50, le=100)
    keep_metadata: bool = True


class AppSettings(BaseModel):
    model_config = ConfigDict(extra="ignore")

    output_dir: str | None = None
    theme: Literal["system", "light", "dark"] = "system"
    upscale: UpscaleSettings = Field(default_factory=UpscaleSettings)


def load_settings() -> AppSettings:
    path = config_dir() / "settings.json"
    try:
        return AppSettings.model_validate_json(path.read_text("utf-8"))
    except FileNotFoundError:
        return AppSettings()
    except (ValidationError, ValueError, OSError):
        # Keep the unreadable file for inspection and start from defaults.
        try:
            os.replace(path, path.with_suffix(".invalid.json"))
        except OSError:
            pass
        return AppSettings()


def save_settings(settings: AppSettings) -> None:
    path = config_dir() / "settings.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(settings.model_dump(), indent=2), "utf-8")
    os.replace(temporary, path)
