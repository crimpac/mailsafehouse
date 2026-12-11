"""Settings read the MAILSAFEHOUSE_ names and, for older installs, S365B_."""

import pytest

from mailsafehouse.core.config import Settings


@pytest.fixture(autouse=True)
def _clean(monkeypatch: pytest.MonkeyPatch) -> None:
    for prefix in ("MAILSAFEHOUSE_", "S365B_"):
        for name in ("BASE_URL", "MODULES", "TIMEZONE", "DATABASE_URL"):
            monkeypatch.delenv(prefix + name, raising=False)
    monkeypatch.chdir("/")  # no .env file


def test_new_name(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MAILSAFEHOUSE_BASE_URL", "https://new.example")
    monkeypatch.setenv("MAILSAFEHOUSE_MODULES", "exchange, onedrive")
    s = Settings()
    assert s.base_url == "https://new.example"
    assert s.modules == ["exchange", "onedrive"]


def test_old_name_still_works(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("S365B_BASE_URL", "https://old.example")
    monkeypatch.setenv("S365B_TIMEZONE", "Europe/Paris")
    s = Settings()
    assert s.base_url == "https://old.example"
    assert s.timezone == "Europe/Paris"


def test_new_name_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("S365B_BASE_URL", "https://old.example")
    monkeypatch.setenv("MAILSAFEHOUSE_BASE_URL", "https://new.example")
    assert Settings().base_url == "https://new.example"


def test_keyword_arguments() -> None:
    assert Settings(base_url="https://kw.example").base_url == "https://kw.example"


def test_defaults() -> None:
    s = Settings()
    assert s.base_url == "https://localhost"
    assert s.modules == []
    assert s.web_dir is None


def test_bare_names_are_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TIMEZONE", "Asia/Tokyo")
    monkeypatch.setenv("DATABASE_URL", "postgresql://someone@elsewhere/other")
    monkeypatch.setenv("BASE_URL", "https://elsewhere.example")
    s = Settings()
    assert s.timezone == "UTC"
    assert "elsewhere" not in s.database_url.get_secret_value()
    assert s.base_url == "https://localhost"
