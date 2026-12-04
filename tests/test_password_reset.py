import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from fastapi_commercial_app import email_utils
from fastapi_commercial_app.auth import hash_reset_token
from fastapi_commercial_app.config import settings
from fastapi_commercial_app.database.connection_settings import get_db
from fastapi_commercial_app.main import app
from fastapi_commercial_app.models import PasswordResetToken
from fastapi_commercial_app.routers import users as users_router

FORGOT_MESSAGE = "If an account exists with this email, you will receive password reset instructions."


@pytest.fixture
def outbox(monkeypatch):
    """Replace the real email sender; each 'sent' email is recorded here."""
    sent = []

    async def fake_send(to_email, username, token):
        sent.append({"to_email": to_email, "username": username, "token": token})

    monkeypatch.setattr(users_router, "send_password_reset_email", fake_send)
    return sent


def forgot(client, email):
    return client.post("/api/users/forgot-password", json={"email": email})


def reset(client, token, new_password="brand-new-pass"):
    return client.post("/api/users/reset-password", json={"token": token, "new_password": new_password})


def login(client, email, password):
    return client.post("/api/users/token", data={"username": email, "password": password})


def db_tokens(client):
    """Read the password_reset_tokens table through the app's (test) session."""
    async def query():
        async for session in app.dependency_overrides[get_db]():
            return (await session.execute(select(PasswordResetToken))).scalars().all()
    return client.portal.call(query)


# ------------------------------------------------------------ forgot


def test_forgot_password_sends_email_with_token(client, alice, outbox):
    response = forgot(client, "alice@example.com")

    assert response.status_code == 202
    assert response.json() == {"message": FORGOT_MESSAGE}
    assert len(outbox) == 1
    assert outbox[0]["to_email"] == "alice@example.com"
    assert outbox[0]["username"] == "alice"
    assert len(outbox[0]["token"]) >= 40


def test_unknown_email_gets_identical_response_and_no_email(client, alice, outbox):
    known = forgot(client, "alice@example.com")
    unknown = forgot(client, "nobody@example.com")

    assert unknown.status_code == known.status_code == 202
    assert unknown.json() == known.json()
    assert len(outbox) == 1  # only alice's


def test_forgot_password_email_is_case_insensitive(client, alice, outbox):
    forgot(client, "ALICE@Example.com")
    assert outbox[0]["to_email"] == "alice@example.com"


def test_forgot_password_rejects_invalid_email(client, outbox):
    assert forgot(client, "not-an-email").status_code == 422
    assert outbox == []


def test_only_hash_of_token_is_stored(client, alice, outbox):
    forgot(client, "alice@example.com")
    token = outbox[0]["token"]

    [stored] = db_tokens(client)
    assert stored.token_hash == hash_reset_token(token)
    assert stored.token_hash != token
    assert token not in stored.token_hash


def test_token_expiry_is_set_from_config(client, alice, outbox):
    before = datetime.now(UTC)
    forgot(client, "alice@example.com")

    [stored] = db_tokens(client)
    expires_at = stored.expires_at.replace(tzinfo=UTC) if stored.expires_at.tzinfo is None else stored.expires_at
    expected = before + timedelta(minutes=settings.reset_token_expire_minutes)
    assert abs((expires_at - expected).total_seconds()) < 10


def test_requesting_again_invalidates_previous_link(client, alice, outbox):
    forgot(client, "alice@example.com")
    forgot(client, "alice@example.com")
    old, new = outbox[0]["token"], outbox[1]["token"]

    assert old != new
    assert len(db_tokens(client)) == 1
    assert reset(client, old).status_code == 400
    assert reset(client, new).status_code == 200


# ------------------------------------------------------------- reset


def test_reset_password_changes_password(client, alice, outbox):
    forgot(client, "alice@example.com")

    response = reset(client, outbox[0]["token"], "brand-new-pass")

    assert response.status_code == 200
    assert "reset successfully" in response.json()["message"]
    assert login(client, "alice@example.com", "password123").status_code == 401
    assert login(client, "alice@example.com", "brand-new-pass").status_code == 200


