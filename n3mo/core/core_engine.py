# Copyright (C) 2026 Raj shekhar
#
# This file is part of N3MO.
# N3MO is licensed under the PolyForm Noncommercial License 1.0.0.
# You may obtain a copy of the License at
# https://polyformproject.org/licenses/noncommercial/1.0.0

import os
import logging
import subprocess
import urllib.request
import urllib.error
import json

from n3mo.core.crawler import crawl_directory
from n3mo.core.database import get_connection, release_connection

logger = logging.getLogger("n3mo.core_engine")



def get_workspace_dir(repo_name: str) -> str:
    workspace_root = os.getenv('N3MO_WORKSPACE_DIR', os.path.join(os.getcwd(), 'n3mo_workspaces'))
    return os.path.abspath(os.path.join(workspace_root, repo_name.replace('/', '_')))



def calculate_repo_loc(repo_dir: str) -> int:
    files = crawl_directory(repo_dir)
    total_lines = 0
    for fpath in files:
        if (not os.path.exists(fpath)):
            continue
        try:
            with open(fpath, 'r', encoding='utf-8', errors='ignore') as f:
                total_lines += sum((1 for _ in f))
        except Exception:
            pass
    return total_lines



def checkout_repo(clone_url: str, repo_name: str, sha: str) -> str:
    repo_dir = get_workspace_dir(repo_name)
    os.makedirs(os.path.dirname(repo_dir), exist_ok=True)
    if (not os.path.exists(repo_dir)):
        logger.info(f'Cloning {clone_url} to {repo_dir}...')
        subprocess.run(['git', 'clone', '--', clone_url, repo_dir], check=True)
    else:
        logger.info(f'Fetching updates for {repo_name}...')
        subprocess.run(['git', 'fetch', 'origin'], cwd=repo_dir, check=True)
    logger.info(f'Checking out {sha}...')
    subprocess.run(['git', 'checkout', '-f', '--', sha], cwd=repo_dir, check=True)
    return repo_dir



def get_changed_files(repo_dir: str, base_sha: str, head_sha: str) -> list:
    res = subprocess.run(['git', 'diff', '--name-only', '--', base_sha, head_sha], cwd=repo_dir, capture_output=True, text=True, check=True)
    return [line.strip() for line in res.stdout.splitlines() if line.strip()]



def get_project_id(repo_dir: str):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute('SELECT id FROM projects WHERE repo_url = %s', (repo_dir,))
            row = cur.fetchone()
            return (row[0] if row else None)
    finally:
        release_connection(conn)



def get_impact_for_changed_files(project_id, changed_files: list) -> dict:
    if ((not project_id) or (not changed_files)):
        return {}
    conn = get_connection()
    impacts = {}
    try:
        with conn.cursor() as cur:
            cur.execute('\n                SELECT id, name, file_path, start_line\n                FROM symbols\n                WHERE project_id = %s AND file_path = ANY(%s)\n                ', (project_id, changed_files))
            symbols = cur.fetchall()
            for (sym_id, name, file_path, start_line) in symbols:
                query = '\n                WITH RECURSIVE impact_chain AS (\n                    SELECT s.name AS source, s.file_path, c.line_number, 1 AS depth, target_sym.name AS target, c.source_symbol_id AS source_id,\n                           ARRAY[c.source_symbol_id] AS path,\n                           FALSE AS cycle\n                    FROM calls c\n                    JOIN symbols s ON c.source_symbol_id = s.id\n                    JOIN symbols target_sym ON c.resolved_symbol_id = target_sym.id\n                    WHERE c.resolved_symbol_id = %s\n                    UNION ALL\n                    SELECT s.name, s.file_path, c.line_number, ic.depth + 1, ic.source, c.source_symbol_id,\n                           ic.path || c.source_symbol_id,\n                           c.source_symbol_id = ANY(ic.path)\n                    FROM impact_chain ic\n                    JOIN calls c ON c.resolved_symbol_id = ic.source_id\n                    JOIN symbols s ON c.source_symbol_id = s.id\n                    WHERE ic.depth < 4 AND NOT ic.cycle\n                )\n                SELECT DISTINCT source, file_path, line_number, depth, target\n                FROM impact_chain WHERE NOT cycle ORDER BY depth ASC, file_path;\n                '
                cur.execute(query, (sym_id,))
                callers = cur.fetchall()
                impacts[name] = {'file_path': file_path, 'line': start_line, 'callers': [{'source': c[0], 'file_path': c[1], 'line': c[2], 'depth': c[3]} for c in callers]}
    finally:
        release_connection(conn)
    return impacts



