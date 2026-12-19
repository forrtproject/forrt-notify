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
DEFAULT_ENV_FILE = Path(".env")


class IngestSettings(BaseModel):
    sources: list[str] = Field(
        default_factory=lambda: ["osf_preprints", "psycharchives"], min_length=1
    )
    start_date: date = date(2026, 9, 17)
    excluded_providers: list[str] = Field(default_factory=lambda: ["thesiscommons"])


class OsfSettings(BaseModel):
    api_base: str = "https://api.osf.io/v2"
    page_size: int = 100
    api_token: SecretStr | None = None
    request_delay_seconds: float = 0.3


class PsychArchivesSettings(BaseModel):
    base_url: str = "https://www.psycharchives.org"
    collection: str = "col_20.500.12034_718"
    # Their robots.txt asks for two seconds between requests.
    request_delay_seconds: float = 2


class ParsingSettings(BaseModel):
    cache_dir: str = "data/tei"
    max_file_mb: int = 50
    download_timeout_seconds: float = 300
    request_delay_seconds: float = 0.3
    min_pdf_pages: int = 5
    min_pdf_words: int = 1000
    soffice_bin: str = ""
    soffice_timeout_seconds: float = 180
    grobid_timeout_seconds: float = 120


class EnrichmentSettings(BaseModel):
    crossref_api: str = "https://api.crossref.org"
    openalex_api: str = "https://api.openalex.org"
    mailto: str = ""
    openalex_api_key: str = ""
    citation_url_template: str = "https://api.crossref.org/works/{doi}/transform"
    citation_style: str = "apa"
    crossref_rows: int = 30
    crossref_threshold: int = 78
    openalex_per_page: int = 5
    openalex_threshold: int = 78
    request_delay_seconds: float = 0.2
    timeout_seconds: float = 30.0
    lookup_cache: bool = True
    lookup_cache_miss_days: int = 30


class ChecksSettings(BaseModel):
    enabled: list[str] = Field(default_factory=lambda: ["flora_replications", "retractions"])


class FloraSettings(BaseModel):
    csv_url: str = (
        "https://github.com/forrtproject/FReD-data/raw/refs/heads/main/output/flora_filtered.csv"
    )
    csv_path: str = "data/flora/flora_filtered.csv"
    csv_ttl_hours: float = 48
    atlas_url: str = "https://forrt.org/flora-replication-atlas/"
    replications_only: bool = False
    title_guard_ratio: int = 90
    download_timeout_seconds: float = 180
    max_csv_mb: int = 100
    api_url: str = "https://rep-api.forrt.org/v1"
    use_api: bool = True
    api_batch_size: int = 50
    api_timeout_seconds: float = 30


class RetractionsSettings(BaseModel):
    csv_url: str = (
        "https://gitlab.com/crossref/retraction-watch-data/-/raw/main/retraction_watch.csv"
        "?ref_type=heads"
    )
    csv_path: str = "data/retractions/retraction_watch.csv"
    csv_ttl_hours: float = 24
    max_csv_mb: int = 200
    download_timeout_seconds: float = 300


class GatingSettings(BaseModel):
    auto_pass_max: float = Field(default=0.32, ge=0)
    min_title_similarity: float = Field(default=80, ge=0, le=100)


class DeliverySettings(BaseModel):
    sink: str = "dry_run"
    outbox_dir: str = "data/outbox"
    recipient_policy: str = "none"
    live_sending_enabled: bool = False


class PipelineSettings(BaseModel):
    # Runs get the lease TTL minus 30 minutes as their time budget.
    lease_ttl_minutes: float = Field(default=180, gt=30)


class NotificationSettings(BaseModel):
    greeting: str = "Dear Author,"
    feedback_base_url: str = ""
    unsubscribe_url: str = ""
    privacy_url: str = "https://forrt.org/marco/privacy"
    project_url: str = "https://forrt.org/marco"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_nested_delimiter="__",
        toml_file=None,
        env_file=DEFAULT_ENV_FILE,
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = "sqlite:///./data/notify.db"
    grobid_url: str = "http://localhost:8070"
    log_json: bool = False
    ingest: IngestSettings = Field(default_factory=IngestSettings)
    osf: OsfSettings = Field(default_factory=OsfSettings)
    psycharchives: PsychArchivesSettings = Field(default_factory=PsychArchivesSettings)
    parsing: ParsingSettings = Field(default_factory=ParsingSettings)
    enrichment: EnrichmentSettings = Field(default_factory=EnrichmentSettings)
    checks: ChecksSettings = Field(default_factory=ChecksSettings)
    flora: FloraSettings = Field(default_factory=FloraSettings)
    retractions: RetractionsSettings = Field(default_factory=RetractionsSettings)
    gating: GatingSettings = Field(default_factory=GatingSettings)
    delivery: DeliverySettings = Field(default_factory=DeliverySettings)
    notification: NotificationSettings = Field(default_factory=NotificationSettings)
    pipeline: PipelineSettings = Field(default_factory=PipelineSettings)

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
            dotenv_settings,
            TomlConfigSettingsSource(settings_cls),
            file_secret_settings,
        )


def load_settings(config_path: Path | None = None) -> Settings:
    path = config_path or Path(os.environ.get("FORRT_NOTIFY_CONFIG", DEFAULT_CONFIG_PATH))

    env_file = Path(os.environ.get("FORRT_NOTIFY_ENV_FILE", DEFAULT_ENV_FILE))

    class _Settings(Settings):
        model_config = SettingsConfigDict(toml_file=path, env_file=env_file)

    return _Settings()
