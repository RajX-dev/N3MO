# Copyright (C) 2026 Raj shekhar
#
# This file is part of N3MO.
# N3MO is licensed under the GNU Affero General Public License v3.0 (AGPL-3.0-or-later).
# You may obtain a copy of the License at
# https://www.gnu.org/licenses/agpl-3.0.html

import ast
from collections import defaultdict, deque
import logging
import os
import time
from typing import Any

from n3mo.core.database import (
    bulk_update_call_resolutions,
    get_connection,
    release_connection,
)
from n3mo.core.graph_queries import cursor_is_sqlite, placeholder
from n3mo.core.resolve_imports import get_candidate_file_paths

logger = logging.getLogger("n3mo")


def _ast_name(node: ast.AST) -> str | None:
    """Return dotted identifier text for simple Name/Attribute AST nodes."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        left = _ast_name(node.value)
        return f"{left}.{node.attr}" if left else node.attr
    return None


def _extract_py_type_metadata(
    repo_dir: str, py_files: list[str]
) -> tuple[
    dict[tuple[str, str], list[str]],
    dict[tuple[str, str], dict[str, str]],
    dict[tuple[str, int], dict[str, str]],
]:
    """Extract Python class base lists, ``self.attr`` types, and function local/param types."""
    class_bases: dict[tuple[str, str], list[str]] = {}
    class_attr_types: dict[tuple[str, str], dict[str, str]] = defaultdict(dict)
    fn_var_types: dict[tuple[str, int], dict[str, str]] = defaultdict(dict)

    if not repo_dir or not os.path.isdir(repo_dir):
        return class_bases, class_attr_types, fn_var_types

    for rel in py_files:
        full_path = rel if os.path.isabs(rel) else os.path.join(repo_dir, rel)
        if not os.path.isfile(full_path):
            continue
        try:
            with open(full_path, "r", encoding="utf-8", errors="ignore") as f:
                tree = ast.parse(f.read(), filename=rel)
        except Exception:
            continue

        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                bases = [bn for b in node.bases if (bn := _ast_name(b))]
                if bases:
                    class_bases[(rel, node.name)] = bases
                for item in node.body:
                    if not isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        continue
                    for stmt in ast.walk(item):
                        if (
                            isinstance(stmt, ast.AnnAssign)
                            and isinstance(stmt.target, ast.Attribute)
                            and isinstance(stmt.target.value, ast.Name)
                            and stmt.target.value.id == "self"
                        ):
                            tn = _ast_name(stmt.annotation)
                            if tn:
                                class_attr_types[(rel, node.name)][stmt.target.attr] = tn
                        elif isinstance(stmt, ast.Assign) and isinstance(stmt.value, ast.Call):
                            cn = _ast_name(stmt.value.func)
                            if cn and (cn[0].isupper() or "." in cn):
                                for tgt in stmt.targets:
                                    if (
                                        isinstance(tgt, ast.Attribute)
                                        and isinstance(tgt.value, ast.Name)
                                        and tgt.value.id == "self"
                                    ):
                                        class_attr_types[(rel, node.name)][tgt.attr] = cn
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                all_args = list(node.args.posonlyargs) + list(node.args.args) + list(node.args.kwonlyargs)
                for arg in all_args:
                    if arg.annotation:
                        tn = _ast_name(arg.annotation)
                        if tn:
                            fn_var_types[(rel, node.lineno)][arg.arg] = tn
                for stmt in ast.walk(node):
                    if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                        tn = _ast_name(stmt.annotation)
                        if tn:
                            fn_var_types[(rel, node.lineno)][stmt.target.id] = tn
                    elif isinstance(stmt, ast.Assign) and isinstance(stmt.value, ast.Call):
                        cn = _ast_name(stmt.value.func)
                        if cn and cn.split(".")[-1][:1].isupper():
                            for tgt in stmt.targets:
                                if isinstance(tgt, ast.Name):
                                    fn_var_types[(rel, node.lineno)][tgt.id] = cn

    return class_bases, class_attr_types, fn_var_types


_JEDI_SKIP_METHODS = {
    "append", "extend", "insert", "pop", "remove", "clear", "sort", "reverse",
    "copy", "keys", "values", "items", "setdefault", "strip", "lstrip", "rstrip",
    "split", "rsplit", "splitlines", "join", "replace", "find", "rfind", "index",
    "count", "encode", "decode", "lower", "upper", "title", "capitalize",
    "startswith", "endswith", "format", "isdigit", "isalpha", "isalnum",
    "info", "debug", "warning", "error", "exception", "critical",
}


def _resolve_calls_with_jedi(
    repo_dir: str,
    unresolved_py_calls: list[tuple[str, str, str, int]],
    symbol_by_id: dict[str, dict],
    symbols_by_file_name: dict[tuple[str, str], list[str]],
    max_calls: int = 1200,
    max_seconds: float = 15.0,
) -> list[tuple[str, str, str]]:
    """Optional post-pass resolving lowercase ``obj.method()`` calls via Jedi.

    Bounded by *max_calls* and *max_seconds* so large repos cannot stall indexing.
    Returns ``[(resolved_symbol_id, 'JEDI', call_id), ...]``.
    """
    if (
        not repo_dir
        or not os.path.isdir(repo_dir)
        or not unresolved_py_calls
        or os.getenv("N3MO_DISABLE_JEDI", "").strip() == "1"
    ):
        return []

    try:
        import jedi  # type: ignore[import-not-found]
    except ImportError:
        return []

    repo_abs = os.path.abspath(repo_dir)
    repo_norm = repo_abs.replace("\\", "/").rstrip("/") + "/"
    try:
        project = jedi.Project(path=repo_abs)
    except Exception:
        return []

    scripts_cache: dict[str, tuple[Any, list[str]]] = {}
    resolved: list[tuple[str, str, str]] = []
    deadline = time.monotonic() + max_seconds

    for call_id, caller_file, call_name, line_no in unresolved_py_calls[:max_calls]:
        if time.monotonic() > deadline:
            logger.info(f"🧠 Jedi time budget ({max_seconds:.0f}s) reached; keeping {len(resolved)} resolved edges.")
            break
        if not line_no or call_name.count(".") != 1:
            continue
        method_name = call_name.rsplit(".", 1)[-1]
        if not method_name or method_name in _JEDI_SKIP_METHODS or "(" in call_name:
            continue

        cached = scripts_cache.get(caller_file)
        if cached is None:
            full_path = caller_file if os.path.isabs(caller_file) else os.path.join(repo_abs, caller_file)
            if not os.path.isfile(full_path):
                scripts_cache[caller_file] = (None, [])
                continue
            try:
                with open(full_path, "r", encoding="utf-8", errors="ignore") as f:
                    src_text = f.read()
                script = jedi.Script(code=src_text, path=full_path, project=project)
                scripts_cache[caller_file] = (script, src_text.splitlines())
            except Exception:
                scripts_cache[caller_file] = (None, [])
                continue
            cached = scripts_cache[caller_file]

        script, lines = cached
        if script is None or line_no < 1 or line_no > len(lines):
            continue

        line_str = lines[line_no - 1]
        col = line_str.find(call_name)
        if col != -1:
            col = col + len(call_name) - len(method_name)
        else:
            needle = f".{method_name}"
            idx = line_str.find(needle)
            if idx == -1:
                continue
            col = idx + 1

        try:
            defns = script.goto(line_no, col, follow_imports=True)
        except Exception:
            continue

        for defn in defns:
            mod_path = getattr(defn, "module_path", None)
            defn_name = getattr(defn, "name", None)
            if not mod_path or not defn_name:
                continue
            mod_norm = os.path.abspath(str(mod_path)).replace("\\", "/")
            if not mod_norm.startswith(repo_norm):
                continue
            rel_tgt = mod_norm[len(repo_norm) :]
            cands = symbols_by_file_name.get((rel_tgt, defn_name))
            if not cands:
                continue
            tgt_id = cands[0]
            if len(cands) > 1 and getattr(defn, "line", None):
                defn_line = int(defn.line)
                tgt_id = min(
                    cands,
                    key=lambda sid: abs((symbol_by_id[sid].get("start_line") or 0) - defn_line),
                )
            resolved.append((tgt_id, "JEDI", call_id))
            break

    return resolved


def resolve_call_links(project_id: str, enable_jedi: bool | None = None) -> None:
    """Resolve extracted calls against symbol definitions using scope, MRO, and optional Jedi."""
    logger.info("🔗 Linking function calls (Scope-Aware + MRO Strategy)...")
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            is_sqlite = cursor_is_sqlite(cur, conn)
            ph = placeholder(cur, conn)

            cur.execute(
                f"SELECT repo_url FROM projects WHERE id = {ph}",
                (project_id,),
            )
            proj_row = cur.fetchone()
            repo_dir = proj_row[0] if proj_row and proj_row[0] else ""

            # 1. Fetch all symbols in the project
            cur.execute(
                f"SELECT id, name, file_path, parent_id, kind, start_line FROM symbols WHERE project_id = {ph}",
                (project_id,),
            )
            symbols_rows = cur.fetchall()

            symbol_by_id: dict[str, dict] = {}
            symbols_by_file_name: dict[tuple[str, str], list[str]] = {}
            symbols_by_class_member: dict[tuple[str, str], str] = {}
            classes_by_file_name: dict[tuple[str, str], str] = {}
            py_files_set: set[str] = set()

            for s_id, s_name, s_file, s_parent, s_kind, s_start in symbols_rows:
                s_file_norm = s_file.replace("\\", "/")
                symbol_info = {
                    "id": s_id,
                    "name": s_name,
                    "file_path": s_file_norm,
                    "parent_id": s_parent,
                    "kind": s_kind,
                    "start_line": s_start,
                }
                symbol_by_id[s_id] = symbol_info
                symbols_by_file_name.setdefault((s_file_norm, s_name), []).append(s_id)
                if s_parent:
                    symbols_by_class_member[(s_parent, s_name)] = s_id
                if s_kind == "CLASS":
                    classes_by_file_name[(s_file_norm, s_name)] = s_id
                if s_file_norm.endswith(".py"):
                    py_files_set.add(s_file_norm)

            # 2. Fetch all resolved imports & build submodule/module alias index
            cur.execute(
                f"SELECT file_path, module, name, alias, resolved_symbol_id FROM imports WHERE project_id = {ph}",
                (project_id,),
            )
            imports_rows = cur.fetchall()

            imports_by_alias: dict[tuple[str, str], str] = {}
            imports_modules_by_alias: dict[tuple[str, str], list[str]] = defaultdict(list)

            for imp_file, imp_mod, imp_name, imp_alias, resolved_id in imports_rows:
                imp_file_norm = imp_file.replace("\\", "/")
                alias = imp_alias or imp_name
                if alias:
                    if resolved_id:
                        imports_by_alias[(imp_file_norm, alias)] = resolved_id
                    if imp_name and imp_mod:
                        if imp_mod == ".":
                            imports_modules_by_alias[(imp_file_norm, alias)].append(f".{imp_name}")
                        else:
                            imports_modules_by_alias[(imp_file_norm, alias)].append(f"{imp_mod}.{imp_name}")
                    if imp_mod:
                        imports_modules_by_alias[(imp_file_norm, alias)].append(imp_mod)
                elif imp_mod:
                    mod_alias = imp_mod.split(".")[-1].split("/")[-1]
                    imports_modules_by_alias[(imp_file_norm, mod_alias)].append(imp_mod)
                    imports_modules_by_alias[(imp_file_norm, imp_mod)].append(imp_mod)

            # 3. Extract Python inheritance & local/self.attr type hints (gracefully empty if off-disk)
            class_bases, class_attr_types, fn_var_types = _extract_py_type_metadata(
                repo_dir, sorted(py_files_set)
            )

            def _resolve_class_ref(from_file: str, ref: str) -> str | None:
                if "." in ref:
                    parts = ref.split(".")
                    mod_alias, cls_name = ".".join(parts[:-1]), parts[-1]
                    for mod_path in imports_modules_by_alias.get((from_file, mod_alias), []):
                        for cand in get_candidate_file_paths(from_file, mod_path):
                            cid = classes_by_file_name.get((cand, cls_name))
                            if cid:
                                return cid
                    return None
                cid = classes_by_file_name.get((from_file, ref))
                if cid:
                    return cid
                imp_sym = imports_by_alias.get((from_file, ref))
                if imp_sym and symbol_by_id.get(imp_sym, {}).get("kind") == "CLASS":
                    return imp_sym
                return None

            parent_classes: dict[str, list[str]] = defaultdict(list)
            for (f_path, cls_name), bases in class_bases.items():
                cid = classes_by_file_name.get((f_path, cls_name))
                if not cid:
                    continue
                for base_ref in bases:
                    bid = _resolve_class_ref(f_path, base_ref)
                    if bid and bid != cid:
                        parent_classes[cid].append(bid)

            def _lookup_member_mro(cls_id: str, member_name: str, skip_self: bool = False) -> str | None:
                queue: deque[str] = deque(parent_classes.get(cls_id, [])) if skip_self else deque([cls_id])
                visited: set[str] = set()
                while queue:
                    cur_cls = queue.popleft()
                    if cur_cls in visited:
                        continue
                    visited.add(cur_cls)
                    hit = symbols_by_class_member.get((cur_cls, member_name))
                    if hit:
                        return hit
                    queue.extend(parent_classes.get(cur_cls, []))
                return None

            def _enclosing_class_id(sym_id: str) -> str | None:
                cur_s = symbol_by_id.get(sym_id)
                while cur_s:
                    if cur_s["kind"] == "CLASS":
                        return str(cur_s["id"])
                    pid = cur_s.get("parent_id")
                    cur_s = symbol_by_id.get(pid) if pid else None
                return None

            # 4. Resolve all calls strictly via Class/MRO, Local, Direct Import, Qualified Import, or Typed Receiver
            cur.execute(
                f"SELECT id, source_symbol_id, call_name, line_number FROM calls WHERE project_id = {ph}",
                (project_id,),
            )
            calls_rows = cur.fetchall()

            resolved_calls: list[tuple[str, str, str]] = []
            unresolved_py_calls: list[tuple[str, str, str, int]] = []
            for call_id, src_sym_id, call_name, line_no in calls_rows:
                src_sym = symbol_by_id.get(src_sym_id)
                if not src_sym:
                    continue

                caller_file = src_sym["file_path"]
                cls_id = _enclosing_class_id(src_sym_id)

                norm_call_name = call_name
                is_method_call = False
                is_super_call = False
                if norm_call_name.startswith("self.") or norm_call_name.startswith("this."):
                    norm_call_name = norm_call_name[5:]
                    is_method_call = True
                elif norm_call_name.startswith("super()."):
                    norm_call_name = norm_call_name[len("super()."):]
                    is_super_call = True

                matched_id: str | None = None
                confidence_tier = "DIRECT"

                # --- STRATEGY A: Class & Inherited MRO Scope ---
                if cls_id and "." not in norm_call_name:
                    if is_super_call:
                        matched_id = _lookup_member_mro(cls_id, norm_call_name, skip_self=True)
                        if matched_id:
                            confidence_tier = "INFERRED"
                    elif is_method_call:
                        direct_member = symbols_by_class_member.get((cls_id, norm_call_name))
                        if direct_member:
                            matched_id = direct_member
                            confidence_tier = "DIRECT"
                        else:
                            matched_id = _lookup_member_mro(cls_id, norm_call_name, skip_self=True)
                            if matched_id:
                                confidence_tier = "INFERRED"
                    elif not caller_file.endswith(".py"):
                        matched_id = symbols_by_class_member.get((cls_id, norm_call_name))

                # --- STRATEGY B: Local File Scope ---
                if not matched_id and not is_method_call and not is_super_call and "." not in norm_call_name:
                    local_syms = symbols_by_file_name.get((caller_file, norm_call_name))
                    if local_syms:
                        matched_id = local_syms[0]
                        confidence_tier = "DIRECT"

                # --- STRATEGY C: Direct Imports ---
                if not matched_id and not is_method_call and not is_super_call and "." not in norm_call_name:
                    matched_id = imports_by_alias.get((caller_file, norm_call_name))
                    if matched_id:
                        confidence_tier = "DIRECT"

                # --- STRATEGY D: Qualified Imports, Class Methods & Typed Receivers ---
                if not matched_id and "." in norm_call_name:
                    parts = norm_call_name.split(".")
                    suffix = parts[-1]
                    for prefix in (".".join(parts[:-1]), parts[0]):
                        for imported_module in imports_modules_by_alias.get((caller_file, prefix), []):
                            for candidate in get_candidate_file_paths(caller_file, imported_module):
                                cand_syms = symbols_by_file_name.get((candidate, suffix))
                                if cand_syms:
                                    matched_id = cand_syms[0]
                                    confidence_tier = "DIRECT"
                                    break
                            if matched_id:
                                break
                        if matched_id:
                            break

                    if not matched_id and len(parts) == 2 and not is_method_call and not is_super_call:
                        target_cls = _resolve_class_ref(caller_file, parts[0])
                        if target_cls:
                            matched_id = _lookup_member_mro(target_cls, parts[1])
                            if matched_id:
                                confidence_tier = "INFERRED"

                    if not matched_id and len(parts) == 2 and not is_super_call:
                        type_ref: str | None = None
                        if is_method_call and cls_id:
                            cls_info = symbol_by_id.get(cls_id)
                            if cls_info:
                                type_ref = class_attr_types.get(
                                    (cls_info["file_path"], cls_info["name"]), {}
                                ).get(parts[0])
                        elif not is_method_call:
                            fn_vars = fn_var_types.get((caller_file, src_sym["start_line"]), {})
                            type_ref = fn_vars.get(parts[0])

                        if type_ref:
                            target_cls = _resolve_class_ref(caller_file, type_ref)
                            if target_cls:
                                matched_id = _lookup_member_mro(target_cls, parts[1])
                                if matched_id:
                                    confidence_tier = "INFERRED"

                if matched_id:
                    resolved_calls.append((matched_id, confidence_tier, call_id))
                elif caller_file.endswith(".py") and "." in call_name and not is_method_call and not is_super_call:
                    unresolved_py_calls.append((call_id, caller_file, call_name, line_no or 0))

            use_jedi = (os.getenv("N3MO_ENABLE_JEDI", "").strip() == "1") if enable_jedi is None else enable_jedi
            if use_jedi and unresolved_py_calls:
                jedi_resolved = _resolve_calls_with_jedi(
                    repo_dir, unresolved_py_calls, symbol_by_id, symbols_by_file_name
                )
                if jedi_resolved:
                    resolved_calls.extend(jedi_resolved)
                    logger.info(f"🧠 Resolved {len(jedi_resolved)} additional Python receiver calls via Jedi.")

            # 5. Write back to database in bulk (reset first so re-linking is idempotent)
            cur.execute(
                f"UPDATE calls SET resolved_symbol_id = NULL, confidence_tier = NULL WHERE project_id = {ph}",
                (project_id,),
            )
            if resolved_calls:
                bulk_update_call_resolutions(cur, resolved_calls, is_sqlite)
                conn.commit()
                logger.info(f"🔗 Resolved {len(resolved_calls)} calls using scope-aware + MRO analysis.")
            else:
                conn.commit()
                logger.info("🔗 No calls resolved.")

    except Exception as e:
        logger.error(f"❌ Call resolution failed: {e}")
        conn.rollback()
    finally:
        release_connection(conn)
