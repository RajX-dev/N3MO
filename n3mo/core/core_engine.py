# Copyright (C) 2026 Raj shekhar
#
# This file is part of N3MO.
# N3MO is licensed under the GNU Affero General Public License v3.0 (AGPL-3.0-or-later).
# You may obtain a copy of the License at
# https://www.gnu.org/licenses/agpl-3.0.html

import ast
import os
import re
import logging
import subprocess
import urllib.request
import urllib.error
import json

from n3mo.core.coverage_ingestor import ranges_intersect
from n3mo.core.crawler import crawl_directory, crawl_test_files, is_test_or_mock_file
from n3mo.core.database import (
    fetch_test_coverage_for_files,
    get_connection,
    project_has_test_coverage,
    release_connection,
)
from n3mo.core.graph_queries import (
    fetch_blast_radius_rows,
    fetch_call_sites,
    fetch_changed_file_symbols,
    fetch_project_id,
)
from n3mo.core.resolve_imports import get_candidate_file_paths

logger = logging.getLogger("n3mo.core_engine")


def get_workspace_dir(repo_name: str) -> str:
    workspace_root = os.getenv('N3MO_WORKSPACE_DIR', os.path.join(os.getcwd(), 'n3mo_workspaces'))
    return os.path.abspath(os.path.join(workspace_root, repo_name.replace('/', '_')))


def calculate_repo_loc(repo_dir: str) -> int:
    files = crawl_directory(repo_dir)
    total_lines = 0
    for fpath in files:
        if not os.path.exists(fpath):
            continue
        try:
            with open(fpath, 'r', encoding='utf-8', errors='ignore') as f:
                total_lines += sum(1 for _ in f)
        except Exception:
            pass
    return total_lines


def checkout_repo(clone_url: str, repo_name: str, sha: str) -> str:
    repo_dir = get_workspace_dir(repo_name)
    os.makedirs(os.path.dirname(repo_dir), exist_ok=True)
    if not os.path.exists(repo_dir):
        logger.info(f'Cloning {clone_url} to {repo_dir}...')
        subprocess.run(['git', 'clone', clone_url, repo_dir], check=True)
    else:
        logger.info(f'Fetching updates for {repo_name}...')
        subprocess.run(['git', 'fetch', 'origin'], cwd=repo_dir, check=True)
    logger.info(f'Checking out {sha}...')
    subprocess.run(['git', 'checkout', '-f', sha], cwd=repo_dir, check=True)
    return repo_dir


def get_changed_files(repo_dir: str, base_sha: str, head_sha: str) -> list:
    res = subprocess.run(
        ['git', 'diff', '--name-only', base_sha, head_sha],
        cwd=repo_dir,
        capture_output=True,
        text=True,
        check=True
    )
    return [line.strip().replace('\\', '/') for line in res.stdout.splitlines() if line.strip()]


def parse_diff_hunks(repo_dir: str, base_sha: str, head_sha: str) -> dict:
    """
    Parses git diff -U0 to determine modified line ranges per file for base and head commits.
    Returns:
    {
        "changed_files": list[str],
        "head_ranges": dict[str, list[tuple[int, int]]],
        "base_ranges": dict[str, list[tuple[int, int]]],
        "added_files": set[str],
        "deleted_files": set[str]
    }
    """
    try:
        res = subprocess.run(
            ['git', 'diff', '-U0', '--no-color', base_sha, head_sha],
            cwd=repo_dir,
            capture_output=True,
            text=True,
            check=True
        )
    except Exception as e:
        logger.error(f"Failed to execute git diff: {e}")
        changed = get_changed_files(repo_dir, base_sha, head_sha)
        return {
            "changed_files": changed,
            "head_ranges": {},
            "base_ranges": {},
            "added_files": set(),
            "deleted_files": set()
        }

    head_ranges: dict[str, list[tuple[int, int]]] = {}
    base_ranges: dict[str, list[tuple[int, int]]] = {}
    added_files = set()
    deleted_files = set()
    changed_files_set = set()

    curr_base_file = None
    curr_head_file = None

    hunk_regex = re.compile(r'^@@\s+-(\d+)(?:,(\d+))?\s+\+(\d+)(?:,(\d+))?\s+@@')

    for line in res.stdout.splitlines():
        if line.startswith('--- '):
            raw = line[4:].strip()
            if raw == '/dev/null':
                curr_base_file = None
            elif raw.startswith('a/'):
                curr_base_file = raw[2:].replace('\\', '/')
            else:
                curr_base_file = raw.replace('\\', '/')
            continue

        if line.startswith('+++ '):
            raw = line[4:].strip()
            if raw == '/dev/null':
                curr_head_file = None
                if curr_base_file:
                    deleted_files.add(curr_base_file)
                    changed_files_set.add(curr_base_file)
            elif raw.startswith('b/'):
                curr_head_file = raw[2:].replace('\\', '/')
                if curr_base_file is None:
                    added_files.add(curr_head_file)
                changed_files_set.add(curr_head_file)
            else:
                curr_head_file = raw.replace('\\', '/')
                changed_files_set.add(curr_head_file)
            continue

        m = hunk_regex.match(line)
        if m:
            old_start = int(m.group(1))
            old_count = int(m.group(2)) if m.group(2) is not None else 1
            new_start = int(m.group(3))
            new_count = int(m.group(4)) if m.group(4) is not None else 1

            if curr_base_file:
                if old_count > 0:
                    base_ranges.setdefault(curr_base_file, []).append((old_start, old_start + old_count - 1))
                else:
                    base_ranges.setdefault(curr_base_file, []).append((old_start, old_start))

            if curr_head_file:
                if new_count > 0:
                    head_ranges.setdefault(curr_head_file, []).append((new_start, new_start + new_count - 1))
                else:
                    head_ranges.setdefault(curr_head_file, []).append((new_start, new_start))

    return {
        "changed_files": sorted(list(changed_files_set)),
        "head_ranges": head_ranges,
        "base_ranges": base_ranges,
        "added_files": added_files,
        "deleted_files": deleted_files
    }


def get_changed_files_with_hunks(repo_dir: str, base_sha: str, head_sha: str) -> dict:
    return parse_diff_hunks(repo_dir, base_sha, head_sha)


def get_project_id(repo_dir: str):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            return fetch_project_id(cur, repo_dir, conn=conn)
    finally:
        release_connection(conn)


