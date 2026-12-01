"""Configuración común: sin refresco periódico y descargas "en segundo plano" sincrónicas."""
import os

os.environ.setdefault("ECONOMIAPP_NO_BG_REFRESH", "1")

import pytest  # noqa: E402

import pipeline  # noqa: E402


@pytest.fixture(autouse=True)
def _sync_background(monkeypatch):
    monkeypatch.setattr(pipeline, "BACKGROUND_SYNC", True, raising=False)
    pipeline._BG.update(thread=None, last_failure=None) if hasattr(pipeline, "_BG") else None
    yield
    t = getattr(pipeline, "_BG", {}).get("thread")
    if t is not None:
        t.join(timeout=5)
