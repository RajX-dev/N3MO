# Copyright (C) 2026 Raj shekhar
#
# This file is part of N3MO.
# N3MO is licensed under the GNU Affero General Public License v3.0 (AGPL-3.0-or-later).
# You may obtain a copy of the License at
# https://www.gnu.org/licenses/agpl-3.0.html

import json
import os
import subprocess
import sys
import uuid

import pytest

from n3mo.cli import cli
from n3mo.core.database import (
    delete_file_index,
    ensure_project,
    get_connection,
    get_db_backend,
    get_file_hashes,
    get_registered_backends,
    get_sqlite_path,
    register_storage_backend,
    release_connection,
    upsert_file_hash,
    use_db_backend,
    use_sqlite_target,
)
from n3mo.core.graph_queries import (
    fetch_blast_radius_rows,
    fetch_cli_blast_radius_rows,
    fetch_project_id,
)
from n3mo.core.run_indexer import run_indexer_for_path
from n3mo.mcp.mcp_server import handle_call_tool


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def sqlite_env(monkeypatch, tmp_path):
    """Force zero-Docker SQLite backend in an isolated repository directory."""
    monkeypatch.setenv("N3MO_DB_BACKEND", "sqlite")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("POSTGRES_HOST", raising=False)
    monkeypatch.delenv("N3MO_SQLITE_PATH", raising=False)
    monkeypatch.setenv("TARGET_CODE_DIR", str(tmp_path))
    return tmp_path


