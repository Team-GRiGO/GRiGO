import os
import shutil
import subprocess
import sys

import pytest

from infra.ec2.make_test_bundle import FILES, ROOT

START = """
import sys
sys.path[:0] = [".", "apps/control-api", "apps/runtime-api"]
import main, runtime, workers.ai.edit, workers.ai.form, workers.ai.provider, workers.ai.questions
from workers.ai.sections.legacy import needs_migration
assert not needs_migration([{"type": "HeroFull"}])
assert needs_migration([{"type": "ServiceTiles"}])
assert "workers.ai.sections.parts" not in sys.modules
assert "packages.trial_environment" not in sys.modules
for api in (main.app, runtime.app):
    assert all("/trial-" not in path and "/trial/briefing" not in path for path in api.openapi()["paths"])
"""


@pytest.mark.parametrize("trials", ["0", "1"])
def test_server_starts_from_the_bundled_files_alone(tmp_path, trials):
    for name in FILES:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / name, tmp_path / name)
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"} | {
        "GRIGO_ROLE": "all",
        **{f"GRIGO_TRIAL_{name}": trials for name in ("PAYMENTS", "CONNECTIONS", "DOMAINS", "HOSTING", "BRIEFING")},
        "GRIGO_DATA": str(tmp_path / "data"),
    }
    done = subprocess.run(
        [sys.executable, "-c", START], cwd=tmp_path, env=env, capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, done.stderr


@pytest.mark.parametrize("setting", ["GRIGO_FOUNDER_AUTH_MODE", "GRIGO_AUTH_MODE", "GRIGO_AI_MODE"])
def test_rehearsal_cannot_start_in_a_live_environment(monkeypatch, setting):
    from packages.local import trial_available

    monkeypatch.setenv("GRIGO_TRIAL_PAYMENTS", "1")
    monkeypatch.delenv("GRIGO_PUBLISH_STACK", raising=False)
    monkeypatch.delenv("GRIGO_OAUTH_SECRET_ARN", raising=False)
    monkeypatch.setenv("GRIGO_STORAGE", "sqlite")
    monkeypatch.setenv("GRIGO_SPLIT_DB_TEST", "0")
    assert trial_available("GRIGO_TRIAL_PAYMENTS", "packages.trial_environment")
    assert not trial_available("GRIGO_TRIAL_PAYMENTS", "packages.module_that_is_absent")
    monkeypatch.setenv(setting, "oauth" if setting != "GRIGO_AI_MODE" else "openai")
    assert not trial_available("GRIGO_TRIAL_PAYMENTS", "packages.trial_environment")
