"""Fail-closed switches for providers that charge money for each request.

A provider may spend only when the global switch AND its own switch are on.
Having an API token configured never enables spending. These switches live apart
from ``core.config`` so an isolated provider command can check them without
needing Telegram or database credentials.
"""
from typing import Annotated

from pydantic import BeforeValidator
from pydantic_settings import BaseSettings, SettingsConfigDict

APIFY_INSTAGRAM_STORIES = "apify_instagram_stories"
APIFY_TIKTOK_HIGHLIGHTS = "apify_tiktok_highlights"


def _explicitly_on(value: object) -> bool:
    # Blank or misspelled values mean off. They must neither enable spending nor
    # stop the API and bot from starting.
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


Switch = Annotated[bool, BeforeValidator(_explicitly_on)]


class PaidProviderSwitches(BaseSettings):
    paid_providers_enabled: Switch = False
    paid_apify_instagram_stories_enabled: Switch = False
    paid_apify_tiktok_highlights_enabled: Switch = False
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


switches = PaidProviderSwitches()


def paid_provider_enabled(provider: str) -> bool:
    """Return whether one named provider may spend; unknown names never may."""
    return bool(
        switches.paid_providers_enabled
        and getattr(switches, f"paid_{provider}_enabled", False)
    )
