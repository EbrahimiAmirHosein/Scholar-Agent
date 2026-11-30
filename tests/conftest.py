import pytest

from scholar_agent import http
from scholar_agent.config import get_settings


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """Every test gets a fresh cache file and no retries, so tests are fast and independent."""
    monkeypatch.setenv("SCHOLAR_CACHE_PATH", str(tmp_path / "cache.sqlite"))
    monkeypatch.setenv("SCHOLAR_MAX_RETRIES", "0")
    monkeypatch.setenv("SCHOLAR_CONTACT_EMAIL", "test@example.com")
    monkeypatch.setenv("SCHOLAR_OPENALEX_API_KEY", "")  # never send the developer's real keys from .env
    monkeypatch.setenv("SCHOLAR_S2_API_KEY", "")
    get_settings.cache_clear()
    http._client = None
    yield
    get_settings.cache_clear()
    http._client = None