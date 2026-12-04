from datetime import timedelta

from fastapi import HTTPException, UploadFile, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from starlette.concurrency import run_in_threadpool

from fastapi_commercial_app.config import settings
from fastapi_commercial_app.models import Post, User
from fastapi_commercial_app.schemas import UserCreate, UserUpdate
from fastapi_commercial_app.schemas.user_schema import Token
from fastapi_commercial_app.auth import create_access_token, hash_password, verify_password
from fastapi_commercial_app.image_utils import (
    InvalidImageError,
    delete_profile_image,
    process_profile_image,
)


async def create_user(user: UserCreate, db: AsyncSession) -> User:
    result = await db.execute(select(User).where(func.lower(User.username) == user.username.lower()))
    existing_user = result.scalars().first()
    if existing_user:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Username already exists")

    result = await db.execute(select(User).where(func.lower(User.email) == user.email.lower()))
    existing_user = result.scalars().first()
    if existing_user:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Email already exists")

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
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"}
        )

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

    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")


async def get_posts_by_user(user_id: int, db: AsyncSession, skip: int, limit: int):
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalars().first()
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
        )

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
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized"
        )

    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalars().first()
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found"
        )

    if update_model.username is not None and update_model.username.lower() != user.username.lower():
        result = await db.execute(select(User).where(func.lower(User.username) == update_model.username.lower()))
        existing_user = result.scalars().first()
        if existing_user:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Username already exists"
            )

    if update_model.email is not None and update_model.email.lower() != user.email.lower():
        result = await db.execute(select(User).where(func.lower(User.email) == update_model.email.lower()))
        existing_user = result.scalars().first()
        if existing_user:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Email already exists"
            )

    for key, value in update_model.model_dump(exclude_unset=True).items():
        if key == "email" and value is not None:
            value = value.lower()
        setattr(user, key, value)

    await db.commit()
    await db.refresh(user)
    return user


async def delete_user(user_id: int, current_user: User, db: AsyncSession) -> None:
    if user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized"
        )

    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalars().first()
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found"
        )

    old_filename = user.image_file

    await db.delete(user)
    await db.commit()

    delete_profile_image(old_filename)


async def upload_profile_picture(user_id: int, file: UploadFile, current_user: User, db: AsyncSession) -> User:
    if current_user.id != user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized to update profile picture"
        )

    # Read at most one byte past the limit so an oversized upload is never fully loaded into memory.
    content = await file.read(settings.max_upload_size_bytes + 1)

    if len(content) > settings.max_upload_size_bytes:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"File too large. Maximum size is {settings.max_upload_size_bytes // (1024 * 1024)} MB"
        )

    try:
        new_filename = await run_in_threadpool(process_profile_image, content)
    except InvalidImageError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid image file. Must be JPEG, PNG, GIF, WebP"
        ) from e

    old_filename = current_user.image_file

    current_user.image_file = new_filename
    try:
        await db.commit()
    except Exception:
        await db.rollback()
        delete_profile_image(new_filename)
        raise
    await db.refresh(current_user)

    if old_filename:
        delete_profile_image(old_filename)

    return current_user


async def delete_profile_picture(user_id: int, current_user: User, db: AsyncSession) -> User:
    if current_user.id != user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized to delete profile picture"
        )

    old_filename = current_user.image_file

    if old_filename is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No profile picture to delete"
        )

    current_user.image_file = None
    await db.commit()
    await db.refresh(current_user)

    delete_profile_image(old_filename)

    return current_user
