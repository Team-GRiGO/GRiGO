import pytest
from fastapi import HTTPException

from packages import modules
from packages.sitespec import Strict


class Body(Strict):
    text: str


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path))
    modules.RECENT.clear()


def test_modules_do_not_share_switch_limit_or_notices():
    with modules.store() as c:
        modules.set_open(c, "forms", "s", True)
        assert modules.accepting(c, "forms", "s")
        assert not modules.accepting(c, "booking", "s")
        # Two modules may use the same id.
        for module in ("forms", "booking"):
            modules.notify(c, module, "s", "1", "2027-01-01")
    for _ in range(modules.PER_SENDER):
        modules.limit("forms", "s", "visitor")
    with pytest.raises(HTTPException):
        modules.limit("forms", "s", "visitor")
    modules.limit("booking", "s", "visitor")

    assert modules.deliver(lambda module, *_: module == "forms") == 1
    sent = []
    assert modules.deliver(lambda module, *_: sent.append(module) or True) == 1
    assert sent == ["booking"]


def test_each_module_has_its_own_setting_with_real_login(monkeypatch):
    monkeypatch.setattr(modules, "real_login", lambda *_: True)
    monkeypatch.setenv("GRIGO_FORWARDED_HOPS", "1")
    monkeypatch.setenv("GRIGO_FORMS", "1")
    assert modules.enabled("forms")
    assert not modules.enabled("booking")


def test_retry_finds_the_first_record_of_its_own_table_and_site():
    digest = modules.digest_of(Body(text="a"))
    with modules.store() as c:
        c.execute("CREATE TABLE booked (site TEXT, id TEXT, request_key TEXT, digest TEXT, created TEXT)")
        c.execute("INSERT INTO booked VALUES ('s','1','k',?,'now')", (digest,))
        assert modules.earlier(c, "booked", "s", "k", digest) == ("1", "now")
        assert modules.earlier(c, "booked", "other", "k", digest) is None
        with pytest.raises(HTTPException) as error:
            modules.earlier(c, "booked", "s", "k", modules.digest_of(Body(text="b")))
    assert error.value.status_code == 409
