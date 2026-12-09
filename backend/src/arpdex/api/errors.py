from http import HTTPStatus
from typing import Any

from fastapi import HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from fastapi.utils import is_body_allowed_for_status_code
from starlette.exceptions import HTTPException as StarletteHTTPException

from ..errors import ErrorInfo


class APIError(HTTPException):
    def __init__(self, status_code: int, detail: str, error_code: str, /, **error_params: Any) -> None:
        super().__init__(status_code, detail)
        self.info = ErrorInfo(detail, error_code, error_params)

    @classmethod
    def from_info(cls, status_code: int, info: ErrorInfo) -> "APIError":
        return cls(status_code, info.detail, info.error_code, **info.error_params)


async def http_error_response(_: Request, error: StarletteHTTPException) -> Response:
    if not is_body_allowed_for_status_code(error.status_code):
        return Response(status_code=error.status_code, headers=error.headers)
    if isinstance(error, APIError):
        body = error.info.payload()
    elif isinstance(error.detail, str):
        body = {"detail": error.detail}
    else:
        try:
            detail = HTTPStatus(error.status_code).phrase
        except ValueError:
            detail = "Request failed"
        body = {"detail": detail}
    return JSONResponse(body, status_code=error.status_code, headers=error.headers)


async def validation_error_response(_: Request, error: RequestValidationError) -> JSONResponse:
    fields = [".".join(map(str, item["loc"])) for item in error.errors()]
    info = ErrorInfo("Request validation failed", "REQUEST_VALIDATION_FAILED", {"fields": fields})
    return JSONResponse(info.payload(), status_code=422)
