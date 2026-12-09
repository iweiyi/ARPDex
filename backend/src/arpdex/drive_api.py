from __future__ import annotations

import json
import re
import time
from collections.abc import Iterator
from pathlib import Path, PurePosixPath
from threading import RLock
from uuid import uuid4

import httpx

from .config import Credentials, missing_drive_credentials
from .errors import CodedError
from .fetchers.http import storage_attempt
from .models import StorageMethod, StorageOperation

DRIVE_API = "https://www.googleapis.com/drive/v3"
UPLOAD_API = "https://www.googleapis.com/upload/drive/v3"
TOKEN_URL = "https://oauth2.googleapis.com/token"
FOLDER_MIME_TYPE = "application/vnd.google-apps.folder"
DRIVE_ID = re.compile(r"[a-zA-Z0-9_-]+")


class DriveAPIError(CodedError):
    """A Drive operation failed with a credential-free message."""

    default_code = "DRIVE_REQUEST_FAILED"


class DriveClient:
    def __init__(self, client: httpx.Client, credentials: Credentials) -> None:
        self.client = client
        self.client_id = credentials.google_drive_client_id
        self.client_secret = credentials.google_drive_client_secret
        self.refresh_token = credentials.google_drive_refresh_token
        self.root_folder_id = credentials.google_drive_root_folder_id
        missing = missing_drive_credentials(credentials)
        if missing:
            raise DriveAPIError(
                "Required Google Drive credentials are missing: " + ", ".join(missing),
                error_code="DRIVE_CONFIG_MISSING", missing_env_vars=missing,
            )
        if not DRIVE_ID.fullmatch(self.root_folder_id):
            raise DriveAPIError("Invalid GOOGLE_DRIVE_ROOT_FOLDER_ID format.", error_code="DRIVE_ROOT_ID_INVALID")
        self._token: str | None = None
        self._expires_at = 0.0
        self._folders: dict[tuple[str, str], str] = {}
        self._lock = RLock()

    def resolve_folder(self, *parts: str) -> str:
        with self._lock:
            parent = self.root_folder_id
            for part in parts:
                key = (parent, part)
                identifier = self._folders.get(key)
                if identifier is None:
                    identifier = self._find(parent, part, folder=True)
                    if identifier is None:
                        data = self._request(
                            "POST", f"{DRIVE_API}/files", operation="create_folder", params={"fields": "id"},
                            json={"name": part, "parents": [parent], "mimeType": FOLDER_MIME_TYPE},
                        )
                        identifier = _response_id(data)
                    self._folders[key] = identifier
                parent = identifier
            return parent

    def validate_root_folder(self, expected_name: str) -> None:
        with self._lock:
            data = self._request(
                "GET", f"{DRIVE_API}/files/{self.root_folder_id}", operation="get_folder",
                params={"fields": "name,mimeType,trashed"},
            )
        if data.get("name") != expected_name or data.get("mimeType") != FOLDER_MIME_TYPE or data.get("trashed"):
            raise DriveAPIError("The configured Google Drive folder is unavailable.", error_code="DRIVE_DIR_UNAVAILABLE")

    def read_json(self, path: PurePosixPath) -> dict | None:
        with self._lock:
            parent = self._existing_folder(path.parts[:-1])
            if parent is None:
                return None
            identifier = self._find(parent, path.name, folder=False)
            return self._read_json_file(identifier) if identifier is not None else None

    def read_json_with_prefix(self, folder: PurePosixPath, prefix: str) -> Iterator[dict]:
        with self._lock:
            parent = self._existing_folder(folder.parts)
            if parent is None:
                return
            quoted = _quote(prefix)
            params = {
                "q": f"'{parent}' in parents and name contains '{quoted}' and trashed = false "
                     f"and mimeType != '{FOLDER_MIME_TYPE}'",
                "fields": "nextPageToken,files(id,name)", "pageSize": "100",
            }
            for entries in self._file_pages(params):
                for entry in entries:
                    if not isinstance(entry, dict) or not isinstance(entry.get("name"), str):
                        raise DriveAPIError("Google Drive returned an invalid file list.", error_code="DRIVE_INVALID_RESPONSE")
                    if entry["name"].startswith(prefix) and entry["name"].endswith(".json"):
                        payload = self._read_json_file(_response_id(entry))
                        if payload is not None:
                            yield payload

    def _read_json_file(self, identifier: str) -> dict | None:
        response = self._send("GET", f"{DRIVE_API}/files/{identifier}", operation="read_json", params={"alt": "media"})
        return None if response.status_code == 404 else drive_json(response, "Google Drive")

    def _existing_folder(self, parts: tuple[str, ...]) -> str | None:
        parent = self.root_folder_id
        for part in parts:
            key = (parent, part)
            identifier = self._folders.get(key) or self._find(parent, part, folder=True)
            if identifier is None:
                return None
            self._folders[key] = identifier
            parent = identifier
        return parent

    def upload(self, path: PurePosixPath, content: Path | bytes, content_type: str) -> str:
        with self._lock:
            parent = self.resolve_folder(*path.parts[:-1])
            identifier = self._find(parent, path.name, folder=False)
            metadata = {"name": path.name, "mimeType": content_type.split(";", 1)[0]}
            url = f"{UPLOAD_API}/files"
            if identifier is None:
                metadata["parents"] = [parent]
            else:
                url = f"{url}/{identifier}"
            method = "POST" if identifier is None else "PATCH"
            media = _MediaBody(content)
            body = _MultipartUpload(metadata, media, content_type)
            response = self._send(
                method, url, operation="upload",
                params={"uploadType": "multipart", "fields": "id"}, headers=body.headers, content=body,
            )
            if response.status_code == 413:
                response = self._upload_resumable(method, url, metadata, media, content_type)
            _response_id(drive_json(response, "Google Drive"))
        return path.as_posix()

    def _upload_resumable(
        self, method: StorageMethod, url: str, metadata: dict, media: _MediaBody, content_type: str,
    ) -> httpx.Response:
        session = self._send(
            method, url, operation="upload", params={"uploadType": "resumable", "fields": "id"}, json=metadata,
            headers={"X-Upload-Content-Type": content_type, "X-Upload-Content-Length": str(media.length)},
        )
        if not session.is_success:
            raise DriveAPIError(
                f"Google Drive upload session returned HTTP {session.status_code}.",
                error_code="DRIVE_UPLOAD_FAILED", status_code=session.status_code,
            )
        try:
            upload = httpx.URL(session.headers.get("Location", ""))
        except httpx.InvalidURL:
            raise DriveAPIError("Google Drive returned an invalid upload session URL.", error_code="DRIVE_INVALID_RESPONSE") from None
        if (
            upload.scheme != "https" or upload.host not in {"www.googleapis.com", "content.googleapis.com"}
            or upload.port not in (None, 443) or upload.userinfo or not upload.path.startswith("/upload/drive/v3/files")
        ):
            raise DriveAPIError("Google Drive returned an invalid upload session URL.", error_code="DRIVE_INVALID_RESPONSE")
        return self._send(
            "PUT", str(upload), operation="upload", content=media,
            headers={"Content-Type": content_type, "Content-Length": str(media.length)},
        )

    def _find(self, parent: str, name: str, *, folder: bool) -> str | None:
        quoted = _quote(name)
        operator = "=" if folder else "!="
        params = {
            "q": f"'{parent}' in parents and name = '{quoted}' and trashed = false and mimeType {operator} '{FOLDER_MIME_TYPE}'",
            "fields": "nextPageToken,files(id)", "pageSize": "1", "orderBy": "createdTime",
        }
        for entries in self._file_pages(params):
            if entries:
                return _response_id(entries[0])
        return None

    def _file_pages(self, params: dict[str, str]) -> Iterator[list]:
        seen: set[str] = set()
        while True:
            page = self._request("GET", f"{DRIVE_API}/files", operation="list_files", params=params)
            files = page.get("files", [])
            if not isinstance(files, list):
                raise DriveAPIError("Google Drive returned an invalid file list.", error_code="DRIVE_INVALID_RESPONSE")
            yield files
            token = page.get("nextPageToken")
            if not token:
                return
            if not isinstance(token, str) or token in seen:
                raise DriveAPIError("Google Drive returned an invalid pagination marker.", error_code="DRIVE_INVALID_RESPONSE")
            seen.add(token)
            params["pageToken"] = token

    def _request(self, method: StorageMethod, url: str, *, operation: StorageOperation, **kwargs) -> dict:
        return drive_json(self._send(method, url, operation=operation, **kwargs), "Google Drive")

    def _send(
        self, method: StorageMethod, url: str, *, operation: StorageOperation, headers: dict | None = None, **kwargs,
    ) -> httpx.Response:
        if self._token is None or time.monotonic() >= self._expires_at:
            self._refresh()
        for attempt in range(2):
            try:
                with storage_attempt("Google Drive", operation, method) as audit:
                    response = self.client.request(
                        method, url, headers=(headers or {}) | {"Authorization": f"Bearer {self._token}"},
                        follow_redirects=False, **kwargs,
                    )
                    audit.status_code = response.status_code
            except httpx.RequestError as error:
                raise DriveAPIError("Google Drive request failed.", reason=type(error).__name__) from None
            if response.status_code != 401 or attempt == 1:
                return response
            self._refresh()
        raise AssertionError("unreachable Drive retry")

    def _refresh(self) -> None:
        try:
            with storage_attempt("Google Drive", "token_refresh", "POST") as audit:
                response = self.client.post(TOKEN_URL, data={
                    "grant_type": "refresh_token", "client_id": self.client_id,
                    "client_secret": self.client_secret.get_secret_value(),
                    "refresh_token": self.refresh_token.get_secret_value(),
                }, follow_redirects=False)
                audit.status_code = response.status_code
                data = drive_json(response, "Google OAuth")
                token = data.get("access_token")
                lifetime = data.get("expires_in")
                if not isinstance(token, str) or not token or type(lifetime) is not int or lifetime <= 0:
                    raise DriveAPIError("Google OAuth returned an invalid token response.", error_code="DRIVE_TOKEN_REFRESH_FAILED")
        except httpx.RequestError as error:
            raise DriveAPIError(
                "Google OAuth request failed.", error_code="DRIVE_TOKEN_REFRESH_FAILED", reason=type(error).__name__,
            ) from None
        self._token = token
        self._expires_at = time.monotonic() + lifetime - min(60, lifetime / 2)


