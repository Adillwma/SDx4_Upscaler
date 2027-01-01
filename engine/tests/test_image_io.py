import numpy as np
import pytest
from PIL import Image, ImageCms

from sdx4 import image_io
from sdx4.errors import EngineError

SRGB = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()


def roundtrip(source, tmp_path, fmt="png", **options):
    rgb = source.rgb.repeat(4, 0).repeat(4, 1)
    path = image_io.output_path(tmp_path / "out", tmp_path / "in.png", 4, fmt)
    image_io.save(image_io.to_pil(source, rgb), path, fmt, source, **options)
    return Image.open(path)


@pytest.mark.parametrize("fmt", ["png", "webp"])
def test_transparency_survives(tmp_path, fmt):
    image = Image.new("RGBA", (20, 10), (200, 30, 30, 0))
    image.paste((200, 30, 30, 255), (0, 0, 10, 10))
    image.save(tmp_path / "in.png")
    result = roundtrip(image_io.load(tmp_path / "in.png"), tmp_path, fmt)
    assert result.mode == "RGBA" and result.size == (80, 40)
    alpha = np.asarray(result.getchannel("A"))
    assert alpha[20, 5] == 255 and alpha[20, 75] == 0


def test_transparency_becomes_white_in_jpg(tmp_path):
    Image.new("RGBA", (20, 10), (200, 0, 0, 0)).save(tmp_path / "in.png")
    result = roundtrip(image_io.load(tmp_path / "in.png"), tmp_path, "jpg")
    assert result.mode == "RGB" and min(result.getpixel((5, 5))) > 250


def test_palette_transparency(tmp_path):
    image = Image.new("P", (8, 8), 0)
    image.putpalette([255, 0, 0, 0, 255, 0])
    image.putpixel((0, 0), 1)
    image.save(tmp_path / "in.png", transparency=0)
    source = image_io.load(tmp_path / "in.png")
    assert source.alpha is not None and source.alpha[0, 0] == 255 and source.alpha[4, 4] == 0


@pytest.mark.parametrize("fmt", ["png", "jpg", "webp"])
def test_profile_and_exif_survive_and_can_be_stripped(tmp_path, fmt):
    exif = Image.Exif()
    exif[0x010F] = "Camera Maker"
    Image.new("RGB", (16, 16), "teal").save(tmp_path / "in.jpg", exif=exif, icc_profile=SRGB)
    source = image_io.load(tmp_path / "in.jpg")
    kept = roundtrip(source, tmp_path, fmt)
    assert kept.info["icc_profile"] == SRGB
    assert kept.getexif()[0x010F] == "Camera Maker"
    stripped = roundtrip(source, tmp_path, fmt, keep_metadata=False)
    assert 0x010F not in stripped.getexif()
    assert stripped.info["icc_profile"] == SRGB  # colours must still be right


def test_phone_orientation_is_applied_once(tmp_path):
    exif = Image.Exif()
    exif[image_io.ORIENTATION_TAG] = 6
    Image.new("RGB", (30, 10)).save(tmp_path / "in.jpg", exif=exif)
    assert image_io.image_size(tmp_path / "in.jpg") == (10, 30)
    source = image_io.load(tmp_path / "in.jpg")
    assert source.size == (10, 30)
    result = roundtrip(source, tmp_path)
    assert result.size == (40, 120)
    assert result.getexif().get(image_io.ORIENTATION_TAG, 1) == 1


def test_sixteen_bit_keeps_its_range(tmp_path):
    values = np.linspace(0, 65535, 64, dtype=np.uint16).reshape(8, 8)
    Image.fromarray(values).save(tmp_path / "in.png")
    source = image_io.load(tmp_path / "in.png")
    assert source.gray
    assert source.rgb[0, 0, 0] == 0 and source.rgb[7, 7, 0] == 255
    assert abs(int(source.rgb[4, 0, 0]) - 130) < 4


def test_gray_stays_gray(tmp_path):
    Image.new("L", (8, 8), 90).save(tmp_path / "in.png")
    assert roundtrip(image_io.load(tmp_path / "in.png"), tmp_path).mode == "L"


def test_cmyk_is_converted(tmp_path):
    Image.new("CMYK", (8, 8), (0, 255, 255, 0)).save(tmp_path / "in.jpg")
    pixel = image_io.load(tmp_path / "in.jpg").rgb[0, 0]
    assert pixel[0] > 200 and pixel[1] < 60


def test_existing_files_are_never_replaced(tmp_path):
    for expected in ("a_x4.png", "a_x4 (2).png", "a_x4 (3).png"):
        path = image_io.output_path(tmp_path, tmp_path / "a.jpg", 4, "png")
        assert path.name == expected
        path.touch()


def test_unreadable_files_are_explained(tmp_path):
    (tmp_path / "notes.png").write_text("not an image")
    with pytest.raises(EngineError, match="not an image"):
        image_io.load(tmp_path / "notes.png")
    with pytest.raises(EngineError, match="could not be found"):
        image_io.load(tmp_path / "gone.png")
    Image.fromarray(np.random.default_rng(0).integers(0, 255, (99, 99, 3), np.uint8)).save(
        tmp_path / "cut.png"
    )
    (tmp_path / "cut.png").write_bytes((tmp_path / "cut.png").read_bytes()[:9000])
    with pytest.raises(EngineError, match="damaged"):
        image_io.load(tmp_path / "cut.png")


def test_limits_are_checked_before_the_work():
    with pytest.raises(EngineError, match="Choose PNG"):
        image_io.check_size(5000, 100, 4, 4, "webp")
    with pytest.raises(EngineError, match="free memory"):
        image_io.check_size(200_000, 200_000, 4, 4, "png")


def test_other_formats_are_refused_whatever_their_name(tmp_path):
    Image.new("RGB", (8, 8)).save(tmp_path / "fake.png", "EPS")
    with pytest.raises(EngineError, match="not an image"):
        image_io.load(tmp_path / "fake.png")


def test_blending_mixes_in_the_original():
    source = image_io.SourceImage(np.full((10, 20, 3), 100, np.uint8))
    upscaled = np.full((40, 80, 3), 200, np.uint8)
    for amount, expected in ((0, 200), (0.25, 175), (1, 100)):
        result = image_io.blend_original(source, upscaled, amount)
        assert result.shape == (40, 80, 3) and (result == expected).all()
