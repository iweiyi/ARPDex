from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class ErrorInfo:
    detail: str
    error_code: str
    error_params: dict[str, Any] = field(default_factory=dict)

    def payload(self) -> dict[str, Any]:
        return {"detail": self.detail, "error_code": self.error_code, "error_params": self.error_params}


class CodedError(RuntimeError):
    """An application error whose message and parameters are safe for API clients."""

    default_code = "OPERATION_FAILED"

    def __init__(self, detail: str, *, error_code: str | None = None, **error_params: Any) -> None:
        super().__init__(detail)
        self.info = ErrorInfo(detail, error_code or self.default_code, error_params)


SHOWCASE_READ_ONLY = ErrorInfo("showcase mode is read-only", "SHOWCASE_READ_ONLY")
