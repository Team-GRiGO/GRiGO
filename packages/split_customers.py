"""Scoped customer sign-in settings for the disposable three-database exercise."""

from fastapi import HTTPException

from packages.split_runtime import active_page, configured, session


def _open(raw, site):
    row = raw.execute("SELECT is_open FROM grigo_customers.settings WHERE site=%s", (site,)).fetchone()
    return bool(row and row[0])


def accepting(site, *, owner=False):
    """Existing sessions follow the login switch even while the page is offline.

    Members can still view and cancel their own bookings. New sign-ins check
    publication in admit() and new bookings check it in booking.reserve().
    """
    if not configured("customers", owner=owner):
        return False
    with session(site, "customers", owner=owner) as raw:
        return _open(raw, site)


def admit(site):
    if not configured("customers", owner=False):
        raise HTTPException(403, "login is closed")
    with session(site, "customers", owner=False) as raw:
        if not active_page(raw, site):
            raise HTTPException(404, "no public page")
        if not _open(raw, site):
            raise HTTPException(403, "login is closed")


def update(site, opened):
    with session(site, "customers", owner=True) as raw:
        if not opened:
            # The owner cannot query bookings or member names. Only the
            # tenant-scoped answer is granted by the booking schema.
            row = raw.execute("SELECT required FROM grigo_booking.login_required").fetchone()
            if row is None or row[0] is not False:
                raise HTTPException(409, "BOOKING_NEEDS_LOGIN")
        raw.execute(
            "INSERT INTO grigo_customers.settings (site,is_open) VALUES (%s,%s) "
            "ON CONFLICT (site) DO UPDATE SET is_open=EXCLUDED.is_open",
            (site, opened),
        )
