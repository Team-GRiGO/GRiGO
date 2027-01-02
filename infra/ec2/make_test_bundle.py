"""Build a secret-free backend test archive from an explicit file allowlist."""

import hashlib
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / "dist" / "grigo-ec2-test-v2.zip"
FILES = (
    ".python-version",
    "pyproject.toml",
    "uv.lock",
    "fixtures/demo.json",
    "apps/control-api/main.py",
    "apps/control-api/support_chat.py",
    "apps/control-api/support_requests.py",
    "apps/control-api/admin.py",
    "apps/control-api/usage.py",
    "apps/control-api/conversions.py",
    "apps/control-api/aws_costs.py",
    "apps/control-api/traffic.py",
    "apps/control-api/incidents.py",
    "apps/control-api/files.py",
    "apps/control-api/jobs.py",
    "apps/control-api/marketplace.py",
    "apps/control-api/creator_admin.py",
    "apps/control-api/ordering.py",
    "apps/control-api/releases.py",
    "apps/control-api/submissions.py",
    "apps/control-api/customers.py",
    "apps/control-api/booking.py",
    "apps/control-api/catalog_items.py",
    "apps/control-api/voice.py",
    "apps/runtime-api/runtime.py",
    "packages/__init__.py",
    "packages/local.py",
    "packages/cutover.py",
    "packages/usage.py",
    "packages/costs.py",
    "packages/aws_costs.py",
    "packages/conversions.py",
    "packages/traffic.py",
    "packages/generation.py",
    "packages/job_runs.py",
    "packages/marketplace.py",
    "packages/creator.py",
    "packages/admin_cognito.py",
    "packages/operator_audit.py",
    "packages/admin_login.py",
    "packages/login.py",
    "packages/workspaces.py",
    "packages/domains.py",
    "packages/section_images.py",
    "packages/edge_recovery.py",
    "packages/publish_assets.py",
    "packages/stock_photos.py",
    "apps/control-api/sites.py",
    "packages/oauth.py",
    "packages/release_delivery.py",
    "packages/sitespec/__init__.py",
    "packages/visits.py",
    "packages/incidents.py",
    "packages/forms.py",
    "packages/customers.py",
    "packages/booking.py",
    "packages/catalog.py",
    "packages/voice.py",
    "packages/modules.py",
    "packages/orders.py",
    "packages/page_links.py",
    "workers/ai/provider.py",
    "workers/ai/edit.py",
    "workers/ai/form.py",
    "workers/ai/sessions.py",
    "workers/ai/voice.py",
    "workers/ai/questions.py",
    "workers/ai/sections/__init__.py",
    "workers/ai/sections/legacy.py",
    "infra/ec2/run_local_test.sh",
)


def main():
    OUTPUT.parent.mkdir(exist_ok=True)
    with ZipFile(OUTPUT, "x", compression=ZIP_DEFLATED) as archive:
        for name in FILES:
            archive.write(ROOT / name, arcname=name)
    print("Created:", OUTPUT)
    print("SHA256:", hashlib.sha256(OUTPUT.read_bytes()).hexdigest())
    print("Contains only explicitly listed backend files. No .env or database files.")


if __name__ == "__main__":
    main()