def merge_impacts(base_impacts: dict, head_impacts: dict) -> dict:
    merged = {}
    all_symbols = (set(base_impacts.keys()) | set(head_impacts.keys()))
    for sym in all_symbols:
        in_base = (sym in base_impacts)
        in_head = (sym in head_impacts)
        if (in_base and in_head):
            status = 'Modified'
            data = head_impacts[sym]
        elif in_head:
            status = 'Added'
            data = head_impacts[sym]
        else:
            status = 'Deleted'
            data = base_impacts[sym]
        merged[sym] = {'status': status, 'file_path': data['file_path'], 'line': data['line'], 'callers': data['callers']}
    return merged



N3MO_COMMENT_MARKER = "<!-- n3mo-impact-report -->"


def format_impact_markdown(merged_impacts: dict, repo_name: str, pr_number: int, total_lines: int) -> str:
    if (not merged_impacts):
        return (
            f'{N3MO_COMMENT_MARKER}\n'
            '### ◈ N3MO Pull Request Impact Analysis\n\n'
            '✓ **Safe to change:** No active symbols were modified/affected in this Pull Request.'
        )

    impacted_symbols = sorted(
        ((name, data) for (name, data) in merged_impacts.items() if data.get('callers')),
        key=(lambda x: (-len(x[1]['callers']), x[1]['file_path'], x[0])),
    )
    isolated_symbols = sorted(
        ((name, data) for (name, data) in merged_impacts.items() if not data.get('callers')),
        key=(lambda x: (x[1]['file_path'], x[0])),
    )

    total_symbols = len(merged_impacts)
    markdown = f'{N3MO_COMMENT_MARKER}\n'
    markdown += '### ◈ N3MO Pull Request Impact Analysis\n\n'
    markdown += (
        f"Analyzed **{total_lines:,} lines of code** across **{total_symbols} modified "
        f"symbol{'s' if total_symbols != 1 else ''}** in PR #{pr_number} — "
        f"**{len(impacted_symbols)} with callers**, **{len(isolated_symbols)} isolated (0 callers)**.\n\n"
    )

    if not impacted_symbols:
        markdown += '✓ **Low Blast Radius:** None of the modified symbols have active callers in the repository.\n\n'
        markdown += f'<details>\n<summary><b>View {len(isolated_symbols)} modified symbols (0 callers)</b></summary>\n\n'
        for (name, data) in isolated_symbols[:50]:
            markdown += f"- `{data['file_path']}:{data['line']}` — `{name}` ({data['status']})\n"
        if len(isolated_symbols) > 50:
            markdown += f"- *...and {len(isolated_symbols) - 50} more*\n"
        markdown += '\n</details>\n'
        return markdown

    if len(impacted_symbols) > 5:
        file_stats: dict[str, dict] = {}
        for (name, data) in impacted_symbols:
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
        markdown += '\n'

    max_table_rows = 20
    shown_symbols = impacted_symbols[:max_table_rows]
    symbol_table = '| File | Symbol | Status | Direct Callers | Total Impacted | Details |\n'
    symbol_table += '| :--- | :--- | :--- | :---: | :---: | :--- |\n'
    details_sections = []
    for (name, data) in shown_symbols:
        status = data['status']
        file_path = data['file_path']
        line = data['line']
        callers = data['callers']
        direct_callers = [c for c in callers if (c['depth'] == 1)]
        ripple_callers = [c for c in callers if (c['depth'] > 1)]
        direct_count = len(direct_callers)
        total_count = len(callers)
        status_badge = f' `{status}`'
        if (status == 'Modified'):
            status_badge = ' 🟠 `Modified`'
        elif (status == 'Added'):
            status_badge = ' 🟢 `Added`'
        elif (status == 'Deleted'):
            status_badge = ' 🔴 `Deleted`'
        symbol_table += f"| `{file_path}` | `{name}` | {status_badge} | {direct_count} | {total_count} | [View Details](#{name.lower()}) |\n"
        details = f'<a name="{name.lower()}"></a>\n'
        details += f"#### ◉ `{name}` ({status})\n"
        details += f"*   **Location:** `{file_path}:{line}`\n"
        if direct_callers:
            details += f"*   **Direct Callers ({len(direct_callers)}):**\n"
            for c in direct_callers[:15]:
                details += f"    *   `{c['source']}` (`{c['file_path']}:{c['line']}`)\n"
            if len(direct_callers) > 15:
                details += f"    *   *...and {len(direct_callers) - 15} more direct callers*\n"
        if ripple_callers:
            details += f"\n<details>\n<summary><b>View {len(ripple_callers)} Ripple Effects</b></summary>\n\n"
            for c in sorted(ripple_callers, key=(lambda x: x['depth']))[:30]:
                indent = ('  ' * (c['depth'] - 1))
                details += f"{indent}* ─▸ `{c['source']}` (`{c['file_path']}:{c['line']}`)\n"
            if len(ripple_callers) > 30:
                details += f"*   *...and {len(ripple_callers) - 30} more downstream callers*\n"
            details += '\n</details>\n'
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
        for (name, data) in isolated_symbols[:50]:
            markdown += f"- `{data['file_path']}:{data['line']}` — `{name}` ({data['status']})\n"
        if len(isolated_symbols) > 50:
            markdown += f"- *...and {len(isolated_symbols) - 50} more*\n"
        markdown += '\n</details>\n'

    markdown += '\n---\n\n'
    if len(shown_symbols) > 5:
        markdown += (
            f"<details>\n"
            f"<summary><b>🔍 Impact Details ({len(shown_symbols)} symbols)</b></summary>\n\n"
            + '\n'.join(details_sections)
            + '\n</details>\n'
        )
    else:
        markdown += '### 🔍 Impact Details\n\n'
        markdown += '\n'.join(details_sections)

    if len(markdown) > 60_000:
        markdown = markdown[:59_500] + '\n\n*...report truncated to fit GitHub comment size limits.*\n'
    return markdown



