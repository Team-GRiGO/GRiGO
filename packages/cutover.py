"""Host-local cutover interlock for the EC2 web, checker and recovery tools."""

import os
import sys
from contextlib import contextmanager
from pathlib import Path

RDS_REQUIRED = Path("/etc/systemd/system/grigo-web@.service.d/90-rds-required.conf")
DATA_ROOT = Path("/var/lib/grigo-alpha")
DEPLOY_PENDING = Path(__file__).resolve().parents[1] / ".deploy-pending"


def deployment_pending() -> bool:
    """Only the candidate port is fenced. A restart must preserve the fence."""
    try:
        DEPLOY_PENDING.lstat()
    except FileNotFoundError:
        return False
    except OSError:
        # An unreadable release directory is not permission to write.
        return True
    return True


def storage_mode():
    """Systemd loads rds.env for web services, but not for a shell or checker."""
    mode = os.getenv("GRIGO_STORAGE", "sqlite")
    if mode != "rds":
        try:
            RDS_REQUIRED.lstat()
        except FileNotFoundError:
            return mode
        raise RuntimeError("RDS cutover is active. Load both alpha.env and rds.env.")
    return mode


@contextmanager
def maintenance_lock(*, migrating=False):
    """Keep a checker or offline recovery from starting during --apply."""
    if not migrating:
        storage_mode()
        if sys.platform != "linux" or not DATA_ROOT.exists():
            # Development machines without the EC2 state directory.
            yield
            return
    elif sys.platform != "linux":
        raise RuntimeError("Cutover requires the EC2 host")
    import fcntl

    # Lock the existing directory inode without creating a writable control file.
    directory = os.open(DATA_ROOT, os.O_RDONLY | os.O_DIRECTORY)
    try:
        try:
            fcntl.flock(directory, (fcntl.LOCK_EX if migrating else fcntl.LOCK_SH) | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("Migration and maintenance cannot run concurrently") from None
        yield
    finally:
        os.close(directory)