def get_impact_for_changed_files(
    project_id,
    changed_files: list,
    file_line_ranges: dict | None = None,
    added_files: set | None = None,
    deleted_files: set | None = None,
    is_head: bool = True,
    max_depth: int = 3,
) -> dict:
    if not project_id or not changed_files:
        return {}
    conn = get_connection()
    impacts = {}
    try:
        with conn.cursor() as cur:
            symbols = fetch_changed_file_symbols(cur, project_id, changed_files, conn=conn)

            symbols_to_analyze = []
            for (sym_id, name, file_path, start_line, end_line) in symbols:
                norm_path = file_path.replace('\\', '/')

                if file_line_ranges is None:
                    # Fallback mode: analyze all symbols in changed files
                    symbols_to_analyze.append((sym_id, name, file_path, start_line, False))
                    continue

                if is_head and added_files and norm_path in added_files:
                    symbols_to_analyze.append((sym_id, name, file_path, start_line, True))
                    continue

                if not is_head and deleted_files and norm_path in deleted_files:
                    symbols_to_analyze.append((sym_id, name, file_path, start_line, True))
                    continue

                ranges = file_line_ranges.get(norm_path, [])
                if not ranges:
                    continue

                s_start = start_line or 0
                s_end = end_line if (end_line is not None and end_line > 0) else s_start

                overlaps = any(s_start <= h_end and s_end >= h_start for h_start, h_end in ranges)
                if overlaps:
                    sig_touched = any(h_start <= s_start <= h_end for h_start, h_end in ranges)
                    symbols_to_analyze.append((sym_id, name, file_path, start_line, sig_touched))

            for (sym_id, name, file_path, start_line, sig_touched) in symbols_to_analyze:
                test_fetch_depth = max(max_depth, 6)
                chain_rows = fetch_blast_radius_rows(cur, sym_id, max_depth=test_fetch_depth, conn=conn)

                # Deduplicate callers by (source_file, source_name); keep prod callers <= max_depth,
                # while preserving deeper tests/ callers up to depth 6 for test linkage.
                caller_map: dict[tuple[str, str], dict] = {}
                for (src_id, src_name, src_file, tgt_id, tgt_name, depth) in chain_rows:
                    if depth > max_depth and not _is_test_file(src_file):
                        continue
                    src_key = (src_file, src_name)
                    if src_key not in caller_map or depth < caller_map[src_key]["depth"]:
                        caller_map[src_key] = {
                            "source_id": str(src_id),
                            "source": src_name,
                            "file_path": src_file,
                            "target_id": str(tgt_id),
                            "target": tgt_name,
                            "depth": depth,
                            "lines": []
                        }

                if caller_map:
                    src_ids = list({row[0] for row in chain_rows})
                    tgt_ids = list({row[3] for row in chain_rows})
                    for (s_id, t_id, line_no) in fetch_call_sites(cur, src_ids, tgt_ids, conn=conn):
                        for caller in caller_map.values():
                            if caller["source_id"] == str(s_id) and caller["target_id"] == str(t_id):
                                if line_no and line_no not in caller["lines"]:
                                    caller["lines"].append(line_no)

                formatted_callers = []
                for c in sorted(caller_map.values(), key=lambda x: (x["depth"], x["file_path"], x["source"])):
                    c["line"] = c["lines"][0] if c["lines"] else 0
                    formatted_callers.append(c)

                norm_file_key = file_path.replace('\\', '/')
                sym_key = f"{norm_file_key}::{name}"
                impacts[sym_key] = {
                    "name": name,
                    "file_path": file_path,
                    "line": start_line,
                    "signature_changed": sig_touched,
                    "callers": formatted_callers
                }
    finally:
        release_connection(conn)
    return impacts


def merge_impacts(base_impacts: dict, head_impacts: dict) -> dict:
    merged = {}
    all_keys = set(base_impacts.keys()) | set(head_impacts.keys())
    for key in all_keys:
        in_base = key in base_impacts
        in_head = key in head_impacts
        if in_base and in_head:
            status = 'Modified'
            data = head_impacts[key]
            change_kind = 'signature' if data.get('signature_changed') else 'body'
        elif in_head:
            status = 'Added'
            data = head_impacts[key]
            change_kind = 'added'
        else:
            status = 'Deleted'
            data = base_impacts[key]
            change_kind = 'deleted'

        name = data.get('name') or key.split('::')[-1]
        file_path = data.get('file_path') or (key.split('::')[0] if '::' in key else '')
        merged[key] = {
            'name': name,
            'status': status,
            'change_kind': change_kind,
            'file_path': file_path,
            'line': data.get('line', 0),
            'callers': data.get('callers', [])
        }
    return merged


N3MO_COMMENT_MARKER = "<!-- n3mo-impact-report -->"


