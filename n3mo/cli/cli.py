# Copyright (C) 2026 Raj shekhar
#
# This file is part of N3MO.
# N3MO is licensed under the GNU Affero General Public License v3.0 (AGPL-3.0-or-later).
# You may obtain a copy of the License at
# https://www.gnu.org/licenses/agpl-3.0.html

import json
import sys
import os
import argparse
from n3mo.core.database import (
    delete_project_by_url,
    get_connection,
    get_db_backend,
    release_connection,
    use_db_backend,
    use_sqlite_target,
)
from n3mo.core.graph_queries import (
    fetch_cli_blast_radius_rows,
    fetch_project_id,
    fetch_target_symbols,
)
from n3mo.cli.graph_visualizer import generate_solar_graph_html

from typing import Any

# Try to import the indexer logic
run_indexer_logic: Any = None
try:
    from n3mo.core.run_indexer import main as run_indexer_logic_impl
    run_indexer_logic = run_indexer_logic_impl
except ImportError:
    pass

# ==========================================
# 🛠️ HELPER FUNCTIONS
# ==========================================

def get_code_context(file_path, line_number, context=2):
    if not os.path.exists(file_path):
        return []
    start = max(1, line_number - context)
    end = line_number + context
    results = []
    try:
        with open(file_path, 'r', encoding='utf-8') as f:
            for current_line_num, content in enumerate(f, 1):
                if current_line_num >= start and current_line_num <= end:
                    results.append((current_line_num, content.rstrip()))
                if current_line_num > end:
                    break
    except Exception:
        return []
    return results

# ANSI color codes
R  = "\033[0m"
BOLD = "\033[1m"
DIM  = "\033[2m"
RED  = "\033[38;2;255;85;85m"
AMBER= "\033[38;2;255;189;46m"
BLUE = "\033[38;2;88;166;255m"
CYAN = "\033[38;2;79;212;190m"
GRAY = "\033[38;2;110;118;129m"
WHITE= "\033[38;2;230;237;243m"
BG_DARK = "\033[48;2;13;17;23m"

def print_ascii_tree(results, target_name):
    W = 64
    print()
    print(f"{BG_DARK}{CYAN}{BOLD}  ◈ IMPACT ANALYSIS  {R}")
    print(f"{GRAY}  {'─' * W}{R}")
    print(f"  {WHITE}{BOLD}Target:{R}  {AMBER}{BOLD}{target_name}{R}")
    print(f"{GRAY}  {'─' * W}{R}")

    sorted_results = sorted(results, key=lambda x: (x[3], x[1]))

    direct = [(s, p, line, d, t) for s, p, line, d, t in sorted_results if d == 1]
    ripple = [(s, p, line, d, t) for s, p, line, d, t in sorted_results if d > 1]

    if direct:
        print(f"\n  {RED}{BOLD}◉ Direct Callers{R}  {GRAY}({len(set(r[0] for r in direct))} symbols){R}\n")
        seen_direct = set()
        for source, path, line, depth, target in direct:
            if source in seen_direct:
                continue
            seen_direct.add(source)
            short_path = os.path.basename(path)
            print(f"  {RED}▸{R} {WHITE}{BOLD}{source:<28}{R} {GRAY}{short_path}:{line}{R}")

    if ripple:
        print(f"\n  {BLUE}{BOLD}◎ Ripple Effects{R}  {GRAY}({len(set(r[0] for r in ripple))} symbols){R}\n")
        seen_ripple = set()
        for source, path, line, depth, target in ripple:
            key = (source, path, line)
            if key in seen_ripple:
                continue
            seen_ripple.add(key)
            short_path = os.path.basename(path)
            indent = "    " * (depth - 1)
            print(f"  {BLUE}{indent}╰─▸{R} {CYAN}{source:<26}{R} {GRAY}{short_path}:{line}{R}")

    total = len(set((r[0], r[1], r[2]) for r in sorted_results))
    print(f"\n{GRAY}  {'─' * W}{R}")
    print(f"  {DIM}Total impacted: {WHITE}{total} references{R}  {GRAY}│  depth ≤ {max(r[3] for r in sorted_results)}{R}\n")



# ==========================================
# 🚀 COMMAND: IMPACT
# ==========================================

