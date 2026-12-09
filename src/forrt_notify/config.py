import os
from datetime import date
from pathlib import Path

from pydantic import BaseModel, Field, SecretStr
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
    TomlConfigSettingsSource,
)

DEFAULT_CONFIG_PATH = Path("config/default.toml")


class IngestSettings(BaseModel):
    start_date: date = date(2026, 9, 17)
    excluded_providers: list[str] = Field(default_factory=lambda: ["thesiscommons"])


class OsfSettings(BaseModel):
    api_base: str = "https://api.osf.io/v2"
    page_size: int = 100
    api_token: SecretStr | None = None
    request_delay_seconds: float = 0.3


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_nested_delimiter="__", toml_file=None)

    database_url: str = "sqlite:///./data/notify.db"
    grobid_url: str = "http://localhost:8070"
    log_json: bool = False
    ingest: IngestSettings = Field(default_factory=IngestSettings)
    osf: OsfSettings = Field(default_factory=OsfSettings)

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        return (
            init_settings,
            env_settings,
            TomlConfigSettingsSource(settings_cls),
            file_secret_settings,
        )


def load_settings(config_path: Path | None = None) -> Settings:
    path = config_path or Path(os.environ.get("FORRT_NOTIFY_CONFIG", DEFAULT_CONFIG_PATH))

    class _Settings(Settings):
        model_config = SettingsConfigDict(toml_file=path)

    return _Settings()
