"""Application settings and TOML-backed report options."""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any, Literal

from pydantic import AliasChoices, BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from aims.models import Mode

DEFAULT_CATEGORIES: tuple[str, ...] = (
    "rx",
    "vitamins",
    "surgery",
    "genetics",
    "nutritional",
    "alternative",
    "homeopathic",
)

DEFAULT_FORMATS: tuple[str, ...] = ("pdf", "html", "md", "json")


class Settings(BaseSettings):
    """Runtime settings loaded from environment variables and optional `.env` file."""

    model_config = SettingsConfigDict(
        env_prefix="AIMS_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    provider: str = "auto"
    model: str | None = None
    effort: str = "medium"
    openai_base_url: str | None = None

    anthropic_api_key: str | None = Field(
        default=None,
        validation_alias=AliasChoices("ANTHROPIC_API_KEY", "AIMS_ANTHROPIC_API_KEY"),
    )
    anthropic_auth_token: str | None = Field(
        default=None,
        validation_alias=AliasChoices("ANTHROPIC_AUTH_TOKEN", "AIMS_ANTHROPIC_AUTH_TOKEN"),
    )
    openai_api_key: str | None = Field(
        default=None,
        validation_alias=AliasChoices("OPENAI_API_KEY", "AIMS_OPENAI_API_KEY"),
    )

    ncbi_api_key: str | None = None
    ncbi_email: str | None = None

    concurrency: int = Field(default=24, ge=1, le=32)
    cli_timeout: int = Field(default=300, ge=1)
    cli_concurrency: int = Field(default=24, ge=1, le=32)
    cache_dir: Path = Path("data/cache")
    data_dir: Path = Path("data")
    cache_ttl_days: int = Field(default=7, ge=0)
    max_sources: int = Field(default=8, ge=1, le=50)

    def has_anthropic_credentials(self) -> bool:
        """Return True if an Anthropic API key or auth token is configured."""
        return bool(
            (self.anthropic_api_key or "").strip() or (self.anthropic_auth_token or "").strip()
        )

    def has_openai_credentials(self) -> bool:
        """Return True if an OpenAI API key is configured."""
        return bool((self.openai_api_key or "").strip())


class ReportOptions(BaseModel):
    """Per-run report configuration, optionally loaded from `aims.toml`."""

    topic: str | None = None
    mode: Mode = Mode.medical
    sections: list[str] | None = None
    skip_sections: list[str] = Field(default_factory=list)
    categories: list[str] = Field(default_factory=lambda: list(DEFAULT_CATEGORIES))
    max_sources: int = Field(default=8, ge=1, le=50)
    depth: Literal["standard", "deep"] = "standard"
    use_cache: bool = True
    enrich: bool = True
    images: bool = True
    formats: list[str] = Field(default_factory=lambda: list(DEFAULT_FORMATS))
    out_dir: Path = Path("reports")
    provider: str | None = None
    model: str | None = None

    @classmethod
    def from_toml(cls, path: Path) -> ReportOptions:
        """Load report options from a TOML configuration file."""
        raw: dict[str, Any] = tomllib.loads(path.read_text(encoding="utf-8"))
        report_cfg = raw.get("report", {})
        llm_cfg = raw.get("llm", {})
        sections_cfg = raw.get("sections", {})
        categories_cfg = raw.get("categories", {})

        skip_sections = [
            key
            for key, enabled in sections_cfg.items()
            if isinstance(enabled, bool) and not enabled
        ]
        if categories_cfg:
            categories = [cat for cat in DEFAULT_CATEGORIES if bool(categories_cfg.get(cat, True))]
        else:
            categories = list(DEFAULT_CATEGORIES)

        mode_raw = str(report_cfg.get("mode", "medical")).strip().lower()
        mode = Mode(mode_raw)

        provider = llm_cfg.get("provider") or None
        model = llm_cfg.get("model") or None

        return cls(
            topic=report_cfg.get("topic") or None,
            mode=mode,
            skip_sections=skip_sections,
            categories=categories,
            max_sources=int(report_cfg.get("max_sources", 8)),
            depth=str(report_cfg.get("depth", "standard")).strip().lower() or "standard",
            use_cache=bool(report_cfg.get("use_cache", True)),
            enrich=bool(report_cfg.get("enrich", True)),
            images=bool(report_cfg.get("images", True)),
            formats=list(report_cfg.get("formats", DEFAULT_FORMATS)),
            out_dir=Path(report_cfg.get("out_dir", "reports")),
            provider=provider,
            model=model,
        )
