import json
import os
import sqlite3
import subprocess
import sys

import pytest

from n3mo.core.core_engine import build_diff_impact_report, select_impacted_tests
from n3mo.core.coverage_ingestor import (
    compress_line_ranges,
    ingest_coverage_file,
    load_coverage_entries,
    numbits_to_lines,
    parse_coverage_context,
    ranges_intersect,
)
from n3mo.core.database import get_connection, release_connection, use_db_backend, use_sqlite_target
from n3mo.core.run_indexer import run_indexer_for_path


def test_numbits_and_line_ranges_parity():
    from coverage.numbits import nums_to_numbits  # type: ignore[import-not-found]

    nums = [1, 2, 3, 7, 8, 9, 42, 105, 106, 255]
    blob = nums_to_numbits(nums)
    assert numbits_to_lines(blob) == nums

    ranges = compress_line_ranges(nums)
    assert ranges == [[1, 3], [7, 9], [42, 42], [105, 106], [255, 255]]
    assert ranges_intersect(ranges, [(40, 41)], pad=2) is True
    assert ranges_intersect(ranges, [(50, 60)], pad=2) is False


def test_parse_coverage_context_variants(tmp_path):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_alpha.py").write_text("def test_x(): pass\n", encoding="utf-8")

    assert parse_coverage_context("tests/test_alpha.py::TestA::test_x|run", str(tmp_path)) == "tests/test_alpha.py"
    assert parse_coverage_context("tests\\test_alpha.py::test_x[p1]|setup", str(tmp_path)) == "tests/test_alpha.py"
    assert parse_coverage_context("tests.test_alpha.TestA.test_x", str(tmp_path)) == "tests/test_alpha.py"
    assert parse_coverage_context("", str(tmp_path)) is None


