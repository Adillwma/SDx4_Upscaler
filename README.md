# SDx4 Upscaler

Upscale pictures up to 4× on your own computer with the
[Stable Diffusion x4 upscaler](https://huggingface.co/stabilityai/stable-diffusion-x4-upscaler).
Nothing is uploaded.

> **Version 2 is a beta and a complete rewrite.** The original PyQt6 app (v0.9.1) is kept in
> [`legacy/`](legacy/). The Windows installer and NVIDIA cards haven't been tested yet: please
> [report](https://github.com/Adillwma/SDx4_Upscaler/issues) what you find.

## What it does

- **Best or Fast.** Stable Diffusion x4 is the default. Real-ESRGAN models are there for speed, for
  illustrations, and for computers without a graphics card.
- **Large images on modest hardware.** Images are processed in overlapping tiles that are blended
  into each other. Tile size follows your free memory, and shrinks by itself if memory runs out.
- **Try before you wait.** Upscale one small area first, then compare before and after with a slider.
- **Batches.** Add folders, pause, resume or cancel. One bad file doesn't stop the rest, and existing
  files are never overwritten.
- **Your picture stays your picture.** Transparency, colour profiles, orientation and camera details
  are kept. Output is 8 bits per channel.
- **Faces.** Optional restoration with GFPGAN, with a strength control.

## Requirements

- Windows 10 or later, or Linux. macOS can run it from source but is untested.
- An NVIDIA card is strongly recommended for Stable Diffusion. Without one, use Fast.
- Up to 6 GB of disk space for the engine, plus 1.7 GB for the Stable Diffusion model.
- Internet for the first start and for downloading models. After that it works offline.

## Install

Installers are on the [releases page](https://github.com/Adillwma/SDx4_Upscaler/releases) once a
version is published. Until then, run it from source as described under [Development](#development).

## Command line

The engine works without the app:

```shell
cd engine
uv run sdx4 upscale photo.jpg -o upscaled          # Stable Diffusion x4
uv run sdx4 upscale holiday/ --fast --faces        # a folder, Real-ESRGAN, restored faces
uv run sdx4 upscale --help
uv run sdx4 models list
```

Models download the first time they are used.

## Development

You need [uv](https://docs.astral.sh/uv/), Node.js 22, Rust, and the
[Tauri prerequisites](https://v2.tauri.app/start/prerequisites/).

```shell
cd engine
uv sync                     # add --no-dev for running only
uv run pytest

cd ../app
npm install
npm run tauri dev           # uses engine/.venv
npm test                    # logic
npm run build && npm run e2e   # the interface against the real engine
```

On Windows, `uv sync` installs PyTorch without NVIDIA support. To use your card while developing,
run `uv pip install --torch-backend=auto --reinstall-package torch --reinstall-package torchvision torch torchvision`
in `engine/`, and then use `uv run --no-sync`.

| Folder | What's in it |
|---|---|
| `engine/` | Python: tiling, models, image files, command line |
| `app/src/` | React interface |
| `app/src-tauri/` | Rust shell: starts, installs and stops the engine |
| `docs/protocol.md` | How the two talk |
| `legacy/` | The original app, unchanged |

### Building an installer

```shell
python scripts/prepare_bundle.py
cd app && npx tauri build --config src-tauri/tauri.bundle.conf.json
```

The installer is small because it doesn't contain PyTorch: on first start the app downloads the
build that fits the computer. Pushing a tag such as `v2.0.0` builds installers into a draft release
on GitHub. They are not code-signed, so Windows shows a warning until a certificate is set up
([guide](https://v2.tauri.app/distribute/sign/windows/)).

## Licence

[GPL-3.0](LICENSE). Models are downloaded separately and have their own licences:

| Model | Licence |
|---|---|
| Stable Diffusion x4 upscaler | [CreativeML Open RAIL++-M](https://huggingface.co/stabilityai/stable-diffusion-x4-upscaler) |
| Real-ESRGAN | [BSD-3-Clause](https://github.com/xinntao/Real-ESRGAN/blob/master/LICENSE) |
| GFPGAN | [Apache-2.0, with third-party parts under other terms](https://github.com/TencentARC/GFPGAN/blob/master/LICENSE) |
| YuNet face detector (included) | [MIT](https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet) |

Made by Adill Al-Ashgar.
