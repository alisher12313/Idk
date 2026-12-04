from pathlib import Path
from fastapi.staticfiles import StaticFiles
from fastapi import FastAPI, Request, HTTPException, status
from fastapi.templating import Jinja2Templates
from contextlib import asynccontextmanager

from .models import User, Post

from sqlalchemy import select, func
from sqlalchemy.orm import selectinload

from .database.connection_settings import Base, engine, DbSession

from .routers import users, posts
from .services import post_service, user_service
from .config import settings
from .exceptions import register_exception_handlers

# Base.metadata.create_all(bind=engine)
@asynccontextmanager
async def lifespan(_app: FastAPI):
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield
    await engine.dispose()

BASE_DIR = Path(__file__).resolve().parent

app = FastAPI(lifespan=lifespan)
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name='static')
app.mount('/media', StaticFiles(directory=BASE_DIR / 'media'), name='media')
templates = Jinja2Templates(directory=BASE_DIR / "templates")
app.include_router(users.router, prefix='/api/users', tags=['users'])
app.include_router(posts.router, prefix='/api/posts', tags=['posts'])
register_exception_handlers(app, templates)


# ============================================================
# HTML pages (hidden from /docs)
# ============================================================

@app.get("/", include_in_schema=False, name='home')
@app.get("/posts", include_in_schema=False, name='posts')
async def home(request: Request, db: DbSession):
    # Same query as GET /api/posts, so "Load More" continues exactly where this page stops.
    posts, _total, has_more = await post_service.get_posts(db, 0, settings.posts_per_page)
    return templates.TemplateResponse(
        request,
        "home.html",
        {
            "posts": posts,
            "title": "Home",
            "limit": settings.posts_per_page,
            "has_more": has_more,
        },
    )

@app.get("/posts/{post_id}", include_in_schema=False)
async def post_page(request: Request, post_id: int, db: DbSession):
    result = await db.execute(select(Post).options(selectinload(Post.author)).where(Post.id == post_id))
    post = result.scalars().first()
    if post:
        return templates.TemplateResponse(
            request,
            "post.html",
            {"post": post, "title": post.title[:50]},
            )

    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail="Post not found"
    )

@app.get("/users/{user_id}/posts", include_in_schema=False, name="user_posts")
async def user_posts_page(
    request: Request,
    user_id: int,
    db: DbSession,
):
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalars().first()
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
        )

    # Same query as GET /api/users/{user_id}/posts, so "Load More" continues exactly where this page stops.
    posts, total, has_more = await user_service.get_posts_by_user(user_id, db, 0, settings.posts_per_page)
    return templates.TemplateResponse(
        request,
        "user_posts.html",
        {
            "posts": posts,
            "user": user,
            "title": f"{user.username}'s Posts",
            "total": total,
            "limit": settings.posts_per_page,
            "has_more": has_more,
        },
    )

@app.get("/login", include_in_schema=False)
async def login_page(request: Request):
    return templates.TemplateResponse(
        request,
        "login.html",
        {"title": "Login"},
    )

@app.get("/register", include_in_schema=False)
async def register_page(request: Request):
    return templates.TemplateResponse(
        request,
        "register.html",
        {"title": "Register"},
    )

@app.get("/forgot-password", include_in_schema=False)
async def forgot_password_page(request: Request):
    return templates.TemplateResponse(
        request,
        "forgot_password.html",
        {"title": "Forgot Password"},
    )

@app.get("/reset-password", include_in_schema=False)
async def reset_password_page(request: Request):
    response = templates.TemplateResponse(
        request,
        "reset_password.html",
        {"title": "Reset Password"},
    )
    # The token is in this page's URL; don't leak it to other sites via the Referer header.
    response.headers["Referrer-Policy"] = "no-referrer"
    return response

@app.get("/account", include_in_schema=False)
async def account_page(request: Request):
    return templates.TemplateResponse(
        request,
        "account.html",
        {"title": "Account"},
    )
