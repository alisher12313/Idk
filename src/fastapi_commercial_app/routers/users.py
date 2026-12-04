from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, UploadFile, status, Query
from fastapi.params import Depends
from fastapi.security import OAuth2PasswordRequestForm

from fastapi_commercial_app.database.connection_settings import DbSession
from fastapi_commercial_app.schemas import (
    PostResponse,
    UserCreate,
    UserUpdate,
    UserPublic,
    UserPrivate,
    PaginatedPostResponse,
    ForgotPasswordRequest,
    ResetPasswordRequest,
    ChangePasswordRequest,
    MessageResponse,
)
from fastapi_commercial_app.schemas.user_schema import Token
from fastapi_commercial_app.services import user_service
from fastapi_commercial_app.auth import CurrentUser
from fastapi_commercial_app.email_utils import send_password_reset_email

router = APIRouter()

@router.post("", response_model=UserPrivate, status_code=status.HTTP_201_CREATED)
async def create_user(user: UserCreate, db: DbSession):
    return await user_service.create_user(user, db)

@router.post("/token", response_model=Token)
async def login_for_access_token(form_data: Annotated[OAuth2PasswordRequestForm, Depends()], db: DbSession):
    return await user_service.login_for_access_token(form_data, db)

@router.post("/me", response_model=UserPrivate)
async def get_current_user(current_user: CurrentUser):
    return current_user

@router.post("/forgot-password", response_model=MessageResponse, status_code=status.HTTP_202_ACCEPTED)
async def forgot_password(request_data: ForgotPasswordRequest, background_tasks: BackgroundTasks, db: DbSession):
    reset_email = await user_service.forgot_password(request_data, db)
    if reset_email:
        # Sent after the response goes out, so the client doesn't wait on the mail server.
        background_tasks.add_task(send_password_reset_email, *reset_email)
    return MessageResponse(message=user_service.FORGOT_PASSWORD_MESSAGE)

@router.post("/reset-password", response_model=MessageResponse)
async def reset_password(request_data: ResetPasswordRequest, db: DbSession):
    await user_service.reset_password(request_data, db)
    return MessageResponse(message="Password reset successfully. You can now log in with your new password.")

@router.patch("/me/password", response_model=MessageResponse)
async def change_password(password_data: ChangePasswordRequest, current_user: CurrentUser, db: DbSession):
    await user_service.change_password(password_data, current_user, db)
    return MessageResponse(message="Password changed successfully")

@router.get("", response_model=list[UserPublic])
async def get_users(db: DbSession):
    return await user_service.get_users(db)

@router.get("/{user_id}", response_model=UserPublic)
async def get_user(user_id: int, db: DbSession):
    return await user_service.get_user(user_id, db)

@router.get("/{user_id}/posts", response_model=PaginatedPostResponse)
async def get_posts_by_user(user_id: int, db: DbSession, skip: Annotated[int, Query(ge=0)] = 0, limit: Annotated[int, Query(ge=1, le=100)] = 10):
    posts, total, has_next = await user_service.get_posts_by_user(user_id, db, skip, limit)
    return PaginatedPostResponse(
        posts=[PostResponse.model_validate(post) for post in posts],
        total=total,
        skip=skip,
        limit=limit,
        has_more=has_next
    )

@router.put("/{user_id}", response_model=UserPrivate)
@router.patch("/{user_id}", response_model=UserPrivate)
async def update_user_full(user_id: int, update_model: UserUpdate, current_user: CurrentUser, db: DbSession):
    return await user_service.update_user_full(user_id, update_model, current_user, db)

@router.delete('/{user_id}', status_code=status.HTTP_204_NO_CONTENT)
async def delete_user(user_id: int, current_user: CurrentUser, db: DbSession):
    await user_service.delete_user(user_id, current_user, db)

@router.patch("/{user_id}/picture", response_model=UserPrivate)
async def upload_profile_picture(user_id: int, file: UploadFile, current_user: CurrentUser, db: DbSession):
    return await user_service.upload_profile_picture(user_id, file, current_user, db)

@router.delete("/{user_id}/picture", response_model=UserPrivate)
async def delete_profile_picture(user_id: int, current_user: CurrentUser, db: DbSession):
    return await user_service.delete_profile_picture(user_id, current_user, db)