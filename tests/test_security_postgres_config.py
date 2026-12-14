# Copyright (C) 2026 Raj shekhar
#
# This file is part of N3MO.
# N3MO is licensed under the GNU Affero General Public License v3.0 (AGPL-3.0-or-later).
# You may obtain a copy of the License at
# https://www.gnu.org/licenses/agpl-3.0.html

import os
import pytest

from n3mo.core import database as db


def test_compose_files_bind_loopback_and_require_password():
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for rel_path in ("docker-compose.yml", os.path.join("n3mo", "docker-compose.yml")):
        full_path = os.path.join(repo_root, rel_path)
        with open(full_path, "r", encoding="utf-8") as f:
            content = f.read()

        assert '"127.0.0.1:5432:5432"' in content
        assert '"5432:5432"' not in content.replace('"127.0.0.1:5432:5432"', "")
        assert "POSTGRES_PASSWORD: n3mo" not in content
        assert "PGPASSWORD: n3mo" not in content
        assert "${POSTGRES_PASSWORD:?" in content


def test_get_pool_rejects_missing_password(monkeypatch, tmp_path):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("POSTGRES_PASSWORD", raising=False)
    monkeypatch.setattr(db, "get_postgres_env_path", lambda: str(tmp_path / "missing.env"))
    monkeypatch.chdir(tmp_path)
    db.reset_pool()

    if not db.HAS_PSYCOPG2:
        pytest.skip("psycopg2 not installed")

    with pytest.raises(db.DatabaseConnectionError, match="POSTGRES_PASSWORD is not set"):
        db.get_pool()


def test_ensure_postgres_env_generates_random_password(monkeypatch, tmp_path):
    env_file = tmp_path / ".n3mo" / "postgres.env"
    monkeypatch.delenv("POSTGRES_PASSWORD", raising=False)
    monkeypatch.setattr(db, "get_postgres_env_path", lambda: str(env_file))
    monkeypatch.chdir(tmp_path)

    path, pw = db.ensure_postgres_env()
    assert path == str(env_file)
    assert len(pw) == 64
    assert pw != "n3mo"
    assert db.load_postgres_password() == pw

    # Calling again reuses the persisted password instead of overwriting
    path2, pw2 = db.ensure_postgres_env()
    assert path2 == path
    assert pw2 == pw
