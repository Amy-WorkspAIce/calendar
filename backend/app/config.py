"""Runtime configuration, read from environment variables prefixed with ``AMY_``."""

from functools import lru_cache
from pathlib import Path

from amy_common.fetch import Allow, allow_hosts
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

    def allow_hosts(self) -> Allow:
        """Hosts inside the network that calendar addresses and ntfy may reach: the suite's
        ``AMY_FETCH_ALLOW_HOSTS`` plus the older ``AMY_CALENDAR_ALLOW_HOSTS``."""
        return allow_hosts(extra=self.calendar_allow_hosts)


@lru_cache
def get_settings() -> Settings:
    return Settings()