def test_reset_token_is_single_use(client, alice, outbox):
    forgot(client, "alice@example.com")
    token = outbox[0]["token"]

    assert reset(client, token, "first-new-pass").status_code == 200
    second = reset(client, token, "second-new-pass")

    assert second.status_code == 400
    assert second.json() == {"detail": "Invalid or expired reset token"}
    assert login(client, "alice@example.com", "first-new-pass").status_code == 200
    assert db_tokens(client) == []


def test_expired_token_is_rejected_and_deleted(client, alice, outbox, monkeypatch):
    monkeypatch.setattr(settings, "reset_token_expire_minutes", -1)  # already expired when created
    forgot(client, "alice@example.com")

    response = reset(client, outbox[0]["token"])

    assert response.status_code == 400
    assert response.json() == {"detail": "Invalid or expired reset token"}
    assert db_tokens(client) == []
    assert login(client, "alice@example.com", "password123").status_code == 200


@pytest.mark.parametrize("token", ["made-up-token", "x" * 43])
def test_unknown_token_is_rejected(client, alice, token):
    response = reset(client, token)
    assert response.status_code == 400
    assert response.json() == {"detail": "Invalid or expired reset token"}


def test_new_password_must_be_8_chars(client, alice, outbox):
    forgot(client, "alice@example.com")
    response = reset(client, outbox[0]["token"], "short")

    assert response.status_code == 422
    assert reset(client, outbox[0]["token"], "long-enough").status_code == 200  # token wasn't consumed


def test_empty_token_is_422(client):
    assert reset(client, "").status_code == 422


def test_one_users_token_cannot_reset_another_user(client, alice, bob, outbox):
    forgot(client, "alice@example.com")
    reset(client, outbox[0]["token"], "alice-new-pass")

    assert login(client, "bob@example.com", "password123").status_code == 200
    assert login(client, "alice@example.com", "alice-new-pass").status_code == 200


def test_deleting_user_deletes_their_tokens(client, alice, outbox):
    forgot(client, "alice@example.com")
    client.delete(f"/api/users/{alice['id']}", headers=alice["headers"])

    assert db_tokens(client) == []
    assert reset(client, outbox[0]["token"]).status_code == 400


# --------------------------------------------------- change password


def change(client, user, current, new):
    return client.patch(
        "/api/users/me/password",
        json={"current_password": current, "new_password": new},
        headers=user["headers"],
    )


def test_change_password(client, alice):
    response = change(client, alice, "password123", "changed-pass")

    assert response.status_code == 200
    assert response.json() == {"message": "Password changed successfully"}
    assert login(client, "alice@example.com", "password123").status_code == 401
    assert login(client, "alice@example.com", "changed-pass").status_code == 200


def test_change_password_wrong_current(client, alice):
    response = change(client, alice, "wrong-password", "changed-pass")

    assert response.status_code == 400
    assert response.json() == {"detail": "Current password is incorrect"}
    assert login(client, "alice@example.com", "password123").status_code == 200


def test_change_password_requires_auth(client):
    response = client.patch("/api/users/me/password", json={"current_password": "a", "new_password": "bbbbbbbb"})
    assert response.status_code == 401


def test_change_password_min_length(client, alice):
    assert change(client, alice, "password123", "short").status_code == 422


def test_change_password_kills_outstanding_reset_links(client, alice, outbox):
    forgot(client, "alice@example.com")
    change(client, alice, "password123", "changed-pass")

    assert reset(client, outbox[0]["token"], "attacker-pass").status_code == 400
    assert login(client, "alice@example.com", "changed-pass").status_code == 200


def test_me_password_does_not_clash_with_user_id_routes(client, alice):
    # PATCH /api/users/{user_id} exists too; "me" must not be parsed as a user id
    assert change(client, alice, "password123", "changed-pass").status_code == 200


# ------------------------------------------------------------- pages


def test_forgot_password_page(client):
    response = client.get("/forgot-password")
    assert response.status_code == 200
    assert 'id="forgotPasswordForm"' in response.text


def test_reset_password_page_sets_no_referrer(client):
    response = client.get("/reset-password?token=abc")
    assert response.status_code == 200
    assert 'id="resetPasswordForm"' in response.text
    assert response.headers["referrer-policy"] == "no-referrer"


