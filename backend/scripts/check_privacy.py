"""Check a public source tree for credentials, local paths and unexpected artifacts."""

from __future__ import annotations

import argparse
import hashlib
import re
import sys
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path


RESIDUE_EXTENSIONS = (
    ".db", ".db-wal", ".db-shm", ".db-journal", ".sqlite", ".sqlite-wal", ".sqlite-shm", ".sqlite-journal",
    ".sqlite3", ".sqlite3-wal", ".sqlite3-shm", ".sqlite3-journal", ".pem", ".p12", ".pfx",
)
LOGO = Path("frontend/public/arpdex-logo.png")
# Allow the reviewed binary asset by digest. A changed logo needs its own review.
LOGO_SHA256 = "750fa668103d9c5194f91e51380f7f323ff202abd8d81a90851c693a882ee750"
ABSOLUTE_DRIVE_PATH = re.compile(r"""(?:(?<![\w/])|(?<=file:///))[a-z]:[\\/]+[^\s<>()|\"']*""", re.I)
BINARY_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
KNOWN_CREDENTIAL = re.compile(
    r"(?<![\w-])(?:sk-[\w-]{20,}|AIza[\w-]{30,}|gh[pousr]_[\w]{20,}|github_pat_[\w]{20,}|"
    r"hf_[\w]{25,}|(?:GOCSPX-|ya29\.|1//)[\w.-]{18,}|xox[baprs]-[\w-]{15,}|"
    r"AKIA[A-Z0-9]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----)"
)
SECRET_NAME = r"[\w-]*(?:api[_ -]?key|token|client[_ -]?secret|password)"
SECRET_VALUE = r"[\w./+~-]{12,}"
CREDENTIAL_VALUES = (
    re.compile(rf"""(?<![\w]){SECRET_NAME}["']?[ \t]*[:=][ \t]*(?P<quote>["'])(?P<value>{SECRET_VALUE})(?P=quote)""", re.I),
    re.compile(rf"""(?:^[ \t]*(?:#[ \t]*)?(?:export[ \t]+)?|[?&]){SECRET_NAME}[ \t]*[:=][ \t]*(?P<value>{SECRET_VALUE})(?![\w./+~(-])""", re.I),
    re.compile(r"\bBearer[ \t]+(?P<value>[\w./+~-]{16,})", re.I),
)
ENV_REFERENCE = re.compile(r"[A-Z][A-Z0-9_]*_(?:API_KEY|TOKEN|CLIENT_SECRET|PASSWORD)")
PLACEHOLDER_PREFIXES = ("dummy", "example", "fixture", "mock", "placeholder", "test-only", "your_")


class PrivacyError(ValueError):
    pass


def sensitive_residue(path: Path) -> bool:
    parts = [part.lower() for part in path.parts]
    return (
        any(part.endswith(RESIDUE_EXTENSIONS) for part in parts)
        or (any(part.startswith(".env") for part in parts) and path != Path(".env.example"))
        or any(part.startswith("client_secret") and part.endswith(".json") for part in parts)
        or any(part in {"credentials.json", "token.json"} for part in parts)
    )


def read_text(path: Path) -> str:
    contents = path.read_bytes()
    encoding = "utf-16" if contents.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
    text = contents.decode(encoding)
    if BINARY_CONTROL.search(text):
        raise UnicodeError("unexpected binary file")
    return text


def problems(line: str) -> Iterator[str]:
    if ABSOLUTE_DRIVE_PATH.search(line):
        yield "absolute drive path"
    if KNOWN_CREDENTIAL.search(line) or any(
        not match["value"].lower().startswith(PLACEHOLDER_PREFIXES)
        and not ENV_REFERENCE.fullmatch(match["value"])
        for pattern in CREDENTIAL_VALUES
        for match in pattern.finditer(line)
    ):
        yield "possible credential"


def raise_walk_error(error: OSError) -> None:
    raise error


def privacy_findings(
    root: Path,
    *,
    excluded: Callable[[Path], bool] = sensitive_residue,
    find_problems: Callable[[str], Iterable[str]] = problems,
) -> Iterator[str]:
    for parent, folders, files in root.walk(on_error=raise_walk_error):
        for name in sorted(folders + files):
            path = parent / name
            relative = path.relative_to(root)
            linked = path.is_symlink() or path.is_junction()
            if relative == Path(".git") and not linked:
                if name in folders:
                    folders.remove(name)
                continue
            name_findings = list(find_problems(relative.as_posix()))
            display = "[redacted path]" if name_findings else relative.as_posix()
            if name_findings:
                yield f"{display}: {', '.join(name_findings)} in path"
            if excluded(relative) or linked or (name not in folders and not path.is_file()):
                if name in folders:
                    folders.remove(name)
                yield f"{display}: excluded path or unsupported filesystem entry"
                continue
            if name in folders:
                continue
            if relative == LOGO:
                if hashlib.sha256(path.read_bytes()).hexdigest() != LOGO_SHA256:
                    yield f"{display}: bundled logo differs from the reviewed binary"
                continue
            try:
                contents = read_text(path)
            except UnicodeError:
                yield f"{display}: unexpected binary file or unsupported text encoding"
                continue
            for number, line in enumerate(contents.splitlines(), 1):
                reasons = ", ".join(find_problems(line))
                if reasons:
                    yield f"{display}:{number}: {reasons}: [redacted line]"


def check_privacy(
    root: Path,
    *,
    excluded: Callable[[Path], bool] = sensitive_residue,
    find_problems: Callable[[str], Iterable[str]] = problems,
) -> None:
    if not root.is_dir() or root.is_symlink() or root.is_junction():
        raise PrivacyError("Check target must be an existing directory.")
    findings = list(privacy_findings(root, excluded=excluded, find_problems=find_problems))
    if findings:
        raise PrivacyError("Privacy check failed\n" + "\n".join(findings))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="Path of the public source tree")
    args = parser.parse_args(argv)
    try:
        check_privacy(args.root)
    except (PrivacyError, OSError) as error:
        print(error, file=sys.stderr)
        return 1
    print("Privacy check passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