def _resolve_target_dir(args) -> str:
    raw = getattr(args, "target_dir", None) or os.getenv("TARGET_CODE_DIR") or os.getcwd()
    return os.path.abspath(raw)


def _backend_from_args(args) -> str | None:
    if getattr(args, "postgres", False):
        return "postgres"
    if getattr(args, "sqlite", False):
        return "sqlite"
    return None


def cmd_impact(args):
    W = 64
    target_dir = _resolve_target_dir(args)
    backend_override = _backend_from_args(args)
    output_format = getattr(args, "format", "text")
    symbol_name = args.symbol
    file_filter = args.file if hasattr(args, 'file') else None

    if output_format == "text":
        print()
        print(f"{BG_DARK}{CYAN}{BOLD}  N3MO  {R}{GRAY}  ◈  impact tracker{R}")
        print(f"{GRAY}  {'─' * W}{R}")

    with use_db_backend(backend_override), use_sqlite_target(target_dir):
        conn = get_connection(target_dir=target_dir)
        project_id = None
        try:
            with conn.cursor() as cur:
                project_id = fetch_project_id(
                    cur, target_dir, fallback_name=os.path.basename(target_dir), conn=conn
                )
        finally:
            release_connection(conn)

        if not project_id and get_db_backend(backend_override) == "sqlite":
            from n3mo.core.run_indexer import run_indexer_for_path
            if output_format == "text":
                print(f"  {CYAN}▸{R} No local index found — building SQLite index for {target_dir}...")
            run_indexer_for_path(target_dir, backend="sqlite", quiet=(output_format != "text"))

        conn = get_connection(target_dir=target_dir)
        try:
            with conn.cursor() as cur:
                project_id = fetch_project_id(
                    cur, target_dir, fallback_name=os.path.basename(target_dir), conn=conn
                )
                if not project_id:
                    if output_format == "json":
                        print(json.dumps({"schema_version": "1.0", "error": "No index found", "repo": target_dir}))
                    else:
                        print(f"\n  {RED}✗{R} No index found for this directory. Run `n3mo index` first.\n")
                    return

                targets = fetch_target_symbols(
                    cur,
                    project_id,
                    symbol_name,
                    file_path=file_filter,
                    order_by_call_count=True,
                    limit=1,
                    conn=conn,
                )
                if not targets:
                    if output_format == "json":
                        print(json.dumps({"schema_version": "1.0", "target": symbol_name, "found": False, "callers": []}))
                    else:
                        print(f"\n  {RED}✗{R} Symbol {WHITE}'{symbol_name}'{R} not found in index.\n")
                    return

                target_id, real_name, target_file, target_start_line = targets[0]
                results = fetch_cli_blast_radius_rows(cur, target_id, depth=args.depth, conn=conn)

                if output_format == "json":
                    callers_json = [
                        {
                            "source": source,
                            "file_path": (path or "").replace("\\", "/"),
                            "line": line_no or 0,
                            "depth": d,
                            "target": target_sym,
                        }
                        for source, path, line_no, d, target_sym in results
                    ]
                    payload = {
                        "schema_version": "1.0",
                        "backend": get_db_backend(backend_override),
                        "repo": target_dir,
                        "target": {
                            "name": real_name,
                            "file_path": (target_file or "").replace("\\", "/"),
                            "line": target_start_line or 1,
                        },
                        "depth": args.depth,
                        "total_impacted": len(callers_json),
                        "callers": callers_json,
                    }
                    print(json.dumps(payload, indent=2))
                    return

                print(f"\n  {DIM}Analyzing{R}  {AMBER}{BOLD}{real_name}{R}")
                print(f"  {GRAY}Location: {DIM}{target_file}{R}\n")

                if not results:
                    print(f"  {CYAN}✓{R}  Safe to change — no dependencies found.\n")
                    return
                print_ascii_tree(results, real_name)

                if args.graph:
                    # Auto-detect terminal directory so VS Code links work perfectly
                    base_dir = args.root or target_dir

                    target_full_path = f"{base_dir}/{target_file}".replace("\\", "/") if target_file else ""
                    target_start_line = target_start_line or 1
                    target_code_ctx = get_code_context(target_full_path, target_start_line)

                    nodes_map = {real_name: {"group": 0, "path": target_full_path, "line": target_start_line, "code_context": target_code_ctx}}
                    edges = set()

                    for source, path, line, depth, target_node in results:
                        s_group = depth
                        t_group = max(depth - 1, 0)
                        if target_node == real_name:
                            t_group = 0

                        full_path = ""
                        if path:
                            full_path = f"{base_dir}/{path}".replace("\\", "/")

                        code_ctx = get_code_context(full_path, line)

                        if source not in nodes_map or s_group < nodes_map[source]["group"]:
                            nodes_map[source] = {"group": s_group, "path": full_path, "line": line, "code_context": code_ctx}
                        if target_node not in nodes_map or t_group < nodes_map[target_node]["group"]:
                            nodes_map[target_node] = {"group": t_group, "path": full_path, "line": line, "code_context": code_ctx}
                        edges.add((source, target_node))

                    nodes_set = list(nodes_map.items())
                    filename = generate_solar_graph_html(nodes_set, edges, real_name, args.depth)
                    abs_filename = os.path.abspath(filename)
                    serve_dir = os.path.dirname(abs_filename)
                    serve_file = os.path.basename(abs_filename)
                    url = f"http://127.0.0.1:8080/{serve_file}"

                    print(f"  {CYAN}◈{R}  Graph ready")
                    print(f"  {BOLD}{WHITE}Server:{R}  {BLUE}\033[4m{url}\033[0m{R}")
                    print(f"  {CYAN}◈{R}  Opening browser automatically... Press Ctrl+C to stop server")

                    import subprocess
                    import threading
                    import webbrowser

                    # Bind to 127.0.0.1 to avoid Windows Firewall popups
                    server = subprocess.Popen(
                        [sys.executable, "-m", "http.server", "8080", "--bind", "127.0.0.1"],
                        cwd=serve_dir
                    )

                    # Wait 1.5s for the server to boot, then pop the browser
                    threading.Timer(1.5, lambda: webbrowser.open(url)).start()

                    try:
                        server.wait()
                    except KeyboardInterrupt:
                        server.terminate()
                        print(f"\n  {CYAN}◈{R}  Server stopped.")

        except KeyboardInterrupt:
            print(f"\n  {GRAY}Shutting down…{R}\n")
        except Exception as e:
            if output_format == "json":
                print(json.dumps({"schema_version": "1.0", "error": str(e)}))
            else:
                print(f"\n  {RED}✗  Error:{R} {e}\n")
        finally:
            if conn:
                release_connection(conn)


