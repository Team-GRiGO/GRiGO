"""Open published pages in a browser and record whether they work.

python -m workers.checks.main [--loop]
"""

import argparse
import json
import logging
import subprocess
import time
from uuid import uuid4

from pydantic import model_validator

from packages import edge_recovery, incidents
from packages.cutover import maintenance_lock, storage_mode
from packages.local import db
from packages.sitespec import APPLY, ROOT, Strict
from packages.visits import has_button

LOG = logging.getLogger(__name__)
BROWSER = ROOT / "workers/checks/browser.mjs"
TIMEOUT = 60


class Outcome(Strict):
    ok: bool
    reasons: list[incidents.CheckReason]

    @model_validator(mode="after")
    def validate_reasons(self):
        if self.ok == bool(self.reasons):
            raise ValueError("reasons are for failures only")
        return self


def browse(site, view):
    """Why the page is broken, [] when it works, None when the checker itself failed."""
    spec = view["spec"]
    blocks = spec["blocks"]
    # Additional pages may copy the home form but link back to it. Check
    # their buttons for clickability without expecting a local dialog.
    opens_form = view.get("home", True) and bool(spec.get("form"))
    job = {
        "url": view["url"],
        "siteId": site,
        "releaseId": view["releaseId"],
        "blocks": [{"id": b["id"], "text": b.get("text")} for b in blocks],
        "cta": [
            {"id": b["id"], "form": opens_form and b.get("targetId") in (None, APPLY)}
            for b in blocks
            if has_button(b)
        ],
    }
    try:
        done = subprocess.run(
            ["node", str(BROWSER)],
            input=json.dumps(job),
            capture_output=True,
            encoding="utf8",
            timeout=TIMEOUT,
            cwd=ROOT,
            check=True,
        )
        return Outcome.model_validate_json(done.stdout).reasons
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        # The error itself can hold page text.
        LOG.error("CHECKER_ERROR site=%s error_type=%s", site, type(exc).__name__)
        return None


def check_page(site, check, views):
    comparison_ok = None
    # Stops at the first page that is broken or could not be checked.
    for view in views:
        reasons = browse(site, view)
        if reasons != []:
            break
    if (
        reasons
        and check["failures"]
        and not check["incidentId"]
        and not incidents.unsettled(check, reasons)
    ):
        with db() as conn:
            others = incidents.comparison(conn, site, view)
        seen = []
        for other in others:
            seen.append(browse(*other))
            if seen[-1] == []:
                break
        if seen:
            comparison_ok = seen[-1] == []
            if all(found is None for found in seen):
                reasons = None
    with db() as conn:
        incidents.record(conn, site, check, uuid4().hex, reasons, comparison_ok)
    LOG.info("CHECKED site=%s generation=%s reasons=%s", site, check["generation"], reasons)


def run_once():
    with db() as conn:
        stopped = incidents.interrupted(conn)
    for site in stopped:
        try:
            edge_recovery.recover(site, automatic=True)
        except Exception as exc:  # noqa: BLE001 - one site must not stop the others
            LOG.error("RECOVERY_FAILED site=%s error_type=%s", site, type(exc).__name__)
        with db() as conn:
            incidents.flag_interrupted(conn, site)
    with db() as conn:
        incidents.settle(conn)
        found = incidents.due(conn)
        if not found:
            # With pages to check, only a finished check shows that the checker runs.
            incidents.beat(conn)
    for site, check, views in found:
        try:
            check_page(site, check, views)
            with db() as conn:
                incidents.beat(conn)
        except Exception as exc:  # noqa: BLE001 - one site must not stop the others
            LOG.error("CHECK_FAILED site=%s error_type=%s", site, type(exc).__name__)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--loop", action="store_true", help="Poll every two seconds until stopped")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        with maintenance_lock():
            while args.loop:
                storage_mode()  # A stale worker must exit, not retry on SQLite.
                try:
                    run_once()
                except Exception as exc:  # noqa: BLE001 - keep polling through a short storage failure
                    LOG.error("CHECK_LOOP_FAILED error_type=%s", type(exc).__name__)
                time.sleep(2)
            run_once()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
