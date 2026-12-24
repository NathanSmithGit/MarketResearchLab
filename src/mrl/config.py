"""Settings, read from environment variables or a .env file."""

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    sec_user_agent: str = Field(default="", alias="SEC_USER_AGENT")
    data_dir: Path = Field(default=Path("data"), alias="MRL_DATA_DIR")

    # Empty: an embedded Qdrant database under data/. Set to use a Qdrant server.
    qdrant_url: str = Field(default="", alias="QDRANT_URL")

    # "ollama" (local) or "openai" (any OpenAI-compatible API).
    llm_provider: str = Field(default="ollama", alias="MRL_LLM_PROVIDER")
    llm_model: str = Field(default="qwen3:4b-instruct", alias="MRL_LLM_MODEL")
    llm_url: str = Field(default="", alias="MRL_LLM_URL")
    llm_api_key: str = Field(default="", alias="MRL_LLM_API_KEY", repr=False)

    # Daily share prices for the earnings-tone study.
    tiingo_api_key: str = Field(default="", alias="TIINGO_API_KEY", repr=False)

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

    @property
    def vectors_dir(self) -> Path:
        return self.data_dir / "processed" / "vectors"

    @property
    def releases_dir(self) -> Path:
        return self.data_dir / "raw" / "releases"

    @property
    def prices_dir(self) -> Path:
        return self.data_dir / "raw" / "prices"

    @property
    def lexicon_path(self) -> Path:
        return self.data_dir / "raw" / "lexicon" / "lm.csv"

    @property
    def qdrant_dir(self) -> Path:
        return self.data_dir / "qdrant"


@lru_cache
def get_settings() -> Settings:
    return Settings()