def cmd_diff(args):
    W = 64
    from n3mo.core.core_engine import (
        build_diff_impact_report,
        format_impact_markdown,
        get_impact_for_changed_files,
        merge_impacts,
        parse_diff_hunks,
    )
    from n3mo.core.run_indexer import run_indexer_for_path

    target_dir = _resolve_target_dir(args)
    backend_override = _backend_from_args(args)
    active_backend = get_db_backend(backend_override)
    output_format = getattr(args, "format", "text")
    tests_only = bool(getattr(args, "tests_only", False))
    selection_mode = getattr(args, "mode", "balanced")
    base_ref = getattr(args, "base_ref", "main")
    head_ref = getattr(args, "head", "HEAD")
    depth = getattr(args, "depth", 3)

    with use_db_backend(backend_override), use_sqlite_target(target_dir):
        conn = get_connection(target_dir=target_dir)
        project_id = None
        try:
            with conn.cursor() as cur:
                project_id = fetch_project_id(
                    cur, target_dir, fallback_name=os.path.basename(target_dir), conn=conn
                )
        finally:
            release_connection(conn)

        if not project_id and active_backend == "sqlite":
            if output_format == "text":
                print(f"  {CYAN}▸{R} Indexing {target_dir} into zero-Docker SQLite...")
            run_indexer_for_path(target_dir, backend="sqlite", quiet=(output_format != "text"))
            conn = get_connection(target_dir=target_dir)
            try:
                with conn.cursor() as cur:
                    project_id = fetch_project_id(
                        cur, target_dir, fallback_name=os.path.basename(target_dir), conn=conn
                    )
            finally:
                release_connection(conn)

        if not project_id:
            msg = f"No index found for '{target_dir}'. Run `n3mo index` first."
            if output_format == "json":
                print(json.dumps({"schema_version": "1.0", "error": msg}))
            else:
                print(f"\n  {RED}✗{R} {msg}\n")
            return

        diff_info = parse_diff_hunks(target_dir, base_ref, head_ref)
        changed_files = diff_info.get("changed_files", [])
        if not changed_files:
            empty_report = build_diff_impact_report(
                {},
                os.path.basename(target_dir),
                base_ref=base_ref,
                head_ref=head_ref,
                changed_files=[],
                backend=active_backend,
                repo_dir=target_dir,
            )
            if tests_only:
                if output_format == "json":
                    print(json.dumps({"impacted_tests": [], "test_selection": empty_report["test_selection"]}, indent=2))
            elif output_format == "json":
                print(json.dumps(empty_report, indent=2))
            elif output_format == "markdown":
                print(empty_report["markdown"])
            else:
                print(f"\n  {CYAN}✓{R}  No code changes detected between '{base_ref}' and '{head_ref}'.\n")
            return

        base_impacts = get_impact_for_changed_files(
            project_id,
            changed_files,
            file_line_ranges=diff_info.get("base_ranges", {}),
            added_files=diff_info.get("added_files", set()),
            deleted_files=diff_info.get("deleted_files", set()),
            is_head=False,
            max_depth=depth,
        )
        head_impacts = get_impact_for_changed_files(
            project_id,
            changed_files,
            file_line_ranges=diff_info.get("head_ranges", {}),
            added_files=diff_info.get("added_files", set()),
            deleted_files=diff_info.get("deleted_files", set()),
            is_head=True,
            max_depth=depth,
        )
        merged = merge_impacts(base_impacts, head_impacts)
        report = build_diff_impact_report(
            merged,
            os.path.basename(target_dir),
            base_ref=base_ref,
            head_ref=head_ref,
            changed_files=changed_files,
            backend=active_backend,
            repo_dir=target_dir,
            project_id=project_id,
            base_ranges=diff_info.get("base_ranges", {}),
            head_ranges=diff_info.get("head_ranges", {}),
            added_files=diff_info.get("added_files", set()),
            selection_mode=selection_mode,
        )

        if tests_only:
            if output_format == "json":
                print(json.dumps({
                    "impacted_tests": report["impacted_tests"],
                    "test_selection": report["test_selection"],
                }, indent=2))
            else:
                for tpath in report["impacted_tests"]:
                    print(tpath)
        elif output_format == "json":
            print(json.dumps(report, indent=2))
        elif output_format == "markdown":
            print(format_impact_markdown(merged, os.path.basename(target_dir), 0, 0, repo_dir=target_dir))
        else:
            W = 64
            print()
            print(f"{BG_DARK}{CYAN}{BOLD}  N3MO  {R}{GRAY}  ◈  diff impact ({base_ref}..{head_ref}){R}")
            print(f"{GRAY}  {'─' * W}{R}")
            sel = report.get("test_selection", {})
            print(f"  Changed symbols: {WHITE}{report['summary']['changed_symbols']}{R}  "
                  f"Direct callers: {AMBER}{report['summary']['direct_callers']}{R}  "
                  f"Total impacted: {RED}{report['summary']['total_impacted_callers']}{R}  "
                  f"Tests: {CYAN}{len(report['impacted_tests'])}/{sel.get('total_tests', 0)}{R}")
            for sym in report["symbols"]:
                print(f"\n  {AMBER}◉{R} {BOLD}{sym['name']}{R} ({sym['status']})  {GRAY}{sym['file_path']}:{sym['line']}{R}")
                if not sym["callers"]:
                    print(f"    {CYAN}✓{R} 0 callers found")
                for c in sym["callers"]:
                    marker = f"{RED}▸{R}" if c["depth"] == 1 else f"{BLUE}╰─▸{R}"
                    print(f"    {marker} {c['source']} {GRAY}{c['file_path']}:{c.get('line', 0)} (depth {c['depth']}){R}")
            if report["impacted_tests"]:
                note = " (full suite recommended due to shared config/fixture edit)" if sel.get("full_suite_recommended") else ""
                print(f"\n  {CYAN}▶{R} {BOLD}Selected Tests ({len(report['impacted_tests'])}/{sel.get('total_tests', 0)}){R}{GRAY}{note}{R}")
                for tpath in report["impacted_tests"][:12]:
                    print(f"    • {tpath}")
                if len(report["impacted_tests"]) > 12:
                    print(f"    {GRAY}...and {len(report['impacted_tests']) - 12} more{R}")
            print()