def test_coverage_arc_and_json_ingestion(tmp_path):
    repo = tmp_path / "arc_repo"
    (repo / "app").mkdir(parents=True)
    (repo / "tests").mkdir(parents=True)
    (repo / "app" / "core.py").write_text("def f():\n    return 1\n", encoding="utf-8")
    (repo / "tests" / "test_core.py").write_text("def test_f(): pass\n", encoding="utf-8")

    # 1. Synthetic branch-coverage SQLite (.coverage with arc table, empty line_bits)
    cov_db = repo / ".coverage"
    conn = sqlite3.connect(str(cov_db))
    conn.executescript(
        """
        CREATE TABLE file (id integer primary key, path text);
        CREATE TABLE context (id integer primary key, context text);
        CREATE TABLE line_bits (file_id integer, context_id integer, numbits blob);
        CREATE TABLE arc (file_id integer, context_id integer, fromno integer, tono integer);
        """
    )
    conn.execute("INSERT INTO file VALUES (1, ?)", (str(repo / "app" / "core.py"),))
    conn.execute("INSERT INTO context VALUES (1, 'tests/test_core.py::test_f|run')")
    conn.execute("INSERT INTO arc VALUES (1, 1, 1, 2)")
    conn.commit()
    conn.close()

    rows = load_coverage_entries(str(cov_db), str(repo))
    assert len(rows) == 1
    assert rows[0][0] == "app/core.py"
    assert rows[0][1] == "tests/test_core.py"
    assert json.loads(rows[0][3]) == [[1, 2]]

    # 2. coverage.json --show-contexts format
    cov_json = repo / "coverage.json"
    cov_json.write_text(
        json.dumps(
            {
                "files": {
                    "app/core.py": {
                        "contexts": {
                            "1": ["tests/test_core.py::test_f|run"],
                            "2": ["tests/test_core.py::test_f|run", ""],
                        }
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    json_rows = load_coverage_entries(str(cov_json), str(repo))
    assert len(json_rows) == 1
    assert json.loads(json_rows[0][3]) == [[1, 2]]

    with pytest.raises(FileNotFoundError):
        load_coverage_entries(str(repo / "missing.cov"), str(repo))


def test_real_pytest_cov_dynamic_selection_catches_registry_dispatch(tmp_path):
    """End-to-end test: dynamic getattr/dict dispatch missed by AST is caught by .coverage."""
    repo = tmp_path / "dyn_repo"
    (repo / "app").mkdir(parents=True)
    (repo / "tests").mkdir(parents=True)

    (repo / "app" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "app" / "handlers.py").write_text(
        "def run_alpha(x):\n"
        "    return x + 10\n",
        encoding="utf-8",
    )
    (repo / "app" / "router.py").write_text(
        "import importlib\n\n"
        "def dispatch_dynamic(name, val):\n"
        "    mod = importlib.import_module('app.handlers')\n"
        "    fn = getattr(mod, name)\n"
        "    return fn(val)\n",
        encoding="utf-8",
    )
    (repo / "tests" / "test_dynamic.py").write_text(
        "from app.router import dispatch_dynamic\n\n"
        "def test_dyn():\n"
        "    assert dispatch_dynamic('run_alpha', 5) == 15\n",
        encoding="utf-8",
    )
    (repo / "tests" / "test_unrelated.py").write_text(
        "def test_math():\n    assert 2 + 2 == 4\n",
        encoding="utf-8",
    )

    ok, msg = run_indexer_for_path(str(repo), backend="sqlite", quiet=True)
    assert ok, msg

    # Generate real .coverage with dynamic test contexts (isolate from any parent pytest-cov env)
    child_env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("COVERAGE_", "COV_CORE"))
    }
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "--cov=app", "--cov-context=test"],
        cwd=str(repo),
        env=child_env,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr

    stats = ingest_coverage_file(str(repo), cov_file=str(repo / ".coverage"), backend="sqlite")
    assert stats["rows_written"] >= 2
    project_id = stats["project_id"]

    # Simulate an edit on line 2 inside app/handlers.py (`run_alpha`), where static AST
    # sees 0 callers because router.py uses importlib + getattr.
    with use_db_backend("sqlite"), use_sqlite_target(str(repo)):
        report_balanced = build_diff_impact_report(
            {},
            "dyn_repo",
            changed_files=["app/handlers.py"],
            repo_dir=str(repo),
            project_id=project_id,
            head_ranges={"app/handlers.py": [(2, 2)]},
            selection_mode="balanced",
        )
        assert report_balanced["test_selection"]["coverage_backed"] is True
        assert report_balanced["impacted_tests"] == ["tests/test_dynamic.py"]
        assert "coverage:app/handlers.py" in report_balanced["test_selection"]["reasons"]["tests/test_dynamic.py"]

        # Fast mode with coverage still catches test_dynamic and excludes test_unrelated
        sel_fast = select_impacted_tests(
            str(repo),
            {},
            ["app/handlers.py"],
            project_id=project_id,
            head_ranges={"app/handlers.py": [(2, 2)]},
            mode="fast",
        )
        assert sel_fast["selected"] == ["tests/test_dynamic.py"]


def test_jedi_pass_resolves_factory_receiver_and_sets_confidence_tier(tmp_path):
    repo = tmp_path / "jedi_repo"
    (repo / "pkg").mkdir(parents=True)
    (repo / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "pkg" / "service.py").write_text(
        "class AuthService:\n"
        "    def verify_user(self, uid):\n"
        "        return uid > 0\n\n"
        "def make_service() -> AuthService:\n"
        "    return AuthService()\n",
        encoding="utf-8",
    )
    (repo / "pkg" / "handler.py").write_text(
        "from pkg.service import make_service\n\n"
        "def login_flow(uid):\n"
        "    svc = make_service()\n"
        "    return svc.verify_user(uid)\n",
        encoding="utf-8",
    )

    # Without Jedi: svc.verify_user cannot be resolved purely via simple assignment hints
    ok, _ = run_indexer_for_path(str(repo), backend="sqlite", quiet=True, enable_jedi=False)
    assert ok

    with use_db_backend("sqlite"), use_sqlite_target(str(repo)):
        conn = get_connection(target_dir=str(repo))
        try:
            with conn.cursor() as cur:
                row_no_jedi = cur.execute(
                    "SELECT resolved_symbol_id, confidence_tier FROM calls WHERE call_name = 'svc.verify_user'"
                ).fetchone()
        finally:
            release_connection(conn)
    assert row_no_jedi[0] is None

    # With Jedi: svc.verify_user resolves to AuthService.verify_user with confidence_tier == 'JEDI'
    ok2, _ = run_indexer_for_path(str(repo), backend="sqlite", quiet=True, enable_jedi=True)
    assert ok2
    with use_db_backend("sqlite"), use_sqlite_target(str(repo)):
        conn = get_connection(target_dir=str(repo))
        try:
            with conn.cursor() as cur:
                row_jedi = cur.execute(
                    """
                    SELECT tgt.name, c.confidence_tier
                    FROM calls c
                    JOIN symbols tgt ON c.resolved_symbol_id = tgt.id
                    WHERE c.call_name = 'svc.verify_user'
                    """
                ).fetchone()
        finally:
            release_connection(conn)
    assert row_jedi == ("verify_user", "JEDI")


def test_sqlite_legacy_db_auto_migrates_confidence_and_coverage_table(tmp_path):
    repo = tmp_path / "legacy_repo"
    dot = repo / ".n3mo"
    dot.mkdir(parents=True)
    db_file = dot / "n3mo.db"

    # Build a legacy SQLite DB missing calls.confidence_tier and test_line_coverage
    raw = sqlite3.connect(str(db_file))
    raw.executescript(
        """
        CREATE TABLE projects (id TEXT PRIMARY KEY, name TEXT, repo_url TEXT NOT NULL);
        CREATE TABLE symbols (id TEXT PRIMARY KEY, project_id TEXT, name TEXT, file_path TEXT);
        CREATE TABLE calls (id TEXT PRIMARY KEY, project_id TEXT, source_symbol_id TEXT, call_name TEXT NOT NULL, line_number INTEGER, resolved_symbol_id TEXT);
        CREATE TABLE imports (id TEXT PRIMARY KEY, project_id TEXT, file_path TEXT, module TEXT, name TEXT, alias TEXT, resolved_symbol_id TEXT);
        CREATE TABLE files (project_id TEXT, file_path TEXT, sha256 TEXT);
        """
    )
    raw.commit()
    raw.close()

    with use_db_backend("sqlite"), use_sqlite_target(str(repo)):
        conn = get_connection(target_dir=str(repo))
        try:
            with conn.cursor() as cur:
                cols = {r[1] for r in cur.execute("PRAGMA table_info(calls)").fetchall()}
                tables = {
                    r[0]
                    for r in cur.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
                }
        finally:
            release_connection(conn)

    assert "confidence_tier" in cols
    assert "test_line_coverage" in tables
