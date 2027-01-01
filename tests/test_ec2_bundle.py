import os
import shutil
import subprocess
import sys

from infra.ec2.make_test_bundle import FILES, ROOT

START = """
import sys
sys.path[:0] = [".", "apps/control-api"]
import main, workers.ai.edit, workers.ai.form, workers.ai.provider, workers.ai.questions
"""


def test_server_starts_from_the_bundled_files_alone(tmp_path):
    for name in FILES:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / name, tmp_path / name)
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"} | {
        "GRIGO_ROLE": "all",
        "GRIGO_DATA": str(tmp_path / "data"),
    }
    done = subprocess.run(
        [sys.executable, "-c", START], cwd=tmp_path, env=env, capture_output=True, text=True
    )
    assert done.returncode == 0, done.stderr
