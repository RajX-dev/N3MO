import json
from unittest.mock import patch

from n3mo.core.core_engine import build_diff_impact_report, select_impacted_tests
from n3mo.core.database import get_connection, release_connection, use_db_backend, use_sqlite_target
from n3mo.core.run_indexer import run_indexer_for_path


def test_resolver_mro_super_submodule_typed_and_no_builtin_phantom(tmp_path):
    repo = tmp_path / "app_repo"
    (repo / "pkg").mkdir(parents=True)
    (repo / "other").mkdir(parents=True)

    (repo / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "pkg" / "helpers.py").write_text(
        "def sub_helper():\n    return 42\n",
        encoding="utf-8",
    )
    (repo / "other" / "noise.py").write_text(
        "class Noise:\n"
        "    def super(self):\n        return 0\n"
        "    def set(self):\n        return 0\n"
        "    def dispatch(self):\n        return 0\n",
        encoding="utf-8",
    )
    (repo / "pkg" / "base.py").write_text(
        "class BaseView:\n"
        "    def dispatch(self):\n        return 'base'\n"
        "    def helper_method(self):\n        return 'mro'\n",
        encoding="utf-8",
    )
    (repo / "pkg" / "views.py").write_text(
        "from pkg import helpers\n"
        "from pkg.base import BaseView\n\n"
        "class Client:\n"
        "    def ping(self):\n        return 'pong'\n\n"
        "class ChildView(BaseView):\n"
        "    def __init__(self):\n"
        "        self.client = Client()\n"
        "    def dispatch(self):\n"
        "        super().dispatch()\n"
        "        self.helper_method()\n"
        "        self.client.ping()\n"
        "        helpers.sub_helper()\n"
        "        s = set()\n"
        "        return s\n",
        encoding="utf-8",
    )
    (repo / "web.js").write_text(
        "function renderItems(arr) {\n"
        "  return set(arr);\n"
        "}\n",
        encoding="utf-8",
    )

    ok, msg = run_indexer_for_path(str(repo), backend="sqlite", quiet=True)
    assert ok, msg

    with use_db_backend("sqlite"), use_sqlite_target(str(repo)):
        conn = get_connection(target_dir=str(repo))
        try:
            with conn.cursor() as cur:
                rows = cur.execute(
                    """
                    SELECT src.name, c.call_name, tgt.file_path, tgt.name
                    FROM calls c
                    JOIN symbols src ON c.source_symbol_id = src.id
                    LEFT JOIN symbols tgt ON c.resolved_symbol_id = tgt.id
                    """
                ).fetchall()
        finally:
            release_connection(conn)

    resolved = {(src, cname): (tfile.replace("\\", "/"), tname) for src, cname, tfile, tname in rows if tname}

    # Inherited self.helper_method() -> BaseView.helper_method (not unrelated Noise!)
    assert resolved[("dispatch", "self.helper_method")] == ("pkg/base.py", "helper_method")
    # super().dispatch() -> BaseView.dispatch (not ChildView.dispatch or Noise.dispatch)
    assert resolved[("dispatch", "super().dispatch")] == ("pkg/base.py", "dispatch")
    # Submodule import `from pkg import helpers` -> helpers.sub_helper()
    assert resolved[("dispatch", "helpers.sub_helper")] == ("pkg/helpers.py", "sub_helper")
    # Typed self.client = Client() -> self.client.ping() -> Client.ping
    assert resolved[("dispatch", "self.client.ping")] == ("pkg/views.py", "ping")

    # Python builtin set() and JS set() must NEVER resolve to Noise.set
    assert ("dispatch", "set") not in resolved
    assert ("renderItems", "set") not in resolved


