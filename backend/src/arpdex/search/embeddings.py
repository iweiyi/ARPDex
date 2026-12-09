from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Sequence
from pathlib import Path

from ..config import Settings
from ..errors import CodedError


class EmbeddingUnavailable(CodedError):
    """The local embedding model cannot be used in this environment."""

    default_code = "EMBEDDING_UNAVAILABLE"


class EmbeddingProvider(ABC):
    @property
    @abstractmethod
    def model(self) -> str:
        """Identify the model that defines the vector space."""

    @abstractmethod
    def embed(self, texts: Sequence[str]) -> Sequence[Sequence[float]]:
        """Return one vector per input, in the same order."""


class SentenceTransformerProvider(EmbeddingProvider):
    def __init__(self, model: str, *, cache_dir: Path, local_files_only: bool, device: str = "auto") -> None:
        self._name = model
        self._options = {"cache_folder": str(cache_dir), "local_files_only": local_files_only, "trust_remote_code": False}
        self._encoder = None
        self._device = device

    @property
    def model(self) -> str:
        return self._name

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        try:
            import torch
            from sentence_transformers import SentenceTransformer
        except (ImportError, OSError, RuntimeError) as error:
            raise EmbeddingUnavailable("Optional embedding dependencies are unavailable.", reason=type(error).__name__) from None

        if self._encoder is None:
            device = _preferred_device(torch) if self._device == "auto" else self._device
            try:
                self._encoder = SentenceTransformer(self.model, device=device, **self._options)
            except Exception as error:
                if device == "cpu" or self._device != "auto":
                    raise EmbeddingUnavailable(
                        f"The local embedding model could not load on {device}.", device=device, reason=type(error).__name__,
                    ) from None
                try:
                    self._encoder = SentenceTransformer(self.model, device="cpu", **self._options)
                except Exception as cpu_error:
                    raise EmbeddingUnavailable(
                        "The local embedding model could not load on CPU.", device="cpu", reason=type(cpu_error).__name__,
                    ) from None

        options = {"normalize_embeddings": True, "show_progress_bar": False, "convert_to_numpy": True}
        try:
            return self._encoder.encode(list(texts), **options).tolist()
        except (AssertionError, RuntimeError) as error:
            if self._device != "auto" or self._encoder.device.type == "cpu":
                raise EmbeddingUnavailable(
                    "The local embedding model could not generate vectors.",
                    device=self._encoder.device.type, reason=type(error).__name__,
                ) from None
            try:
                self._encoder.to("cpu")
                return self._encoder.encode(list(texts), **options).tolist()
            except Exception as cpu_error:
                raise EmbeddingUnavailable(
                    "The local embedding model could not generate vectors on CPU.",
                    device="cpu", reason=type(cpu_error).__name__,
                ) from None


def _preferred_device(torch) -> str:
    mps = getattr(getattr(torch, "backends", None), "mps", None)
    for device, backend in (("cuda:0", torch.cuda), ("mps", mps)):
        try:
            if backend is not None and backend.is_available():
                return device
        except (AssertionError, RuntimeError, OSError):
            continue
    return "cpu"


def build_embedder(settings: Settings, *, allow_download: bool = False) -> EmbeddingProvider:
    return SentenceTransformerProvider(
        settings.embedding_model, cache_dir=settings.paths.sqlite_path.parent / "embedding-models",
        local_files_only=not allow_download,
        device=settings.embedding_device,
    )
