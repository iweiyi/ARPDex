from __future__ import annotations

import json
import os
from collections.abc import Mapping
from pathlib import Path, PureWindowsPath
from tempfile import NamedTemporaryFile
from typing import Annotated, Literal
from urllib.parse import urlsplit

import yaml
from dotenv import dotenv_values
from pydantic import BaseModel, ConfigDict, Field, SecretStr, StringConstraints, field_validator, model_validator

Task = Literal["screen", "deep_summary", "trend_report"]
NonBlank = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
ProviderName = NonBlank
Edition = Literal["private", "opensource", "showcase"]
LanguageCode = Literal["en", "zh-CN", "zh-TW", "ja"]
SUPPORTED_LANGUAGES: tuple[LanguageCode, ...] = ("en", "zh-CN", "zh-TW", "ja")
BRAND_NAME = "ARPDex"
Protocol = Literal["openai_compatible", "anthropic", "gemini", "deepseek"]
TokenRate = Annotated[float, Field(ge=0, allow_inf_nan=False, strict=True)]
SummaryLimit = Annotated[int, Field(ge=0, strict=True)] | None
DailyBudgetLimit = Annotated[float, Field(gt=0, allow_inf_nan=False, strict=True)] | None
MaxCallsPerRun = Annotated[int, Field(ge=0, strict=True)] | None
UnpricedBudgetPolicy = Literal["allow_untracked", "block_when_budget_enabled"]
PROJECT_ROOT = Path(__file__).resolve().parents[3]
PROTOCOL_BASE_URLS: dict[Protocol, str] = {
    "openai_compatible": "https://api.openai.com/v1",
    "anthropic": "https://api.anthropic.com/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta",
    "deepseek": "https://api.deepseek.com",
}


