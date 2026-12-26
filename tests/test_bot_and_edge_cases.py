from contextlib import redirect_stdout
from io import StringIO
import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from n3mo.core.core_engine import (
    N3MO_COMMENT_MARKER,
    format_impact_markdown,
    post_github_comment,
)


def test_bot_signature_break_and_deleted_symbol_risk_verdicts():
    sig_impacts = {
        "n3mo/core/auth.py::verify": {
            "name": "verify",
            "status": "Modified",
            "change_kind": "signature",
            "file_path": "n3mo/core/auth.py",
            "line": 12,
            "callers": [
                {
                    "source": "cmd_diff",
                    "file_path": "n3mo/cli/cli.py",
                    "line": 90,
                    "lines": [90, 95],
                    "depth": 1,
                }
            ],
        }
    }
    md_sig = format_impact_markdown(
        sig_impacts,
        "RajX-dev/N3MO",
        47,
        head_sha="abcdef1234567890",
    )
    assert "Medium risk" in md_sig
    assert "signature change" in md_sig
    assert "https://github.com/RajX-dev/N3MO/blob/abcdef1234567890/n3mo/cli/cli.py#L90" in md_sig
    assert "CLI (`cmd_diff`)" in md_sig

    del_impacts = {
        "n3mo/core/auth.py::legacy_fn": {
            "name": "legacy_fn",
            "status": "Deleted",
            "change_kind": "deleted",
            "file_path": "n3mo/core/auth.py",
            "line": 40,
            "callers": [
                {"source": "main", "file_path": "n3mo/worker.py", "line": 120, "lines": [120], "depth": 1}
            ],
        }
    }
    md_del = format_impact_markdown(del_impacts, "RajX-dev/N3MO", 48)
    assert "High risk" in md_del
    assert "deleted" in md_del


def test_bot_qualifies_colliding_file_stems_and_truncates_safely():
    impacts = {
        "n3mo/core/engine.py::run": {
            "name": "run",
            "status": "Modified",
            "change_kind": "body",
            "file_path": "n3mo/core/engine.py",
            "line": 10,
            "callers": [
                {"source": "helper", "file_path": "n3mo/cli/utils.py", "line": 20, "lines": [20], "depth": 1},
                {"source": "helper", "file_path": "n3mo/core/utils.py", "line": 30, "lines": [30], "depth": 1},
            ],
        }
    }
    md = format_impact_markdown(impacts, "RajX-dev/N3MO", 50)
    assert "cli/utils.helper" in md
    assert "core/utils.helper" in md

    # Large comment safety truncation (< 60,000 chars)
    huge_callers = [
        {
            "source": f"caller_{i}_{'x' * 80}",
            "file_path": f"pkg/mod_{i}/file_{'y' * 60}.py",
            "line": i + 1,
            "lines": [i + 1],
            "depth": 2,
        }
        for i in range(600)
    ]
    huge_impacts = {
        f"pkg/src_{j}.py::fn_{j}": {
            "name": f"fn_{j}",
            "status": "Modified",
            "change_kind": "signature",
            "file_path": f"pkg/src_{j}.py",
            "line": 10,
            "callers": huge_callers[:60],
        }
        for j in range(15)
    }
    huge_md = format_impact_markdown(huge_impacts, "RajX-dev/N3MO", 51)
    assert len(huge_md) <= 60_000
    assert "File-Level Blast Radius Graph" in huge_md


def test_post_github_comment_sticky_patch_vs_post():
    body = f"{N3MO_COMMENT_MARKER}\n## ◈ N3MO Verdict"

    # Case 1: Existing N3MO comment found -> PATCH existing comment
    get_resp = MagicMock()
    get_resp.read.return_value = json.dumps([{"id": 9876, "body": f"old\n{N3MO_COMMENT_MARKER}"}]).encode()
    get_ctx = MagicMock()
    get_ctx.__enter__.return_value = get_resp

    patch_resp = MagicMock()
    patch_resp.read.return_value = json.dumps({"id": 9876}).encode()
    patch_ctx = MagicMock()
    patch_ctx.__enter__.return_value = patch_resp

    with patch.dict("os.environ", {"GITHUB_TOKEN": "ghp_test"}), patch(
        "urllib.request.urlopen", side_effect=[get_ctx, patch_ctx]
    ) as mock_open:
        res = post_github_comment("RajX-dev/N3MO", 47, body)
        assert res == {"status": "updated", "comment_id": 9876}
        req_second = mock_open.call_args_list[1].args[0]
        assert req_second.get_method() == "PATCH"
        assert req_second.full_url.endswith("/issues/comments/9876")

    # Case 2: No existing comment -> POST new comment
    empty_resp = MagicMock()
    empty_resp.read.return_value = json.dumps([]).encode()
    empty_ctx = MagicMock()
    empty_ctx.__enter__.return_value = empty_resp

    post_resp = MagicMock()
    post_resp.read.return_value = json.dumps({"id": 1122}).encode()
    post_ctx = MagicMock()
    post_ctx.__enter__.return_value = post_resp

    with patch.dict("os.environ", {"GITHUB_TOKEN": "ghp_test"}), patch(
        "urllib.request.urlopen", side_effect=[empty_ctx, post_ctx]
    ) as mock_open2:
        res2 = post_github_comment("RajX-dev/N3MO", 47, body)
        assert res2 == {"status": "posted", "comment_id": 1122}
        req_post = mock_open2.call_args_list[1].args[0]
        assert req_post.get_method() == "POST"
        assert req_post.full_url.endswith("/repos/RajX-dev/N3MO/issues/47/comments")


def test_cli_coverage_ingest_json_command(monkeypatch, tmp_path):
    from n3mo.cli.cli import cmd_coverage

    monkeypatch.setenv("N3MO_DB_BACKEND", "sqlite")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("POSTGRES_HOST", raising=False)
    repo = tmp_path / "cli_cov_repo"
    (repo / "app").mkdir(parents=True)
    (repo / "tests").mkdir(parents=True)
    (repo / "app" / "mod.py").write_text("def x(): return 1\n", encoding="utf-8")
    (repo / "tests" / "test_mod.py").write_text("def test_x(): pass\n", encoding="utf-8")

    cov_json = repo / "coverage.json"
    cov_json.write_text(
        json.dumps({"files": {"app/mod.py": {"contexts": {"1": ["tests/test_mod.py::test_x|run"]}}}}),
        encoding="utf-8",
    )

    buf = StringIO()
    args = SimpleNamespace(
        target_dir=str(repo),
        cov_file=str(cov_json),
        format="json",
        postgres=False,
    )
    with redirect_stdout(buf):
        cmd_coverage(args)

    payload = json.loads(buf.getvalue())
    assert payload["rows_written"] == 1
    assert payload["source_files"] == 1
    assert payload["test_files"] == 1
