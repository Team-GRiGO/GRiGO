import os
from packages.local import app_for

app = app_for("control")
role = os.getenv("GRIGO_ROLE", "all")
if role in ("all", "be1"):
    from jobs import router as jobs

    app.include_router(jobs)
if role in ("all", "be2"):
    from releases import router as releases

    app.include_router(releases)
