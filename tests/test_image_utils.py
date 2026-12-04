from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image

import fastapi_commercial_app.main as main_module
from fastapi_commercial_app import image_utils
from fastapi_commercial_app.exceptions import BadRequestError, InvalidImageError
from fastapi_commercial_app.image_utils import delete_profile_image, process_profile_image

from conftest import make_image


def open_saved(directory: Path, filename: str) -> Image.Image:
    img = Image.open(directory / filename)
    img.load()
    return img


def assert_close(pixel, expected, tolerance=40):
    assert all(abs(a - b) <= tolerance for a, b in zip(pixel, expected)), (pixel, expected)


# ---------------------------------------------------------------- output shape


@pytest.mark.parametrize("fmt", ["JPEG", "PNG", "GIF", "WEBP"])
def test_allowed_formats_become_300px_rgb_jpeg(pics_dir, fmt):
    filename = process_profile_image(make_image(fmt))

    assert filename.endswith(".jpg")
    img = open_saved(pics_dir, filename)
    assert img.format == "JPEG"
    assert img.mode == "RGB"
    assert img.size == (300, 300)


@pytest.mark.parametrize("size", [(1200, 300), (300, 1200), (50, 80), (300, 300)])
def test_any_aspect_ratio_is_center_cropped_to_square(pics_dir, size):
    img = open_saved(pics_dir, process_profile_image(make_image(size=size)))
    assert img.size == (300, 300)


def test_wide_image_keeps_the_center(pics_dir):
    # red | green | blue strips; a center crop of a 900x300 image keeps only green
    src = Image.new("RGB", (900, 300))
    src.paste((255, 0, 0), (0, 0, 300, 300))
    src.paste((0, 255, 0), (300, 0, 600, 300))
    src.paste((0, 0, 255), (600, 0, 900, 300))
    buf = BytesIO()
    src.save(buf, "PNG")

    img = open_saved(pics_dir, process_profile_image(buf.getvalue()))
    assert_close(img.getpixel((10, 150)), (0, 255, 0))
    assert_close(img.getpixel((290, 150)), (0, 255, 0))


def test_filenames_are_unique(pics_dir):
    content = make_image()
    names = {process_profile_image(content) for _ in range(5)}
    assert len(names) == 5
    assert len(list(pics_dir.iterdir())) == 5


def test_creates_missing_directory(pics_dir):
    assert not pics_dir.exists()
    process_profile_image(make_image())
    assert pics_dir.is_dir()


# ------------------------------------------------------------- colour modes


@pytest.mark.parametrize(
    "mode,color",
    [("L", 128), ("1", 1), ("CMYK", (0, 0, 0, 0)), ("I;16", 1000), ("I", 1000), ("F", 0.5)],
)
def test_non_rgb_modes_are_converted(pics_dir, monkeypatch, mode, color):
    # Formats like TIFF would be needed to carry these modes, so feed them
    # straight into the pipeline after decoding.
    monkeypatch.setattr(image_utils, "_decode", lambda _content: Image.new(mode, (100, 100), color))
    img = open_saved(pics_dir, process_profile_image(b"ignored"))
    assert img.mode == "RGB"


@pytest.mark.parametrize("mode", ["RGBA", "LA", "PA"])
def test_fully_transparent_pixels_become_white_not_black(pics_dir, monkeypatch, mode):
    transparent = Image.new("RGBA", (100, 100), (0, 0, 0, 0)).convert(mode)
    monkeypatch.setattr(image_utils, "_decode", lambda _content: transparent)

    img = open_saved(pics_dir, process_profile_image(b"ignored"))
    assert_close(img.getpixel((150, 150)), (255, 255, 255), tolerance=5)


def test_transparent_png_becomes_white(pics_dir):
    content = make_image("PNG", mode="RGBA", color=(0, 0, 0, 0))
    img = open_saved(pics_dir, process_profile_image(content))
    assert_close(img.getpixel((150, 150)), (255, 255, 255), tolerance=5)


def test_palette_png_with_transparency_becomes_white(pics_dir):
    src = Image.new("P", (100, 100), 0)
    src.putpalette([0, 0, 0] * 256)
    buf = BytesIO()
    src.save(buf, "PNG", transparency=0)

    img = open_saved(pics_dir, process_profile_image(buf.getvalue()))
    assert_close(img.getpixel((150, 150)), (255, 255, 255), tolerance=5)


