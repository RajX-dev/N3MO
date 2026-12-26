# Changelog

All notable changes to N3MO are documented in this file.

## License History

To be explicit for teams auditing dependencies:

- **v0.x – v1.0.x (early releases):** Released under **AGPL-3.0**.
- **v1.x (intermediate experiment):** Temporarily switched to **PolyForm Noncommercial 1.0.0** while exploring commercial boundaries.
- **v2.0.0+ (current & permanent):** Returned to **AGPL-3.0** + optional **[Commercial License](COMMERCIAL.md)** so individuals, open-source maintainers, and companies running N3MO internally can use the CLI, SQLite/PostgreSQL backends, and MCP server freely with zero non-commercial ambiguity. A commercial license is only required to embed N3MO in proprietary products or host it as a commercial multi-tenant service.

---

## [2.1.0] — 2026-12-26

### Added
- **Dynamic `.coverage` context ingestion (`n3mo coverage ingest` / `n3mo index --cov-file`):** Pure-Python reader for `coverage.py` SQLite (`line_bits` + `arc`) and `coverage.json --show-contexts`, storing compact compressed line intervals in `test_line_coverage` (Alembic revision `0002_coverage_and_confidence` + auto SQLite schema upgrade).
- **Hybrid AST + `.coverage` test selection (`n3mo diff --tests-only --mode fast|balanced|strict`):** Fuses diff line hunks (`base_ranges`/`head_ranges` ±2 lines), AST/MRO blast radius, test helpers, and ingested `.coverage` contexts; includes `coverage_backed` and per-test `reasons` in JSON output.
- **Call resolution `confidence_tier` (`DIRECT` | `INFERRED` | `JEDI`) & optional Jedi pass (`n3mo index --jedi` / `n3mo[python]`):** Time-bounded `jedi` lowercase-receiver resolution pass (`svc.method()`).
- **Fault-injection & PR replay benchmark (`benchmarks/replay_prs.py`):** Verifies static vs. hybrid catch rate (`4/4` mutations caught) and CI speedup across real mutations and historical PRs.
- **Expanded bot & test-selection suites (`tests/test_coverage_and_jedi.py`, `tests/test_bot_and_edge_cases.py`):** Verifies `.coverage` parity, dynamic `importlib`/`getattr` dispatch catch, Jedi factory resolution, legacy SQLite auto-migration, stem collision qualification, and sticky GitHub PR PATCH/POST handling.
- **Diff-based CI test selection (`n3mo diff --tests-only`):** Populates `impacted_tests` and `test_selection` in `n3mo diff --format json`, propagates dependencies through test helper modules (`tests/`), handles `mock.patch` / CLI / MCP targets, skips non-code/docs edits, and falls back to the full suite when `conftest.py`, `setup.py`, `pyproject.toml`, `requirements*.txt`, migrations, or workflow files change.
- **Python call-graph accuracy benchmark (`benchmarks/measure_accuracy.py`):** Measures executed-site precision and runtime edge recall against `sys.setprofile` on Django.
- **CI test-selection benchmark (`benchmarks/benchmark_test_selection.py`):** Measures wall-clock `pytest` time saved across historical commits and module edits.
- **Python MRO & typed receiver resolution (`n3mo/core/resolve_calls.py`):** Resolves inherited `self.method()`, `super().method()`, `from pkg import submodule` calls, `ClassName.method()`, and `self.attr` / annotated local receiver types.

### Changed
- **Removed noisy Strategy E global fallback** from `resolve_call_links`, eliminating cross-language and Python builtin (`super`, `set`, `tuple`, `list`, `type`) false edges (Django executed-site precision improved from `78.7%` to `94.3%`, and runtime edge recall improved from `36.5%` to `42.2%`).
- Excluded `vendor/`, `benchmarks/`, and minified `.min.js`/`.bundle.js` assets in `n3mo/core/crawler.py`.
- Aligned documentation across `README.md`, `PRIVACY.md`, `COMMERCIAL.md`, and `server.json`, and added explicit **Limitations** and **Accuracy Benchmarks** sections.

## [2.0.4] — 2026-12-15

### Security
- Bound Docker PostgreSQL ports to loopback (`127.0.0.1:5432:5432`) in `docker-compose.yml` and `n3mo/docker-compose.yml` and replaced hardcoded `n3mo` superuser credentials with generated random passwords stored in `~/.n3mo/postgres.env` (thanks to `@arhuman` / KwalitAI).

### Added
- Alembic schema migrations for PostgreSQL (`n3mo/db/migrations/`).
- Concise `◈ N3MO Verdict` PR comment formatting with AST body/signature classification, surface reachability, pinned `head_sha` call-site links, and collapsible downstream ripples.

## [2.0.0] — 2026-12-03

### Added
- Zero-Docker **SQLite** storage backend at `.n3mo/n3mo.db` as the default local backend (`--postgres` flag retained for container/shared PostgreSQL).
- Returned dual-licensing permanently to **AGPL-3.0 + Commercial**.
