"""Runtime configuration, read from environment variables prefixed with ``AMY_``."""

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="AMY_", env_file=".env", extra="ignore")

    data_dir: Path = Path("/data")

    api_key: str | None = None
    hub_secret: str | None = None

    tasks_url: str | None = None
    tasks_key: str | None = None
    calendar_allow_hosts: str = ""
    reminders: bool = True

    static_dir: Path = Path("/app/static")

    def allow_hosts(self) -> set[str]:
        """Hosts inside the network that calendar addresses and ntfy may reach."""
        return {
            h.strip().lower().rstrip(".") for h in self.calendar_allow_hosts.split(",") if h.strip()
        }


@lru_cache
def get_settings() -> Settings:
    return Settings()
