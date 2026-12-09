import sys
from types import SimpleNamespace

import pytest

from arpdex.config import load_settings
from arpdex.search.embeddings import _preferred_device, build_embedder


@pytest.mark.parametrize(("cuda", "mps", "expected"), [
    (True, True, "cuda:0"), (False, True, "mps"), (False, False, "cpu"),
])
def test_auto_embedding_device_order(cuda, mps, expected):
    torch = SimpleNamespace(
        cuda=SimpleNamespace(is_available=lambda: cuda),
        backends=SimpleNamespace(mps=SimpleNamespace(is_available=lambda: mps)),
    )
    assert _preferred_device(torch) == expected


@pytest.mark.parametrize("device", ["cpu", "cuda:1", "mps"])
def test_explicit_embedding_device_passes_through_without_probing(project_root, monkeypatch, device):
    settings = load_settings(project_root, environ={"EMBEDDING_DEVICE": device})
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace())
    actual = []

    class Encoder:
        def __init__(self, model, **kwargs):
            actual.append((model, kwargs["device"]))

        def encode(self, texts, **_):
            return SimpleNamespace(tolist=lambda: [[1.0, 0.0] for _ in texts])

    monkeypatch.setitem(sys.modules, "sentence_transformers", SimpleNamespace(SentenceTransformer=Encoder))
    assert build_embedder(settings).embed(["paper"]) == [[1.0, 0.0]]
    assert actual == [(settings.embedding_model, device)]
