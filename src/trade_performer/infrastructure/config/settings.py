"""Application settings (TIP Section 11). Secrets are read from the environment or .env and never logged."""
import csv
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from trade_performer.domain.config import AnalysisConfig

ROOT = Path(__file__).resolve().parents[4]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore", env_ignore_empty=True)

    database_url: SecretStr
    app_role: str = "user"
    app_timezone: str = "America/New_York"
    analysis_defaults_path: Path = Path("config/analysis_defaults.yaml")
    order_cost_path: Path = Path("data/models/order_cost")
    historical_event_comparison_enabled: bool = False
    upload_max_mb: int = 25
    log_level: str = "INFO"
    web_port: int = 8600                                # Of the website and its API
    databento_api_key: SecretStr | None = None
    twelve_data_api_key: SecretStr | None = None
    alpaca_api_key: SecretStr | None = None
    alpaca_secret_key: SecretStr | None = None
    market_sample_dir: Path | None = None
    market_data_offline: bool = False
    symbol_map_path: Path = Path("config/symbol_map.csv")
    llm_provider: str | None = None
    llm_model: str | None = None
    llm_api_key: SecretStr | None = None
    llm_base_url: str | None = None
    llm_effort: Literal["low", "medium", "high"] = "medium"
    llm_daily_budget: Decimal = Decimal("0.50")         # US dollars. No new question starts once a limit is reached.
    llm_total_budget: Decimal = Decimal("4.50")
    embedding_provider: str = "local"
    embedding_model: str = "Snowflake/snowflake-arctic-embed-m-v1.5"
    faiss_index_path: Path = Path("data/faiss")
    min_similarity: float = 0.42            # Set from the retrieval evaluation (scripts/evaluate_retrieval.py)

    @property
    def is_maintainer(self) -> bool:
        return self.app_role.strip().lower() == "maintainer"

    def path(self, value: Path) -> Path:
        return value if value.is_absolute() else ROOT / value


@lru_cache
def get_settings() -> Settings:
    return Settings()


def load_symbol_map(path: Path) -> dict[tuple[str, str], str]:
    """(provider, symbol) -> the provider's own notation. Symbols that are not listed are sent as they are."""
    with path.open(encoding="utf-8", newline="") as f:
        return {(r["provider"], r["symbol"]): r["provider_symbol"] for r in csv.DictReader(f)}


def load_analysis_defaults(path: Path) -> AnalysisConfig:
    return AnalysisConfig.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