def _generate_file_level_mermaid(impacted_items: list[dict], max_nodes: int = 18) -> str:
    """Build a compact file-to-file Mermaid graph for large PRs."""
    def sanitize(s: str) -> str:
        return (
            s.replace('"', "'")
            .replace('<', '&lt;')
            .replace('>', '&gt;')
            .replace('[', '(')
            .replace(']', ')')
        )

    file_edges: dict[str, set[str]] = {}
    for data in impacted_items:
        src_file = data['file_path']
        ext_callers = {
            c['file_path']
            for c in data.get('callers', [])
            if c.get('file_path') and c['file_path'] != src_file
        }
        file_edges.setdefault(src_file, set()).update(ext_callers)

    # Sort modified files by cross-file impact descending, fallback to total callers
    ranked_files = sorted(
        file_edges.keys(),
        key=lambda f: (-len(file_edges[f]), f),
    )

    mod_nodes: dict[str, str] = {}
    ext_nodes: dict[str, str] = {}
    edges: set[tuple[str, str]] = set()
    counter = 0

    for src_file in ranked_files[:max(1, max_nodes // 2)]:
        if len(mod_nodes) + len(ext_nodes) >= max_nodes:
            break
        if src_file not in mod_nodes:
            mod_nodes[src_file] = f"mf_{counter}"
            counter += 1
        src_id = mod_nodes[src_file]

        for tgt_file in sorted(file_edges[src_file]):
            if tgt_file in mod_nodes:
                edges.add((src_id, mod_nodes[tgt_file]))
                continue
            if tgt_file not in ext_nodes:
                if len(mod_nodes) + len(ext_nodes) >= max_nodes:
                    continue
                ext_nodes[tgt_file] = f"ef_{counter}"
                counter += 1
            edges.add((src_id, ext_nodes[tgt_file]))

    if not mod_nodes:
        return ""

    lines = [
        "```mermaid",
        "graph LR",
        "    classDef modified fill:#ef4444,stroke:#dc2626,color:#ffffff,stroke-width:2px,rx:6px,ry:6px;",
        "    classDef external fill:#f59e0b,stroke:#d97706,color:#ffffff,stroke-width:2px,rx:6px,ry:6px;",
        '    subgraph Modified_Files ["Modified Files"]',
    ]
    for fpath, nid in mod_nodes.items():
        short_f = fpath.replace("\\", "/").split("/")[-1]
        lines.append(f'        {nid}["{sanitize(short_f)}"]:::modified')
    lines.append('    end')

    if ext_nodes:
        lines.append('    subgraph Impacted_Files ["Impacted Files"]')
        for fpath, nid in ext_nodes.items():
            short_f = fpath.replace("\\", "/").split("/")[-1]
            lines.append(f'        {nid}["{sanitize(short_f)}"]:::external')
        lines.append('    end')

    valid_ids = set(mod_nodes.values()) | set(ext_nodes.values())
    for u, v in sorted(edges):
        if u in valid_ids and v in valid_ids:
            lines.append(f'    {u} --> {v}')

    lines.append("```")
    lines.append("*Legend: 🔴 Modified file · 🟠 Impacted file*")
    return "\n".join(lines)


def generate_mermaid_graph(merged_impacts: dict, max_nodes: int = 18) -> str:
    if not merged_impacts:
        return ""

    def sanitize(s: str) -> str:
        return (
            s.replace('"', "'")
            .replace('<', '&lt;')
            .replace('>', '&gt;')
            .replace('[', '(')
            .replace(']', ')')
        )

    # Exclude Added symbols (new functions cannot break existing callers)
    # and prioritize Modified/Deleted symbols with the highest blast radius.
    impacted_items = [
        item for item in merged_impacts.values()
        if item.get('callers') and item.get('status') != 'Added'
    ]
    if not impacted_items:
        return ""

    impacted_items.sort(key=lambda x: (-len(x.get('callers', [])), x['file_path'], x['name']))

    if len(impacted_items) > 5:
        return _generate_file_level_mermaid(impacted_items, max_nodes=max_nodes)

    changed_nodes: list[tuple[str, str, str, str]] = []
    direct_nodes: dict[tuple[str, str], tuple[str, str, str]] = {}
    downstream_nodes: dict[tuple[str, str], tuple[str, str, str]] = {}
    edges: set[tuple[str, str]] = set()

    node_counter = 0
    node_id_map: dict[tuple[str, str], str] = {}
    max_changed = max(1, min(len(impacted_items), max_nodes // 2))

    for data in impacted_items[:max_changed]:
        if len(changed_nodes) + len(direct_nodes) + len(downstream_nodes) >= max_nodes:
            break

        name = data['name']
        fpath = data['file_path']
        short_f = fpath.replace("\\", "/").split("/")[-1]
        status = data['status']
        m_key = (fpath, name)
        if m_key not in node_id_map:
            node_id = f"m_{node_counter}"
            node_counter += 1
            node_id_map[m_key] = node_id
        else:
            node_id = node_id_map[m_key]
        changed_nodes.append((node_id, sanitize(name), sanitize(short_f), status))

        # Add direct callers first, then downstream callers, respecting max_nodes
        sorted_callers = sorted(data.get('callers', []), key=lambda c: c['depth'])
        for c in sorted_callers:
            c_name = c['source']
            c_fpath = c['file_path']
            c_short_f = c_fpath.replace("\\", "/").split("/")[-1]
            c_depth = c['depth']
            c_key = (c_fpath, c_name)

            if c_key not in node_id_map:
                if len(changed_nodes) + len(direct_nodes) + len(downstream_nodes) >= max_nodes:
                    continue
                c_id = f"c_{node_counter}"
                node_counter += 1
                node_id_map[c_key] = c_id
            else:
                c_id = node_id_map[c_key]

            if c_depth == 1:
                direct_nodes[c_key] = (c_id, sanitize(c_name), sanitize(c_short_f))
                edges.add((node_id, c_id))
            else:
                downstream_nodes[c_key] = (c_id, sanitize(c_name), sanitize(c_short_f))
                tgt_name = c.get('target')
                tgt_id = None
                for k, nid in node_id_map.items():
                    if k[1] == tgt_name:
                        tgt_id = nid
                        break
                edges.add((tgt_id or node_id, c_id))

    if not changed_nodes:
        return ""

    valid_ids = (
        {nid for nid, _, _, _ in changed_nodes}
        | {nid for nid, _, _ in direct_nodes.values()}
        | {nid for nid, _, _ in downstream_nodes.values()}
    )
    filtered_edges = {(u, v) for u, v in edges if u in valid_ids and v in valid_ids}

    lines = [
        "```mermaid",
        "graph LR",
        "    classDef modified fill:#ef4444,stroke:#dc2626,color:#ffffff,stroke-width:2px,rx:6px,ry:6px;",
        "    classDef direct fill:#f59e0b,stroke:#d97706,color:#ffffff,stroke-width:2px,rx:6px,ry:6px;",
        "    classDef downstream fill:#3b82f6,stroke:#2563eb,color:#ffffff,stroke-width:2px,rx:6px,ry:6px;"
    ]

    lines.append('    subgraph PR_Changes ["Modified in PR"]')
    for nid, name, fpath, _ in changed_nodes:
        lines.append(f'        {nid}["{name}<br/><small>{fpath}</small>"]:::modified')
    lines.append('    end')

    if direct_nodes:
        lines.append('    subgraph Direct_Callers ["Direct Callers"]')
        for nid, name, fpath in direct_nodes.values():
            lines.append(f'        {nid}["{name}<br/><small>{fpath}</small>"]:::direct')
        lines.append('    end')

    if downstream_nodes:
        lines.append('    subgraph Downstream_Impact ["Downstream Impact"]')
        for nid, name, fpath in downstream_nodes.values():
            lines.append(f'        {nid}["{name}<br/><small>{fpath}</small>"]:::downstream')
        lines.append('    end')

    for u, v in sorted(filtered_edges):
        lines.append(f'    {u} --> {v}')

    lines.append("```")
    lines.append("*Legend: 🔴 Modified · 🟠 Direct caller · 🔵 Downstream*")
    return "\n".join(lines)


def _is_test_file(file_path: str) -> bool:
    norm = file_path.replace("\\", "/").lower()
    fname = norm.split("/")[-1]
    return (
        norm.startswith("tests/")
        or norm.startswith("test/")
        or "/tests/" in norm
        or "/test/" in norm
        or fname.startswith("test_")
        or "_test." in fname
        or ".test." in fname
        or ".spec." in fname
    )


def _classify_surface(file_path: str, symbol_name: str) -> str | None:
    norm = file_path.replace("\\", "/").lower()
    fname = norm.split("/")[-1]
    if "cli" in fname or "/cli/" in norm:
        return "CLI"
    if "mcp_server" in fname or "/mcp/" in norm:
        return "MCP"
    if fname == "worker.py":
        return "worker"
    if "api_server" in fname or "/api/" in norm or "webhook" in fname:
        return "API"
    return None


def _format_call_site_links(
    file_path: str,
    lines_list: list[int],
    fallback_line: int,
    repo_name: str,
    head_sha: str,
) -> str:
    norm = file_path.replace("\\", "/").lstrip("/")
    nums = lines_list if lines_list else ([fallback_line] if fallback_line else [])
    if not nums:
        return ""

    def fmt_line(ln: int) -> str:
        if repo_name and head_sha:
            return f"[L{ln}](https://github.com/{repo_name}/blob/{head_sha}/{norm}#L{ln})"
        return f"L{ln}"

    preview = ", ".join(fmt_line(ln) for ln in nums[:5])
    if len(nums) > 5:
        preview += f" (+{len(nums) - 5} more)"
    suffix = "s" if len(nums) != 1 else ""
    return f" — {len(nums)} call site{suffix} ({preview})"


def _qualify_caller(file_path: str, source_name: str, colliding_stems: set[str] | None = None) -> str:
    """Return module-qualified caller name (e.g. 'core_engine.get_project_id', or 'cli/utils.fn' on stem collision)."""
    if not file_path:
        return source_name
    parts = [p for p in file_path.replace("\\", "/").split("/") if p]
    if not parts:
        return source_name
    stem = parts[-1].rsplit(".", 1)[0]
    if colliding_stems and stem in colliding_stems and len(parts) >= 2:
        return f"{parts[-2]}/{stem}.{source_name}"
    return f"{stem}.{source_name}" if stem else source_name


def _scan_test_references(repo_dir: str, symbol_names: set[str]) -> set[str]:
    """Scan test files for mock.patch targets, direct references, and CLI/MCP runner dispatches."""
    if not repo_dir or not symbol_names or not os.path.isdir(repo_dir):
        return set()

    matched: set[str] = set()
    # Map CLI/MCP runner dispatch strings to their handler symbols when relevant
    dispatch_map = {
        "cmd_diff": ['"diff"', "'diff'", "cmd_diff"],
        "cmd_impact": ['"impact"', "'impact'", "cmd_impact"],
        "handle_call_tool": ["handle_call_tool", "n3mo_diff_impact", "n3mo_get_blast_radius"],
    }

    for root, dirs, files in os.walk(repo_dir):
        dirs[:] = [d for d in dirs if d not in {".git", "node_modules", ".venv", "venv", "__pycache__"}]
        for fname in files:
            fpath = os.path.join(root, fname)
            rel_path = os.path.relpath(fpath, repo_dir).replace("\\", "/")
            if not _is_test_file(rel_path) or not fname.endswith((".py", ".ts", ".js", ".go", ".rb", ".kt")):
                continue
            try:
                with open(fpath, "r", encoding="utf-8", errors="ignore") as f:
                    content = f.read()
            except OSError:
                continue

            for sym in symbol_names:
                if sym in matched:
                    continue
                if sym in content:
                    matched.add(sym)
                    continue
                for needle in dispatch_map.get(sym, []):
                    if needle in content:
                        matched.add(sym)
                        break

    return matched


def format_impact_markdown(
    merged_impacts: dict,
    repo_name: str,
    pr_number: int,
    total_lines: int = 0,
    head_sha: str = "",
    repo_dir: str = "",
) -> str:
    if not merged_impacts:
        return (
            f"{N3MO_COMMENT_MARKER}\n"
            "### ◈ N3MO Verdict — ✅ Safe to change\n\n"
            "No existing symbols with callers were modified in this PR.\n\n"
            "> *Static AST call graph only — dynamic dispatch (`getattr`, callbacks, decorators) is not tracked.*"
        )

    added_symbols = sorted(
        (d for d in merged_impacts.values() if d.get('status') == 'Added'),
        key=lambda x: (x['file_path'], x['name']),
    )
    existing_symbols = [
        d for d in merged_impacts.values() if d.get('status') != 'Added'
    ]

    # Classify each modified/deleted symbol's callers into production vs test callers
    impacted_existing: list[dict] = []
    safe_existing: list[dict] = []
    sig_changes: list[dict] = []
    body_changes: list[dict] = []
    deleted_changes: list[dict] = []

    all_prod_callers: dict[tuple[str, str], dict] = {}
    tested_symbols_or_files: set[str] = set()
    entry_points: dict[str, list[str]] = {}

    for d in existing_symbols:
        ck = d.get('change_kind') or ('deleted' if d.get('status') == 'Deleted' else 'body')
        if d.get('status') == 'Deleted':
            deleted_changes.append(d)
        elif ck == 'signature':
            sig_changes.append(d)
        else:
            body_changes.append(d)

        callers = d.get('callers', [])
        prod_c = [c for c in callers if not _is_test_file(c.get('file_path', ''))]
        test_c = [c for c in callers if _is_test_file(c.get('file_path', ''))]

        if test_c:
            tested_symbols_or_files.add(d['name'])
            tested_symbols_or_files.add(d['file_path'].replace("\\", "/"))

        for c in prod_c:
            c_key = (c.get('file_path', ''), c.get('source', ''))
            all_prod_callers[c_key] = c
            surface = _classify_surface(c.get('file_path', ''), c.get('source', ''))
            if surface:
                entry_points.setdefault(surface, [])
                if c['source'] not in entry_points[surface]:
                    entry_points[surface].append(c['source'])

        if prod_c:
            impacted_existing.append({**d, '_prod_callers': prod_c, '_test_callers': test_c})
        else:
            safe_existing.append(d)

    # Sort impacted symbols: Deleted / Signature first, then by prod caller count desc
    impacted_existing.sort(
        key=lambda x: (
            0 if x.get('status') == 'Deleted' else (1 if x.get('change_kind') == 'signature' else 2),
            -len(x['_prod_callers']),
            x['file_path'],
            x['name'],
        )
    )

    # Verdict calculation
    sig_with_callers = [d for d in impacted_existing if d.get('change_kind') == 'signature']
    del_with_callers = [d for d in impacted_existing if d.get('status') == 'Deleted']
    if del_with_callers or (sig_with_callers and len(entry_points) >= 2):
        verdict_badge = "⚠️ Medium-High risk" if not del_with_callers else "🚨 High risk"
        lead = del_with_callers[0]['name'] if del_with_callers else sig_with_callers[0]['name']
        verdict_detail = (
            f"deleted symbol `{lead}` with callers"
            if del_with_callers
            else f"signature change in `{lead}`"
        )
    elif sig_with_callers:
        verdict_badge = "⚠️ Medium risk"
        verdict_detail = f"signature change in `{sig_with_callers[0]['name']}`"
    elif impacted_existing:
        verdict_badge = "✅ Low risk"
        change_noun = "body-only change" if len(impacted_existing) == 1 else "body-only changes"
        ep_note = (
            f"reaches {len(entry_points)} entry point{'s' if len(entry_points) != 1 else ''}"
            if entry_points
            else "external callers impacted"
        )
        verdict_detail = f"{change_noun}; {ep_note}"
    else:
        verdict_badge = "✅ Low risk"
        verdict_detail = "no existing external callers impacted"

    markdown = f"{N3MO_COMMENT_MARKER}\n"
    markdown += f"### ◈ N3MO Verdict — {verdict_badge} ({verdict_detail})\n\n"

    if entry_points:
        reaches_parts = [
            f"{surf} (`{'`, `'.join(syms[:2])}`)"
            for surf, syms in entry_points.items()
        ]
        markdown += f"- **Reaches:** {', '.join(reaches_parts)}\n"

    if impacted_existing:
        # Detect stem collisions (e.g. cli/utils.py vs core/utils.py)
        stem_paths: dict[str, set[str]] = {}
        for c in all_prod_callers.values():
            fp = c.get('file_path', '').replace("\\", "/")
            if fp:
                st = fp.split("/")[-1].rsplit(".", 1)[0]
                stem_paths.setdefault(st, set()).add(fp)
        colliding_stems = {st for st, fps in stem_paths.items() if len(fps) > 1}

        # Supplement AST test linkage with mock.patch / string / CLI / MCP test scan
        if repo_dir:
            candidate_syms = {d['name'] for d in impacted_existing} | {
                c['source'] for c in all_prod_callers.values()
            }
            tested_symbols_or_files.update(_scan_test_references(repo_dir, candidate_syms))

        covered_callers = [
            _qualify_caller(c.get('file_path', ''), c['source'], colliding_stems)
            for c in all_prod_callers.values()
            if c['source'] in tested_symbols_or_files
            or c.get('file_path', '').replace("\\", "/") in tested_symbols_or_files
            or any(
                d['name'] in tested_symbols_or_files
                for d in impacted_existing
                if any(pc['source'] == c['source'] and pc['file_path'] == c['file_path'] for pc in d['_prod_callers'])
            )
        ]
        untested_callers = [
            _qualify_caller(c.get('file_path', ''), c['source'], colliding_stems)
            for c in all_prod_callers.values()
            if _qualify_caller(c.get('file_path', ''), c['source'], colliding_stems) not in covered_callers
        ]
        total_prod = len(all_prod_callers)
        cov_count = len(covered_callers)
        if untested_callers:
            shown_untested = untested_callers if len(untested_callers) <= 6 else untested_callers[:4]
            extra_untested = len(untested_callers) - len(shown_untested)
            extra_txt = f" (+{extra_untested} more)" if extra_untested > 0 else ""
            untested_preview = f" · **No static test link:** `{'`, `'.join(shown_untested)}`{extra_txt}"
        else:
            untested_preview = ""
        markdown += (
            f"- **Tests (static):** {cov_count}/{total_prod} callers linked to `tests/`"
            f"{untested_preview}\n"
        )

    summary_bits = []
    if sig_changes:
        summary_bits.append(f"{len(sig_changes)} signature change{'s' if len(sig_changes) != 1 else ''}")
    if body_changes:
        summary_bits.append(f"{len(body_changes)} body-only change{'s' if len(body_changes) != 1 else ''}")
    if deleted_changes:
        summary_bits.append(f"{len(deleted_changes)} deleted")
    if added_symbols:
        summary_bits.append(f"{len(added_symbols)} new helper{'s' if len(added_symbols) != 1 else ''} (no external callers)")
    if summary_bits:
        markdown += f"- **Scope:** {' · '.join(summary_bits)}\n"

    markdown += "\n"

    # Concrete call sites for impactful modified/deleted symbols (no duplicate table!)
    if impacted_existing:
        shown = impacted_existing[:12]
        for d in shown:
            ck_label = "deleted" if d.get('status') == 'Deleted' else (
                "signature change" if d.get('change_kind') == 'signature' else "body-only"
            )
            direct_c = [c for c in d['_prod_callers'] if c['depth'] == 1]
            ripple_c = [c for c in d['_prod_callers'] if c['depth'] > 1]
            markdown += f"**`{d['name']}`** (`{d['file_path']}:{d['line']}` · {ck_label})\n"
            for c in direct_c[:8]:
                links = _format_call_site_links(
                    c.get('file_path', ''), c.get('lines', []), c.get('line', 0), repo_name, head_sha
                )
                markdown += f"- `{c['source']}` (`{c['file_path']}`){links}\n"
            if len(direct_c) > 8:
                markdown += f"- *...and {len(direct_c) - 8} more direct callers*\n"
            if ripple_c:
                markdown += f"<details>\n<summary>View {len(ripple_c)} downstream ripple caller{'s' if len(ripple_c) != 1 else ''}</summary>\n\n"
                for c in sorted(ripple_c, key=lambda x: (x['depth'], x['file_path']))[:20]:
                    links = _format_call_site_links(
                        c.get('file_path', ''), c.get('lines', []), c.get('line', 0), repo_name, head_sha
                    )
                    markdown += f"{'  ' * (c['depth'] - 1)}* ─▸ `{c['source']}` (`{c['file_path']}`){links}\n"
                markdown += "\n</details>\n"
            markdown += "\n"

        if len(impacted_existing) > 12:
            markdown += f"*Showing top 12 of {len(impacted_existing)} impacted symbols.*\n\n"

    # Optional Mermaid graph (only when > 5 impacted symbols, collapsed in <details>)
    if len(impacted_existing) > 5:
        mermaid_graph = generate_mermaid_graph(merged_impacts)
        if mermaid_graph:
            markdown += (
                "<details>\n"
                "<summary><b>File-Level Blast Radius Graph</b></summary>\n\n"
                f"{mermaid_graph}\n\n"
                "</details>\n\n"
            )

    # Collapse added + 0-caller symbols into one quiet drawer
    quiet_count = len(added_symbols) + len(safe_existing)
    if quiet_count > 0:
        markdown += f"<details>\n<summary>{quiet_count} low-risk symbols ({len(added_symbols)} added, {len(safe_existing)} with 0 external callers)</summary>\n\n"
        for d in (safe_existing + added_symbols)[:40]:
            markdown += f"- `{d['file_path']}:{d['line']}` — `{d['name']}` ({d['status']})\n"
        if quiet_count > 40:
            markdown += f"- *...and {quiet_count - 40} more*\n"
        markdown += "\n</details>\n\n"

    markdown += "> *Static AST call graph only — dynamic dispatch (`getattr`, callbacks, decorators) is not tracked.*\n"

    if len(markdown) > 60_000:
        markdown = markdown[:59_500] + "\n\n*...report truncated to fit GitHub comment size limits.*\n"

    return markdown


_NON_CODE_EXTENSIONS = {
    ".md", ".rst", ".txt", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp",
    ".ico", ".pdf", ".mp4", ".csv",
}
_GLOBAL_TEST_TRIGGER_NAMES = {
    "conftest.py", "pytest.ini", "pyproject.toml", "setup.py", "setup.cfg", "tox.ini",
}
_GENERIC_SYM_NAMES = {
    "main", "get", "set", "run", "init", "setup", "close", "read", "write",
    "open", "load", "save", "delete", "update", "create", "list", "check",
    "test", "helper", "utils", "clean", "start", "stop", "build", "parse",
}


def _file_to_module_candidates(file_path: str) -> set[str]:
    """Convert a relative source path like ``n3mo/core/db.py`` into module names."""
    norm = file_path.replace("\\", "/").lstrip("./")
    if norm.endswith(".py"):
        mod = norm[:-3].replace("/", ".")
        if mod.endswith(".__init__"):
            mod = mod[: -len(".__init__")]
        cands = {mod}
        # Also support src-layout or nested package roots (strip leading dir if >=2 parts)
        parts = mod.split(".")
        if len(parts) > 1:
            cands.add(".".join(parts[1:]))
        return {c for c in cands if c}
    stem = os.path.splitext(norm)[0]
    return {stem, stem.replace("/", "."), os.path.basename(stem)}


def _extract_test_dependencies(repo_dir: str, rel_path: str) -> tuple[set[str], set[str], set[str]]:
    """Return ``(imported_files_or_modules, referenced_identifiers, string_literals)`` for a test file."""
    full_path = os.path.join(repo_dir, rel_path)
    try:
        with open(full_path, "r", encoding="utf-8", errors="ignore") as f:
            content = f.read()
    except OSError:
        return set(), set(), set()

    imported_refs: set[str] = set()
    identifiers: set[str] = set()
    strings: set[str] = set()

    if rel_path.endswith(".py"):
        try:
            tree = ast.parse(content, filename=rel_path)
        except SyntaxError:
            tree = None
        if tree is not None:
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        imported_refs.add(alias.name)
                        for cand in get_candidate_file_paths(rel_path, alias.name):
                            imported_refs.add(cand)
                elif isinstance(node, ast.ImportFrom):
                    mod = node.module or "."
                    imported_refs.add(mod)
                    for cand in get_candidate_file_paths(rel_path, mod):
                        imported_refs.add(cand)
                    for alias in node.names:
                        if alias.name != "*":
                            submod = f"{mod}.{alias.name}" if mod != "." else f".{alias.name}"
                            imported_refs.add(submod)
                            for cand in get_candidate_file_paths(rel_path, submod):
                                imported_refs.add(cand)
                            identifiers.add(alias.name)
                elif isinstance(node, ast.Name):
                    identifiers.add(node.id)
                elif isinstance(node, ast.Attribute):
                    identifiers.add(node.attr)
                elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                    if 2 <= len(node.value) <= 200:
                        strings.add(node.value)
            return imported_refs, identifiers, strings

    # Generic fallback for JS/TS/Go/Ruby/Kotlin tests
    for match in re.finditer(r"""(?:from|import|require\()\s*['"]([^'"]+)['"]""", content):
        mod = match.group(1)
        imported_refs.add(mod)
        for cand in get_candidate_file_paths(rel_path, mod):
            imported_refs.add(cand)
    identifiers.update(re.findall(r"\b[A-Za-z_][A-Za-z0-9_]{2,}\b", content))
    return imported_refs, identifiers, strings


def select_impacted_tests(
    repo_dir: str,
    merged_impacts: dict,
    changed_files: list[str] | None = None,
    *,
    project_id: str | None = None,
    base_ranges: dict[str, list[tuple[int, int]]] | None = None,
    head_ranges: dict[str, list[tuple[int, int]]] | None = None,
    added_files: set[str] | None = None,
    mode: str = "balanced",
) -> dict:
    """Select runnable test files impacted by *changed_files* and *merged_impacts*.

    Combines static AST/MRO blast radius, test imports, helper propagation, and
    ingested ``.coverage`` dynamic line-to-test mappings (when available).
    """
    norm_mode = mode if mode in {"fast", "balanced", "strict"} else "balanced"
    if not repo_dir or not os.path.isdir(repo_dir):
        return {
            "selected": [],
            "total_tests": 0,
            "full_suite_recommended": False,
            "coverage_backed": False,
            "mode": norm_mode,
            "reasons": {},
        }

    crawled_abs = crawl_test_files(repo_dir)
    all_crawled_rel = sorted({os.path.relpath(p, repo_dir).replace("\\", "/") for p in crawled_abs})
    runnable_tests = [
        p for p in all_crawled_rel
        if is_test_or_mock_file(os.path.basename(p))
    ]
    if not runnable_tests:
        runnable_tests = all_crawled_rel
    runnable_set = set(runnable_tests)

    norm_changed = [f.replace("\\", "/").lstrip("./") for f in (changed_files or []) if f]
    if not norm_changed:
        return {
            "selected": [],
            "total_tests": len(runnable_tests),
            "full_suite_recommended": False,
            "coverage_backed": False,
            "mode": norm_mode,
            "reasons": {},
        }

    # If only documentation/media files changed, 0 tests are needed
    has_code_or_config = any(
        os.path.splitext(f)[1].lower() not in _NON_CODE_EXTENSIONS
        and os.path.basename(f).upper() not in {"LICENSE", "NOTICE"}
        for f in norm_changed
    )
    if not has_code_or_config:
        return {
            "selected": [],
            "total_tests": len(runnable_tests),
            "full_suite_recommended": False,
            "coverage_backed": False,
            "mode": norm_mode,
            "reasons": {},
        }

    # Safe fallback: global fixture/packaging/schema/workflow edits affect the full test suite
    global_triggers = []
    for f in norm_changed:
        base = os.path.basename(f).lower()
        if (
            base in _GLOBAL_TEST_TRIGGER_NAMES
            or (base.startswith("requirements") and base.endswith(".txt"))
            or f.startswith(".github/workflows/")
            or "/db/migrations/" in f
            or base.startswith("schema") and base.endswith(".sql")
        ):
            global_triggers.append(f)

    if global_triggers:
        return {
            "selected": list(runnable_tests),
            "total_tests": len(runnable_tests),
            "full_suite_recommended": True,
            "coverage_backed": False,
            "mode": norm_mode,
            "reasons": {t: [f"global_trigger:{global_triggers[0]}"] for t in runnable_tests},
        }

    # Build impacted file, module, and symbol sets from diff + transitive blast radius
    impacted_files: set[str] = set()
    impacted_modules: set[str] = set()
    impacted_symbols: set[str] = set()

    for f in norm_changed:
        if not _is_test_file(f):
            impacted_files.add(f)
            impacted_modules.update(_file_to_module_candidates(f))

    for data in merged_impacts.values():
        fp = (data.get("file_path") or "").replace("\\", "/").lstrip("./")
        sname = data.get("name") or ""
        if fp and not _is_test_file(fp):
            impacted_files.add(fp)
            impacted_modules.update(_file_to_module_candidates(fp))
        if sname and sname not in _GENERIC_SYM_NAMES and len(sname) >= 4:
            impacted_symbols.add(sname)
        for c in data.get("callers", []):
            cfp = (c.get("file_path") or "").replace("\\", "/").lstrip("./")
            cname = c.get("source") or ""
            if cfp and not _is_test_file(cfp):
                impacted_files.add(cfp)
                impacted_modules.update(_file_to_module_candidates(cfp))
            if cname and cname not in _GENERIC_SYM_NAMES and len(cname) >= 4:
                impacted_symbols.add(cname)

    reasons: dict[str, list[str]] = {}
    selected_set: set[str] = set()

    norm_added = {f.replace("\\", "/").lstrip("./") for f in (added_files or set()) if f}
    for f in norm_changed:
        if f in runnable_set or (_is_test_file(f) and os.path.isfile(os.path.join(repo_dir, f))):
            if f in runnable_set:
                selected_set.add(f)
                reasons.setdefault(f, []).append("added_test_file" if f in norm_added else "modified_test_file")
            else:
                impacted_files.add(f)
                impacted_modules.update(_file_to_module_candidates(f))

    # Dynamic .coverage context intersection (when ingested for this project)
    coverage_backed = False
    if project_id:
        try:
            coverage_backed = project_has_test_coverage(project_id)
        except Exception:
            coverage_backed = False

    if coverage_backed and project_id:
        query_ranges_by_file: dict[str, list[tuple[int, int]]] = {}
        for f in impacted_files:
            file_ranges: list[tuple[int, int]] = []
            if base_ranges and f in base_ranges:
                file_ranges.extend(base_ranges[f])
            if head_ranges and f in head_ranges:
                file_ranges.extend(head_ranges[f])
            query_ranges_by_file[f] = file_ranges

        for data in merged_impacts.values():
            fp = (data.get("file_path") or "").replace("\\", "/").lstrip("./")
            ln = int(data.get("line") or 0)
            if fp and not _is_test_file(fp) and ln > 0:
                query_ranges_by_file.setdefault(fp, []).append((ln, ln + 5))
            for c in data.get("callers", []):
                cfp = (c.get("file_path") or "").replace("\\", "/").lstrip("./")
                if not cfp or _is_test_file(cfp):
                    continue
                c_lines = c.get("lines") or ([c["line"]] if c.get("line") else [])
                for cln in c_lines:
                    if cln:
                        query_ranges_by_file.setdefault(cfp, []).append((int(cln), int(cln)))

        cov_rows = fetch_test_coverage_for_files(project_id, list(query_ranges_by_file.keys()))
        for src_file, cov_test_file, _node, lines_json in cov_rows:
            norm_test = cov_test_file.replace("\\", "/").lstrip("./")
            if norm_test not in runnable_set:
                continue
            try:
                cov_ranges = json.loads(lines_json)
            except Exception:
                continue
            q_ranges = query_ranges_by_file.get(src_file) or [(1, 10_000_000)]
            if ranges_intersect(cov_ranges, q_ranges, pad=2):
                selected_set.add(norm_test)
                reasons.setdefault(norm_test, []).append(f"coverage:{src_file}")

    # Extract dependencies for all files under test roots (including test helper modules)
    deps_by_file: dict[str, tuple[set[str], set[str], set[str]]] = {}
    for rel in all_crawled_rel:
        deps_by_file[rel] = _extract_test_dependencies(repo_dir, rel)

    # Propagate from impacted prod files -> test helper modules -> runnable tests (up to 2 hops)
    affected_test_helpers: set[str] = set()
    for rel, (imp_refs, idents, lits) in deps_by_file.items():
        if rel in runnable_tests:
            continue
        if (imp_refs & impacted_files) or (imp_refs & impacted_modules):
            affected_test_helpers.add(rel)

    all_target_files = impacted_files | affected_test_helpers
    all_target_mods = set(impacted_modules)
    for h in affected_test_helpers:
        all_target_mods.update(_file_to_module_candidates(h))

    dispatch_needles: dict[str, list[str]] = {
        "cmd_diff": ["diff"],
        "cmd_impact": ["impact"],
        "handle_call_tool": ["handle_call_tool", "n3mo_diff_impact", "n3mo_get_blast_radius"],
    }

    _GENERIC_SYM_NAMES_LOCAL = _GENERIC_SYM_NAMES | {
        "view", "post", "head", "options", "dispatch", "render", "clear",
        "lock", "incr", "decr", "touch", "keys", "items", "values", "copy",
        "call", "name", "info", "data", "error", "status", "result", "fetch",
    }
    impacted_symbols = {
        s for s in impacted_symbols if s.lower() not in _GENERIC_SYM_NAMES_LOCAL
    }
    specific_symbols = {s for s in impacted_symbols if len(s) >= 8 or "_" in s}
    impacted_pkg_roots = {m.split(".")[0] for m in impacted_modules if "." in m}

    has_sig_break = any(d.get("change_kind") == "signature" for d in merged_impacts.values())
    narrow_fast = norm_mode == "fast" and coverage_backed

    for test_rel in runnable_tests:
        imp_refs, idents, lits = deps_by_file.get(test_rel, (set(), set(), set()))
        hit_reasons: list[str] = []

        file_hits = imp_refs & all_target_files
        if file_hits:
            hit_reasons.append(f"imports:{sorted(file_hits)[0]}")

        mod_hits = imp_refs & all_target_mods
        if mod_hits and not file_hits:
            hit_reasons.append(f"imports_mod:{sorted(mod_hits)[0]}")

        if not narrow_fast:
            # Check mock.patch("pkg.mod.sym") dotted string literals
            if not hit_reasons:
                dotted_mods = {m for m in all_target_mods if "." in m}
                for lit in lits:
                    if "." in lit and any(mod in lit for mod in dotted_mods):
                        hit_reasons.append(f"string_ref:{lit[:40]}")
                        break

            if not hit_reasons:
                # Match distinctive symbol names when the test touches the same top-level package
                shares_pkg = not impacted_pkg_roots or any(
                    any(ref == r or ref.startswith(r + ".") or ref.startswith(r + "/") for r in impacted_pkg_roots)
                    for ref in imp_refs
                )
                if shares_pkg:
                    sym_hits = idents & specific_symbols
                    if sym_hits:
                        hit_reasons.append(f"symbol:{sorted(sym_hits)[0]}")

            if not hit_reasons:
                for sym, needles in dispatch_needles.items():
                    if sym in impacted_symbols and any(n in lits for n in needles):
                        hit_reasons.append(f"dispatch:{sym}")
                        break

        if not hit_reasons and norm_mode == "strict" and has_sig_break and impacted_pkg_roots:
            if any(
                any(ref == r or ref.startswith(r + ".") or ref.startswith(r + "/") for r in impacted_pkg_roots)
                for ref in imp_refs
            ):
                hit_reasons.append("strict_signature_pkg")

        if hit_reasons:
            selected_set.add(test_rel)
            reasons.setdefault(test_rel, []).extend(hit_reasons)

    # Also catch explicit AST caller edges into test files present in merged_impacts
    for data in merged_impacts.values():
        for c in data.get("callers", []):
            cfp = (c.get("file_path") or "").replace("\\", "/").lstrip("./")
            if cfp in runnable_set:
                selected_set.add(cfp)
                reasons.setdefault(cfp, []).append("ast_caller")

    selected_sorted = sorted(selected_set)
    return {
        "selected": selected_sorted,
        "total_tests": len(runnable_tests),
        "full_suite_recommended": False,
        "coverage_backed": coverage_backed,
        "mode": norm_mode,
        "reasons": {k: sorted(set(v)) for k, v in reasons.items()},
    }


def build_diff_impact_report(
    merged_impacts: dict,
    repo_name: str,
    base_ref: str = "main",
    head_ref: str = "HEAD",
    changed_files: list[str] | None = None,
    total_lines: int = 0,
    backend: str = "sqlite",
    repo_dir: str = "",
    *,
    project_id: str | None = None,
    base_ranges: dict[str, list[tuple[int, int]]] | None = None,
    head_ranges: dict[str, list[tuple[int, int]]] | None = None,
    added_files: set[str] | None = None,
    selection_mode: str = "balanced",
) -> dict:
    """Build canonical N3MO v1 JSON report for CLI, GitHub Action, MCP, and API v1."""
    sorted_symbols = sorted(
        merged_impacts.values(),
        key=lambda x: (x.get("status", ""), x.get("file_path", ""), x.get("name", "")),
    )

    unique_impacted_files: set[str] = set()
    total_direct = 0
    total_callers = 0
    symbol_entries = []

    for data in sorted_symbols:
        callers = data.get("callers", [])
        direct = [c for c in callers if c.get("depth") == 1]
        total_direct += len(direct)
        total_callers += len(callers)
        for c in callers:
            if c.get("file_path"):
                unique_impacted_files.add(c["file_path"].replace("\\", "/"))

        symbol_entries.append(
            {
                "name": data.get("name", ""),
                "status": data.get("status", "Modified"),
                "file_path": (data.get("file_path") or "").replace("\\", "/"),
                "line": data.get("line", 0),
                "direct_caller_count": len(direct),
                "total_caller_count": len(callers),
                "callers": callers,
            }
        )

    test_selection = select_impacted_tests(
        repo_dir,
        merged_impacts,
        changed_files,
        project_id=project_id,
        base_ranges=base_ranges,
        head_ranges=head_ranges,
        added_files=added_files,
        mode=selection_mode,
    )

    return {
        "schema_version": "1.0",
        "backend": backend,
        "repo": repo_name,
        "base_ref": base_ref,
        "head_ref": head_ref,
        "changed_files": [f.replace("\\", "/") for f in (changed_files or [])],
        "summary": {
            "changed_symbols": len(symbol_entries),
            "direct_callers": total_direct,
            "total_impacted_callers": total_callers,
            "impacted_files": sorted(unique_impacted_files),
        },
        "symbols": symbol_entries,
        "impacted_tests": test_selection["selected"],
        "test_selection": test_selection,
        "contract_breaks": [],
        "verification": {"status": "not_run", "checks": []},
        "mermaid": generate_mermaid_graph(merged_impacts),
        "markdown": format_impact_markdown(merged_impacts, repo_name, 0, total_lines, repo_dir=repo_dir),
    }


def post_github_comment(repo_name: str, pr_number: int, body_markdown: str, installation_id: str | int | None = None) -> dict:
    token = os.getenv('GITHUB_TOKEN') or os.getenv('GITHUB_PAT')
    app_id = os.getenv('GITHUB_APP_ID')
    private_key_env = os.getenv('GITHUB_APP_PRIVATE_KEY')
    private_key_path = os.getenv('GITHUB_APP_PRIVATE_KEY_PATH') or os.getenv('GITHUB_PRIVATE_KEY_PATH')
    if not token and app_id and (private_key_env or private_key_path) and installation_id:
        logger.info('Authenticating as GitHub App...')
        token = get_github_app_installation_token(app_id, private_key_env, private_key_path, installation_id)
    if not token:
        logger.warning('⚠️ No GITHUB_TOKEN or GITHUB_APP credentials found. Printing report to stdout.')
        print('\n--- REPORT COMMENT ---\n')
        print(body_markdown)
        print('\n----------------------\n')
        return {'status': 'printed_locally', 'reason': 'no_credentials'}
    headers = {
        'Authorization': f'token {token}',
        'Accept': 'application/vnd.github.v3+json',
        'Content-Type': 'application/json',
        'User-Agent': 'N3MO-Impact-Tracker'
    }

    # Sticky comment: update existing N3MO report comment on the PR if present
    existing_comment_id = None
    if N3MO_COMMENT_MARKER in body_markdown:
        list_url = f'https://api.github.com/repos/{repo_name}/issues/{pr_number}/comments?per_page=100'
        list_req = urllib.request.Request(list_url, headers=headers, method='GET')
        try:
            with urllib.request.urlopen(list_req) as resp:
                comments = json.loads(resp.read().decode())
                for c in reversed(comments):
                    if N3MO_COMMENT_MARKER in (c.get('body') or ''):
                        existing_comment_id = c.get('id')
                        break
        except Exception as e:
            logger.debug(f'Could not list existing PR comments for sticky update: {e}')

    if existing_comment_id:
        url = f'https://api.github.com/repos/{repo_name}/issues/comments/{existing_comment_id}'
        method = 'PATCH'
    else:
        url = f'https://api.github.com/repos/{repo_name}/issues/{pr_number}/comments'
        method = 'POST'

    req = urllib.request.Request(
        url,
        data=json.dumps({'body': body_markdown}).encode('utf-8'),
        headers=headers,
        method=method,
    )
    try:
        with urllib.request.urlopen(req) as resp:
            data = json.loads(resp.read().decode())
            action = 'updated' if existing_comment_id else 'posted'
            logger.info(f'Successfully {action} comment on PR #{pr_number}')
            return {'status': action, 'comment_id': data.get('id')}
    except urllib.error.HTTPError as e:
        err_msg = e.read().decode()
        logger.error(f'Failed to post comment: {e.code} - {err_msg}')
        raise Exception(f'GitHub API Error: {err_msg}')


def get_github_app_installation_token(app_id, private_key_env, private_key_path, installation_id):
    if not app_id:
        raise Exception("Missing GITHUB_APP_ID")

    try:
        import jwt
        import time
    except ImportError:
        logger.error("jwt package not found.")
        raise Exception("PyJWT required for GitHub App auth")

    private_key = private_key_env
    if not private_key and private_key_path:
        if os.path.exists(private_key_path):
            with open(private_key_path, "r") as f:
                private_key = f.read()

    if not private_key:
        raise Exception("GitHub App private key is empty or not found")

    private_key = private_key.replace("\\n", "\n")

    now = int(time.time())
    payload = {
        "iat": now - 60,
        "exp": now + 600,
        "iss": str(app_id)
    }

    token_jwt = jwt.encode(payload, private_key, algorithm="RS256")

    if not installation_id:
        raise Exception("Missing installation ID")

    url = f"https://api.github.com/app/installations/{installation_id}/access_tokens"
    req = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {token_jwt}",
            "Accept": "application/vnd.github.v3+json",
            "User-Agent": "N3MO-Impact-Tracker"
        },
        method="POST"
    )

    try:
        with urllib.request.urlopen(req) as resp:
            data = json.loads(resp.read().decode())
            return data.get("token")
    except urllib.error.HTTPError as e:
        err_msg = e.read().decode()
        logger.error(f"Failed to get App installation token: {e.code} - {err_msg}")
        raise Exception(f"GitHub App Token Error: {err_msg}")
