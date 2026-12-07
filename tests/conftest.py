import os
from contextlib import asynccontextmanager
from io import BytesIO

os.environ.setdefault("SECRET_KEY", "pytest-only-secret-key-not-used-anywhere-else")
# Real env vars beat .env, so tests never build URLs for (or talk to) your actual bucket.
os.environ.setdefault("S3_ENDPOINT_URL", "http://s3.test")
os.environ.setdefault("S3_BUCKET_NAME", "test-bucket")

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from fastapi_commercial_app import image_utils
from fastapi_commercial_app.database.connection_settings import Base, get_db
from fastapi_commercial_app.main import app


def make_image(fmt: str = "PNG", size=(400, 400), mode: str = "RGB", color=(200, 30, 30), **save_kwargs) -> bytes:
    """Build an image entirely in memory; tests never need fixture files on disk."""
    buf = BytesIO()
    Image.new(mode, size, color).save(buf, fmt, **save_kwargs)
    return buf.getvalue()


@pytest.fixture
def pics_dir(tmp_path, monkeypatch):
    """Fake S3 bucket: an object with key "profile_pics/x.jpg" becomes the file tmp_path/profile_pics/x.jpg.

    Returns the profile_pics directory, so tests can check which pictures are "in the bucket".
    """
    def fake_upload(file_bytes: bytes, key: str) -> None:
        path = tmp_path / key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(file_bytes)

    def fake_delete(key: str) -> None:
        (tmp_path / key).unlink(missing_ok=True)

    monkeypatch.setattr(image_utils, "_upload_to_s3", fake_upload)
    monkeypatch.setattr(image_utils, "_delete_from_s3", fake_delete)
    return tmp_path / "profile_pics"


@pytest.fixture
def client(pics_dir):
    """App wired to an in-memory SQLite database, so no blog.db is created."""
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=True)

    @asynccontextmanager
    async def test_lifespan(_app):
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        yield
        await engine.dispose()

    async def override_get_db():
        async with session_factory() as session:
            yield session

    original_lifespan = app.router.lifespan_context
    app.router.lifespan_context = test_lifespan
    app.dependency_overrides[get_db] = override_get_db
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.clear()
        app.router.lifespan_context = original_lifespan


def register(client: TestClient, username: str, email: str, password: str = "password123") -> dict:
    response = client.post("/api/users", json={"username": username, "email": email, "password": password})
    assert response.status_code == 201, response.text
    user = response.json()

    response = client.post("/api/users/token", data={"username": email, "password": password})
    assert response.status_code == 200, response.text
    user["headers"] = {"Authorization": f"Bearer {response.json()['access_token']}"}
    return user


@pytest.fixture
def alice(client):
    return register(client, "alice", "alice@example.com")


@pytest.fixture
def bob(client):
    return register(client, "bob", "bob@example.com")
