"""Runs the real diffusers pipeline with a tiny, randomly initialised model."""

import json

import numpy as np
import pytest
import torch

from sdx4.control import JobControl
from sdx4.errors import Cancelled
from sdx4.image_io import SourceImage
from sdx4.models import VARIANT, get_model
from sdx4.pipeline import Hooks, Upscaler
from sdx4.settings import UpscaleSettings


@pytest.fixture(scope="module")
def tiny_model(tmp_path_factory):
    from diffusers import (
        AutoencoderKL,
        DDIMScheduler,
        DDPMScheduler,
        StableDiffusionUpscalePipeline,
        UNet2DConditionModel,
    )
    from transformers import CLIPTextConfig, CLIPTextModel, CLIPTokenizer

    folder = tmp_path_factory.mktemp("tiny")
    words = ["<|startoftext|>", "<|endoftext|>"]
    letters = [chr(c) for c in range(ord("a"), ord("z") + 1)]
    vocab = {t: i for i, t in enumerate(words + letters + [f"{c}</w>" for c in letters])}
    (folder / "vocab.json").write_text(json.dumps(vocab))
    (folder / "merges.txt").write_text("#version: 0.2\n")
    tokenizer = CLIPTokenizer(
        str(folder / "vocab.json"), str(folder / "merges.txt"), model_max_length=77
    )
    torch.manual_seed(0)
    pipe = StableDiffusionUpscalePipeline(
        vae=AutoencoderKL(
            block_out_channels=[32, 32, 64],
            down_block_types=["DownEncoderBlock2D"] * 3,
            up_block_types=["UpDecoderBlock2D"] * 3,
            latent_channels=4,
            scaling_factor=0.08333,
        ),
        text_encoder=CLIPTextModel(
            CLIPTextConfig(
                hidden_size=32,
                intermediate_size=37,
                num_attention_heads=4,
                num_hidden_layers=2,
                vocab_size=len(vocab),
                bos_token_id=0,
                eos_token_id=1,
            )
        ),
        tokenizer=tokenizer,
        unet=UNet2DConditionModel(
            block_out_channels=(32, 32, 32, 64),
            layers_per_block=1,
            in_channels=7,
            out_channels=4,
            down_block_types=("DownBlock2D",) + ("CrossAttnDownBlock2D",) * 3,
            up_block_types=("CrossAttnUpBlock2D",) * 3 + ("UpBlock2D",),
            cross_attention_dim=32,
            attention_head_dim=8,
            num_class_embeds=1000,
        ),
        low_res_scheduler=DDPMScheduler(),
        scheduler=DDIMScheduler(prediction_type="v_prediction"),
        max_noise_level=350,
    )
    pipe.save_pretrained(folder / "snapshot", variant=VARIANT)
    return folder / "snapshot"


@pytest.fixture
def installed(tiny_model):
    spec = get_model("sdx4")
    spec.path.mkdir(parents=True)
    (spec.path / "snapshot").symlink_to(tiny_model)
    (spec.path / "complete.json").write_text('{"snapshot": "snapshot"}')
    return spec


def image(width=100, height=61):
    return SourceImage(np.random.default_rng(1).integers(0, 256, (height, width, 3), np.uint8))


def run(**options):
    settings = UpscaleSettings(steps=4, tile=64, device="cpu", **options)
    return Upscaler().upscale(image(), settings)


def test_odd_sizes_and_seed(installed):
    first = run(seed=7)
    assert first.shape == (244, 400, 3)
    np.testing.assert_array_equal(first, run(seed=7))
    assert (first != run(seed=8)).any()


def test_prompt_is_used_when_guidance_is_on(installed):
    plain = run(seed=1, guidance=8, prompt="a", negative_prompt="")
    assert (plain != run(seed=1, guidance=8, prompt="b c d", negative_prompt="")).any()
    assert (plain != run(seed=1, guidance=8, prompt="a", negative_prompt="z")).any()


def test_noise_is_shared_where_tiles_overlap(installed):
    upscaler = Upscaler()
    settings = UpscaleSettings(steps=4, tile=64, device="cpu", seed=3)
    backend = upscaler.backend(settings)
    given = []
    original = type(backend.pipe).__call__

    class Spy:
        def __init__(self, pipe):
            self._pipe = pipe

        def __getattr__(self, name):
            return getattr(self._pipe, name)

        def __call__(self, **kwargs):
            given.append(kwargs["latents"])
            return original(self._pipe, **kwargs)

    backend.pipe = Spy(backend.pipe)
    upscaler.upscale(image(112, 64), settings)
    first, second = given
    torch.testing.assert_close(first[..., 48:], second[..., :16])


def test_cancel_between_steps(installed):
    control, steps = JobControl(), []

    def progress(_fraction, _tile, _tiles, step, _steps):
        steps.append(step)
        if step == 2:
            control.cancel()

    with pytest.raises(Cancelled):
        settings = UpscaleSettings(steps=20, tile=64, device="cpu")
        Upscaler().upscale(image(), settings, control, Hooks(progress=progress))
    assert steps == [0, 1, 2]
