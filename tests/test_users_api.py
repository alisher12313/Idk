import pytest
from botocore.exceptions import EndpointConnectionError
from sqlalchemy.ext.asyncio import AsyncSession

from fastapi_commercial_app import image_utils
from fastapi_commercial_app.config import settings

from conftest import make_image


def upload(client, user, content, user_id=None, filename="avatar.png", content_type="image/png"):
    return client.patch(
        f"/api/users/{user_id or user['id']}/picture",
        files={"file": (filename, content, content_type)},
        headers=user["headers"],
    )


def me(client, user):
    response = client.post("/api/users/me", headers=user["headers"])
    assert response.status_code == 200
    return response.json()


# --------------------------------------------------------- picture upload


def test_new_user_has_default_picture(client, alice):
    assert alice["image_file"] is None
    assert alice["image_path"] == "/static/profile_pics/default.jpg"


def test_upload_sets_picture_and_saves_file(client, alice, pics_dir):
    response = upload(client, alice, make_image())

    assert response.status_code == 200, response.text
    data = response.json()
    assert data["image_file"].endswith(".jpg")
    assert data["image_path"] == f"http://s3.test/test-bucket/profile_pics/{data['image_file']}"
    assert data["email"] == "alice@example.com"
    assert (pics_dir / data["image_file"]).is_file()
    assert me(client, alice)["image_file"] == data["image_file"]


def test_public_profile_exposes_new_picture(client, alice):
    filename = upload(client, alice, make_image()).json()["image_file"]
    public = client.get(f"/api/users/{alice['id']}").json()
    assert public["image_file"] == filename
    assert "email" not in public


def test_replacing_picture_deletes_old_file(client, alice, pics_dir):
    first = upload(client, alice, make_image()).json()["image_file"]
    second = upload(client, alice, make_image("JPEG")).json()["image_file"]

    assert first != second
    assert not (pics_dir / first).exists()
    assert (pics_dir / second).exists()
    assert [p.name for p in pics_dir.iterdir()] == [second]


def test_upload_requires_authentication(client, alice, pics_dir):
    response = client.patch(
        f"/api/users/{alice['id']}/picture",
        files={"file": ("a.png", make_image(), "image/png")},
    )
    assert response.status_code == 401
    assert not pics_dir.exists()


def test_upload_with_bad_token_is_rejected(client, alice):
    response = client.patch(
        f"/api/users/{alice['id']}/picture",
        files={"file": ("a.png", make_image(), "image/png")},
        headers={"Authorization": "Bearer not-a-jwt"},
    )
    assert response.status_code == 401


def test_cannot_upload_for_another_user(client, alice, bob, pics_dir):
    response = upload(client, alice, make_image(), user_id=bob["id"])

    assert response.status_code == 403
    assert not pics_dir.exists()
    assert me(client, bob)["image_file"] is None


def test_upload_without_file_is_422(client, alice):
    response = client.patch(f"/api/users/{alice['id']}/picture", headers=alice["headers"])
    assert response.status_code == 422


def test_oversized_upload_is_rejected_before_processing(client, alice, pics_dir, monkeypatch):
    content = make_image()
    monkeypatch.setattr(settings, "max_upload_size_bytes", len(content) - 1)

    response = upload(client, alice, content)

    assert response.status_code == 400
    assert "too large" in response.json()["detail"].lower()
    assert not pics_dir.exists()


def test_upload_exactly_at_limit_is_accepted(client, alice, monkeypatch):
    content = make_image()
    monkeypatch.setattr(settings, "max_upload_size_bytes", len(content))
    assert upload(client, alice, content).status_code == 200


def test_default_limit_is_5mb():
    assert settings.max_upload_size_bytes == 5 * 1024 * 1024


@pytest.mark.parametrize(
    "content,filename,content_type",
    [
        (b"not an image", "evil.png", "image/png"),
        (b"", "empty.png", "image/png"),
        (make_image("PNG")[:100], "cut.png", "image/png"),
    ],
    ids=["text-as-png", "empty", "truncated"],
)
def test_invalid_image_is_400_and_keeps_existing_picture(client, alice, pics_dir, content, filename, content_type):
    original = upload(client, alice, make_image()).json()["image_file"]

    response = upload(client, alice, content, filename=filename, content_type=content_type)

    assert response.status_code == 400
    assert "invalid image" in response.json()["detail"].lower()
    assert me(client, alice)["image_file"] == original
    assert [p.name for p in pics_dir.iterdir()] == [original]


def test_client_filename_and_content_type_are_ignored(client, alice, pics_dir):
    # A real PNG named like a script must still be stored under a generated .jpg name.
    response = upload(client, alice, make_image(), filename="../../shell.php", content_type="text/plain")
    assert response.status_code == 200
    filename = response.json()["image_file"]
    assert filename.endswith(".jpg") and "/" not in filename and ".." not in filename
    assert (pics_dir / filename).exists()


def test_failed_commit_removes_newly_saved_file(client, alice, pics_dir, monkeypatch):
    async def broken_commit(self):
        raise RuntimeError("database is down")

    monkeypatch.setattr(AsyncSession, "commit", broken_commit)

    with pytest.raises(RuntimeError):
        upload(client, alice, make_image())

    assert not pics_dir.exists() or not any(pics_dir.iterdir())


