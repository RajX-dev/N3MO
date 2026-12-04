# Copyright (C) 2026 Raj shekhar
#
# This file is part of N3MO.
# N3MO is licensed under the GNU Affero General Public License v3.0 (AGPL-3.0-or-later).
# You may obtain a copy of the License at
# https://www.gnu.org/licenses/agpl-3.0.html

import os
import re
import logging
import subprocess
import urllib.request
import urllib.error
import json

from n3mo.core.crawler import crawl_directory
from n3mo.core.database import get_connection, release_connection
from n3mo.core.graph_queries import (
    fetch_blast_radius_rows,
    fetch_call_sites,
    fetch_changed_file_symbols,
    fetch_project_id,
)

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
                    symbols_to_analyze.append((sym_id, name, file_path, start_line))
                    continue

                if is_head and added_files and norm_path in added_files:
                    symbols_to_analyze.append((sym_id, name, file_path, start_line))
                    continue

                if not is_head and deleted_files and norm_path in deleted_files:
                    symbols_to_analyze.append((sym_id, name, file_path, start_line))
                    continue

                ranges = file_line_ranges.get(norm_path, [])
                if not ranges:
                    continue

                s_start = start_line or 0
                s_end = end_line if (end_line is not None and end_line > 0) else s_start

                overlaps = any(s_start <= h_end and s_end >= h_start for h_start, h_end in ranges)
                if overlaps:
                    symbols_to_analyze.append((sym_id, name, file_path, start_line))

            for (sym_id, name, file_path, start_line) in symbols_to_analyze:
                chain_rows = fetch_blast_radius_rows(cur, sym_id, max_depth=max_depth, conn=conn)

                # Deduplicate callers by (source_file, source_name)
                caller_map: dict[tuple[str, str], dict] = {}
                for (src_id, src_name, src_file, tgt_id, tgt_name, depth) in chain_rows:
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
        elif in_head:
            status = 'Added'
            data = head_impacts[key]
        else:
            status = 'Deleted'
            data = base_impacts[key]

        name = data.get('name') or key.split('::')[-1]
        file_path = data.get('file_path') or (key.split('::')[0] if '::' in key else '')
        merged[key] = {
            'name': name,
            'status': status,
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
        lines.append(f'        {nid}["{sanitize(fpath)}"]:::modified')
    lines.append('    end')

    if ext_nodes:
        lines.append('    subgraph Impacted_Files ["Impacted Files"]')
        for fpath, nid in ext_nodes.items():
            lines.append(f'        {nid}["{sanitize(fpath)}"]:::external')
        lines.append('    end')

    for u, v in sorted(edges):
        lines.append(f'    {u} --> {v}')

    lines.append("```")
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

    # Prioritize symbols with callers (highest blast radius first) so large PRs
    # never blow past max_nodes or Mermaid's diagram text limit.
    impacted_items = [
        item for item in merged_impacts.values() if item.get('callers')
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
        status = data['status']
        m_key = (fpath, name)
        if m_key not in node_id_map:
            node_id = f"m_{node_counter}"
            node_counter += 1
            node_id_map[m_key] = node_id
        else:
            node_id = node_id_map[m_key]
        changed_nodes.append((node_id, sanitize(name), sanitize(fpath), status))

        # Add direct callers first, then downstream callers, respecting max_nodes
        sorted_callers = sorted(data.get('callers', []), key=lambda c: c['depth'])
        for c in sorted_callers:
            c_name = c['source']
            c_fpath = c['file_path']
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
                direct_nodes[c_key] = (c_id, sanitize(c_name), sanitize(c_fpath))
                edges.add((node_id, c_id))
            else:
                downstream_nodes[c_key] = (c_id, sanitize(c_name), sanitize(c_fpath))
                tgt_name = c.get('target')
                tgt_id = None
                for k, nid in node_id_map.items():
                    if k[1] == tgt_name:
                        tgt_id = nid
                        break
                edges.add((tgt_id or node_id, c_id))

    if not changed_nodes:
        return ""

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

    for u, v in sorted(edges):
        lines.append(f'    {u} --> {v}')

    lines.append("```")
    return "\n".join(lines)


def format_impact_markdown(merged_impacts: dict, repo_name: str, pr_number: int, total_lines: int) -> str:
    if not merged_impacts:
        return (
            f"{N3MO_COMMENT_MARKER}\n"
            "### ◈ N3MO Pull Request Impact Analysis\n\n"
            "✓ **Safe to change:** No active symbols were modified/affected in this Pull Request."
        )

    impacted_symbols = sorted(
        (d for d in merged_impacts.values() if d.get('callers')),
        key=lambda x: (-len(x['callers']), x['file_path'], x['name']),
    )
    isolated_symbols = sorted(
        (d for d in merged_impacts.values() if not d.get('callers')),
        key=lambda x: (x['file_path'], x['name']),
    )

    total_symbols = len(merged_impacts)
    markdown = f"{N3MO_COMMENT_MARKER}\n"
    markdown += '### ◈ N3MO Pull Request Impact Analysis\n\n'
    markdown += (
        f"Analyzed **{total_lines:,} lines of code** across **{total_symbols} modified "
        f"symbol{'s' if total_symbols != 1 else ''}** in PR #{pr_number} — "
        f"**{len(impacted_symbols)} with callers**, **{len(isolated_symbols)} isolated (0 callers)**.\n\n"
    )

    if not impacted_symbols:
        markdown += "✓ **Low Blast Radius:** None of the modified symbols have active callers in the repository.\n\n"
        markdown += f"<details>\n<summary><b>View {len(isolated_symbols)} modified symbols (0 callers)</b></summary>\n\n"
        for data in isolated_symbols[:50]:
            markdown += f"- `{data['file_path']}:{data['line']}` — `{data['name']}` ({data['status']})\n"
        if len(isolated_symbols) > 50:
            markdown += f"- *...and {len(isolated_symbols) - 50} more*\n"
        markdown += "\n</details>\n"
        return markdown

    # 1. Visual Mermaid graph (file-level on large PRs, collapsed when > 8 symbols)
    mermaid_graph = generate_mermaid_graph(merged_impacts)
    if mermaid_graph:
        if total_symbols > 8:
            graph_label = "File-Level Blast Radius Graph" if len(impacted_symbols) > 5 else "Blast Radius Graph"
            markdown += (
                "<details>\n"
                f"<summary><b>{graph_label}</b></summary>\n\n"
                f"{mermaid_graph}\n\n"
                "</details>\n\n"
            )
        else:
            markdown += mermaid_graph + "\n\n"

    # 2. File-grouped repo-wise summary on larger PRs (> 5 impacted symbols)
    if len(impacted_symbols) > 5:
        file_stats: dict[str, dict] = {}
        for data in impacted_symbols:
            fp = data['file_path']
            entry = file_stats.setdefault(fp, {
                'symbols': 0,
                'cross_callers': set(),
                'ext_files': set(),
                'same_callers': set(),
            })
            entry['symbols'] += 1
            for c in data.get('callers', []):
                c_fp = c.get('file_path', '')
                c_id = (c_fp, c.get('source', ''))
                if c_fp and c_fp != fp:
                    entry['cross_callers'].add(c_id)
                    entry['ext_files'].add(c_fp)
                else:
                    entry['same_callers'].add(c_id)

        ranked_files = sorted(
            file_stats.items(),
            key=lambda kv: (-len(kv[1]['ext_files']), -len(kv[1]['cross_callers']), -len(kv[1]['same_callers']), kv[0]),
        )
        markdown += '| File | Modified Symbols | Cross-File Callers | Impacted Files | Same-File | Risk |\n'
        markdown += '| :--- | :---: | :---: | :---: | :---: | :--- |\n'
        for fp, st in ranked_files[:20]:
            ext_count = len(st['ext_files'])
            cross_count = len(st['cross_callers'])
            same_count = len(st['same_callers'])
            if ext_count >= 3 or cross_count >= 5:
                risk = '🔴 High'
            elif ext_count >= 1:
                risk = '🟠 Medium'
            else:
                risk = '🟢 Internal'
            markdown += f"| `{fp}` | {st['symbols']} | {cross_count} | {ext_count} | {same_count} | {risk} |\n"
        if len(ranked_files) > 20:
            markdown += f"\n*Showing top 20 of {len(ranked_files)} impacted files.*\n"
        markdown += "\n"

    # 3. Impact Summary Table (impacted symbols only, capped to top 20)
    max_table_rows = 20
    shown_symbols = impacted_symbols[:max_table_rows]
    symbol_table = '| File | Symbol | Status | Direct Callers | Total Impacted | Details |\n'
    symbol_table += '| :--- | :--- | :--- | :---: | :---: | :--- |\n'

    details_sections = []
    for data in shown_symbols:
        name = data['name']
        status = data['status']
        file_path = data['file_path']
        line = data['line']
        callers = data['callers']

        direct_callers = [c for c in callers if c['depth'] == 1]
        ripple_callers = [c for c in callers if c['depth'] > 1]
        direct_count = len(direct_callers)
        total_count = len(callers)

        status_badge = f' `{status}`'
        if status == 'Modified':
            status_badge = ' 🟠 `Modified`'
        elif status == 'Added':
            status_badge = ' 🟢 `Added`'
        elif status == 'Deleted':
            status_badge = ' 🔴 `Deleted`'

        anchor = f"{file_path}-{name}".lower().replace('/', '-').replace('.', '-').replace('_', '-')
        symbol_table += f"| `{file_path}` | `{name}` | {status_badge} | {direct_count} | {total_count} | [View Details](#{anchor}) |\n"

        details = f'<a name="{anchor}"></a>\n'
        details += f"#### ◉ `{name}` ({status})\n"
        details += f"*   **Location:** `{file_path}:{line}`\n"

        if direct_callers:
            details += f"*   **Direct Callers ({len(direct_callers)}):**\n"
            for c in direct_callers[:15]:
                lines_list = c.get('lines', [])
                if lines_list:
                    lines_preview = ', '.join(str(line_no) for line_no in lines_list[:5])
                    if len(lines_list) > 5:
                        lines_preview += '...'
                    call_site_label = f" — {len(lines_list)} call site{'s' if len(lines_list) != 1 else ''} (lines: {lines_preview})"
                else:
                    call_site_label = f" (`line {c['line']}`)" if c.get('line') else ""
                details += f"    *   `{c['source']}` (`{c['file_path']}`){call_site_label}\n"
            if len(direct_callers) > 15:
                details += f"    *   *...and {len(direct_callers) - 15} more direct callers*\n"

        if ripple_callers:
            details += f"\n<details>\n<summary><b>View {len(ripple_callers)} Downstream Ripple Effects</b></summary>\n\n"
            for c in sorted(ripple_callers, key=lambda x: (x['depth'], x['file_path']))[:30]:
                indent = '  ' * (c['depth'] - 1)
                lines_list = c.get('lines', [])
                if lines_list:
                    lines_preview = ', '.join(str(line_no) for line_no in lines_list[:5])
                    if len(lines_list) > 5:
                        lines_preview += '...'
                    call_site_label = f" — {len(lines_list)} call site{'s' if len(lines_list) != 1 else ''} (lines: {lines_preview})"
                else:
                    call_site_label = f" (`line {c['line']}`)" if c.get('line') else ""
                details += f"{indent}* ─▸ `{c['source']}` (`{c['file_path']}`){call_site_label}\n"
            if len(ripple_callers) > 30:
                details += f"*   *...and {len(ripple_callers) - 30} more downstream callers*\n"
            details += "\n</details>\n"

        details_sections.append(details)

    if len(impacted_symbols) > max_table_rows:
        symbol_table += f"\n*Showing top {max_table_rows} of {len(impacted_symbols)} impacted symbols sorted by blast radius.*\n"

    if len(impacted_symbols) > 5:
        markdown += (
            f"<details>\n"
            f"<summary><b>Symbol Breakdown (top {len(shown_symbols)} impacted symbols)</b></summary>\n\n"
            f"{symbol_table}\n"
            "</details>\n"
        )
    else:
        markdown += symbol_table

    if isolated_symbols:
        markdown += f"\n<details>\n<summary><b>{len(isolated_symbols)} modified symbol{'s' if len(isolated_symbols) != 1 else ''} with 0 callers (safe to change)</b></summary>\n\n"
        for data in isolated_symbols[:50]:
            markdown += f"- `{data['file_path']}:{data['line']}` — `{data['name']}` ({data['status']})\n"
        if len(isolated_symbols) > 50:
            markdown += f"- *...and {len(isolated_symbols) - 50} more*\n"
        markdown += "\n</details>\n"

    markdown += '\n---\n\n'
    if len(shown_symbols) > 5:
        markdown += (
            f"<details>\n"
            f"<summary><b>🔍 Impact Details ({len(shown_symbols)} symbols)</b></summary>\n\n"
            + '\n'.join(details_sections)
            + "\n</details>\n"
        )
    else:
        markdown += '### 🔍 Impact Details\n\n'
        markdown += '\n'.join(details_sections)

    if len(markdown) > 60_000:
        markdown = markdown[:59_500] + "\n\n*...report truncated to fit GitHub comment size limits.*\n"

    return markdown


def build_diff_impact_report(
    merged_impacts: dict,
    repo_name: str,
    base_ref: str = "main",
    head_ref: str = "HEAD",
    changed_files: list[str] | None = None,
    total_lines: int = 0,
    backend: str = "sqlite",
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
        "impacted_tests": [],
        "contract_breaks": [],
        "verification": {"status": "not_run", "checks": []},
        "mermaid": generate_mermaid_graph(merged_impacts),
        "markdown": format_impact_markdown(merged_impacts, repo_name, 0, total_lines),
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
