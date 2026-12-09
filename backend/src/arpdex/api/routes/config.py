from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import ValidationError

from ...config import save_topics_config
from ..deps import AppState, check_path_status, get_app_state
from ..errors import APIError
from ..schemas import ConfigUpdateRequest, TopicsResponse

router = APIRouter(prefix="/api/config", tags=["config"])


def _has_secret(secret) -> bool:
    return bool(secret is not None and secret.get_secret_value().strip())


def _masked_config_payload(state: AppState) -> dict[str, Any]:
    settings = state.settings
    creds = settings.credentials
    topics_file = state.topics_file or settings.config_path
    return {
        "paths": {
            "obsidian_dir": check_path_status(settings.paths.obsidian_dir),
            "gdrive_dir": check_path_status(settings.paths.gdrive_dir),
            "sqlite_path": check_path_status(settings.paths.sqlite_path, is_file=True),
            "topics_file": check_path_status(topics_file, is_file=True) if topics_file else None,
        },
        "credentials_status": {
            "deepseek_api_key": _has_secret(creds.deepseek_api_key),
            "gemini_api_key": _has_secret(creds.gemini_api_key),
            "openalex_email": bool(creds.openalex_email),
            "openalex_api_key": _has_secret(creds.openalex_api_key),
            "s2_api_key": _has_secret(creds.s2_api_key),
        },
        "provider_credentials_status": [
            {
                "name": name, "protocol": provider.protocol, "api_key_env": provider.api_key_env,
                "configured": settings.provider_configured(provider),
            }
            for name, provider in sorted(settings.providers.items())
        ],
        "screening": settings.screening.model_dump(mode="json"),
        "budget": settings.budget.model_dump(mode="json"),
        "integrations": settings.integrations.model_dump(mode="json"),
        "edition": settings.edition,
        "default_language": settings.default_language,
        "available_providers": settings.available_providers(),
        "dedup": settings.dedup.model_dump(mode="json"),
        "backfill": settings.backfill.model_dump(mode="json"),
        "model_routes": settings.model_routes.model_dump(mode="json"),
        "topics": {key: topic.model_dump(mode="json") for key, topic in settings.topics.items()},
        "embedding_model": settings.embedding_model,
        "embedding_device": settings.embedding_device,
    }


@router.get("")
def get_config(state: AppState = Depends(get_app_state)) -> dict[str, Any]:
    return _masked_config_payload(state)


@router.get("/topics")
def get_topics(state: AppState = Depends(get_app_state)) -> TopicsResponse:
    return TopicsResponse(topics=state.settings.topics)


@router.patch("/topics")
def update_topics_config(
    payload: ConfigUpdateRequest,
    state: AppState = Depends(get_app_state),
) -> dict[str, Any]:
    topics_file = state.topics_file or state.settings.config_path
    if topics_file is None or not topics_file.is_file():
        raise APIError(500, "topics config file path is unavailable", "TOPICS_CONFIG_UNAVAILABLE")

    with state.config_lock:
        try:
            updated = save_topics_config(topics_file, state.settings, payload.to_updates())
        except ValidationError as error:
            fields = [".".join(map(str, item["loc"])) for item in error.errors(include_input=False)]
            raise APIError(422, "Topics configuration failed validation.", "TOPICS_CONFIG_INVALID", fields=fields) from error
        except ValueError as error:
            raise APIError(422, "Topics configuration failed validation.", "TOPICS_CONFIG_INVALID") from error
        except OSError as error:
            raise APIError(500, "The topics configuration could not be saved.", "TOPICS_CONFIG_SAVE_FAILED") from error
        state.settings = updated
        return _masked_config_payload(state)
