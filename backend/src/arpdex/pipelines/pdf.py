from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx

from ..fetchers.http import USER_AGENT, storage_attempt
from ..models import Paper
from ..storage import StorageAdapter

PDF_MAGIC = b"%PDF-"


class PDFDownloadError(ValueError):
    """A failed download or PDF validation."""


def has_local_pdf(path: str | None) -> bool:
    if not path:
        return False
    try:
        with Path(path).open("rb") as file:
            return file.read(len(PDF_MAGIC)) == PDF_MAGIC
    except (OSError, ValueError):
        return False


def download_pdf(
    client: httpx.Client, storage: StorageAdapter, paper: Paper, *, staging_dir: Path | None = None,
) -> Path | str:
    directory = nullcontext(staging_dir) if staging_dir is not None else TemporaryDirectory(prefix="arpdex-pdf-")
    with directory as temporary:
        path = Path(temporary) / "paper.pdf"
        with storage_attempt("PDF Fetch", "download_pdf", "GET") as audit:
            if not paper.pdf_url:
                raise PDFDownloadError("no PDF URL")
            url = httpx.URL(paper.pdf_url)
            for _ in range(6):
                audit.status_code = None
                if url.scheme not in {"https", "http"} or not url.host or url.userinfo:
                    raise PDFDownloadError("invalid PDF URL")
                with client.stream("GET", url, headers={"User-Agent": USER_AGENT}, follow_redirects=False) as response:
                    audit.status_code = response.status_code
                    if response.has_redirect_location:
                        url = response.url.join(response.headers["location"])
                        continue
                    if response.status_code != 200:
                        raise PDFDownloadError(f"PDF HTTP {response.status_code}")
                    chunks = response.iter_bytes(chunk_size=64 * 1024)
                    first = next(chunks, b"")
                    if not first.startswith(PDF_MAGIC):
                        raise PDFDownloadError("invalid PDF signature")
                    with path.open("wb") as output:
                        output.write(first)
                        for chunk in chunks:
                            output.write(chunk)
                    break
            else:
                raise PDFDownloadError("too many PDF redirects")
        return storage.archive_pdf(path, paper)
