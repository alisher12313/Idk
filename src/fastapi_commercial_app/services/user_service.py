from datetime import UTC, datetime, timedelta
from typing import NamedTuple

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import UploadFile
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from starlette.concurrency import run_in_threadpool

from fastapi_commercial_app.config import settings
from fastapi_commercial_app.exceptions import (
    AlreadyExistsError,
    AuthenticationError,
    BadRequestError,
    FileTooLargeError,
    InvalidImageError,
    NotFoundError,
    PermissionDeniedError,
    S3StorageError,
)
from fastapi_commercial_app.models import PasswordResetToken, Post, User
from fastapi_commercial_app.schemas import (
    ChangePasswordRequest,
    ForgotPasswordRequest,
    ResetPasswordRequest,
    UserCreate,
    UserUpdate,
)
from fastapi_commercial_app.schemas.user_schema import Token
from fastapi_commercial_app.auth import (
    create_access_token,
    generate_reset_token,
    hash_password,
    hash_reset_token,
    verify_password,
)
from fastapi_commercial_app.image_utils import delete_profile_image, process_profile_image, upload_profile_image

FORGOT_PASSWORD_MESSAGE = "If an account exists with this email, you will receive password reset instructions."
INVALID_RESET_TOKEN = "Invalid or expired reset token"


class PasswordResetEmail(NamedTuple):
    """What the caller needs to send the reset email (plain values, safe to use after the session closes)."""
    to_email: str
    username: str
    token: str


async def create_user(user: UserCreate, db: AsyncSession) -> User:
    result = await db.execute(select(User).where(func.lower(User.username) == user.username.lower()))
    existing_user = result.scalars().first()
    if existing_user:
        raise AlreadyExistsError("Username already exists")

    result = await db.execute(select(User).where(func.lower(User.email) == user.email.lower()))
    existing_user = result.scalars().first()
    if existing_user:
        raise AlreadyExistsError("Email already exists")

    new_user = User(
        username=user.username,
        email=str(user.email).lower(),
        password_hash=hash_password(user.password)
    )

    db.add(new_user)
    await db.commit()
    await db.refresh(new_user)

    return new_user


async def login_for_access_token(form_data: OAuth2PasswordRequestForm, db: AsyncSession) -> Token:
    result = await db.execute(select(User).where(func.lower(User.email) == form_data.username.lower()))
    user = result.scalars().first()

    if not user or not verify_password(form_data.password, user.password_hash):
        raise AuthenticationError("Incorrect email or password")

    access_token_expires = timedelta(minutes=settings.access_token_expire_minutes)
    access_token = create_access_token(
        data={'sub': str(user.id)},
        expires_delta=access_token_expires
    )

    return Token(access_token=access_token, token_type='bearer')


async def get_users(db: AsyncSession):
    result = await db.execute(select(User))
    return result.scalars().all()


async def get_user(user_id: int, db: AsyncSession) -> User:
    result = await db.execute(
        select(User).where(User.id == user_id),
    )
    user = result.scalars().first()

    if user:
        return user

    raise NotFoundError("User not found")


async def get_posts_by_user(user_id: int, db: AsyncSession, skip: int, limit: int):
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalars().first()
    if not user:
        raise NotFoundError("User not found")

    count_result = await db.execute(select(func.count()).select_from(Post).where(Post.user_id == user_id))
    total = count_result.scalar() or 0

    # Newest first; id breaks ties so pages never overlap or skip posts with equal timestamps.
    result = await db.execute(
        select(Post)
        .options(selectinload(Post.author))
        .where(Post.user_id == user_id)
        .order_by(Post.date_posted.desc(), Post.id.desc())
        .offset(skip)
        .limit(limit)
    )
    posts = result.scalars().all()
    has_more = skip + len(posts) < total
    return posts, total, has_more


async def update_user_full(user_id: int, update_model: UserUpdate, current_user: User, db: AsyncSession) -> User:
    if user_id != current_user.id:
        raise PermissionDeniedError("Not authorized")

    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalars().first()
    if not user:
        raise NotFoundError("User not found")

    if update_model.username is not None and update_model.username.lower() != user.username.lower():
        result = await db.execute(select(User).where(func.lower(User.username) == update_model.username.lower()))
        existing_user = result.scalars().first()
        if existing_user:
            raise AlreadyExistsError("Username already exists")

    if update_model.email is not None and update_model.email.lower() != user.email.lower():
        result = await db.execute(select(User).where(func.lower(User.email) == update_model.email.lower()))
        existing_user = result.scalars().first()
        if existing_user:
            raise AlreadyExistsError("Email already exists")

    for key, value in update_model.model_dump(exclude_unset=True).items():
        if key == "email" and value is not None:
            value = value.lower()
        setattr(user, key, value)

    await db.commit()
    await db.refresh(user)
    return user


