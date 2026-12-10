"""Every setting of the Streamlit app, read once from environment variables.

The app holds no secrets: the backend address, the emergency number shown to patients, a fallback time zone and
the waiting times for backend calls. The app refuses to start when BACKEND_URL is missing or not a web address.
"""

from functools import lru_cache
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

WEB_ADDRESS_PREFIXES = ("http://", "https://")
EMERGENCY_NUMBER_PATTERN = r"^\+?[0-9]{2,15}$"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_ignore_empty=True, hide_input_in_errors=True)

    backend_url: str
    emergency_number: str = Field(default="1122", pattern=EMERGENCY_NUMBER_PATTERN)
    fallback_timezone: str = "Asia/Karachi"  # used only when the browser does not report its time zone
    connect_timeout_seconds: float = Field(default=3.05, gt=0)
    request_timeout_seconds: float = Field(default=15, gt=0)  # staff screens and simple patient reads
    turn_timeout_seconds: float = Field(default=110, gt=0)  # a patient answer (and the summary at the end)
    voice_timeout_seconds: float = Field(default=60, gt=0)  # speech-to-text with one retry, plus the Roman rewrite
    wake_timeout_seconds: float = Field(default=90, gt=0)  # a sleeping hosted backend needs up to about a minute

    @field_validator("backend_url")
    @classmethod
    def check_backend_url(cls, value: str) -> str:
        """Keep the address without a trailing "/", so paths can be added with one "/"."""
        if not value.startswith(WEB_ADDRESS_PREFIXES):
            raise ValueError("BACKEND_URL must start with http:// or https://")
        return value.rstrip("/")

    @field_validator("fallback_timezone")
    @classmethod
    def check_timezone(cls, value: str) -> str:
        """Refuse a time zone name the system does not know (for example a typo)."""
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError("FALLBACK_TIMEZONE must be a time zone name such as Asia/Karachi") from None
        return value


@lru_cache
def get_settings() -> Settings:
    """The app's settings, read once."""
    return Settings()
