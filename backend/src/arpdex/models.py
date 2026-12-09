from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationInfo, field_validator

from .config import LanguageCode, NonBlank
from .dedup import normalize_arxiv_id, normalize_doi, normalize_external_id, normalize_title, title_fingerprint

ReadStatus = Literal["unread", "reading", "read", "archived"]
SummaryStatus = Literal["pending", "screened", "summarized", "failed"]
IngestionStatus = Literal["running", "completed", "failed", "partial"]
LogStatus = Literal["ok", "error"]
LogOrigin = Literal["local", "cloud"]
LogKind = Literal["llm", "academic", "storage"]
LogFilterKind = Literal["all", "llm", "academic", "storage"]
StorageSource = Literal["Google Drive", "PDF Fetch"]
StorageOperation = Literal["token_refresh", "list_files", "create_folder", "get_folder", "upload", "read_json", "download_pdf"]
StorageMethod = Literal["GET", "POST", "PATCH", "PUT"]
StorageErrorType = Literal[
    "HTTPStatusError", "ConnectError", "ConnectTimeout", "ReadError", "ReadTimeout",
    "WriteError", "WriteTimeout", "PoolTimeout", "RequestError", "InvalidURL",
    "DriveAPIError", "PDFDownloadError", "OSError", "OperationError",
]
Count = Annotated[int, Field(ge=0, strict=True)]


class DataModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Paper(DataModel):
    model_config = ConfigDict(validate_assignment=True)

    title: NonBlank
    abstract: str = ""
    authors: list[NonBlank] = Field(default_factory=list)
    published_date: date | None = None
    venue: str | None = None
    arxiv_id: str | None = None
    doi: str | None = None
    semantic_scholar_id: str | None = None
    openalex_id: str | None = None
    score: Annotated[float, Field(ge=0, le=100)] | None = None
    category: NonBlank | None = None
    tags: list[NonBlank] = Field(default_factory=list)
    code_url: str | None = None
    pdf_path: str | None = None
    obsidian_note_path: str | None = None
    read_status: ReadStatus = "unread"
    source: NonBlank
    source_url: str | None = None
    citation_count: Count = 0
    influential_citation_count: Count = 0
    pdf_url: str | None = None
    summary_status: SummaryStatus = "pending"
    hf_upvotes: Count = 0
    summary_error: str | None = None

    @property
    def normalized_title(self) -> str:
        return normalize_title(self.title)

    @property
    def dedup_fingerprint(self) -> str:
        return title_fingerprint(self.normalized_title)

    @field_validator("title")
    @classmethod
    def check_title(cls, value: str) -> str:
        if not normalize_title(value):
            raise ValueError("title needs searchable content")
        return value

    @field_validator("arxiv_id", "doi", "semantic_scholar_id", "openalex_id")
    @classmethod
    def canonical_id(cls, value: str | None, info: ValidationInfo) -> str | None:
        if value is None:
            return None
        match info.field_name:
            case "arxiv_id":
                return normalize_arxiv_id(value)
            case "doi":
                return normalize_doi(value)
            case "semantic_scholar_id":
                return normalize_external_id(value, hosts={"semanticscholar.org", "www.semanticscholar.org"})
            case "openalex_id":
                return normalize_external_id(value, hosts={"openalex.org", "api.openalex.org"})
        raise AssertionError("unexpected identifier field")


class PaperNote(DataModel):
    source_version: NonBlank
    language: LanguageCode | None = None
    one_sentence: str = ""
    research_question: str = ""
    core_method: str = ""
    key_experiments: str = ""
    limitations_and_insights: str = ""
    related_topics: list[NonBlank] = Field(default_factory=list)


class IngestionRun(DataModel):
    task: NonBlank
    source: NonBlank
    status: IngestionStatus
    started_at: datetime
    finished_at: datetime | None = None
    window_start: date | None = None
    window_end: date | None = None
    fetched_count: Count = 0
    inserted_count: Count = 0
    duplicate_count: Count = 0
    pdf_download_count: Count = 0
    error: str | None = None


class LLMUsage(DataModel):
    input_tokens: Count | None = None
    output_tokens: Count | None = None
    estimated_cost_usd: Annotated[float, Field(ge=0, allow_inf_nan=False)] | None = None


class APICallLog(DataModel):
    status: LogStatus
    status_code: Annotated[int, Field(ge=100, le=599)] | None = None
    error_type: NonBlank | None = None
    created_at: AwareDatetime


class LLMCallLog(APICallLog, LLMUsage):
    task: NonBlank
    provider: NonBlank
    model: NonBlank
    duration_ms: Count | None = None


class AcademicCallLog(APICallLog):
    source: NonBlank
    operation: NonBlank
    method: NonBlank
    duration_ms: Count


class StorageCallLog(APICallLog):
    category: Literal["storage"] = "storage"
    source: StorageSource
    operation: StorageOperation
    method: StorageMethod
    duration_ms: Count
    error_type: StorageErrorType | None = None


ExternalCallLog = AcademicCallLog | StorageCallLog
