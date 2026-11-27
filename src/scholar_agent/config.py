from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """All settings come from environment variables prefixed SCHOLAR_ (or a .env file)."""

    model_config = SettingsConfigDict(env_prefix="SCHOLAR_", env_file=".env", extra="ignore")

    contact_email: str = "anonymous@example.com"
    openalex_api_key: str | None = None
    s2_api_key: str | None = None

    ollama_model: str = "qwen3.5:4b"
    ollama_base_url: str = "http://localhost:11434"
    # Context window in tokens. Ollama's default is small; an agent needs room for the
    # system prompt, tool schemas and several tool results. More context = more RAM/VRAM.
    ollama_num_ctx: int = 16384

    # Where the agent's get_bibtex tool saves entries (relative to where you run it)
    agent_bib_path: Path = Path("agent_references.bib")

    cache_path: Path = Path.home() / ".cache" / "scholar-agent" / "http_cache.sqlite"
    cache_ttl_days: int = 30
    http_timeout: float = 30.0
    max_retries: int = 4

    # Matching thresholds (0-100 scale, rapidfuzz)
    title_match_strong: float = 92.0
    title_match_weak: float = 80.0


@lru_cache
def get_settings() -> Settings:
    return Settings()