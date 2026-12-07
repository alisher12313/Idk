import asyncio
from io import BytesIO

import pytest
from botocore.exceptions import EndpointConnectionError
from PIL import Image

from fastapi_commercial_app import image_utils
from fastapi_commercial_app.exceptions import BadRequestError, InvalidImageError
from fastapi_commercial_app.image_utils import delete_profile_image, process_profile_image, upload_profile_image

from conftest import make_image


def processed(content: bytes) -> Image.Image:
    """Run process_profile_image and open the JPEG bytes it returns."""
    data, _filename = process_profile_image(content)
    img = Image.open(BytesIO(data))
    img.load()
    return img


def assert_close(pixel, expected, tolerance=40):
    assert all(abs(a - b) <= tolerance for a, b in zip(pixel, expected)), (pixel, expected)


# ---------------------------------------------------------------- output shape


@pytest.mark.parametrize("fmt", ["JPEG", "PNG", "GIF", "WEBP"])
def test_allowed_formats_become_300px_rgb_jpeg(pics_dir, fmt):
    _data, filename = process_profile_image(make_image(fmt))

    assert filename.endswith(".jpg")
    img = processed(make_image(fmt))
    assert img.format == "JPEG"
    assert img.mode == "RGB"
    assert img.size == (300, 300)


@pytest.mark.parametrize("size", [(1200, 300), (300, 1200), (50, 80), (300, 300)])
def test_any_aspect_ratio_is_center_cropped_to_square(pics_dir, size):
    img = processed(make_image(size=size))
    assert img.size == (300, 300)


def test_wide_image_keeps_the_center(pics_dir):
    # red | green | blue strips; a center crop of a 900x300 image keeps only green
    src = Image.new("RGB", (900, 300))
    src.paste((255, 0, 0), (0, 0, 300, 300))
    src.paste((0, 255, 0), (300, 0, 600, 300))
    src.paste((0, 0, 255), (600, 0, 900, 300))
    buf = BytesIO()
    src.save(buf, "PNG")

    img = processed(buf.getvalue())
    assert_close(img.getpixel((10, 150)), (0, 255, 0))
    assert_close(img.getpixel((290, 150)), (0, 255, 0))


def test_filenames_are_unique(pics_dir):
    content = make_image()
    names = {process_profile_image(content)[1] for _ in range(5)}
    assert len(names) == 5


# ------------------------------------------------------------------ colours


def test_opaque_colours_are_preserved(pics_dir):
    img = processed(make_image(color=(200, 30, 30)))
    assert_close(img.getpixel((150, 150)), (200, 30, 30), tolerance=10)


def test_animated_gif_uses_first_frame(pics_dir):
    frames = [Image.new("RGB", (100, 100), c) for c in [(255, 0, 0), (0, 0, 255)]]
    buf = BytesIO()
    frames[0].save(buf, "GIF", save_all=True, append_images=frames[1:], duration=100)

    img = processed(buf.getvalue())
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

    img = processed(buf.getvalue())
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


def test_invalid_image_error_is_a_bad_request():
    assert issubclass(InvalidImageError, BadRequestError)


# ------------------------------------------------------------------- delete


def test_upload_puts_file_under_profile_pics_prefix(pics_dir):
    asyncio.run(upload_profile_image(b"jpeg bytes", "abc.jpg"))
    assert (pics_dir / "abc.jpg").read_bytes() == b"jpeg bytes"


def test_delete_removes_file(pics_dir):
    asyncio.run(upload_profile_image(b"jpeg bytes", "abc.jpg"))
    asyncio.run(delete_profile_image("abc.jpg"))
    assert not (pics_dir / "abc.jpg").exists()


@pytest.mark.parametrize("filename", [None, "", "does-not-exist.jpg"])
def test_delete_is_a_no_op_for_missing_files(pics_dir, filename):
    asyncio.run(delete_profile_image(filename))


def test_failed_delete_is_logged_not_raised(pics_dir, monkeypatch, caplog):
    def unreachable(key):
        raise EndpointConnectionError(endpoint_url="http://s3.test")

    monkeypatch.setattr(image_utils, "_delete_from_s3", unreachable)
    asyncio.run(delete_profile_image("abc.jpg"))
    assert "Could not delete profile_pics/abc.jpg" in caplog.text


@pytest.mark.parametrize("filename", ["../victim.txt", "..\\victim.txt", "sub/../../victim.txt"])
def test_delete_refuses_paths_outside_the_directory(pics_dir, filename):
    pics_dir.mkdir()
    victim = pics_dir.parent / "victim.txt"
    victim.write_text("keep me")

    asyncio.run(delete_profile_image(filename))
    assert victim.exists()
