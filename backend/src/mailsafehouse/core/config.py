"""Process configuration read from environment variables.

Only settings needed to *start* the process live here (database, paths, keys,
module allow-list). Everything an admin changes at runtime (schedules,
notification recipients, module on/off) is stored in the database.

All variables use the ``MAILSAFEHOUSE_`` prefix, e.g.
``MAILSAFEHOUSE_DATABASE_URL``. The old ``S365B_`` names (``S365B_DATABASE_URL``)
still work, for installs from before the rename; when both are set, the
``MAILSAFEHOUSE_`` one wins. Values ending in ``_FILE`` point to files,
which is how Docker secrets are passed in.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import AliasChoices, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

PREFIX = "MAILSAFEHOUSE_"
OLD_PREFIX = "S365B_"


def _env(name: str, **kwargs: Any) -> Any:
    """A setting read from ``MAILSAFEHOUSE_<NAME>``, or else ``S365B_<NAME>``.

    Args:
        name: The variable's name without prefix, e.g. ``DATABASE_URL``.
        **kwargs: Passed to :func:`pydantic.Field` (``default``, ...).

    Returns:
        The field.
    """
    return Field(validation_alias=AliasChoices(PREFIX + name, OLD_PREFIX + name), **kwargs)


class Settings(BaseSettings):
    """Settings for every Mail Safehouse process.

    Attributes:
        database_url: PostgreSQL URL in SQLAlchemy form, e.g.
            ``postgresql+psycopg://mailsafehouse:pw@postgres:5432/mailsafehouse``.
        master_key_file: File holding the master key that encrypts secrets
            stored in the database (certificate private keys, SMTP passwords).
            Generate with ``mailsafehouse generate-master-key``.
        repository_path: Default location of the filesystem backup repository.
        modules: Allow-list of module IDs this instance may load. Empty means
            every installed module is allowed. Modules outside the list are
            never imported, whatever the UI says.
        base_url: Public URL of the web UI (``https://host[:port]``), used
            for links in emails, the Entra sign-in callback and secure cookies.
        timezone: IANA time zone that backup schedules are written in.
        web_dir: Built web UI (``frontend/dist``) to serve at ``/``. Unset or
            missing means API only.
        log_level: Minimum log level.
        log_format: ``json`` for containers, ``console`` for development.
    """

    # Field names still work as keyword arguments (Settings(database_url=...)).
    # With populate_by_name the environment is also searched for
    # env_prefix + field name; the prefix keeps that to MAILSAFEHOUSE_*, never
    # a bare DATABASE_URL or TIMEZONE that happens to be set.
    model_config = SettingsConfigDict(
        env_prefix=PREFIX, env_file=".env", extra="ignore", populate_by_name=True
    )

    database_url: SecretStr = _env(
        "DATABASE_URL",
        default=SecretStr(
            "postgresql+psycopg://mailsafehouse:mailsafehouse@localhost:5432/mailsafehouse"
        ),
    )
    master_key_file: Path = _env("MASTER_KEY_FILE", default=Path("/run/secrets/master_key"))
    repository_path: Path = _env("REPOSITORY_PATH", default=Path("/repo"))
    modules: Annotated[list[str], NoDecode] = _env("MODULES", default_factory=list)
    base_url: str = _env("BASE_URL", default="https://localhost")
    timezone: str = _env("TIMEZONE", default="UTC")
    web_dir: Path | None = _env("WEB_DIR", default=None)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = _env("LOG_LEVEL", default="INFO")
    log_format: Literal["json", "console"] = _env("LOG_FORMAT", default="json")

    @field_validator("modules", mode="before")
    @classmethod
    def _split_modules(cls, value: object) -> object:
        """Accept a comma-separated string such as ``entra,exchange``."""
        if isinstance(value, str):
            return [m.strip() for m in value.split(",") if m.strip()]
        return value

    def libpq_url(self) -> str:
        """Return the database URL in plain libpq form (for psycopg/procrastinate).

        Returns:
            The URL without SQLAlchemy's ``+driver`` suffix.
        """
        url = self.database_url.get_secret_value()
        scheme, sep, rest = url.partition("://")
        return f"{scheme.split('+', 1)[0]}{sep}{rest}"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process-wide settings, read once from the environment.

    Returns:
        The cached :class:`Settings` instance.
    """
    return Settings()
