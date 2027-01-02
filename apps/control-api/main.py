import os

from fastapi import APIRouter
from support_chat import router as support_chat

from packages.local import app_for, trial_available

app = app_for("control")
app.include_router(support_chat)
role = os.getenv("GRIGO_ROLE", "all")
if role in ("all", "be1"):
    from jobs import router as jobs

    app.include_router(jobs)
    from marketplace import router as marketplace

    app.include_router(marketplace)
    from files import router as files

    app.include_router(files)
    from submissions import router as submissions

    app.include_router(submissions)
    from customers import router as customers

    app.include_router(customers)
    if trial_available("GRIGO_TRIAL_BRIEFING", "trial_briefing"):
        from trial_briefing import router as trial_briefing

        app.include_router(trial_briefing)
    from booking import router as booking

    app.include_router(booking)
    from catalog_items import router as catalog_items

    app.include_router(catalog_items)
    from ordering import router as ordering

    app.include_router(ordering)
    from voice import router as voice

    app.include_router(voice)

    if trial_available("GRIGO_TRIAL_PAYMENTS", "packages.trial_checkout"):
        from packages.trial_checkout import management

        app.include_router(management)
if role == "be1":  # the other roles get this with the admin router
    from usage import lifespan

    app.include_router(APIRouter(lifespan=lifespan))
if role in ("all", "be2"):
    from admin import router as admin
    from releases import router as releases

    from packages.login import login_router

    app.include_router(login_router(founder=True))

    if trial_available("GRIGO_TRIAL_DOMAINS", "trial_domains"):
        from trial_domains import router as trial_domains

        app.include_router(trial_domains)

    if trial_available("GRIGO_TRIAL_HOSTING", "trial_hosting"):
        from trial_hosting import router as trial_hosting

        app.include_router(trial_hosting)

    app.include_router(releases)
    app.include_router(admin)

    if trial_available("GRIGO_TRIAL_CONNECTIONS", "packages.trial_integration_api"):
        from packages.trial_integration_api import management as connections

        app.include_router(connections)
