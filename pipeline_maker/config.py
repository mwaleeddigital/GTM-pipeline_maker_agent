"""Settings: everything comes from environment variables (or a .env file) and the YAML files in config/."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_dotenv(ROOT / ".env")

# USD per million tokens (input, output). Estimates for the run log; override with PMA_PRICES="model:in:out,...".
DEFAULT_PRICES = {"claude-sonnet-5-5": (3.0, 15.0), "claude-haiku-5-5": (1.0, 5.0)}


def _prices() -> dict[str, tuple[float, float]]:
    prices = dict(DEFAULT_PRICES)
    for item in filter(None, os.getenv("PMA_PRICES", "").split(",")):
        m, i, o = item.split(":")
        prices[m] = (float(i), float(o))
    return prices


@dataclass
class Settings:
    api_key: str = field(default_factory=lambda: os.getenv("ANTHROPIC_API_KEY", ""))
    smart_model: str = field(default_factory=lambda: os.getenv("PMA_SMART_MODEL", "claude-sonnet-5-5"))
    fast_model: str = field(default_factory=lambda: os.getenv("PMA_FAST_MODEL", "claude-haiku-5-5"))
    web_search_tool: str = field(default_factory=lambda: os.getenv("PMA_WEB_SEARCH_TOOL", "web_search_20250305"))
    hubspot_token: str = field(default_factory=lambda: os.getenv("HUBSPOT_TOKEN", ""))
    db_path: Path = field(default_factory=lambda: Path(os.getenv("PMA_DB", ROOT / "data" / "pipeline.db")))
    cache_dir: Path = field(default_factory=lambda: Path(os.getenv("PMA_CACHE", ROOT / "data" / "cache")))
    offline: bool = field(default_factory=lambda: os.getenv("PMA_OFFLINE", "") == "1")
    webhook_secret: str = field(default_factory=lambda: os.getenv("PMA_WEBHOOK_SECRET", "change-me"))
    prices: dict = field(default_factory=_prices)

    @property
    def live_llm(self) -> bool:
        return bool(self.api_key) and not self.offline

    def yaml(self, name: str) -> dict:
        return yaml.safe_load((ROOT / "config" / f"{name}.yaml").read_text()) or {}

    def status(self) -> dict:
        return {
            "claude": "live" if self.live_llm else "rules (no ANTHROPIC_API_KEY)",
            "models": {"smart": self.smart_model, "fast": self.fast_model},
            "crm": "HubSpot" if self.hubspot_token else "local database",
            "job_boards": "Greenhouse and Ashby public APIs" if not self.offline else "cached",
            "news": "Google News RSS" + (" + Claude web search" if self.live_llm else ""),
        }
