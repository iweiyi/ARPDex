import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from arpdex.config import load_settings


PROJECT_ROOT = Path(__file__).resolve().parents[2]
EXPORTER = Path("backend/scripts/export_opensource.py")
CHECKER = Path("backend/scripts/check_privacy.py")
CI_WORKFLOW = Path(".github/workflows/ci.yml")
SMOKE_SCRIPT = Path("backend/scripts/smoke_test.py")
PRIVATE_RULES = Path("config/privacy_rules.private.json")
TOPICS_TEMPLATE = Path("config/topics.opensource.yaml")
README_TEMPLATE = Path("docs/README.opensource.md")
WORKFLOW = Path(".github/workflows/daily-papers.yml")
WORKFLOW_TEMPLATE = WORKFLOW.with_name("daily-papers.opensource.yml")
LOGO = Path("frontend/public/arpdex-logo.png")


def write(root, relative, contents):
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(contents, encoding="utf-8")
    return path


@pytest.fixture
def source_repository(tmp_path):
    if not (PROJECT_ROOT / EXPORTER).is_file():
        pytest.skip("The private exporter is available in the source checkout")
    root = tmp_path / "source"
    root.mkdir()
    subprocess.run(["git", "init", "--quiet", str(root)], check=True)
    public_files = [
        EXPORTER, CHECKER, CI_WORKFLOW, SMOKE_SCRIPT, LOGO, TOPICS_TEMPLATE, Path("LICENSE"), Path("DATA_LICENSE.md"),
        *(path.relative_to(PROJECT_ROOT) for path in (PROJECT_ROOT / "docs").glob("*.md")),
    ]
    for relative in [*public_files, WORKFLOW_TEMPLATE]:
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(PROJECT_ROOT / relative, target)
    write(root, PRIVATE_RULES, '{"private fixture rule": "local-only-marker"}\n')
    write(root, ".gitignore", "ignored.txt\n")
    write(root, "config/topics.yaml", "private config " + "D:" + "\\personal\n")
    write(root, "README.md", "private README " + "G:" + "\\personal\n")
    write(root, WORKFLOW, "private workflow")
    write(root, ".env.example", (
        "# APP_TOPICS_FILE=config/topics.opensource.yaml\n"
        + '# SQLITE_PATH="C:' + '\\personal\\papers.db"\n' + "MODEL_API_KEY=\n"
    ))
    for relative in (
        ".env", ".env.local", "data/papers.db", "backend/client_secret-download.json",
        "frontend/node_modules/cache.js", "frontend/dist/bundle.js", "backend/.pytest_cache/state",
        "notes(archived).pdf",
    ):
        write(root, relative, "local-only-marker")
    subprocess.run(["git", "-C", str(root), "add", "-f", "."], check=True, capture_output=True)
    write(root, "ignored.txt", "ignored")
    write(root, "backend/new_public_source.py", "# Include uncommitted public edits.\n")
    return root


def run_script(script, *args):
    return subprocess.run(
        [sys.executable, "-B", str(script), *map(str, args)],
        capture_output=True, text=True, encoding="utf-8",
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )


def run_export(root, output, *args):
    return run_script(root / EXPORTER, "--output", output, *args)


