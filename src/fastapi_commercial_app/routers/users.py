from typing import Annotated

from fastapi import APIRouter, HTTPException, status
from fastapi.params import Depends
from sqlalchemy import select, func
from sqlalchemy.orm import selectinload

from fastapi_commercial_app.models import User, Post
from fastapi_commercial_app.schemas import PostResponse, UserCreate, UserUpdate, UserPublic, UserPrivate
from fastapi_commercial_app.database.connection_settings import DbSession
from datetime import timedelta
from fastapi.security import OAuth2PasswordRequestForm

from fastapi_commercial_app.config import settings
from fastapi_commercial_app.auth import create_access_token, verify_access_token, hash_password, verify_password, \
    oauth2_scheme
from fastapi_commercial_app.schemas.user_schema import Token

router = APIRouter()

@router.post("", response_model=UserPrivate, status_code=status.HTTP_201_CREATED)
async def create_user(user: UserCreate, db: DbSession):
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

@router.post("/token", response_model=Token)
async def login_for_access_token(form_data: Annotated[OAuth2PasswordRequestForm, Depends()], db: DbSession):
    result = await db.execute(select(User).where(func.lower(User.email) == form_data.username.lower()))
    user: User = result.scalars().first()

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

@router.post("/me", response_model=UserPrivate)
async def get_current_user(token: Annotated[str, Depends(oauth2_scheme)], db: DbSession):
    user_id = verify_access_token(token)

    if user_id is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"}
        )

    try:
        user_id_int = int(user_id)
    except (TypeError, ValueError):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"}
        )

    result = await db.execute(select(User).where(User.id == user_id_int))
    user = result.scalars().first()

    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"}
        )

    return user

@router.get("", response_model=list[UserPublic])
async def get_users(db: DbSession):
    result = await db.execute(select(User))
    return result.scalars().all()

@router.get("/{user_id}", response_model=UserPublic)
async def get_user(user_id: int, db: DbSession):
    result = await db.execute(
        select(User).where(User.id == user_id),
    )
    user = result.scalars().first()

    if user:
        return user

    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

@router.get("/{user_id}/posts", response_model=list[PostResponse])
async def get_posts_by_user(user_id: int, db: DbSession):
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalars().first()
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
        )

    result = await db.execute(select(Post).options(selectinload(Post.author)).where(Post.user_id == user_id))
    posts = result.scalars().all()
    return posts

@router.put("/{user_id}", response_model=UserPrivate)
@router.patch("/{user_id}", response_model=UserPrivate)
async def update_user_full(user_id: int, update_model: UserUpdate, db: DbSession):
    user= await db.execute(select(User).where(User.id == user_id))
    user = user.scalars().first()
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found"
        )

    if update_model.username is not None and update_model.username.lower() != user.username.lower():
        existing_user = await db.execute(select(User).where(func.lower(User.username) == update_model.username.lower()))
        existing_user = existing_user.scalars().first()
        if existing_user:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Username already exists"
            )

    if update_model.email is not None and update_model.email.lower() != user.email.lower():
        existing_user = await db.execute(select(User).where(func.lower(User.email) == update_model.email.lower()))
        existing_user = existing_user.scalars().first()
        if existing_user:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Email already exists"
            )

    for key, value in update_model.model_dump(exclude_unset=True).items():
        setattr(user, key, value)

    await db.commit()
    await db.refresh(user)
    return user

@router.delete('/{user_id}', status_code=status.HTTP_204_NO_CONTENT)
async def delete_user(user_id: int, db: DbSession):
    user = await db.execute(select(User).where(User.id == user_id))
    user = user.scalars().first()
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found"
        )

    await db.delete(user)
    await db.commit()
