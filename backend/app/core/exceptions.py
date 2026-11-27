import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

logger = logging.getLogger(__name__)


def error_response(status_code, code, message,
                   details=None, headers=None):
    return JSONResponse(
        status_code=status_code,
        headers=headers,
        content={
            "success": False,
            "error": {
                "code": code,
                "message": message,
                "details": details,
            },
        },
    )


class AppError(Exception):
    def __init__(self, code, message, status_code=400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


def register_exception_handlers(app: FastAPI):

    @app.exception_handler(AppError)
    async def app_error_handler(request: Request, exc: AppError):
        return error_response(
            exc.status_code,
            exc.code,
            exc.message,
        )

    @app.exception_handler(HTTPException)
    async def http_error_handler(request: Request, exc: HTTPException):
        codes = {
            400: "BAD_REQUEST",
            401: "UNAUTHORIZED",
            403: "FORBIDDEN",
            404: "NOT_FOUND",
            405: "METHOD_NOT_ALLOWED",
            409: "CONFLICT",
            429: "TOO_MANY_REQUESTS",
            503: "SERVICE_UNAVAILABLE",
        }

        return error_response(
            exc.status_code,
            codes.get(exc.status_code, "HTTP_ERROR"),
            exc.detail if isinstance(exc.detail, str)
            else "Request failed",
            headers=exc.headers,
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(request: Request, exc: RequestValidationError):
        details = [
            {
                "location": list(error["loc"]),
                "type": error["type"],
            }
            for error in exc.errors()
        ]

        return error_response(
            422,
            "VALIDATION_ERROR",
            "Invalid request data",
            details,
        )

    @app.exception_handler(Exception)
    async def internal_error_handler(request: Request, exc: Exception):
        logger.error(
            "Unexpected application error",
            exc_info=(type(exc), exc, exc.__traceback__),
        )

        return error_response(
            500,
            "INTERNAL_SERVER_ERROR",
            "An unexpected error occurred",
        )
