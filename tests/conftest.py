import sys

import pytest


@pytest.fixture(autouse=True)
def mock_modes(monkeypatch, tmp_path_factory):
    """A shell or .env set for real runs must not reach paid models or login providers."""
    for name in ("GRIGO_AI_MODE", "GRIGO_AUTH_MODE", "GRIGO_FOUNDER_AUTH_MODE"):
        monkeypatch.setenv(name, "mock")
    monkeypatch.setenv("GRIGO_AWS_COSTS", "0")  # Cost Explorer requests cost money
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path_factory.mktemp("data")))
    if usage := sys.modules.get("packages.usage"):  # importing it here would load .env
        monkeypatch.setattr(usage, "started", None)
        monkeypatch.setattr(usage, "waiting", {})
    monkeypatch.delenv("GRIGO_TIMEOUT", raising=False)
    monkeypatch.delenv("GRIGO_SECTIONS", raising=False)