def test_select_impacted_tests_precision_docs_helpers_and_conftest(tmp_path):
    repo = tmp_path / "sel_repo"
    (repo / "app").mkdir(parents=True)
    (repo / "tests").mkdir(parents=True)

    (repo / "app" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "app" / "auth.py").write_text("def verify_token(tok):\n    return tok == 'ok'\n", encoding="utf-8")
    (repo / "app" / "billing.py").write_text("def charge_card(amt):\n    return amt\n", encoding="utf-8")
    (repo / "README.md").write_text("# Demo\n", encoding="utf-8")
    (repo / "tests" / "conftest.py").write_text("# shared fixtures\n", encoding="utf-8")
    (repo / "tests" / "helpers.py").write_text(
        "from app.auth import verify_token\n"
        "def assert_valid(t):\n    assert verify_token(t)\n",
        encoding="utf-8",
    )
    (repo / "tests" / "test_auth.py").write_text(
        "from tests.helpers import assert_valid\n"
        "def test_ok():\n    assert_valid('ok')\n",
        encoding="utf-8",
    )
    (repo / "tests" / "test_billing.py").write_text(
        "from app.billing import charge_card\n"
        "def test_charge():\n    assert charge_card(5) == 5\n",
        encoding="utf-8",
    )

    # 1. Docs-only change -> 0 tests selected
    docs_sel = select_impacted_tests(str(repo), {}, ["README.md"])
    assert docs_sel["selected"] == []
    assert docs_sel["full_suite_recommended"] is False

    # 2. Change in app/auth.py propagates via tests/helpers.py -> tests/test_auth.py ONLY
    auth_impacts = {
        "app/auth.py::verify_token": {
            "name": "verify_token",
            "status": "Modified",
            "file_path": "app/auth.py",
            "line": 1,
            "callers": [],
        }
    }
    auth_sel = select_impacted_tests(str(repo), auth_impacts, ["app/auth.py"])
    assert auth_sel["selected"] == ["tests/test_auth.py"]
    assert auth_sel["full_suite_recommended"] is False
    assert "tests/test_billing.py" not in auth_sel["selected"]

    # 3. Direct edit to test_billing.py selects only test_billing.py
    direct_sel = select_impacted_tests(str(repo), {}, ["tests/test_billing.py"])
    assert direct_sel["selected"] == ["tests/test_billing.py"]

    # 4. Global conftest.py edit triggers full suite recommendation
    conf_sel = select_impacted_tests(str(repo), {}, ["tests/conftest.py"])
    assert conf_sel["full_suite_recommended"] is True
    assert set(conf_sel["selected"]) == {"tests/test_auth.py", "tests/test_billing.py"}

    # 5. build_diff_impact_report populates impacted_tests cleanly
    report = build_diff_impact_report(
        auth_impacts,
        "sel_repo",
        changed_files=["app/auth.py"],
        repo_dir=str(repo),
    )
    assert report["impacted_tests"] == ["tests/test_auth.py"]


def test_cli_diff_tests_only_outputs_paths(monkeypatch, tmp_path):
    monkeypatch.setenv("N3MO_DB_BACKEND", "sqlite")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("POSTGRES_HOST", raising=False)
    repo = tmp_path / "cli_repo"
    (repo / "app").mkdir(parents=True)
    (repo / "tests").mkdir(parents=True)
    (repo / "app" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "app" / "calc.py").write_text("def add_nums(a, b):\n    return a + b\n", encoding="utf-8")
    (repo / "tests" / "test_calc.py").write_text(
        "from app.calc import add_nums\ndef test_add():\n    assert add_nums(1, 2) == 3\n",
        encoding="utf-8",
    )
    (repo / "tests" / "test_other.py").write_text("def test_noop():\n    assert True\n", encoding="utf-8")

    ok, msg = run_indexer_for_path(str(repo), backend="sqlite", quiet=True)
    assert ok, msg

    fake_diff = {
        "changed_files": ["app/calc.py"],
        "head_ranges": {"app/calc.py": [(1, 2)]},
        "base_ranges": {"app/calc.py": [(1, 2)]},
        "added_files": set(),
        "deleted_files": set(),
    }

    with patch("n3mo.core.core_engine.parse_diff_hunks", return_value=fake_diff):
        from types import SimpleNamespace
        from io import StringIO
        from contextlib import redirect_stdout
        from n3mo.cli.cli import cmd_diff

        buf = StringIO()
        args = SimpleNamespace(
            target_dir=str(repo),
            postgres=False,
            format="text",
            tests_only=True,
            base_ref="main",
            head="HEAD",
            depth=3,
        )
        with redirect_stdout(buf):
            cmd_diff(args)

        lines = [line.strip() for line in buf.getvalue().splitlines() if line.strip()]
        assert lines == ["tests/test_calc.py"]

        # JSON --tests-only
        buf_json = StringIO()
        args.format = "json"
        with redirect_stdout(buf_json):
            cmd_diff(args)
        payload = json.loads(buf_json.getvalue())
        assert payload["impacted_tests"] == ["tests/test_calc.py"]
        assert payload["test_selection"]["total_tests"] == 2
