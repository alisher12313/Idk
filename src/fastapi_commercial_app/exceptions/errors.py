"""Domain exceptions raised by the service layer.

They describe *what* went wrong, not which HTTP status it maps to; the mapping
lives in handlers.py (the FastAPI equivalent of Spring's @ControllerAdvice).
"""


class AppError(Exception):
    """Base class for every error the services raise on purpose."""

    def __init__(self, detail: str):
        super().__init__(detail)
        self.detail = detail


class NotFoundError(AppError):
    """The requested resource does not exist."""


class PermissionDeniedError(AppError):
    """The current user is not allowed to perform this action."""


class AuthenticationError(AppError):
    """The credentials are wrong."""


class AlreadyExistsError(AppError):
    """A unique value (username, email) is already taken."""


class BadRequestError(AppError):
    """The request is understood but cannot be processed as given."""


class FileTooLargeError(BadRequestError):
    """An upload exceeds the configured size limit."""


class InvalidImageError(BadRequestError):
    """The uploaded bytes are not a usable image in one of the allowed formats."""

class S3StorageError(AppError):
    """The S3 file storage could not be reached or refused the request."""