def cmd_index(args):
    target_dir = _resolve_target_dir(args)
    backend_override = _backend_from_args(args)
    enable_jedi = True if getattr(args, "jedi", False) else None
    cov_file = getattr(args, "cov_file", None)
    if run_indexer_logic:
        from n3mo.core.run_indexer import run_indexer_for_path
        with use_db_backend(backend_override):
            run_indexer_for_path(
                target_dir,
                backend=backend_override,
                enable_jedi=enable_jedi,
                cov_file=cov_file,
            )


def cmd_coverage(args):
    from n3mo.core.coverage_ingestor import ingest_coverage_file

    target_dir = _resolve_target_dir(args)
    backend_override = _backend_from_args(args)
    cov_file = getattr(args, "cov_file", None)
    output_format = getattr(args, "format", "text")
    stats = ingest_coverage_file(target_dir, cov_file=cov_file, backend=backend_override)
    if output_format == "json":
        print(json.dumps(stats, indent=2))
    else:
        print(
            f"\n  {CYAN}✓{R}  Ingested {BOLD}{stats['rows_written']}{R} dynamic coverage rows "
            f"({stats['source_files']} source files → {stats['test_files']} tests) into {stats['backend']}.\n"
        )


def cmd_clean(args):
    target_dir = _resolve_target_dir(args)
    backend_override = _backend_from_args(args)
    with use_db_backend(backend_override), use_sqlite_target(target_dir):
        deleted_name = delete_project_by_url(target_dir)
        if deleted_name:
            print(f"🗑️  Index cleared for project '{deleted_name}'")
        else:
            print(f"⚠️  No index found for {target_dir}")


