import sqlite3

import pytest

from infra.smoke.inventory_sqlite import inventory, main


def test_inventory_hides_unknown_kinds_and_record_values(tmp_path, monkeypatch, capsys):
    path = tmp_path / "mock.sqlite"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE records(site text,kind text,id text,data text)")
        conn.executemany("INSERT INTO records VALUES (?,?,?,?)", [
            ("s", "job", "secret-id", "secret-prompt"),
            ("s", "job-lease", "secret-id", "secret-lease"),
            ("studio", "personal-site", "secret-id", "secret-site"),
            ("s", "private-unknown-kind", "id", "value"),
        ])
        conn.execute("CREATE TABLE logins(value text)")
        conn.execute("INSERT INTO logins VALUES ('secret-session')")
        conn.execute("CREATE TABLE submissions(answers text)")
        conn.execute("INSERT INTO submissions VALUES ('secret-answer')")
        conn.execute("CREATE TABLE bookings(answers text)")
        conn.execute("INSERT INTO bookings VALUES ('secret-name')")
    monkeypatch.setattr("sys.argv", ["inventory_sqlite.py", str(path)])
    assert main() == 0
    output = capsys.readouterr().out
    assert "job: 1" in output
    assert "job-lease: 1" in output
    assert "personal-site: 1" in output
    assert "unknown record kinds: 1" in output
    assert "login/state rows: 1" in output
    assert "submission rows: 1" in output
    assert "booking rows: 1" in output
    assert all(secret not in output for secret in ("secret-id", "secret-prompt", "secret-lease", "secret-session", "secret-answer", "secret-name", "secret-site", "private-unknown-kind"))


def test_missing_file_does_not_create_database(tmp_path):
    missing = tmp_path / "missing.sqlite"
    with pytest.raises(ValueError):
        inventory(missing)
    assert not missing.exists()
