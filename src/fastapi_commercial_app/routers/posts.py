from fastapi import APIRouter, status, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from fastapi_commercial_app.auth import CurrentUser
from fastapi_commercial_app.database.connection_settings import DbSession
from fastapi_commercial_app.models import Post
from fastapi_commercial_app.schemas import PostResponse, PostCreate, PostUpdate

router = APIRouter()

@router.post("", response_model=PostResponse, status_code=status.HTTP_201_CREATED)
async def create_post(post: PostCreate, db: DbSession, current_user: CurrentUser):
    new_post = Post(
        title=post.title,
        content=post.content,
        user_id=current_user.id
    )

    db.add(new_post)
    await db.commit()
    await db.refresh(new_post, attribute_names=['author'])

    return new_post

@router.get("", response_model=list[PostResponse])
async def get_posts(db: DbSession):
    posts = await db.execute(select(Post).options(selectinload(Post.author)))
    return posts.scalars().all()

@router.get("/{post_id}", response_model=PostResponse)
async def get_post(post_id: int, db: DbSession):
    post = await db.execute(select(Post).options(selectinload(Post.author)).where(Post.id == post_id))
    post = post.scalars().first()
    if post is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Post not found")
    return post

@router.put("/{post_id}", response_model=PostResponse)
async def update_post_full(post_id: int, post_data: PostCreate, db: DbSession, current_user: CurrentUser):
    post = await db.execute(select(Post).where(Post.id == post_id))
    post = post.scalars().first()
    if not post:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Post not found"
        )

    if post.user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized to update this post"
        )

    post.title = post_data.title
    post.content = post_data.content

    await db.commit()
    await db.refresh(post, attribute_names=['author'])

    return post

@router.patch("/{post_id}", response_model=PostResponse)
async def update_post_partial(post_id: int, post_data: PostUpdate, db: DbSession, current_user: CurrentUser):
    post = await db.execute(select(Post).where(Post.id == post_id))
    post = post.scalars().first()

    if not post:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Post not found"
        )

    if post.user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized to update this post"
        )

    updated_data = post_data.model_dump(exclude_unset=True)
    for field, value in updated_data.items():
        setattr(post, field, value)

    await db.commit()
    await db.refresh(post, attribute_names=['author'])

    return post

@router.delete("/{post_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_post_on_id(post_id: int, db: DbSession, current_user: CurrentUser):
    post = await db.execute(select(Post).where(Post.id == post_id))
    post = post.scalars().first()

    if not post:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Post not found"
        )

    if post.user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized to delete this post"
        )

    await db.delete(post)
    await db.commit()
