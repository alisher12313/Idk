import logging
from email.message import EmailMessage
from pathlib import Path

import aiosmtplib
from fastapi.templating import Jinja2Templates

from fastapi_commercial_app.config import settings

logger = logging.getLogger(__name__)

# Anchored to the package (not the cwd), like PROFILE_PICS_DIR in image_utils.
templates = Jinja2Templates(directory=Path(__file__).resolve().parent / "templates")


async def send_email(to_email: str, subject: str, plain_text: str, html_content: str | None = None) -> None:
    message = EmailMessage()
    message["From"] = settings.mail_from
    message["To"] = to_email
    message["Subject"] = subject

    message.set_content(plain_text)
    if html_content:
        message.add_alternative(html_content, subtype="html")

    if settings.mail_backend == "console":
        print(f"\n----- email (MAIL_BACKEND=console) -----\nTo: {to_email}\nSubject: {subject}\n\n{plain_text}\n" + "-" * 40, flush=True)
        return

    await aiosmtplib.send(
        message,
        hostname=settings.mail_server,
        port=settings.mail_port,
        username=settings.mail_username or None,
        password=settings.mail_password.get_secret_value() or None,
        start_tls=settings.mail_use_tls,
    )


async def send_password_reset_email(to_email: str, username: str, token: str) -> None:
    """Runs as a background task, after the response has been sent."""
    reset_url = f"{settings.frontend_url}/reset-password?token={token}"
    expire_minutes = settings.reset_token_expire_minutes

    html_content = templates.env.get_template("email/password_reset.html").render(
        reset_url=reset_url, username=username, expire_minutes=expire_minutes
    )

    plain_text = f"""Hi {username},

You requested to reset your password. Click the link below to set a new password:

{reset_url}

This link will expire in {expire_minutes} minutes.

If you didn't request this, you can safely ignore this email.

Best regards,
The FastAPI Blog Team
"""

    try:
        await send_email(
            to_email=to_email,
            subject="Reset Your Password - FastAPI Blog",
            plain_text=plain_text,
            html_content=html_content,
        )
    except Exception:
        # The client already got its 202, so there is no one to report this to except the logs.
        logger.exception("Failed to send password reset email to %s", to_email)
