import shutil
import tempfile
from contextlib import closing
from pathlib import Path

import pytest
import httpx

from arpdex.config import load_settings
from arpdex.db import connect, initialize_database


@pytest.fixture(autouse=True)
def isolated_working_directory(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))


@pytest.fixture(autouse=True)
def prohibit_real_http(monkeypatch):
    def unexpected_request(*args, **kwargs):
        raise AssertionError("Use httpx.MockTransport or ASGITransport in tests")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", unexpected_request)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", unexpected_request)


@pytest.fixture
def project_root(tmp_path):
    config = tmp_path / "config"
    config.mkdir()
    source = Path(__file__).with_name("fixtures") / "topics.yaml"
    shutil.copyfile(source, config / "topics.yaml")
    (tmp_path / ".env").write_text(
        "OBSIDIAN_DIR=obsidian\nGDRIVE_DIR=drive\nSQLITE_PATH=data/papers.db\n", encoding="utf-8"
    )
    return tmp_path


@pytest.fixture
def settings(project_root):
    return load_settings(project_root, environ={})


@pytest.fixture
def db(settings):
    path = settings.paths.sqlite_path
    initialize_database(path)
    with closing(connect(path)) as connection, connection:
        yield connection