def cmd_setup(args):
    W = 64
    print()
    print(f"{BG_DARK}{CYAN}{BOLD}  N3MO  {R}{GRAY}  ◈  initial setup{R}")
    print(f"{GRAY}  {'─' * W}{R}")

    if not getattr(args, "postgres", False):
        print(f"  {CYAN}✓{R}  N3MO now runs locally with {BOLD}zero Docker{R} via embedded SQLite (.n3mo/n3mo.db).")
        print("  Run immediately in any repository:")
        print(f"  - {CYAN}n3mo index{R}              Index source files locally")
        print(f"  - {CYAN}n3mo diff main{R}          Analyze PR / branch blast radius")
        print(f"  - {CYAN}n3mo impact <symbol>{R}    Inspect downstream callers")
        print(f"  - {CYAN}n3mo mcp install{R}        Connect Claude Desktop / Cursor\n")
        print(f"  {GRAY}Need container PostgreSQL instead? Run: `n3mo setup --postgres`{R}\n")
        return
    
    # 1. Check if Docker is installed
    import subprocess
    print("  🐳 Validating Docker installation...")
    try:
        res = subprocess.run(["docker", "--version"], capture_output=True, text=True, check=True)
        print(f"  {CYAN}✓{R} Docker is installed: {WHITE}{res.stdout.strip()}{R}")
    except (subprocess.CalledProcessError, FileNotFoundError):
        print(f"\n  {RED}✗{R} {BOLD}Docker not found in system PATH.{R}")
        print("  N3MO requires Docker to run its PostgreSQL (graph storage) automatically.")
        print("\n  👉 Please download and install Docker Desktop:")
        print(f"     {BLUE}\033[4mhttps://www.docker.com/products/docker-desktop/\033[0m")
        print("  👉 Once installed, start Docker Desktop and run: n3mo setup --postgres\n")
        return

    # 2. Check if Docker Daemon is running
    try:
        subprocess.run(["docker", "info"], capture_output=True, text=True, check=True)
        print(f"  {CYAN}✓{R} Docker daemon is running.")
    except (subprocess.CalledProcessError, FileNotFoundError):
        print(f"\n  {RED}✗{R} {BOLD}Docker daemon is not running.{R}")
        print("  Please make sure Docker Desktop is started and active.")
        print("  👉 Once started, run: n3mo setup --postgres\n")
        return

    # 3. Ensure local Postgres credentials exist with a generated random password
    from n3mo.core.database import ensure_postgres_env
    pg_env_path, _ = ensure_postgres_env()
    print(f"  {CYAN}✓{R} PostgreSQL credentials configured in {WHITE}{pg_env_path}{R}")

    # 4. Start Docker services
    from n3mo.core.run_indexer import start_docker_services, wait_for_postgres_and_schema
    print(f"  {CYAN}▸{R} Starting PostgreSQL container...")
    start_docker_services()
    
    # 5. Wait for DB and run Alembic migrations
    print(f"  {CYAN}▸{R} Waiting for PostgreSQL and applying database migrations...")
    with use_db_backend("postgres"):
        ready = wait_for_postgres_and_schema(timeout=25)
    if ready:
        print(f"{GRAY}  {'─' * W}{R}")
        print(f"  {CYAN}🎉{R} {BOLD}{WHITE}N3MO is fully set up and ready to analyze your repositories!{R}")
        print(f"{GRAY}  {'─' * W}{R}")
        print("  Next Steps:")
        print(f"  - Run {CYAN}n3mo index{R} in any project folder to map its dependencies.")
        print(f"  - Run {CYAN}n3mo impact <symbol_name>{R} to see the blast radius of changes.")
        print(f"  - Run {CYAN}n3mo mcp install{R} to register N3MO with Claude Desktop.")
        print()
    else:
        print(f"\n  {RED}✗{R} {BOLD}Setup failed: Database services timed out during boot.{R}")
        print("  Please run `docker ps` to verify container health.\n")