class ConfigModel(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class Paths(ConfigModel):
    obsidian_dir: Path
    gdrive_dir: Path
    sqlite_path: Path

    @field_validator("obsidian_dir", "gdrive_dir", "sqlite_path", mode="before")
    @classmethod
    def check_path(cls, value: object) -> object:
        if isinstance(value, str):
            if not value.strip():
                raise ValueError("path must not be blank")
            if os.name != "nt" and PureWindowsPath(value).drive:
                raise ValueError("set a path for this host instead of a Windows drive path")
        return value


class Credentials(ConfigModel):
    deepseek_api_key: SecretStr | None = None
    gemini_api_key: SecretStr | None = None
    openalex_email: NonBlank | None = None
    openalex_api_key: SecretStr | None = None
    s2_api_key: SecretStr | None = None
    google_drive_client_id: NonBlank | None = None
    google_drive_client_secret: SecretStr | None = None
    google_drive_refresh_token: SecretStr | None = None
    google_drive_root_folder_id: NonBlank | None = None
    provider_keys: dict[str, SecretStr] = Field(default_factory=dict, exclude=True, repr=False)


DRIVE_CREDENTIAL_FIELDS = (
    "google_drive_client_id", "google_drive_client_secret", "google_drive_refresh_token", "google_drive_root_folder_id",
)


def missing_drive_credentials(credentials: Credentials) -> list[str]:
    missing = []
    for field in DRIVE_CREDENTIAL_FIELDS:
        value = getattr(credentials, field)
        value = value.get_secret_value() if isinstance(value, SecretStr) else value
        if not value or not value.strip():
            missing.append(field.upper())
    return missing


class Integrations(ConfigModel):
    obsidian_enabled: bool = True
    drive_enabled: bool = True


class Pricing(ConfigModel):
    input_per_million: TokenRate
    output_per_million: TokenRate

    def rates(self) -> tuple[float, float, float]:
        return self.input_per_million, self.input_per_million, self.output_per_million


class ProviderSettings(ConfigModel):
    protocol: Protocol
    base_url: NonBlank | None = None
    api_key_env: Annotated[str, StringConstraints(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")] | None = None
    pricing: Pricing | None = None

    @field_validator("base_url")
    @classmethod
    def validate_base_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        parsed = urlsplit(value)
        if (
            parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username is not None
            or "?" in value or "#" in value or "\\" in value or any(char.isspace() for char in value)
        ):
            raise ValueError("base_url must be an HTTP(S) API root without credentials, query or fragment")
        if parsed.port == 0:
            raise ValueError("base_url port must be positive")
        return value.rstrip("/")

    @property
    def endpoint(self) -> str:
        return self.base_url or PROTOCOL_BASE_URLS[self.protocol]


def _builtin_providers() -> dict[str, ProviderSettings]:
    return {
        "deepseek": ProviderSettings(protocol="deepseek", api_key_env="DEEPSEEK_API_KEY"),
        "gemini": ProviderSettings(protocol="gemini", api_key_env="GEMINI_API_KEY"),
        "openai": ProviderSettings(protocol="openai_compatible", api_key_env="OPENAI_API_KEY"),
        "anthropic": ProviderSettings(protocol="anthropic", api_key_env="ANTHROPIC_API_KEY"),
        "ollama": ProviderSettings(protocol="openai_compatible", base_url="http://127.0.0.1:11434/v1"),
    }


class Topic(ConfigModel):
    name: NonBlank
    keywords: Annotated[list[NonBlank], Field(min_length=1)]
    arxiv_categories: list[NonBlank]
    venues: list[NonBlank] = Field(default_factory=list)
    search_terms: list[NonBlank] = Field(default_factory=list)


class BackfillSettings(ConfigModel):
    target: Annotated[int, Field(ge=1, strict=True)] = 300
    years: Annotated[int, Field(ge=1, le=20, strict=True)] = 3
    year_weights: Annotated[list[Annotated[float, Field(gt=0, allow_inf_nan=False, strict=True)]], Field(min_length=1)] = Field(
        default_factory=lambda: [0.45, 0.35, 0.20]
    )
    candidate_multiplier: Annotated[int, Field(ge=1, le=10, strict=True)] = 4


class ScreeningSettings(ConfigModel):
    min_score: Annotated[float, Field(ge=0, le=100, strict=True)]
    deep_summary_min_score: Annotated[float, Field(ge=0, le=100, strict=True)]
    daily_max_summaries: SummaryLimit = 25

    @model_validator(mode="after")
    def check_order(self) -> ScreeningSettings:
        if self.deep_summary_min_score < self.min_score:
            raise ValueError("deep_summary_min_score must be at least min_score")
        return self


class DedupSettings(ConfigModel):
    title_similarity_threshold: Annotated[float, Field(gt=0, le=1, strict=True)]
    fuzzy_title_min_length: Annotated[int, Field(ge=1, strict=True)]


class ModelRoute(ConfigModel):
    provider: ProviderName
    model: NonBlank


class ModelRoutes(ConfigModel):
    screen: ModelRoute
    deep_summary: ModelRoute
    trend_report: ModelRoute

    def for_task(self, task: Task) -> ModelRoute:
        return getattr(self, task)


class BudgetSettings(ConfigModel):
    daily_usd_limit: DailyBudgetLimit = 2.0
    max_calls_per_run: MaxCallsPerRun = None
    unpriced_policy: UnpricedBudgetPolicy = "allow_untracked"


class Settings(ConfigModel):
    paths: Paths
    credentials: Credentials = Field(default_factory=Credentials, exclude=True, repr=False)
    topics: Annotated[dict[NonBlank, Topic], Field(min_length=1)]
    screening: ScreeningSettings
    dedup: DedupSettings
    backfill: BackfillSettings = Field(default_factory=BackfillSettings)
    budget: BudgetSettings = Field(default_factory=BudgetSettings)
    model_routes: ModelRoutes
    providers: dict[ProviderName, ProviderSettings] = Field(default_factory=dict)
    edition: Edition = "private"
    default_language: LanguageCode | None = None
    integrations: Integrations = Field(default_factory=Integrations)
    cors_origins: list[NonBlank]
    embedding_model: NonBlank = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
    embedding_device: Annotated[str, StringConstraints(pattern=r"^(auto|cuda(:[0-9]+)?|mps|cpu)$")] = "auto"
    config_path: Path | None = Field(default=None, exclude=True, repr=False)

    @property
    def effective_language(self) -> LanguageCode:
        return self.default_language or ("zh-CN" if self.edition == "private" else "en")

    @model_validator(mode="after")
    def validate_providers(self) -> Settings:
        self.providers = _builtin_providers() | self.providers
        for task, route in self.model_routes:
            if route.provider not in self.providers:
                raise ValueError(f"model route {task} references an unregistered provider")
        return self

    def provider_key(self, provider: ProviderSettings) -> SecretStr | None:
        name = provider.api_key_env
        if name == "DEEPSEEK_API_KEY":
            return self.credentials.deepseek_api_key
        if name == "GEMINI_API_KEY":
            return self.credentials.gemini_api_key
        return self.credentials.provider_keys.get(name) if name else None

    def available_providers(self) -> list[str]:
        if self.edition == "showcase":
            return []
        return sorted(name for name, provider in self.providers.items() if self.provider_configured(provider))

    def provider_configured(self, provider: ProviderSettings) -> bool:
        key = self.provider_key(provider)
        return provider.api_key_env is None or bool(key and key.get_secret_value().strip())


def _apply_environment(config: dict, env: Mapping[str, str]) -> None:
    overrides = {
        "OBSIDIAN_DIR": ("paths", "obsidian_dir"),
        "GDRIVE_DIR": ("paths", "gdrive_dir"),
        "SQLITE_PATH": ("paths", "sqlite_path"),
        "DEEPSEEK_API_KEY": ("credentials", "deepseek_api_key"),
        "GEMINI_API_KEY": ("credentials", "gemini_api_key"),
        "OPENALEX_EMAIL": ("credentials", "openalex_email"),
        "OPENALEX_API_KEY": ("credentials", "openalex_api_key"),
        "S2_API_KEY": ("credentials", "s2_api_key"),
        **{field.upper(): ("credentials", field) for field in DRIVE_CREDENTIAL_FIELDS},
        "SCREEN_MIN_SCORE": ("screening", "min_score"),
        "DEEP_SUMMARY_MIN_SCORE": ("screening", "deep_summary_min_score"),
        "DAILY_MAX_SUMMARIES": ("screening", "daily_max_summaries"),
        "TITLE_SIMILARITY_THRESHOLD": ("dedup", "title_similarity_threshold"),
        "FUZZY_TITLE_MIN_LENGTH": ("dedup", "fuzzy_title_min_length"),
        "BACKFILL_TARGET": ("backfill", "target"),
        "BACKFILL_YEARS": ("backfill", "years"),
        "BACKFILL_YEAR_WEIGHTS": ("backfill", "year_weights"),
        "BACKFILL_CANDIDATE_MULTIPLIER": ("backfill", "candidate_multiplier"),
        "DAILY_BUDGET_USD": ("budget", "daily_usd_limit"),
        "MAX_CALLS_PER_RUN": ("budget", "max_calls_per_run"),
        "UNPRICED_BUDGET_POLICY": ("budget", "unpriced_policy"),
        "APP_EDITION": ("edition",),
        "APP_LANGUAGE": ("default_language",),
        "OBSIDIAN_ENABLED": ("integrations", "obsidian_enabled"),
        "DRIVE_ENABLED": ("integrations", "drive_enabled"),
        "EMBEDDING_DEVICE": ("embedding_device",),
        "EMBEDDING_MODEL": ("embedding_model",),
        "TOPICS_JSON": ("topics",),
        "CORS_ORIGINS_JSON": ("cors_origins",),
    }
    for task in ModelRoutes.model_fields:
        for field in ModelRoute.model_fields:
            overrides[f"{task.upper()}_{field.upper()}"] = ("model_routes", task, field)

    for key, path in overrides.items():
        if key not in env:
            continue
        value = env[key]
        if path[0] in {"screening", "dedup", "backfill", "budget", "topics", "cors_origins"} and key != "UNPRICED_BUDGET_POLICY":
            try:
                value = json.loads(value)
            except ValueError:
                raise ValueError(f"{key} must contain a valid JSON value") from None
        if path[0] == "credentials":
            value = value.strip() or None

        target = config
        for section in path[:-1]:
            target = target.setdefault(section, {})
            if not isinstance(target, dict):
                raise ValueError(f"configuration section {section!r} must be a mapping")
        target[path[-1]] = value


def load_settings(
    project_root: Path | None = None, *, environ: Mapping[str, str] | None = None
) -> Settings:
    root = (project_root if project_root is not None else PROJECT_ROOT).resolve()
    env = {
        key: value
        for key, value in dotenv_values(root / ".env", interpolate=False).items()
        if value is not None
    }
    env.update(os.environ if environ is None else environ)
    config_file = root / env.get("APP_TOPICS_FILE", "config/topics.yaml")
    with config_file.open(encoding="utf-8-sig") as source:
        config = yaml.safe_load(source)
    if not isinstance(config, dict):
        raise ValueError("topics config must be a YAML mapping")
    _apply_environment(config, env)
    settings = Settings.model_validate(config)
    key_names = {provider.api_key_env for provider in settings.providers.values()}
    for name in key_names - {None, "DEEPSEEK_API_KEY", "GEMINI_API_KEY"}:
        if secret := env.get(name, "").strip():
            settings.credentials.provider_keys[name] = SecretStr(secret)

    paths = Paths(**{
        name: (root / path.expanduser()).resolve()
        for name, path in settings.paths
    })
    sync_roots = [paths.gdrive_dir] if settings.integrations.drive_enabled else []
    if settings.integrations.drive_enabled and settings.edition == "private" and os.name == "nt":
        sync_roots.append(Path("G:" + os.sep).resolve())  # Default Windows Drive mount.
    if any(paths.sqlite_path.is_relative_to(directory) for directory in sync_roots):
        raise ValueError("SQLite must use local storage outside Google Drive")
    return settings.model_copy(update={"paths": paths, "config_path": config_file.resolve()})


UPDATABLE_TOPICS_SECTIONS = frozenset({"screening", "model_routes", "topics", "dedup", "backfill", "budget", "default_language"})


def _serialize_config_section(value: object) -> object:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if isinstance(value, Mapping):
        return {str(key): _serialize_config_section(item) for key, item in value.items()}
    return value


def save_topics_config(config_path: Path, current: Settings, updates: Mapping[str, object]) -> Settings:
    unknown = set(updates) - UPDATABLE_TOPICS_SECTIONS
    if unknown:
        raise ValueError(f"unsupported config update sections: {', '.join(sorted(unknown))}")

    with config_path.open(encoding="utf-8-sig") as source:
        existing = yaml.safe_load(source)
    if not isinstance(existing, dict):
        raise ValueError("topics config must be a YAML mapping")

    merged = dict(existing)
    effective = current.model_dump()
    for key, value in updates.items():
        patch = _serialize_config_section(value)
        if key in {"screening", "budget"}:
            merged[key] = merged.get(key, {}) | patch
            effective[key] = effective[key] | patch
        else:
            merged[key] = effective[key] = patch

    Settings.model_validate(merged)
    validated = Settings.model_validate(effective)
    section_updates = {key: getattr(validated, key) for key in updates}

    dumped = yaml.safe_dump(merged, allow_unicode=True, sort_keys=False, width=120)
    config_path.parent.mkdir(parents=True, exist_ok=True)
    temp_path: Path | None = None
    try:
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=config_path.parent, prefix=".topics-", suffix=".tmp", delete=False
        ) as output:
            temp_path = Path(output.name)
            output.write(dumped)
        temp_path.replace(config_path)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)

    return current.model_copy(update=section_updates)
