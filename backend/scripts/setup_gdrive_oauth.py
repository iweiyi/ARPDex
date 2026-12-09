"""Authorize a desktop OAuth client and print the two Drive deployment values."""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import secrets
import sys
import threading
import webbrowser
from getpass import getpass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
from pydantic import SecretStr

from arpdex.config import Credentials
from arpdex.drive_api import TOKEN_URL, DriveAPIError, DriveClient, drive_json

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
DRIVE_SCOPE = "https://www.googleapis.com/auth/drive.file"
ROOT_NAME = "AI-Paper-Intel"
CALLBACK_PATH = "/"


def receive_code(client_id: str, verifier: str) -> tuple[str, str]:
    state = secrets.token_urlsafe(32)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
    finished = threading.Event()
    outcome: dict[str, str] = {}

    class Callback(BaseHTTPRequestHandler):
        def log_message(self, *_):
            # The default log includes the authorization code.
            pass

        def do_GET(self):
            request = urlsplit(self.path)
            params = parse_qs(request.query)
            received = params.get("state", [""])[0]
            if request.path != CALLBACK_PATH or not secrets.compare_digest(received.encode(), state.encode()):
                self._reply(400, "无效的 OAuth 回调。")
                return
            code = params.get("code", [""])[0]
            if params.get("error") or not code:
                outcome["error"] = "Google 未授予访问权限"
                self._reply(400, outcome["error"])
            else:
                outcome["code"] = code
                self._reply(200, "已收到授权。可以关闭页面并回到终端。")
            finished.set()

        def _reply(self, status: int, message: str) -> None:
            body = message.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            try:
                self.wfile.write(body)
            except OSError:
                pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Callback) as server:
        redirect_uri = f"http://127.0.0.1:{server.server_port}{CALLBACK_PATH}"
        query = urlencode({
            "client_id": client_id, "redirect_uri": redirect_uri, "response_type": "code",
            "scope": DRIVE_SCOPE, "access_type": "offline", "prompt": "consent", "include_granted_scopes": "false",
            "state": state, "code_challenge": challenge, "code_challenge_method": "S256",
        })
        url = f"{AUTH_URL}?{query}"
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            print("在浏览器中登录 Google Drive 所用账号并完成授权。")
            print("浏览器未打开时，复制此链接：" + url)
            webbrowser.open(url, new=1)
            if not finished.wait(300):
                raise DriveAPIError("等待浏览器授权超时")
        finally:
            server.shutdown()
            worker.join()
    if "error" in outcome:
        raise DriveAPIError(outcome["error"])
    return outcome["code"], redirect_uri


def desktop_credentials(file: Path | None) -> tuple[str, str]:
    if file is not None:
        try:
            installed = json.loads(file.read_text(encoding="utf-8-sig"))["installed"]
            client_id, secret = installed["client_id"], installed["client_secret"]
        except (TypeError, KeyError, ValueError):
            raise ValueError("请提供桌面应用类型的 OAuth 客户端 JSON") from None
    else:
        client_id = os.environ.get("GOOGLE_DRIVE_CLIENT_ID") or input("Google OAuth client ID: ")
        secret = os.environ.get("GOOGLE_DRIVE_CLIENT_SECRET") or getpass("Google OAuth client secret: ")
    if not isinstance(client_id, str) or not isinstance(secret, str) or not client_id.strip() or not secret.strip():
        raise ValueError("OAuth client ID 和 client secret 均为必填项")
    return client_id.strip(), secret.strip()


def main() -> int:
    parser = argparse.ArgumentParser(description="获取个人 Google Drive 的离线同步授权")
    parser.add_argument("--client-secrets", type=Path, help="Google Cloud 下载的 Desktop app 客户端 JSON")
    parser.add_argument("--root-folder-id", help="已有 Drive 根文件夹的 ID")
    parser.add_argument("--root-folder-name", default=ROOT_NAME, help=f"Drive 根文件夹名称，默认为 {ROOT_NAME}")
    args = parser.parse_args()
    try:
        client_id, client_secret = desktop_credentials(args.client_secrets)
        verifier = secrets.token_urlsafe(64)
        code, redirect_uri = receive_code(client_id, verifier)
        with httpx.Client(timeout=25, follow_redirects=False) as client:
            exchange = client.post(TOKEN_URL, data={
                "grant_type": "authorization_code", "client_id": client_id, "client_secret": client_secret,
                "code": code, "redirect_uri": redirect_uri, "code_verifier": verifier,
            })
            grant = drive_json(exchange, "Google OAuth")
            if "scope" in grant and set(str(grant["scope"]).split()) != {DRIVE_SCOPE}:
                raise DriveAPIError("Google OAuth 返回的权限与 drive.file 不一致。请撤销旧授权后重试")
            token = grant.get("refresh_token")
            if not isinstance(token, str) or not token:
                raise DriveAPIError("Google 未返回 refresh token。请检查离线访问和授权设置后重新授权")

            root_id = args.root_folder_id or os.environ.get("GOOGLE_DRIVE_ROOT_FOLDER_ID")
            drive = DriveClient(client, Credentials(
                google_drive_client_id=client_id, google_drive_client_secret=SecretStr(client_secret),
                google_drive_refresh_token=SecretStr(token), google_drive_root_folder_id=root_id or "root",
            ))
            if root_id:
                drive.validate_root_folder(args.root_folder_name)
            else:
                root_id = drive.resolve_folder(args.root_folder_name)
    except httpx.RequestError as error:
        print(f"Google 请求失败 ({type(error).__name__})", file=sys.stderr)
        return 1
    except (DriveAPIError, ValueError, OSError) as error:
        print(f"授权设置失败。{error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130

    print(f"GOOGLE_DRIVE_REFRESH_TOKEN={token}")
    print(f"GOOGLE_DRIVE_ROOT_FOLDER_ID={root_id}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
