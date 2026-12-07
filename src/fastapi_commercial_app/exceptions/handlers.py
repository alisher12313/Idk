from fastapi import FastAPI, Request, status
from fastapi.exception_handlers import http_exception_handler, request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.templating import Jinja2Templates
from starlette.exceptions import HTTPException as StarletteHTTPException

from .errors import (
    AlreadyExistsError,
    AppError,
    AuthenticationError,
    BadRequestError,
    NotFoundError,
    PermissionDeniedError,
    S3StorageError,
)

# Domain error -> HTTP status. Subclasses inherit their parent's status
# (FileTooLargeError and InvalidImageError are BadRequestErrors -> 400).
STATUS_CODES: dict[type[AppError], int] = {
    NotFoundError: status.HTTP_404_NOT_FOUND,
    PermissionDeniedError: status.HTTP_403_FORBIDDEN,
    AuthenticationError: status.HTTP_401_UNAUTHORIZED,
    AlreadyExistsError: status.HTTP_400_BAD_REQUEST,
    BadRequestError: status.HTTP_400_BAD_REQUEST,
    S3StorageError: status.HTTP_503_SERVICE_UNAVAILABLE
}


def to_http_exception(error: AppError) -> StarletteHTTPException:
    status_code = next(
        (STATUS_CODES[cls] for cls in type(error).__mro__ if cls in STATUS_CODES),
        status.HTTP_500_INTERNAL_SERVER_ERROR,
    )
    headers = {"WWW-Authenticate": "Bearer"} if isinstance(error, AuthenticationError) else None
    return StarletteHTTPException(status_code=status_code, detail=error.detail, headers=headers)


def register_exception_handlers(app: FastAPI, templates: Jinja2Templates) -> None:

    @app.exception_handler(StarletteHTTPException)
    async def general_http_exception_handler(request: Request, exception: StarletteHTTPException):
        message = (
            exception.detail if exception.detail else "An error occurred. Please check your request again"
        )

        if request.url.path.startswith("/api"):
            return await http_exception_handler(request, exception)

        return templates.TemplateResponse(
            request, "error.html", {
                "status_code": exception.status_code,
                "title": exception.status_code,
                "message": message
            },
            status_code=exception.status_code
        )

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(request: Request, exception: RequestValidationError):
        if request.url.path.startswith('/api'):
          return await request_validation_exception_handler(request, exception)

        return templates.TemplateResponse(
            request,
            "error.html",
            {
                "status_code": status.HTTP_422_UNPROCESSABLE_CONTENT,
                "title": status.HTTP_422_UNPROCESSABLE_CONTENT,
                "message": "Invalid request. Please check your input and try again"
            },
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT
        )

    @app.exception_handler(AppError)
    async def app_error_handler(request: Request, error: AppError):
        # Reuse the handler above so API routes get JSON and pages get error.html.
        return await general_http_exception_handler(request, to_http_exception(error))
