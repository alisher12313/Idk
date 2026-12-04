from typing import Annotated

from fastapi import APIRouter, status, Query

from fastapi_commercial_app.database.connection_settings import DbSession
from fastapi_commercial_app.schemas import PostResponse, PostCreate, PostUpdate, PaginatedPostResponse
from fastapi_commercial_app.services import post_service
from fastapi_commercial_app.auth import CurrentUser

router = APIRouter()

@router.post("", response_model=PostResponse, status_code=status.HTTP_201_CREATED)
async def create_post(post: PostCreate, current_user: CurrentUser, db: DbSession):
    return await post_service.create_post(post, current_user, db)

@router.get("", response_model=PaginatedPostResponse)
async def get_posts(db: DbSession, skip: Annotated[int, Query(ge=0)] = 0, limit: Annotated[int, Query(ge=1, le=100)] = 10):
    posts, total, has_next = await post_service.get_posts(db, skip, limit)
    return PaginatedPostResponse(
        posts=[PostResponse.model_validate(post) for post in posts],
        total=total,
        skip=skip,
        limit=limit,
        has_more=has_next
    )

@router.get("/{post_id}", response_model=PostResponse)
async def get_post(post_id: int, db: DbSession):
    return await post_service.get_post(post_id, db)

@router.put("/{post_id}", response_model=PostResponse)
async def update_post_full(post_id: int, post_data: PostCreate, current_user: CurrentUser, db: DbSession):
    return await post_service.update_post_full(post_id, post_data, current_user, db)

@router.patch("/{post_id}", response_model=PostResponse)
async def update_post_partial(post_id: int, post_data: PostUpdate, current_user: CurrentUser, db: DbSession):
    return await post_service.update_post_partial(post_id, post_data, current_user, db)

@router.delete("/{post_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_post_on_id(post_id: int, current_user: CurrentUser, db: DbSession):
    await post_service.delete_post_on_id(post_id, current_user, db)