def cmd_mcp(args):
    mcp_cmd = args.mcp_command if hasattr(args, 'mcp_command') else None
    
    if mcp_cmd == "install":
        W = 64
        print()
        print(f"{BG_DARK}{CYAN}{BOLD}  N3MO  {R}{GRAY}  ◈  mcp client registration{R}")
        print(f"{GRAY}  {'─' * W}{R}")
        
        target_dir = args.target_dir or os.getcwd()
        target_dir = os.path.abspath(target_dir)
        import shutil
        import json
        
        # 1. Claude Desktop config path
        appdata = os.environ.get("APPDATA")
        if appdata:
            claude_config_path = os.path.join(appdata, "Claude", "claude_desktop_config.json")
            claude_dir = os.path.dirname(claude_config_path)
            os.makedirs(claude_dir, exist_ok=True)
            
            # Backup existing config if it exists
            if os.path.exists(claude_config_path):
                backup_path = claude_config_path + ".bak"
                try:
                    shutil.copy(claude_config_path, backup_path)
                    print(f"  {CYAN}✓{R} Backed up existing Claude config to: {os.path.basename(backup_path)}")
                except Exception as e:
                    print(f"  {AMBER}⚠️{R} Failed to create backup Claude config: {e}")
                    
            # Read or init config
            config = {"mcpServers": {}}
            if os.path.exists(claude_config_path):
                try:
                    with open(claude_config_path, "r", encoding="utf-8") as f:
                        content = f.read().strip()
                        if content:
                            config = json.loads(content)
                except Exception as e:
                    print(f"  {AMBER}⚠️{R} Failed to parse existing Claude config: {e}. Starting fresh.")
                    
            if "mcpServers" not in config:
                config["mcpServers"] = {}
                
            package_dir = os.path.dirname(os.path.abspath(__file__))
            
            # Configure n3mo server entry
            config["mcpServers"]["n3mo"] = {
                "command": sys.executable,
                "args": ["-m", "n3mo.mcp.mcp_server"],
                "cwd": os.path.dirname(os.path.dirname(package_dir)),
                "env": {
                    "TARGET_CODE_DIR": target_dir
                }
            }
            
            try:
                with open(claude_config_path, "w", encoding="utf-8") as f:
                    json.dump(config, f, indent=2)
                print(f"  {CYAN}✓{R} Claude Desktop configuration updated successfully!")
            except Exception as e:
                print(f"  {RED}✗{R} Failed to write Claude configuration file: {e}")
        else:
            print(f"  {AMBER}⚠️{R} APPDATA environment variable not found. Skipping Claude Desktop setup.")

        # 2. Cursor config path
        user_home = os.path.expanduser("~")
        cursor_config_path = os.path.join(user_home, ".cursor", "mcp.json")
        cursor_dir = os.path.dirname(cursor_config_path)
        os.makedirs(cursor_dir, exist_ok=True)
        
        # Backup Cursor config if it exists
        if os.path.exists(cursor_config_path):
            backup_cursor_path = cursor_config_path + ".bak"
            try:
                shutil.copy(cursor_config_path, backup_cursor_path)
                print(f"  {CYAN}✓{R} Backed up existing Cursor config to: {os.path.basename(backup_cursor_path)}")
            except Exception as e:
                print(f"  {AMBER}⚠️{R} Failed to create backup Cursor config: {e}")
                
        # Read or init Cursor config
        cursor_config = {"mcpServers": {}}
        if os.path.exists(cursor_config_path):
            try:
                with open(cursor_config_path, "r", encoding="utf-8") as f:
                    content = f.read().strip()
                    if content:
                        cursor_config = json.loads(content)
            except Exception as e:
                print(f"  {AMBER}⚠️{R} Failed to parse existing Cursor config: {e}. Starting fresh.")
                
        if "mcpServers" not in cursor_config:
            cursor_config["mcpServers"] = {}
            
        # Configure n3mo server entry for Cursor
        cursor_config["mcpServers"]["n3mo"] = {
            "command": sys.executable,
            "args": ["-m", "n3mo.mcp.mcp_server"],
            "env": {
                "TARGET_CODE_DIR": target_dir
            }
        }
        
        try:
            with open(cursor_config_path, "w", encoding="utf-8") as f:
                json.dump(cursor_config, f, indent=2)
            print(f"  {CYAN}✓{R} Cursor configuration updated successfully!")
            print(f"  File location: {cursor_config_path}")
        except Exception as e:
            print(f"  {RED}✗{R} Failed to write Cursor configuration file: {e}")

        # 3. Print success details
        print(f"{GRAY}  {'─' * W}{R}")
        print(f"  {CYAN}🎉{R} {BOLD}{WHITE}N3MO MCP Registration Complete!{R}")
        print(f"{GRAY}  {'─' * W}{R}")
        print(f"  {BOLD}For Claude Desktop / Cursor:{R}")
        print("  - Restart the application or reload the window to apply the tools.")
        print("  - N3MO will now have tools to search and trace dependencies in:")
        print(f"    {WHITE}{target_dir}{R}")
        print()
        
    else:
        # Default subcommand: start the stdio server
        try:
            import asyncio
            from n3mo.mcp.mcp_server import main as mcp_main
            asyncio.run(mcp_main())
        except KeyboardInterrupt:
            print(f"\n  {CYAN}◈{R}  MCP Server stopped.")
        except Exception:
            import traceback
            print(f"\n  {RED}✗  Error running MCP server:{R}")
            traceback.print_exc()
            print()