class _MediaBody:
    def __init__(self, content: Path | bytes) -> None:
        self.content = content
        self.length = content.stat().st_size if isinstance(content, Path) else len(content)

    def __iter__(self) -> Iterator[bytes]:
        if isinstance(self.content, Path):
            with self.content.open("rb") as source:
                while chunk := source.read(128 * 1024):
                    yield chunk
        else:
            yield self.content


class _MultipartUpload:
    def __init__(self, metadata: dict, content: _MediaBody, content_type: str) -> None:
        boundary = uuid4().hex
        self.prefix = (
            f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n"
            f"{json.dumps(metadata, ensure_ascii=False)}\r\n--{boundary}\r\nContent-Type: {content_type}\r\n\r\n"
        ).encode("utf-8")
        self.suffix = f"\r\n--{boundary}--\r\n".encode("ascii")
        self.content = content
        self.headers = {
            "Content-Type": f"multipart/related; boundary={boundary}",
            "Content-Length": str(len(self.prefix) + content.length + len(self.suffix)),
        }

    def __iter__(self) -> Iterator[bytes]:
        yield self.prefix
        yield from self.content
        yield self.suffix


def drive_json(response: httpx.Response, service: str) -> dict:
    if not response.is_success:
        raise DriveAPIError(f"{service} HTTP {response.status_code}", error_code="DRIVE_HTTP_ERROR", status_code=response.status_code)
    try:
        data = response.json()
    except ValueError:
        raise DriveAPIError(f"{service} returned invalid JSON.", error_code="DRIVE_INVALID_RESPONSE") from None
    if not isinstance(data, dict):
        raise DriveAPIError(f"{service} did not return a JSON object.", error_code="DRIVE_INVALID_RESPONSE")
    return data


def _response_id(data: object) -> str:
    identifier = data.get("id") if isinstance(data, dict) else None
    if not isinstance(identifier, str) or not DRIVE_ID.fullmatch(identifier):
        raise DriveAPIError("Google Drive returned no valid file ID.", error_code="DRIVE_INVALID_RESPONSE")
    return identifier


def _quote(value: str) -> str:
    return value.replace("\\", "\\\\").replace("'", "\\'")
