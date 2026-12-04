import uuid
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError

# Anchored to the package so it matches the "/media" mount in main.py,
# regardless of the directory the server is started from.
PROFILE_PICS_DIR = Path(__file__).resolve().parent / "media" / "profile_pics"

PROFILE_IMAGE_SIZE = (300, 300)
ALLOWED_FORMATS = ("JPEG", "PNG", "GIF", "WEBP")


class InvalidImageError(ValueError):
    """The uploaded bytes are not a usable image in one of the allowed formats."""


def _flatten_to_rgb(img: Image.Image) -> Image.Image:
    has_alpha = img.mode in ("RGBA", "LA", "PA") or (img.mode == "P" and "transparency" in img.info)
    if has_alpha:
        # JPEG has no alpha channel: composite onto white instead of letting
        # transparent pixels turn into whatever colour they hide (often black).
        rgba = img.convert("RGBA")
        background = Image.new("RGB", rgba.size, (255, 255, 255))
        background.paste(rgba, mask=rgba.getchannel("A"))
        return background
    if img.mode != "RGB":
        return img.convert("RGB")
    return img


def _decode(content: bytes) -> Image.Image:
    try:
        with Image.open(BytesIO(content), formats=ALLOWED_FORMATS) as original:
            original.load()
            # exif_transpose returns a new image, so it outlives the `with` block.
            return ImageOps.exif_transpose(original)
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, SyntaxError, ValueError) as e:
        raise InvalidImageError(str(e)) from e


def process_profile_image(content: bytes) -> str:
    img = _decode(content)

    # Convert before resizing: palette images can only be resized with NEAREST.
    img = _flatten_to_rgb(img)
    img = ImageOps.fit(img, PROFILE_IMAGE_SIZE, method=Image.Resampling.LANCZOS)

    filename = f"{uuid.uuid4().hex}.jpg"
    PROFILE_PICS_DIR.mkdir(parents=True, exist_ok=True)
    img.save(PROFILE_PICS_DIR / filename, "JPEG", quality=85, optimize=True)

    return filename


def delete_profile_image(filename: str | None) -> None:
    if not filename:
        return

    # Only ever delete a plain file name inside PROFILE_PICS_DIR.
    if Path(filename).name != filename:
        return

    (PROFILE_PICS_DIR / filename).unlink(missing_ok=True)
