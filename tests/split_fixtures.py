"""Create separate, disposable role credentials. Never run against an existing service."""
import os
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import make_conninfo
from test_postgres_boundaries import PROTOTYPE, isolated_databases, split_urls  # noqa: F401

from infra.smoke.check_postgres_connection import validate_dsn
from packages import modules


@pytest.fixture(scope="module")
def role_accounts(request):
    base = os.getenv("GRIGO_POSTGRES_INTEGRATION_URL")
    if not base:
        pytest.skip("Requires an isolated disposable PostgreSQL test cluster")
    validate_dsn(base, local=True)
    features = request.module.FEATURES
    roles = ["grigo_" + feature for feature in features]
    created, logins = [], {}
    with psycopg.connect(base, autocommit=True) as admin:
        if admin.execute("SELECT 1 FROM pg_roles WHERE rolname = ANY(%s)", (roles,)).fetchone():
            pytest.skip("Use a disposable cluster without existing test roles")
        try:
            for role in roles:
                admin.execute(sql.SQL("CREATE ROLE {} NOLOGIN NOSUPERUSER NOBYPASSRLS").format(sql.Identifier(role)))
                created.append(role)
            for feature, role in zip(features, roles, strict=True):
                for target in ("sandbox", "live"):
                    login, password = "grigo_t_" + uuid4().hex, uuid4().hex
                    admin.execute(sql.SQL(
                        "CREATE ROLE {} LOGIN NOINHERIT NOSUPERUSER NOBYPASSRLS PASSWORD {} IN ROLE {}"
                    ).format(sql.Identifier(login), sql.Literal(password), sql.Identifier(role)))
                    created.append(login)
                    logins[feature, target] = (login, password)
            yield logins
        finally:
            for role in reversed(created):
                admin.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(role)))


@pytest.fixture(name="connected")
def connections(request, role_accounts, isolated_databases, split_urls, monkeypatch):  # noqa: F811
    base, dbs, _, _ = isolated_databases
    monkeypatch.setattr(modules, "RECENT", {})
    with psycopg.connect(base, autocommit=True) as admin:
        for (feature, target), (login, password) in role_accounts.items():
            admin.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(
                sql.Identifier(dbs[target]), sql.Identifier(login)
            ))
            monkeypatch.setenv(
                f"GRIGO_TEST_{feature.upper()}_{target.upper()}_URL",
                make_conninfo(base, dbname=dbs[target], user=login, password=password),
            )
    for target in ("sandbox", "live"):
        with psycopg.connect(split_urls[target]) as db:
            for file in request.module.GRANTS:
                db.execute((PROTOTYPE / file).read_text(encoding="utf8"))
    return split_urls
