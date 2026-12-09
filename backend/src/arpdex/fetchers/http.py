from __future__ import annotations

import re
import sqlite3
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import cast, get_args

import httpx

from ..db import cloud_run_uuid, record_external_call
from ..models import (
    AcademicCallLog, ExternalCallLog, StorageCallLog, StorageErrorType, StorageMethod, StorageOperation, StorageSource,
)

USER_AGENT = "ARPDex/0.1.1 (AI research paper digest and explorer)"
RETRYABLE_STATUS = {408, 429, 500, 502, 503, 504}
CODE_URL = re.compile(r"https://(?:github\.com|gitlab\.com)/[\w.-]+/[\w.-]+", re.IGNORECASE | re.ASCII)


class FetchError(RuntimeError):
    """An upstream failure described without a request URL or credentials."""


_log_path: ContextVar[Path | None] = ContextVar("academic_log_path", default=None)
_deferred_logs: ContextVar[list[tuple[ExternalCallLog, str | None]] | None] = ContextVar("deferred_logs", default=None)
_STORAGE_ERRORS = frozenset(get_args(StorageErrorType))


@contextmanager
def academic_logging(path: Path, *, defer: bool = False):
    """Capture external API attempts, optionally flushing after a caller's SQLite write transaction."""
    token = _log_path.set(path)
    pending = [] if defer else None
    deferred_token = _deferred_logs.set(pending)
    try:
        yield
    finally:
        _deferred_logs.reset(deferred_token)
        _log_path.reset(token)
        for log, run_uuid in pending or ():
            _persist_attempt(path, log, run_uuid)


def _persist_attempt(path: Path, log: ExternalCallLog, run_uuid: str | None) -> None:
    try:
        record_external_call(path, log, run_uuid=run_uuid)
    except (sqlite3.Error, OSError):
        pass


def _capture_attempt(log: ExternalCallLog) -> None:
    path = _log_path.get()
    if path is None:
        return
    run_uuid = cloud_run_uuid.get()
    pending = _deferred_logs.get()
    if pending is not None:
        pending.append((log, run_uuid))
    else:
        _persist_attempt(path, log, run_uuid)


def _record_attempt(
    source: str, operation: str, method: str, started: float, *,
    status_code: int | None = None, error_type: str | None = None,
) -> None:
    _capture_attempt(AcademicCallLog(
        source=source, operation=operation, method=method, status_code=status_code,
        status="error" if error_type else "ok", error_type=error_type,
        duration_ms=int((time.monotonic() - started) * 1000), created_at=datetime.now(UTC),
    ))


@dataclass
class StorageAttempt:
    status_code: int | None = None


@contextmanager
def storage_attempt(source: StorageSource, operation: StorageOperation, method: StorageMethod):
    started = time.monotonic()
    attempt = StorageAttempt()
    error_type: StorageErrorType | None = None
    try:
        yield attempt
    except BaseException as error:
        name = type(error).__name__
        if name in _STORAGE_ERRORS:
            error_type = cast(StorageErrorType, name)
        elif isinstance(error, OSError):
            error_type = "OSError"
        elif isinstance(error, httpx.RequestError):
            error_type = "RequestError"
        else:
            error_type = "OperationError"
        raise
    finally:
        status = attempt.status_code
        if error_type is None and status is not None and not 200 <= status < 300:
            error_type = "HTTPStatusError"
        if status is not None and not 100 <= status <= 599:
            status = None
        _capture_attempt(StorageCallLog(
            source=source, operation=operation, method=method, status_code=status,
            status="error" if error_type else "ok", error_type=error_type,
            duration_ms=int((time.monotonic() - started) * 1000), created_at=datetime.now(UTC),
        ))


def clean_text(value: object) -> str:
    return " ".join(value.split()) if isinstance(value, str) else ""


def code_url(text: str) -> str | None:
    match = CODE_URL.search(text)
    return match[0].rstrip(".") if match else None


def count(value: object) -> int:
    return max(0, value) if type(value) is int else 0


class RateLimit:
    def __init__(self, interval: float) -> None:
        self.interval = interval
        self.next_request = 0.0

    def wait(self) -> None:
        remaining = self.next_request - time.monotonic()
        if remaining > 0:
            time.sleep(remaining)
        self.next_request = time.monotonic() + self.interval


def request(
    client: httpx.Client,
    limiter: RateLimit,
    source: str,
    method: str,
    url: str,
    *,
    operation: str = "request",
    allowed_statuses: set[int] | None = None,
    max_response_bytes: int | None = None,
    **kwargs,
) -> httpx.Response:
    for attempt in range(3):
        limiter.wait()
        started = time.monotonic()
        status_code = None
        try:
            if max_response_bytes is None:
                response = client.request(method, url, **kwargs)
            else:
                with client.stream(method, url, **kwargs) as stream:
                    status_code = stream.status_code
                    body = bytearray()
                    if stream.is_success:
                        for chunk in stream.iter_bytes(chunk_size=64 * 1024):
                            if len(body) + len(chunk) > max_response_bytes:
                                raise FetchError(f"{source}: response exceeds size limit")
                            body.extend(chunk)
                    # iter_bytes has already decoded any HTTP content encoding.
                    headers = [
                        (name, value) for name, value in stream.headers.multi_items()
                        if name not in {"content-encoding", "content-length"}
                    ]
                    response = httpx.Response(status_code, headers=headers, content=bytes(body), request=stream.request)
        except FetchError:
            _record_attempt(source, operation, method, started, status_code=status_code, error_type="FetchError")
            raise
        except httpx.RequestError as error:
            _record_attempt(source, operation, method, started, error_type=type(error).__name__)
            if attempt == 2:
                raise FetchError(f"{source}: {type(error).__name__}") from None
            time.sleep(2 ** attempt)
            continue
        _record_attempt(
            source, operation, method, started, status_code=response.status_code,
            error_type=None if response.is_success else "HTTPStatusError",
        )
        if response.is_success or (allowed_statuses is not None and response.status_code in allowed_statuses):
            return response
        retry_after = retry_after_seconds(response.headers.get("Retry-After"))
        if response.status_code not in RETRYABLE_STATUS or attempt == 2 or retry_after > 30:
            raise FetchError(f"{source}: HTTP {response.status_code}")
        time.sleep(max(2 ** attempt, retry_after))
    raise AssertionError("request retry loop did not return")


def retry_after_seconds(value: str | None) -> float:
    if not value:
        return 0
    if value.isascii() and value.isdecimal() and len(value) <= 10:
        return float(value)
    try:
        until = parsedate_to_datetime(value)
        if until.tzinfo is None:
            until = until.replace(tzinfo=UTC)
        return max(0, (until - datetime.now(UTC)).total_seconds())
    except (TypeError, ValueError, OverflowError):
        return 0