def test_opaque_colours_are_preserved(pics_dir):
    img = open_saved(pics_dir, process_profile_image(make_image(color=(200, 30, 30))))
    assert_close(img.getpixel((150, 150)), (200, 30, 30), tolerance=10)


def test_animated_gif_uses_first_frame(pics_dir):
    frames = [Image.new("RGB", (100, 100), c) for c in [(255, 0, 0), (0, 0, 255)]]
    buf = BytesIO()
    frames[0].save(buf, "GIF", save_all=True, append_images=frames[1:], duration=100)

    img = open_saved(pics_dir, process_profile_image(buf.getvalue()))
    assert_close(img.getpixel((150, 150)), (255, 0, 0))


# --------------------------------------------------------------- EXIF rotate


def test_exif_orientation_is_applied(pics_dir):
    # Stored as left=red/right=blue; orientation 6 means "rotate 90 deg clockwise
    # to display", which puts red on top and blue at the bottom.
    src = Image.new("RGB", (400, 200))
    src.paste((255, 0, 0), (0, 0, 200, 200))
    src.paste((0, 0, 255), (200, 0, 400, 200))
    exif = Image.Exif()
    exif[0x0112] = 6
    buf = BytesIO()
    src.save(buf, "JPEG", exif=exif, quality=95)

    img = open_saved(pics_dir, process_profile_image(buf.getvalue()))
    assert_close(img.getpixel((150, 20)), (255, 0, 0), tolerance=60)
    assert_close(img.getpixel((150, 280)), (0, 0, 255), tolerance=60)
    # the saved file must not carry the orientation tag again
    assert img.getexif().get(0x0112) in (None, 1)


# ------------------------------------------------------------ invalid input


@pytest.mark.parametrize(
    "content",
    [
        b"",
        b"definitely not an image",
        b"\x89PNG\r\n\x1a\n" + b"\x00" * 20,  # PNG signature, garbage body
        make_image("PNG")[:200],  # truncated
        make_image("JPEG")[:200],  # truncated
    ],
    ids=["empty", "text", "fake-png-header", "truncated-png", "truncated-jpeg"],
)
def test_invalid_bytes_raise_invalid_image_error(pics_dir, content):
    with pytest.raises(InvalidImageError):
        process_profile_image(content)
    assert not pics_dir.exists() or not any(pics_dir.iterdir())


@pytest.mark.parametrize("fmt", ["BMP", "TIFF", "ICO"])
def test_formats_outside_allow_list_are_rejected(pics_dir, fmt):
    with pytest.raises(InvalidImageError):
        process_profile_image(make_image(fmt, size=(64, 64)))


def test_decompression_bomb_is_rejected(pics_dir, monkeypatch):
    # anything over 2 * MAX_IMAGE_PIXELS raises DecompressionBombError
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 1000)
    with pytest.raises(InvalidImageError):
        process_profile_image(make_image(size=(100, 100)))


def test_invalid_image_error_is_a_bad_request():
    assert issubclass(InvalidImageError, BadRequestError)


# ------------------------------------------------------------------- delete


def test_delete_removes_file(pics_dir):
    filename = process_profile_image(make_image())
    delete_profile_image(filename)
    assert not (pics_dir / filename).exists()


@pytest.mark.parametrize("filename", [None, "", "does-not-exist.jpg"])
def test_delete_is_a_no_op_for_missing_files(pics_dir, filename):
    delete_profile_image(filename)


@pytest.mark.parametrize("filename", ["../victim.txt", "..\\victim.txt", "sub/../../victim.txt"])
def test_delete_refuses_paths_outside_the_directory(pics_dir, filename):
    pics_dir.mkdir()
    victim = pics_dir.parent / "victim.txt"
    victim.write_text("keep me")

    delete_profile_image(filename)
    assert victim.exists()


# ------------------------------------------------------------------- config


def test_pictures_are_saved_where_media_is_served_from():
    """Saving relative to the cwd would break the /media mount in main.py."""
    served_from = Path(main_module.__file__).resolve().parent / "media" / "profile_pics"
    assert image_utils.PROFILE_PICS_DIR == served_from
