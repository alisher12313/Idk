from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..config import settings
from ..database.connection_settings import Base

if TYPE_CHECKING:
    from . import PasswordResetToken, Post


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(50), unique=True, nullable=False, index=True)
    email: Mapped[str] = mapped_column(String(120), unique=True, nullable=False, index=True)
    image_file: Mapped[str | None] = mapped_column(String(120), nullable=True, default=None)
    password_hash: Mapped[str] = mapped_column(String(200), nullable=False)

    posts: Mapped[list[Post]] = relationship(back_populates='author', cascade='all, delete-orphan')
    reset_tokens: Mapped[list[PasswordResetToken]] = relationship(back_populates='user', cascade='all, delete-orphan')

    @property
    def image_path(self) -> str:
        if self.image_file:
            return f"{settings.s3_endpoint_url}/{settings.s3_bucket_name}/profile_pics/{self.image_file}"
        return "/static/profile_pics/default.jpg"