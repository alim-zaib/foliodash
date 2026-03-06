"""Pydantic Settings model — loads configuration from .env file."""

from pathlib import Path
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    t212_env: Literal["demo", "live"] = "demo"
    t212_api_key: SecretStr = SecretStr("")
    db_path: Path = Path("data/t212.sqlite")
    timezone: str = "Europe/London"
    sheet_id: str = ""
    google_service_account_json: Path = Path("")
    export_dir: Path = Path("exports")
    log_level: str = "INFO"

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")

    @property
    def base_url(self) -> str:
        if self.t212_env == "live":
            return "https://live.trading212.com/api/v0"
        return "https://demo.trading212.com/api/v0"