def cmd_api(args):
    try:
        from n3mo.api_server import start_server
    except ImportError:
        print(f"\n  {AMBER}⚠️{R}  The REST API server (`n3mo.api_server`) is part of the N3MO SaaS/Commercial distribution (n3mo.shop) and is not included in the open-core package.\n")
        return
    print(f"🚀 Starting N3MO API Server on http://{args.host}:{args.port}...")
    start_server(host=args.host, port=args.port)


def cmd_hook(args):
    from n3mo.common.git_hooks import install_git_hook
    target_dir = args.target_dir or os.getenv("TARGET_CODE_DIR", os.getcwd())
    install_git_hook(target_dir)


def main():
    if sys.stdout.encoding != 'utf-8':
        try:
            sys.stdout.reconfigure(encoding='utf-8')
        except Exception:
            pass

    parser = argparse.ArgumentParser(prog="n3mo")
    subparsers = parser.add_subparsers(dest='command')
    
    parser_api = subparsers.add_parser('api')
    parser_api.add_argument('--host', default="127.0.0.1", help="API bind host")
    parser_api.add_argument('--port', type=int, default=8000, help="API bind port")
    parser_api.set_defaults(func=cmd_api)

    parser_hook = subparsers.add_parser('git-hook')
    hook_subparsers = parser_hook.add_subparsers(dest='hook_command')
    parser_hook_install = hook_subparsers.add_parser('install')
    parser_hook_install.add_argument('--target-dir', help="Path to project directory (default: current directory)", default=None)
    parser_hook_install.set_defaults(func=cmd_hook)
    parser_hook.set_defaults(func=cmd_hook, target_dir=None)

    parser_impact = subparsers.add_parser('impact')
    parser_impact.add_argument('symbol')
    parser_impact.add_argument('--graph', action='store_true')
    parser_impact.add_argument('--file', help="Filter by file path", default=None)
    parser_impact.add_argument('--depth', type=int, default=3, help="Blast radius depth (default: 3, max recommended: 5)")
    parser_impact.add_argument('--root', help="Absolute Windows path to project root for VS Code links", default="")
    parser_impact.add_argument('--target-dir', help="Repository path (default: current directory)", default=None)
    parser_impact.add_argument('--format', choices=['text', 'json'], default='text', help="Output format")
    parser_impact.add_argument('--postgres', action='store_true', help="Use PostgreSQL backend instead of local SQLite")
    parser_impact.set_defaults(func=cmd_impact)

    parser_diff = subparsers.add_parser('diff')
    parser_diff.add_argument('base_ref', nargs='?', default='main', help="Base git ref (default: main)")
    parser_diff.add_argument('--head', default='HEAD', help="Head git ref (default: HEAD)")
    parser_diff.add_argument('--depth', type=int, default=3, help="Blast radius depth (default: 3)")
    parser_diff.add_argument('--target-dir', help="Repository path (default: current directory)", default=None)
    parser_diff.add_argument('--format', choices=['text', 'json', 'markdown'], default='text', help="Output format")
    parser_diff.add_argument('--tests-only', action='store_true', help="Print only impacted test file paths (for CI test selection)")
    parser_diff.add_argument('--mode', choices=['fast', 'balanced', 'strict'], default='balanced', help="Test-selection strategy")
    parser_diff.add_argument('--postgres', action='store_true', help="Use PostgreSQL backend instead of local SQLite")
    parser_diff.set_defaults(func=cmd_diff)

    parser_index = subparsers.add_parser('index')
    parser_index.add_argument('--target-dir', help="Repository path (default: current directory)", default=None)
    parser_index.add_argument('--postgres', action='store_true', help="Use PostgreSQL backend instead of local SQLite")
    parser_index.add_argument('--jedi', action='store_true', help="Run optional time-bounded Jedi receiver-type pass (requires jedi)")
    parser_index.add_argument('--cov-file', default=None, help="Optional .coverage or coverage.json path to ingest")
    parser_index.set_defaults(func=cmd_index)

    parser_coverage = subparsers.add_parser('coverage')
    cov_subparsers = parser_coverage.add_subparsers(dest='coverage_command')
    parser_cov_ingest = cov_subparsers.add_parser('ingest')
    parser_cov_ingest.add_argument('--cov-file', default=None, help="Path to .coverage SQLite or coverage.json (default: .coverage)")
    parser_cov_ingest.add_argument('--target-dir', help="Repository path (default: current directory)", default=None)
    parser_cov_ingest.add_argument('--format', choices=['text', 'json'], default='text', help="Output format")
    parser_cov_ingest.add_argument('--postgres', action='store_true', help="Use PostgreSQL backend instead of local SQLite")
    parser_cov_ingest.set_defaults(func=cmd_coverage)
    parser_coverage.set_defaults(func=cmd_coverage, cov_file=None, target_dir=None, format='text', postgres=False)

    parser_clean = subparsers.add_parser('clean')
    parser_clean.add_argument('--target-dir', help="Repository path (default: current directory)", default=None)
    parser_clean.add_argument('--postgres', action='store_true', help="Use PostgreSQL backend instead of local SQLite")
    parser_clean.set_defaults(func=cmd_clean)

    parser_setup = subparsers.add_parser('setup')
    parser_setup.add_argument('--postgres', action='store_true', help="Start optional Docker PostgreSQL container")
    parser_setup.set_defaults(func=cmd_setup)
    
    parser_mcp = subparsers.add_parser('mcp')
    mcp_subparsers = parser_mcp.add_subparsers(dest='mcp_command')
    parser_mcp_start = mcp_subparsers.add_parser('start')
    parser_mcp_start.set_defaults(func=cmd_mcp)
    parser_mcp_install = mcp_subparsers.add_parser('install')
    parser_mcp_install.add_argument('--target-dir', help="Absolute path to workspace directory (defaults to current dir)", default=None)
    parser_mcp_install.set_defaults(func=cmd_mcp)
    parser_mcp.set_defaults(func=cmd_mcp) # fallback if just `n3mo mcp` is typed
    
    args = parser.parse_args()
    if hasattr(args, 'func'):
        args.func(args)


if __name__ == '__main__':
    main()