import logging
import uuid
from io import BytesIO
from pathlib import Path

import boto3
from botocore.exceptions import BotoCoreError, ClientError
from starlette.concurrency import run_in_threadpool

from fastapi_commercial_app.config import settings

from PIL import Image, ImageOps, UnidentifiedImageError

from fastapi_commercial_app.exceptions import InvalidImageError

logger = logging.getLogger(__name__)

# "Folder" in the bucket; User.image_path builds the URL with the same prefix.
S3_PREFIX = "profile_pics/"

def _get_s3_client():
    return boto3.client(
        's3',
        region_name=settings.s3_region,
        aws_access_key_id=settings.s3_access_key.get_secret_value() if settings.s3_access_key else None,
        aws_secret_access_key=settings.s3_secret_access_key.get_secret_value() if settings.s3_secret_access_key else None,
        endpoint_url=settings.s3_endpoint_url
    )

def process_profile_image(content: bytes) -> tuple[bytes, str]:
    try:
        with Image.open(BytesIO(content)) as original:
            img = ImageOps.exif_transpose(original)
            img = img.convert("RGB")
            img = ImageOps.fit(img, (300, 300), method=Image.Resampling.LANCZOS)
    except (UnidentifiedImageError, OSError) as e:
        # Not an image, or a broken one: the service turns this into a 400 response.
        raise InvalidImageError(str(e)) from e

    filename = f"{uuid.uuid4().hex}.jpg"

    output = BytesIO()
    img.save(output, "JPEG", quality=85, optimize=True)
    output.seek(0)

    return output.read(), filename

def _upload_to_s3(file_bytes: bytes, key: str) -> None:
    s3 = _get_s3_client()
    s3.upload_fileobj(
        BytesIO(file_bytes),
        settings.s3_bucket_name,
        key,
        ExtraArgs={"ContentType": "image/jpeg"}
    )

def _delete_from_s3(key: str) -> None:
    s3 = _get_s3_client()
    s3.delete_object(Bucket=settings.s3_bucket_name, Key=key)

async def upload_profile_image(file_bytes: bytes, filename: str) -> None:
    key = f"{S3_PREFIX}{filename}"
    await run_in_threadpool(_upload_to_s3, file_bytes, key)

async def delete_profile_image(filename: str | None) -> None:
    if not filename:
        return

    # Only plain file names: "../x" or "a/b.jpg" would point outside the profile_pics/ prefix.
    if Path(filename).name != filename:
        return

    key = f"{S3_PREFIX}{filename}"
    try:
        await run_in_threadpool(_delete_from_s3, key)
    except (ClientError, BotoCoreError):
        # Deletes run after the database change is saved: a leftover file in the bucket
        # is harmless, failing the user's request over it is not.
        logger.warning("Could not delete %s from S3", key, exc_info=True)