def test_default_backend_is_sqlite_without_postgres_env(monkeypatch):
    monkeypatch.delenv("N3MO_DB_BACKEND", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("POSTGRES_HOST", raising=False)
    assert get_db_backend() == "sqlite"


def test_sqlite_schema_hashing_and_dot_gitignore(sqlite_env):
    repo_dir = str(sqlite_env)
    with use_db_backend("sqlite"), use_sqlite_target(repo_dir):
        project_id = ensure_project("sqlite-test", repo_dir)
        assert project_id

        db_file = get_sqlite_path(repo_dir)
        assert os.path.exists(db_file)
        assert os.path.exists(os.path.join(os.path.dirname(db_file), ".gitignore"))

        upsert_file_hash(project_id, "app.py", "sha_abc")
        hashes = get_file_hashes(project_id)
        assert hashes == {"app.py": "sha_abc"}

        delete_file_index(project_id, "app.py")
        assert get_file_hashes(project_id) == {}


def test_sqlite_incremental_indexing_and_pruning(sqlite_env):
    file_a = sqlite_env / "file_a.py"
    file_b = sqlite_env / "file_b.py"
    file_a.write_text("def core_fn():\n    return 'A'\n", encoding="utf-8")
    file_b.write_text(
        "from file_a import core_fn\n\ndef caller_fn():\n    return core_fn()\n",
        encoding="utf-8",
    )

    ok, msg = run_indexer_for_path(str(sqlite_env), backend="sqlite", quiet=True)
    assert ok is True
    assert "Indexed:   2 files" in msg

    # No-op incremental run skips both files
    ok2, msg2 = run_indexer_for_path(str(sqlite_env), backend="sqlite", quiet=True)
    assert ok2 is True
    assert "Skipped:   2 files" in msg2

    # Remove file_b and confirm DB prunes it
    file_b.unlink()
    ok3, _ = run_indexer_for_path(str(sqlite_env), backend="sqlite", quiet=True)
    assert ok3 is True

    with use_db_backend("sqlite"), use_sqlite_target(str(sqlite_env)):
        conn = get_connection(target_dir=str(sqlite_env))
        try:
            with conn.cursor() as cur:
                pid = fetch_project_id(cur, str(sqlite_env), conn=conn)
                assert pid is not None
                hashes = get_file_hashes(pid)
                assert "file_b.py" not in hashes
                assert "file_a.py" in hashes
        finally:
            release_connection(conn)


def test_sqlite_scope_aware_call_resolution_and_cycle_guard(sqlite_env):
    src = sqlite_env / "src"
    src.mkdir()
    (src / "utils_a.py").write_text("def hello():\n    return 'a'\n", encoding="utf-8")
    (src / "utils_b.py").write_text("def hello():\n    return 'b'\n", encoding="utf-8")
    (src / "main.py").write_text(
        "from utils_a import hello\n\ndef run():\n    return hello()\n",
        encoding="utf-8",
    )

    ok, _ = run_indexer_for_path(str(sqlite_env), backend="sqlite", quiet=True)
    assert ok is True

    with use_db_backend("sqlite"), use_sqlite_target(str(sqlite_env)):
        conn = get_connection(target_dir=str(sqlite_env))
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT s.file_path, s.name
                    FROM calls c
                    JOIN symbols s ON c.resolved_symbol_id = s.id
                    WHERE c.call_name = 'hello'
                    """
                )
                row = cur.fetchone()
                assert row is not None
                assert "utils_a.py" in row[0].replace("\\", "/")
                assert "utils_b.py" not in row[0].replace("\\", "/")

                # Test recursive CTE cycle guard on cyclic call pair
                pid = fetch_project_id(cur, str(sqlite_env), conn=conn)
                id_a = str(uuid.uuid4())
                id_b = str(uuid.uuid4())
                cur.execute(
                    "INSERT INTO symbols (id, project_id, name, file_path, kind, start_line) VALUES (?, ?, ?, ?, ?, ?)",
                    (id_a, pid, "cyc_a", "cyc.py", "FUNCTION", 1),
                )
                cur.execute(
                    "INSERT INTO symbols (id, project_id, name, file_path, kind, start_line) VALUES (?, ?, ?, ?, ?, ?)",
                    (id_b, pid, "cyc_b", "cyc.py", "FUNCTION", 5),
                )
                cur.execute(
                    "INSERT INTO calls (id, project_id, source_symbol_id, call_name, line_number, resolved_symbol_id) VALUES (?, ?, ?, ?, ?, ?)",
                    (str(uuid.uuid4()), pid, id_a, "cyc_b", 2, id_b),
                )
                cur.execute(
                    "INSERT INTO calls (id, project_id, source_symbol_id, call_name, line_number, resolved_symbol_id) VALUES (?, ?, ?, ?, ?, ?)",
                    (str(uuid.uuid4()), pid, id_b, "cyc_a", 6, id_a),
                )
                conn.commit()

                rows = fetch_blast_radius_rows(cur, id_a, max_depth=5, conn=conn)
                cli_rows = fetch_cli_blast_radius_rows(cur, id_a, depth=5, conn=conn)
                assert len(rows) >= 1
                assert len(cli_rows) >= 1
        finally:
            release_connection(conn)


def test_cli_diff_and_impact_json_zero_docker(sqlite_env, monkeypatch, capsys):
    def git(*args):
        return subprocess.run(
            ["git", *args],
            cwd=str(sqlite_env),
            check=True,
            capture_output=True,
            text=True,
        )

    git("init")
    git("config", "user.name", "N3MO Test")
    git("config", "user.email", "test@n3mo.dev")

    core_py = sqlite_env / "core.py"
    api_py = sqlite_env / "api.py"
    core_py.write_text("def compute_price(x):\n    return x * 2\n", encoding="utf-8")
    api_py.write_text(
        "from core import compute_price\n\ndef checkout():\n    return compute_price(10)\n",
        encoding="utf-8",
    )
    git("add", ".")
    git("commit", "-m", "base")
    base_sha = git("rev-parse", "HEAD").stdout.strip()

    # Modify compute_price without manually pre-running `n3mo index`
    core_py.write_text("def compute_price(x):\n    return x * 3\n", encoding="utf-8")
    git("add", "core.py")
    git("commit", "-m", "change compute_price")

    # Verify CLI diff outputs clean v1 JSON even on first auto-index run
    monkeypatch.setattr(
        sys,
        "argv",
        ["n3mo", "diff", base_sha, "--head", "HEAD", "--target-dir", str(sqlite_env), "--format", "json"],
    )
    cli.main()
    diff_out = json.loads(capsys.readouterr().out)
    assert diff_out["schema_version"] == "1.0"
    assert diff_out["backend"] == "sqlite"
    assert diff_out["summary"]["changed_symbols"] == 1
    assert diff_out["summary"]["direct_callers"] >= 1
    assert any(s["name"] == "compute_price" for s in diff_out["symbols"])

    # Verify CLI impact outputs clean v1 JSON
    monkeypatch.setattr(
        sys,
        "argv",
        ["n3mo", "impact", "compute_price", "--target-dir", str(sqlite_env), "--format", "json"],
    )
    cli.main()
    impact_out = json.loads(capsys.readouterr().out)
    assert impact_out["schema_version"] == "1.0"
    assert impact_out["target"]["name"] == "compute_price"
    assert impact_out["total_impacted"] >= 1
    assert any(c["source"] == "checkout" for c in impact_out["callers"])


@pytest.mark.anyio
async def test_mcp_tools_end_to_end_on_sqlite(sqlite_env):
    (sqlite_env / "utils.py").write_text("def greet(name):\n    return f'hi {name}'\n", encoding="utf-8")
    (sqlite_env / "app.py").write_text(
        "from utils import greet\n\ndef handler():\n    return greet('n3mo')\n",
        encoding="utf-8",
    )

    idx_res = await handle_call_tool("n3mo_index", {"project_path": str(sqlite_env)})
    assert "Success: Indexed workspace" in idx_res[0].text

    search_res = await handle_call_tool(
        "n3mo_search_symbol",
        {"symbol_name": "greet", "project_path": str(sqlite_env)},
    )
    assert "greet" in search_res[0].text
    assert "utils.py" in search_res[0].text

    blast_res = await handle_call_tool(
        "n3mo_get_blast_radius",
        {"symbol_name": "greet", "project_path": str(sqlite_env)},
    )
    assert "handler" in blast_res[0].text
    assert "```mermaid" in blast_res[0].text

    deps_res = await handle_call_tool(
        "n3mo_get_dependencies",
        {"symbol_name": "handler", "project_path": str(sqlite_env)},
    )
    assert "greet" in deps_res[0].text

    file_res = await handle_call_tool(
        "n3mo_get_file_symbols",
        {"file_path": "app.py", "project_path": str(sqlite_env)},
    )
    assert "handler" in file_res[0].text


def test_storage_backend_plugin_registration():
    class _DummyConn:
        backend = "dummy_plugin"

    class _DummyBackend:
        def __init__(self):
            self.released = False

        def get_connection(self, target_dir=None):
            return _DummyConn()

        def release_connection(self, conn):
            self.released = True

    plugin = _DummyBackend()
    register_storage_backend("dummy_plugin", plugin)
    assert "dummy_plugin" in get_registered_backends()

    with use_db_backend("dummy_plugin"):
        assert get_db_backend() == "dummy_plugin"
        conn = get_connection()
        assert conn.backend == "dummy_plugin"
        release_connection(conn)
        assert plugin.released is True
