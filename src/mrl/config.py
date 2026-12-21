"""Settings, read from environment variables or a .env file."""

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    sec_user_agent: str = Field(default="", alias="SEC_USER_AGENT")
    data_dir: Path = Field(default=Path("data"), alias="MRL_DATA_DIR")

    # SEC fair-access policy allows at most 10 requests per second.
    sec_min_interval_s: float = 0.12
    max_document_bytes: int = 30_000_000

    @property
    def raw_dir(self) -> Path:
        return self.data_dir / "raw" / "edgar"

    @property
    def facts_dir(self) -> Path:
        return self.data_dir / "processed" / "facts"

    @property
    def inline_facts_dir(self) -> Path:
        return self.facts_dir / "inline"

    @property
    def chunks_dir(self) -> Path:
        return self.data_dir / "processed" / "chunks"


@lru_cache
def get_settings() -> Settings:
    return Settings()
