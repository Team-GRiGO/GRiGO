"""One local pass over opt-in trial profiles. Run from the checkout root."""

import os
import sys
from pathlib import Path


def main():
    if not os.getenv("GRIGO_DATA"):
        raise SystemExit("Set GRIGO_DATA to a local trial folder")
    os.environ["PYTHON_DOTENV_DISABLED"] = "1"
    root = Path(__file__).resolve().parents[1]
    sys.path[:0] = [str(root), str(root / "apps/control-api")]
    from trial_briefing import refresh_saved

    try:
        updated, failed = refresh_saved()
    except ValueError as error:
        raise SystemExit(str(error)) from None
    print(f"Trial briefings refreshed={updated} failed={failed}")
    return int(bool(failed))


if __name__ == "__main__":
    sys.exit(main())
