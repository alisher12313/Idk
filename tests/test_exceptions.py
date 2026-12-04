import ast
from pathlib import Path

import pytest

import fastapi_commercial_app.services as services_pkg
from fastapi_commercial_app.exceptions import (
    AlreadyExistsError,
    AppError,
    AuthenticationError,
    BadRequestError,
    FileTooLargeError,
    InvalidImageError,
    NotFoundError,
    PermissionDeniedError,
)
from fastapi_commercial_app.exceptions.handlers import to_http_exception


@pytest.mark.parametrize(
    "error_cls,status_code",
    [
        (NotFoundError, 404),
        (PermissionDeniedError, 403),
        (AuthenticationError, 401),
        (AlreadyExistsError, 400),
        (BadRequestError, 400),
        (FileTooLargeError, 400),  # inherits from BadRequestError
        (InvalidImageError, 400),
        (AppError, 500),  # unmapped base class is a server error
    ],
)
def test_status_code_mapping(error_cls, status_code):
    http = to_http_exception(error_cls("some detail"))
    assert http.status_code == status_code
    assert http.detail == "some detail"


def test_only_authentication_error_sets_www_authenticate():
    assert to_http_exception(AuthenticationError("x")).headers == {"WWW-Authenticate": "Bearer"}
    assert to_http_exception(NotFoundError("x")).headers is None


def test_unknown_subclass_inherits_parent_status():
    class PostLockedError(PermissionDeniedError):
        pass

    assert to_http_exception(PostLockedError("locked")).status_code == 403


def test_services_do_not_import_http_exception():
    """The point of the exceptions package: services stay free of HTTP concerns."""
    for path in Path(services_pkg.__file__).parent.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        names = {alias.name for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) for alias in node.names}
        assert "HTTPException" not in names, path.name
        assert "status" not in names, path.name


# ------------------------------------------------- end-to-end through the app


def test_api_not_found_is_json(client):
    response = client.get("/api/posts/999")
    assert response.status_code == 404
    assert response.json() == {"detail": "Post not found"}


def test_api_forbidden_is_json(client, alice, bob):
    post_id = client.post("/api/posts", json={"title": "t", "content": "c"}, headers=bob["headers"]).json()["id"]
    response = client.delete(f"/api/posts/{post_id}", headers=alice["headers"])
    assert response.status_code == 403
    assert response.json() == {"detail": "Not allowed to delete this post"}


def test_api_login_failure_keeps_www_authenticate_header(client, alice):
    response = client.post("/api/users/token", data={"username": "alice@example.com", "password": "wrong-password"})
    assert response.status_code == 401
    assert response.json() == {"detail": "Incorrect email or password"}
    assert response.headers["www-authenticate"] == "Bearer"


def test_api_conflict_is_400(client, alice):
    response = client.post("/api/users", json={"username": "ALICE", "email": "new@example.com", "password": "password123"})
    assert response.status_code == 400
    assert response.json() == {"detail": "Username already exists"}


def test_page_not_found_renders_error_html(client):
    response = client.get("/users/999/posts")
    assert response.status_code == 404
    assert "text/html" in response.headers["content-type"]
    assert "User not found" in response.text


def test_page_validation_error_still_renders_error_html(client):
    response = client.get("/posts/not-a-number")
    assert response.status_code == 422
    assert "text/html" in response.headers["content-type"]


def test_domain_error_raised_on_a_page_route_renders_error_html(client, monkeypatch):
    from fastapi_commercial_app.services import post_service

    async def boom(*_args, **_kwargs):
        raise PermissionDeniedError("Nope")

    monkeypatch.setattr(post_service, "get_posts", boom)
    response = client.get("/")
    assert response.status_code == 403
    assert "text/html" in response.headers["content-type"]
    assert "Nope" in response.text