def test_storage_down_is_503_and_keeps_existing_picture(client, alice, pics_dir, monkeypatch):
    original = upload(client, alice, make_image()).json()["image_file"]

    def unreachable(file_bytes, key):
        raise EndpointConnectionError(endpoint_url="http://s3.test")

    monkeypatch.setattr(image_utils, "_upload_to_s3", unreachable)
    response = upload(client, alice, make_image())

    assert response.status_code == 503
    assert response.json()["detail"] == "Could not save the picture right now. Please try again later."
    assert me(client, alice)["image_file"] == original


def test_image_file_cannot_be_set_through_profile_update(client, alice):
    response = client.patch(
        f"/api/users/{alice['id']}",
        json={"image_file": "../../etc/passwd"},
        headers=alice["headers"],
    )
    assert response.status_code == 200
    assert response.json()["image_file"] is None


# ------------------------------------------------------------ delete user


def test_deleting_user_removes_picture_file(client, alice, pics_dir):
    filename = upload(client, alice, make_image()).json()["image_file"]

    response = client.delete(f"/api/users/{alice['id']}", headers=alice["headers"])

    assert response.status_code == 204
    assert not (pics_dir / filename).exists()
    assert client.get(f"/api/users/{alice['id']}").status_code == 404


def test_deleting_user_without_picture_works(client, alice):
    assert client.delete(f"/api/users/{alice['id']}", headers=alice["headers"]).status_code == 204


def test_cannot_delete_another_user_or_their_picture(client, alice, bob, pics_dir):
    filename = upload(client, bob, make_image()).json()["image_file"]

    response = client.delete(f"/api/users/{bob['id']}", headers=alice["headers"])

    assert response.status_code == 403
    assert (pics_dir / filename).exists()


# ------------------------------------------------------- profile update


def test_email_update_is_stored_lowercase(client, alice):
    response = client.patch(
        f"/api/users/{alice['id']}",
        json={"email": "Alice.New@Example.COM"},
        headers=alice["headers"],
    )
    assert response.status_code == 200
    assert response.json()["email"] == "alice.new@example.com"

    login = client.post("/api/users/token", data={"username": "alice.new@example.com", "password": "password123"})
    assert login.status_code == 200


def test_email_update_conflict_is_case_insensitive(client, alice, bob):
    response = client.patch(
        f"/api/users/{alice['id']}",
        json={"email": "BOB@example.com"},
        headers=alice["headers"],
    )
    assert response.status_code == 400
    assert response.json()["detail"] == "Email already exists"


def test_username_update_conflict_is_case_insensitive(client, alice, bob):
    response = client.patch(
        f"/api/users/{alice['id']}",
        json={"username": "BOB"},
        headers=alice["headers"],
    )
    assert response.status_code == 400


def test_changing_own_username_case_is_allowed(client, alice):
    response = client.patch(
        f"/api/users/{alice['id']}",
        json={"username": "Alice"},
        headers=alice["headers"],
    )
    assert response.status_code == 200
    assert response.json()["username"] == "Alice"


def test_profile_update_keeps_picture(client, alice):
    filename = upload(client, alice, make_image()).json()["image_file"]
    response = client.patch(f"/api/users/{alice['id']}", json={"username": "alice2"}, headers=alice["headers"])
    assert response.json()["image_file"] == filename


# ------------------------------------------------------- delete picture


def delete_picture(client, user, user_id=None):
    return client.delete(f"/api/users/{user_id or user['id']}/picture", headers=user["headers"])


def test_delete_picture_resets_to_default_and_removes_file(client, alice, pics_dir):
    filename = upload(client, alice, make_image()).json()["image_file"]

    response = delete_picture(client, alice)

    assert response.status_code == 200, response.text
    data = response.json()
    assert data["image_file"] is None
    assert data["image_path"] == "/static/profile_pics/default.jpg"
    assert not (pics_dir / filename).exists()
    assert me(client, alice)["image_file"] is None


def test_delete_picture_when_none_is_400(client, alice):
    response = delete_picture(client, alice)
    assert response.status_code == 400
    assert response.json()["detail"] == "No profile picture to delete"


def test_delete_picture_twice_is_400_the_second_time(client, alice):
    upload(client, alice, make_image())
    assert delete_picture(client, alice).status_code == 200
    assert delete_picture(client, alice).status_code == 400


def test_cannot_delete_another_users_picture(client, alice, bob, pics_dir):
    filename = upload(client, bob, make_image()).json()["image_file"]

    response = delete_picture(client, alice, user_id=bob["id"])

    assert response.status_code == 403
    assert (pics_dir / filename).exists()
    assert me(client, bob)["image_file"] == filename


def test_delete_picture_requires_authentication(client, alice):
    upload(client, alice, make_image())
    response = client.delete(f"/api/users/{alice['id']}/picture")
    assert response.status_code == 401


def test_delete_picture_keeps_missing_file_from_failing(client, alice, pics_dir):
    filename = upload(client, alice, make_image()).json()["image_file"]
    (pics_dir / filename).unlink()  # file vanished from disk; DB still references it

    response = delete_picture(client, alice)

    assert response.status_code == 200
    assert response.json()["image_file"] is None


def test_can_upload_again_after_deleting(client, alice, pics_dir):
    upload(client, alice, make_image())
    delete_picture(client, alice)
    response = upload(client, alice, make_image())
    assert response.status_code == 200
    assert (pics_dir / response.json()["image_file"]).exists()