def test_login_page_links_to_forgot_password(client):
    assert 'href="http://testserver/forgot-password"' in client.get("/login").text


def test_account_page_has_working_change_password_form(client):
    html = client.get("/account").text
    assert 'id="changePasswordForm"' in html
    assert "/api/users/me/password" in html
    assert "coming in a future tutorial" not in html


# -------------------------------------------------------- email utils


def run(coro):
    return asyncio.run(coro)


def test_reset_email_content(monkeypatch):
    captured = {}

    async def fake_send_email(to_email, subject, plain_text, html_content=None):
        captured.update(to_email=to_email, subject=subject, plain_text=plain_text, html=html_content)

    monkeypatch.setattr(email_utils, "send_email", fake_send_email)
    monkeypatch.setattr(settings, "frontend_url", "https://blog.example.com")

    run(email_utils.send_password_reset_email("a@example.com", "alice", "tok123"))

    link = "https://blog.example.com/reset-password?token=tok123"
    assert captured["to_email"] == "a@example.com"
    assert link in captured["plain_text"] and link in captured["html"]
    assert f"{settings.reset_token_expire_minutes} minutes" in captured["plain_text"]
    assert f"{settings.reset_token_expire_minutes} minutes" in captured["html"]


def test_reset_email_html_escapes_username(monkeypatch):
    captured = {}

    async def fake_send_email(to_email, subject, plain_text, html_content=None):
        captured["html"] = html_content

    monkeypatch.setattr(email_utils, "send_email", fake_send_email)
    run(email_utils.send_password_reset_email("a@example.com", "<b>evil</b>", "t"))

    assert "<b>evil</b>" not in captured["html"]
    assert "&lt;b&gt;evil&lt;/b&gt;" in captured["html"]


def test_smtp_backend_builds_message_with_settings(monkeypatch):
    calls = {}

    async def fake_smtp_send(message, **kwargs):
        calls["message"], calls["kwargs"] = message, kwargs

    monkeypatch.setattr(email_utils.aiosmtplib, "send", fake_smtp_send)
    monkeypatch.setattr(settings, "mail_backend", "smtp")

    run(email_utils.send_email("to@example.com", "Subj", "plain body", "<p>html body</p>"))

    msg, kwargs = calls["message"], calls["kwargs"]
    assert msg["To"] == "to@example.com" and msg["Subject"] == "Subj"
    assert msg["From"] == settings.mail_from
    assert isinstance(msg["From"], str) and "(" not in msg["From"]  # not a tuple
    assert kwargs["hostname"] == settings.mail_server
    assert kwargs["port"] == settings.mail_port and isinstance(kwargs["port"], int)
    assert kwargs["start_tls"] is settings.mail_use_tls
    assert kwargs["username"] is None and kwargs["password"] is None  # empty -> no auth
    assert msg.get_body(("plain",)).get_content().strip() == "plain body"
    assert "html body" in msg.get_body(("html",)).get_content()


def test_console_backend_prints_instead_of_sending(monkeypatch, capsys):
    async def must_not_send(*args, **kwargs):
        raise AssertionError("SMTP used with console backend")

    monkeypatch.setattr(email_utils.aiosmtplib, "send", must_not_send)
    monkeypatch.setattr(settings, "mail_backend", "console")

    run(email_utils.send_email("to@example.com", "Subj", "the plain body"))

    out = capsys.readouterr().out
    assert "To: to@example.com" in out and "the plain body" in out


def test_smtp_failure_is_logged_not_raised(monkeypatch, caplog):
    async def broken_smtp(*args, **kwargs):
        raise ConnectionRefusedError("no mail server")

    monkeypatch.setattr(email_utils.aiosmtplib, "send", broken_smtp)
    monkeypatch.setattr(settings, "mail_backend", "smtp")

    run(email_utils.send_password_reset_email("a@example.com", "alice", "t"))  # must not raise

    assert "Failed to send password reset email" in caplog.text


def test_default_mail_settings_have_correct_types():
    assert isinstance(settings.mail_port, int)
    assert isinstance(settings.mail_username, str)
    assert isinstance(settings.mail_from, str)