def test_export_is_portable_and_passes_its_own_check(source_repository, tmp_path):
    source = source_repository
    output = tmp_path / "public copy"
    protected = {name: (source / name).read_bytes() for name in (
        ".env", "config/topics.yaml", "data/papers.db", "README.md", WORKFLOW, PRIVATE_RULES,
    )}
    result = run_export(source, output)
    assert result.returncode == 0, result.stderr
    assert (output / "backend/new_public_source.py").exists()
    for relative in (CI_WORKFLOW, SMOKE_SCRIPT):
        assert (output / relative).read_bytes() == (source / relative).read_bytes()
    for relative in (
        EXPORTER, PRIVATE_RULES, TOPICS_TEMPLATE, README_TEMPLATE, WORKFLOW_TEMPLATE,
        ".git", ".env", ".env.local", "data", "backend/client_secret-download.json",
        "frontend/node_modules", "frontend/dist", "backend/.pytest_cache", "ignored.txt", "notes(archived).pdf",
    ):
        assert not (output / relative).exists()
    assert {name: (source / name).read_bytes() for name in protected} == protected
    assert (output / ".env.example").read_text(encoding="utf-8") == (
        "# APP_TOPICS_FILE=config/topics.yaml\n# SQLITE_PATH=./data/papers.db\nMODEL_API_KEY=\n"
    )
    assert (output / LOGO).read_bytes() == (source / LOGO).read_bytes()
    for readme in [output / "README.md", *(output / "docs").glob("README.*.md")]:
        text = readme.read_text(encoding="utf-8")
        links = re.findall(r'(?:href|src)="([^"]+)"', text)
        assert len(links) >= 5
        assert all((readme.parent / link).is_file() for link in links)
    workflow = yaml.safe_load((output / WORKFLOW).read_text(encoding="utf-8"))
    assert workflow["on"]["workflow_dispatch"]["inputs"]["dry_run"]["default"] is True
    preflight = workflow["jobs"]["prerequisites"]
    job = workflow["jobs"]["daily"]
    assert "vars.ENABLE_DAILY_WORKFLOW == 'true'" in preflight["if"]
    assert job["needs"] == "prerequisites"
    assert job["if"] == "needs.prerequisites.outputs.status == 'ready' || needs.prerequisites.outputs.status == 'dry_run'"
    assert workflow["env"]["APP_EDITION"] == "opensource"
    assert workflow["env"]["APP_LANGUAGE"] == "en"
    assert not {"SCREEN_PROVIDER", "SCREEN_MODEL", "DEEP_SUMMARY_PROVIDER", "DEEP_SUMMARY_MODEL"} & workflow["env"].keys()
    check = next(step for step in preflight["steps"] if step.get("id") == "check")
    assert "check-cloud-prereqs --storage gdrive-api" in check["run"]
    assert "3:missing_secrets" in check["run"]
    secret_names = {
        "MODEL_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "DEEPSEEK_API_KEY",
        "GOOGLE_DRIVE_CLIENT_ID", "GOOGLE_DRIVE_CLIENT_SECRET", "GOOGLE_DRIVE_REFRESH_TOKEN",
        "GOOGLE_DRIVE_ROOT_FOLDER_ID",
    }
    assert secret_names <= check["env"].keys()
    assert secret_names <= job["steps"][-1]["env"].keys()
    settings = load_settings(output, environ={"APP_EDITION": "opensource"})
    assert settings.edition == "opensource"
    assert settings.effective_language == "en"
    assert settings.paths.sqlite_path == output / "data/papers.db"
    assert not settings.integrations.drive_enabled
    assert not settings.integrations.obsidian_enabled
    for check in (run_export(source, output, "--check-only"), run_script(output / CHECKER, output)):
        assert check.returncode == 0, check.stderr

    again = run_export(source, output)
    assert again.returncode == 1
    assert "already exists" in again.stderr


def test_export_rejects_leaks_without_creating_output(source_repository, tmp_path):
    credential = "sk-" + "A1b2C3d4E5f6G7h8I9j0K1l2"
    email = "some-person@" + "personal-domain.dev"
    write(
        source_repository, "docs/public.md",
        "D:" + "\\work\n" + "G:" + "/archive\n" + "local-only-marker\n" + email + "\n" + credential + "\n",
    )
    output = tmp_path / "public"
    result = run_export(source_repository, output)
    assert result.returncode == 1
    assert not output.exists()
    assert not list(tmp_path.glob(".arpdex-export-*"))
    assert all(f"docs/public.md:{number}:" in result.stderr for number in range(1, 6))
    assert "possible credential: [redacted line]" in result.stderr
    assert "email address: [redacted line]" in result.stderr
    assert "private fixture rule: [redacted line]" in result.stderr
    assert all(value not in result.stderr for value in (credential, email, "local-only-marker"))


def test_export_requires_local_private_rules(source_repository, tmp_path):
    (source_repository / PRIVATE_RULES).unlink()
    output = tmp_path / "public"
    result = run_export(source_repository, output)
    assert result.returncode == 1
    assert "Missing or invalid local privacy rules" in result.stderr
    assert not output.exists()


def test_public_checker_reports_generic_leaks_without_changing_the_tree(tmp_path):
    output = tmp_path / "public"
    output.mkdir()
    subprocess.run(["git", "init", "--quiet", str(output)], check=True)
    write(output, ".git/private.txt", "D:" + "\\git-metadata")
    write(output, "README.md", "local-only-marker\nContact contact@" + "public-domain.dev\n")
    checker = PROJECT_ROOT / CHECKER
    clean = run_script(checker, output)
    assert clean.returncode == 0, clean.stderr

    credential_line = "MODEL_API_KEY=" + "Abcdef0123456789xyz"
    write(output, ".env", "private dotenv")
    write(output, "data/snapshot.db-wal", "database residue")
    write(output, "blob.bin", "\x00\x01\x02")
    leak = write(output, "info.txt", "file:///" + "D:" + "/work\n" + credential_line)
    logo = output / LOGO
    logo.parent.mkdir(parents=True)
    logo.write_bytes((PROJECT_ROOT / LOGO).read_bytes() + b"extra bytes")
    result = run_script(checker, output)
    assert result.returncode == 1
    assert ".env: excluded path" in result.stderr
    assert "data/snapshot.db-wal: excluded path" in result.stderr
    assert "blob.bin: unexpected binary file" in result.stderr
    assert "info.txt:1: absolute drive path" in result.stderr
    assert "info.txt:2: possible credential" in result.stderr
    assert "bundled logo differs" in result.stderr
    assert credential_line not in result.stderr
    assert leak.read_text(encoding="utf-8").endswith(credential_line)