def post_github_comment(repo_name: str, pr_number: int, body_markdown: str, installation_id: ((str | int) | None)=None) -> dict:
    token = (os.getenv('GITHUB_TOKEN') or os.getenv('GITHUB_PAT'))
    app_id = os.getenv('GITHUB_APP_ID')
    private_key_env = os.getenv('GITHUB_APP_PRIVATE_KEY')
    private_key_path = (os.getenv('GITHUB_APP_PRIVATE_KEY_PATH') or os.getenv('GITHUB_PRIVATE_KEY_PATH'))
    if ((not token) and app_id and (private_key_env or private_key_path) and installation_id):
        logger.info('Authenticating as GitHub App...')
        token = get_github_app_installation_token(app_id, private_key_env, private_key_path, installation_id)
    if (not token):
        logger.warning('⚠️ No GITHUB_TOKEN or GITHUB_APP credentials found. Printing report to stdout.')
        print('\n--- REPORT COMMENT ---\n')
        print(body_markdown)
        print('\n----------------------\n')
        return {'status': 'printed_locally', 'reason': 'no_credentials'}
    headers = {'Authorization': f'token {token}', 'Accept': 'application/vnd.github.v3+json', 'Content-Type': 'application/json', 'User-Agent': 'N3MO-Impact-Tracker'}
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

    req = urllib.request.Request(url, data=json.dumps({'body': body_markdown}).encode('utf-8'), headers=headers, method=method)
    try:
        with urllib.request.urlopen(req) as resp:
            data = json.loads(resp.read().decode())
            action = 'updated' if existing_comment_id else 'posted'
            logger.info(f'Successfully {action} comment to PR #{pr_number}')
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
            import json
            data = json.loads(resp.read().decode())
            return data.get("token")
    except urllib.error.HTTPError as e:
        err_msg = e.read().decode()
        logger.error(f"Failed to get App installation token: {e.code} - {err_msg}")
        raise Exception(f"GitHub App Token Error: {err_msg}")