async def delete_user(user_id: int, current_user: User, db: AsyncSession) -> None:
    if user_id != current_user.id:
        raise PermissionDeniedError("Not authorized")

    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalars().first()
    if not user:
        raise NotFoundError("User not found")

    old_filename = user.image_file

    await db.delete(user)
    await db.commit()

    await delete_profile_image(old_filename)


async def upload_profile_picture(user_id: int, file: UploadFile, current_user: User, db: AsyncSession) -> User:
    if current_user.id != user_id:
        raise PermissionDeniedError("Not authorized to update profile picture")

    # Read at most one byte past the limit so an oversized upload is never fully loaded into memory.
    content = await file.read(settings.max_upload_size_bytes + 1)

    if len(content) > settings.max_upload_size_bytes:
        raise FileTooLargeError(f"File too large. Maximum size is {settings.max_upload_size_bytes // (1024 * 1024)} MB")

    try:
        process_bytes, new_filename = await run_in_threadpool(process_profile_image, content)
    except InvalidImageError as e:
        raise InvalidImageError("Invalid image file. Must be JPEG, PNG, GIF, WebP") from e

    try:
        await upload_profile_image(process_bytes, new_filename)
    except (ClientError, BotoCoreError) as err:
        raise S3StorageError("Could not save the picture right now. Please try again later.") from err

    old_filename = current_user.image_file

    current_user.image_file = new_filename
    try:
        await db.commit()
    except Exception:
        await db.rollback()
        await delete_profile_image(new_filename)
        raise
    await db.refresh(current_user)

    if old_filename:
        await delete_profile_image(old_filename)

    return current_user


async def delete_profile_picture(user_id: int, current_user: User, db: AsyncSession) -> User:
    if current_user.id != user_id:
        raise PermissionDeniedError("Not authorized to delete profile picture")

    old_filename = current_user.image_file

    if old_filename is None:
        raise BadRequestError("No profile picture to delete")

    current_user.image_file = None
    await db.commit()
    await db.refresh(current_user)

    await delete_profile_image(old_filename)

    return current_user


async def forgot_password(request_data: ForgotPasswordRequest, db: AsyncSession) -> PasswordResetEmail | None:
    """Create a reset token for the account, if there is one.

    Returns None for unknown emails; the caller must respond identically either way,
    so the endpoint can't be used to find out which emails are registered.
    """
    result = await db.execute(select(User).where(func.lower(User.email) == request_data.email.lower()))
    user = result.scalars().first()
    if not user:
        return None

    # Only the newest link works: requesting again invalidates earlier ones.
    await db.execute(delete(PasswordResetToken).where(PasswordResetToken.user_id == user.id))

    token = generate_reset_token()
    db.add(PasswordResetToken(
        user_id=user.id,
        token_hash=hash_reset_token(token),
        expires_at=datetime.now(UTC) + timedelta(minutes=settings.reset_token_expire_minutes),
    ))
    email = PasswordResetEmail(to_email=user.email, username=user.username, token=token)
    await db.commit()

    return email


async def reset_password(request_data: ResetPasswordRequest, db: AsyncSession) -> None:
    result = await db.execute(
        select(PasswordResetToken).where(PasswordResetToken.token_hash == hash_reset_token(request_data.token))
    )
    reset_token = result.scalars().first()
    if not reset_token:
        raise BadRequestError(INVALID_RESET_TOKEN)

    # SQLite drops the timezone on read; the value was stored in UTC.
    expires_at = reset_token.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=UTC)
    if expires_at < datetime.now(UTC):
        await db.delete(reset_token)
        await db.commit()
        raise BadRequestError(INVALID_RESET_TOKEN)

    result = await db.execute(select(User).where(User.id == reset_token.user_id))
    user = result.scalars().first()
    if not user:
        raise BadRequestError(INVALID_RESET_TOKEN)

    user.password_hash = hash_password(request_data.new_password)
    # Single use: the token (and any other outstanding one) dies with the reset.
    await db.execute(delete(PasswordResetToken).where(PasswordResetToken.user_id == user.id))
    await db.commit()


async def change_password(password_data: ChangePasswordRequest, current_user: User, db: AsyncSession) -> None:
    if not verify_password(password_data.current_password, current_user.password_hash):
        raise BadRequestError("Current password is incorrect")

    current_user.password_hash = hash_password(password_data.new_password)
    # A reset link requested before the change must not be able to undo it.
    await db.execute(delete(PasswordResetToken).where(PasswordResetToken.user_id == current_user.id))
    await db.commit()
