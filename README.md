<!-- mcp-name: io.github.RajX-dev/n3mo -->
<div align="center">

<img src="docs/n3mo_intro.gif" alt="N3MO In Action" width="750">

<br>

![N3MO Banner](https://img.shields.io/badge/N3MO-Code%20Intelligence%20Layer-blue?style=for-the-badge)
[![SaaS Pipeline](https://img.shields.io/badge/Enterprise_CI%2FCD-Deployed_on_n3mo.shop-7B61FF?style=for-the-badge&logo=vercel)](https://n3mo.shop)
[![PyPI version](https://img.shields.io/pypi/v/n3mo?style=for-the-badge&logo=pypi&logoColor=white)](https://pypi.org/project/n3mo/)
[![License: AGPL-3.0](https://img.shields.io/badge/license-AGPL--3.0-059669?style=for-the-badge)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.10+-3776AB?style=for-the-badge&logo=python)](https://www.python.org)
[![Zero Docker](https://img.shields.io/badge/SQLite-Zero_Docker_Default-0F766E?style=for-the-badge&logo=sqlite&logoColor=white)](#installation)
[![Status](https://img.shields.io/badge/status-stable-brightgreen?style=for-the-badge)]()
[![Pre-Incubated at DTU IIF](https://img.shields.io/badge/Pre--Incubated-DTU_IIF-0EA5E9?style=for-the-badge)](https://www.dtuiif.co.in)
[![MCP Registry](https://img.shields.io/badge/MCP-Registry-purple?style=for-the-badge)](https://registry.modelcontextprotocol.io/?q=n3mo)

[![PyPI Downloads](https://static.pepy.tech/personalized-badge/n3mo?period=total&units=INTERNATIONAL_SYSTEM&left_color=BLACK&right_color=GREEN&left_text=downloads)](https://pepy.tech/projects/n3mo)
[![Sponsor](https://img.shields.io/badge/Sponsor-❤_GitHub_Sponsors-ea4aaa?style=for-the-badge&logo=githubsponsors&logoColor=white)](https://github.com/sponsors/RajX-dev)
[![Discord](https://img.shields.io/badge/Discord-Join_Community-7289da?style=for-the-badge&logo=discord&logoColor=white)](https://discord.gg/cTgZKHf2G)


**A Python-first static call-graph & diff-based test-selection engine that turns git diffs into exact blast-radius verdicts and runnable CI test targets.**

*Parse once. Run only the tests your diff actually touches.*

> *"Text diffs don't tell you which downstream entry points or tests a change can reach. N3MO parses your codebase's ASTs locally into SQLite (or PostgreSQL), traces transitive callers, and outputs the exact test subset to run in CI."*
>
> **[Automate PR blast-radius verdicts at n3mo.shop →](https://n3mo.shop)**

**📜 Dual-Licensed under [AGPL-3.0](LICENSE) + [Commercial License](COMMERCIAL.md)** — Free for individuals, open source, and internal team use. • [License History (CHANGELOG) →](CHANGELOG.md)

[What is N3MO](#-what-is-n3mo) • [Capabilities](#-core-capabilities) • [Installation](#-installation) • [Test Selection](#-diff-based-test-selection-ci) • [MCP](#-model-context-protocol-mcp) • [Benchmarks](#-benchmarks) • [Limitations](#-limitations) • [Sponsor](#-sponsor)

</div>


---

## 🎯 What is N3MO?

N3MO is a symbol-centric code intelligence layer. Instead of scanning raw text, it parses your source code's ASTs, maps call graphs, and models dependencies in a queryable relational database — deterministically, with **zero LLM calls at index time**.

For engineering leaders and teams, N3MO acts as a **structural insurance policy** for your codebases.

### 💡 Why N3MO?

* **🛡️ Eliminate Regression Risks** — Utility functions are rarely refactored because developers fear unknown side effects. N3MO maps the transitive blast radius of any symbol to arbitrary depth, showing you exactly what will break before you make the edit. **[Automate this in your CI/CD →](https://n3mo.shop)**
* **🏎️ Rapid Developer Onboarding** — Instead of senior engineers spending hours explaining codebase flow to new hires, developers run one command to visualize complex call chains and parent-child dependencies interactively.
* **🤖 AI-Agent Ready Infrastructure** — Modern LLM agents (Cursor, Claude Desktop) are limited by context windows and text search. N3MO's native MCP server lets agents query the actual code graph, enabling fast, hallucination-free refactoring.
* **⚡ No Embeddings, No Drift** — N3MO is pure static analysis: Tree-sitter + Python AST parsing into local SQLite (`.n3mo/n3mo.db`) or PostgreSQL. There's no vector index to keep in sync and no embedding cost per repo.
* **🧪 Diff-Based Test Selection** — `n3mo diff main --tests-only` maps changed symbols and transitive callers onto test imports, `mock.patch` targets, and helper modules so CI runs only impacted tests (with automatic full-suite fallback on `conftest.py` / config / migration edits).

### 📊 How N3MO Compares

| Capability | Grep / Text Search | IDE "Find References" | N3MO Code Graph |
| :--- | :--- | :--- | :--- |
| **Analysis Basis** | Substring matching | AST-based, direct refs only | Relational knowledge graph |
| **Transitive Traversal** | ❌ None | ❌ Manual, one level at a time | ⚡ **Instant to arbitrary depth** |
| **Blast Radius Mapping** | ❌ None | ❌ Flat search-result list | 🎨 **Interactive visual orbit map** |
| **CI/CD Integration** | ❌ None | ❌ Bound to IDE runtime | ⚙️ **Dockerized CLI + CTE queries** |
| **AI Agent Integration** | ❌ Injected file chunks | ⚠️ Manual context copy | 🤖 **Native MCP server** |
| **Language Coverage** | ✅ Any text file | ⚠️ Language-specific plugins | 🐍 **Python-first** (+ JS/TS/Java depth, 27 grammars total) |
| **Indexing Method** | N/A | N/A | ✅ **Deterministic AST parse — no embeddings, no LLM calls** |

### 🛠️ The Core Problem N3MO Solves

<table>
<tr>
<td width="50%">

**❌ Without N3MO**
<pre>
Developer: "Where does 'login' appear?"
Tool:      grep -r "login" .
Result:    647 matches across 89 files
           ...now what?
</pre>

</td>
<td width="50%">

**✅ With N3MO**
<pre>
Developer: "What breaks if I change login?"
Tool:      n3mo impact "login"
Result:    3 direct callers → 5 ripple effects
           Full blast radius in < 50ms
</pre>

</td>
</tr>
</table>

> **N3MO doesn't find text — it understands structure.** It traces the actual call graph, not string matches.

**Questions N3MO answers instantly:**

| | Question | How |
|:---:|:---|:---|
| 🔎 | What functions and classes exist in this repo? | Full symbol index across 27 languages |
| 🎯 | Where is this symbol used — directly *and* transitively? | Recursive CTE traversal to arbitrary depth |
| 💥 | What is the **blast radius** of changing this function? | Interactive orbit map with depth slider |
| 🕸️ | How do these components actually connect? | Call graph + parent-child hierarchy |
| 🤖 | Can my AI agent understand this codebase structurally? | Native MCP server for Cursor / Claude |

---

## 👥 Who it's for

| | Start here |
|---|---|
| **Individual Developers** | `pip install n3mo` → index locally into zero-Docker SQLite, query impact, and run targeted pytest suites. Open source and free under **AGPL-3.0**. |
| **Code Reviewers & Team Leads** | Stop merging blindly. Install the **N3MO GitHub App / Webhook** via [n3mo.shop](https://n3mo.shop) for concise `◈ N3MO Verdict` PR comments. |
| **CI & Platform Teams** | Plug `pytest $(n3mo diff main --tests-only)` into CI to skip unrelated test files on scoped PRs while falling back automatically on global fixture/config edits. |


---


## ✨ Core Capabilities

### Ingestion & Parsing

* **Multi-language support** — Deep Python call-graph resolution (scope, imports, MRO inheritance, `super()`, typed receivers); JS/TS and Java support partial call resolution; 24 additional Tree-sitter grammars provide symbol extraction and basic local matching.
* **Parallel AST ingestion** — `ProcessPoolExecutor` distributes CPU-bound parsing across all available cores
* **Incremental re-indexing** — SHA-256 file hashing skips unchanged files automatically
* **Idempotent operations** — re-running ingestion produces identical results without duplication
* **Smart exclusions** — filters build artifacts, `vendor/`, minified `.min.js`/`.bundle.js`, and excludes `tests/` from the production symbol graph (crawled separately for `--tests-only`)

### Analysis & Querying

* **Symbol extraction** — functions, classes, methods with full file path + line context
* **Hierarchical modeling** — parent-child relationships (Module → Class → Method)
* **Call graph construction** — who calls whom, resolved at ingestion time
* **Scope + MRO resolution** — class & inherited MRO (`self.`, `super().`) > local file > direct imports > qualified submodule/typed-receiver paths (no noisy global name guessing)
* **Blast radius analysis** — recursive SQL CTE traversal (SQLite & PostgreSQL) to arbitrary depth with cycle guards

### Performance

* **Connection pooling** — `ThreadedConnectionPool` eliminates per-symbol DB round trips
* **Batch inserts** — symbols, imports, and calls batched per file in single transactions
* **Optimized queries** — `SPLIT_PART` fix delivered a 2× speedup on call resolution

### Visualization & Integration

* **Interactive graph** — vis.js orbit map with click-to-inspect nodes, sidebar, and depth slider
* **Dark mode** — toggleable canvas dark mode with real-time node/edge updates, persisted in `localStorage`
* **Premium styling** — sleek interactive dashboard landing page UI and graph visualizer styled with `Bricolage Grotesque`, `Inter`, and `JetBrains Mono` typography
* **[SKILL.md](SKILL.md)** profile — system instructions to configure Claude as an impact-aware coding agent
* **Native MCP server** — first-class integration with Cursor, Claude Desktop, and Windsurf
* **Git hooks** — automatic re-indexing on every commit
* **CI pipeline** — GitHub Actions with linting (`ruff`), type checking (`mypy`), and `pytest`


---

---


## 🌐 Supported Languages

<div align="center">

| | | | |
|:---:|:---:|:---:|:---:|
| ![Python](https://img.shields.io/badge/Python-3776AB?logo=python&logoColor=white) | ![JavaScript](https://img.shields.io/badge/JavaScript-F7DF1E?logo=javascript&logoColor=black) | ![TypeScript](https://img.shields.io/badge/TypeScript-3178C6?logo=typescript&logoColor=white) | ![Go](https://img.shields.io/badge/Go-00ADD8?logo=go&logoColor=white) |
| ![Rust](https://img.shields.io/badge/Rust-000000?logo=rust&logoColor=white) | ![Java](https://img.shields.io/badge/Java-ED8B00?logo=openjdk&logoColor=white) | ![C](https://img.shields.io/badge/C-A8B9CC?logo=c&logoColor=black) | ![C++](https://img.shields.io/badge/C++-00599C?logo=cplusplus&logoColor=white) |
| ![C#](https://img.shields.io/badge/C%23-239120?logo=csharp&logoColor=white) | ![Kotlin](https://img.shields.io/badge/Kotlin-7F52FF?logo=kotlin&logoColor=white) | ![Swift](https://img.shields.io/badge/Swift-F05138?logo=swift&logoColor=white) | ![Scala](https://img.shields.io/badge/Scala-DC322F?logo=scala&logoColor=white) |
| ![Ruby](https://img.shields.io/badge/Ruby-CC342D?logo=ruby&logoColor=white) | ![PHP](https://img.shields.io/badge/PHP-777BB4?logo=php&logoColor=white) | ![Haskell](https://img.shields.io/badge/Haskell-5D4F85?logo=haskell&logoColor=white) | ![Perl](https://img.shields.io/badge/Perl-39457E?logo=perl&logoColor=white) |
| ![Lua](https://img.shields.io/badge/Lua-2C2D72?logo=lua&logoColor=white) | ![R](https://img.shields.io/badge/R-276DC3?logo=r&logoColor=white) | ![Elixir](https://img.shields.io/badge/Elixir-4B275F?logo=elixir&logoColor=white) | ![Dart](https://img.shields.io/badge/Dart-0175C2?logo=dart&logoColor=white) |
| ![Groovy](https://img.shields.io/badge/Groovy-4298B8?logoColor=white) | ![PowerShell](https://img.shields.io/badge/PowerShell-5391FE?logo=powershell&logoColor=white) | ![MATLAB](https://img.shields.io/badge/MATLAB-orange?logoColor=white) | ![Delphi](https://img.shields.io/badge/Delphi-EE1F35?logo=delphi&logoColor=white) |
| ![Bash](https://img.shields.io/badge/Bash-4EAA25?logo=gnubash&logoColor=white) | ![Zig](https://img.shields.io/badge/Zig-F7A41D?logo=zig&logoColor=black) | ![OCaml](https://img.shields.io/badge/OCaml-EC6813?logo=ocaml&logoColor=white) | *…and more* |

</div>

> Tree-sitter symbol parsing supports 27 languages, but **N3MO is Python-first**: deep call resolution (MRO, `super()`, submodule imports, receiver types) and published precision/recall benchmarks currently apply to **Python** (with JS/TS and Java at partial depth, and remaining grammars at symbol-index level). See [Limitations](#-limitations).


---

---


## 🚀 Installation

### Prerequisites

![SQLite](https://img.shields.io/badge/Storage-SQLite_(Zero_Docker)-0F766E?logo=sqlite&logoColor=white)
![Python](https://img.shields.io/badge/Python-3.10+-3776AB?logo=python)
![Git](https://img.shields.io/badge/Git-Required-F05032?logo=git)

### Quick start (Zero Docker)

Install N3MO directly from PyPI and run immediately on any repository (stores index locally in `.n3mo/n3mo.db`):

```bash
pip install n3mo

# Index your repo and query blast radius immediately
cd /path/to/your/project
n3mo index
n3mo diff main
n3mo diff main --tests-only
n3mo impact my_function
```

### ⚡ Diff-Based Test Selection (CI)

Turn your PR diff's blast radius and runtime coverage directly into a `pytest` target list:

```bash
# Optional: seed dynamic line-to-test mappings once from your main CI run
pytest --cov=. --cov-context=test
n3mo coverage ingest

# Run only the tests impacted by your PR diff (modes: fast | balanced | strict)
pytest $(n3mo diff origin/main --tests-only)

# Or inspect JSON selection metadata (`impacted_tests`, `coverage_backed`, `reasons`)
n3mo diff origin/main --format json
```

When shared fixtures or packaging files change (`conftest.py`, `setup.py`, `pyproject.toml`, `requirements*.txt`, migrations, `.github/workflows/`), `n3mo diff` sets `full_suite_recommended: true` and selects the full suite automatically. On documentation-only changes (`README.md`, `.md`, images), it selects `0` tests.

Pass `--format json` on `n3mo diff` or `n3mo impact` for machine-readable output. For container PostgreSQL instead of local SQLite, pass `--postgres` or run `n3mo setup --postgres`.

Alternatively, for contributors running in editable mode:
```bash
git clone https://github.com/RajX-dev/N3MO.git
cd N3MO
pip install -e .
n3mo index
```


---

---


## 💻 Usage

### Index a repository

```bash
cd /path/to/your/project
n3mo index
```

**What gets indexed:**
* ✅ Source files in all 27 supported languages
* ❌ Virtual environments (`venv/`, `.venv/`)
* ❌ Dependencies (`node_modules/`, `site-packages/`)
* ❌ Build artifacts (`.git/`, `__pycache__/`, `dist/`)
* ❌ Test / fixture directories (`tests/`, `mocks/`, `specs/`)

### Visualizer

#### Dark Mode — Radial Layout
![Dark Mode Radial Layout](docs/images/dark_mode_radial.png)

#### Horizontal Tree View
![Horizontal Tree View](docs/images/horizontal_tree.png)

**Example terminal output:**

```
  ◈ IMPACT ANALYSIS
  ──────────────────────────────────────────────────────────────────
  Target:  authenticate_user
  ──────────────────────────────────────────────────────────────────

  ◉ Direct Callers  (3 symbols)

  ▸ login_endpoint             api/auth.py:12
  ▸ refresh_token              api/token.py:23
  ▸ validate_session           middleware/auth.py:89

  ◎ Ripple Effects  (5 symbols)

    ╰─▸ POST /login              routes.py:67
    ╰─▸ admin_login              admin/views.py:34
    ╰─▸ require_auth             decorators.py:12
    ╰─▸ dashboard_view           views/dashboard.py:8
    ╰─▸ settings_view            views/settings.py:22

  ──────────────────────────────────────────────────────────────────
  Total impacted: 8 references  │  depth ≤ 3
```

### Dependency graph visualization

```mermaid
graph LR
    A[main.py] --> B[auth.py::login]
    A --> C[db.py::connect]
    B --> D[utils.py::hash_password]
    B --> E[models.py::User]
    C --> F[config.py::DB_URI]

    style A fill:#ff6b6b,stroke:#c92a2a,stroke-width:2px,color:#fff
    style B fill:#4ecdc4,stroke:#0ca89e,stroke-width:2px,color:#000
    style C fill:#45b7d1,stroke:#1098ad,stroke-width:2px,color:#000
    style D fill:#96ceb4,stroke:#63b598,stroke-width:2px,color:#000
    style E fill:#ffd93d,stroke:#f5c200,stroke-width:2px,color:#000
    style F fill:#e0e0e0,stroke:#a0a0a0,stroke-width:2px,color:#000
```


---

---


## 🎥 Tutorial

<div align="center">

### See N3MO in Action — Full Walkthrough

https://github.com/user-attachments/assets/tutorial.mp4

<video src="docs/tutorial.mp4" width="800" autoplay loop muted playsinline>
  Your browser does not support the video tag.
</video>

<br>

*Index a repository, trace blast radius, and visualize the dependency graph — all in under 30 seconds.*

</div>

**What the tutorial covers:**

| Step | What You'll See |
|:---|:---|
| **1. Install & Index** | `pip install n3mo` → `n3mo index` builds the local `.n3mo/n3mo.db` SQLite graph (zero Docker) |
| **2. Index a Codebase** | `n3mo index` parses ASTs across 27 languages and builds the call graph |
| **3. Query Impact** | `n3mo impact "symbol_name"` traces direct callers and transitive ripple effects |
| **4. Visualize** | `--graph` flag launches the interactive orbit map in your browser |
| **5. PR Webhook** | A live GitHub PR triggers N3MO's automated blast-radius comment |

> 💡 **Prefer hands-on?** Follow the [Quick Start](#-installation) to run N3MO locally in under 60 seconds.


---

---


## 🤖 Model Context Protocol (MCP)

N3MO includes a native MCP server that exposes repository analysis and graph traversal tools to LLM agents (like Claude, Cursor, or Windsurf).

### Automatic Claude Desktop Setup
```bash
# Navigate to the workspace you want Claude to analyze, then run:
n3mo mcp install
```
This registers N3MO and sets up the paths automatically. Restart Claude Desktop and you're ready!

### 🧠 Claude Skill (System Instructions)
To configure Claude to run N3MO impact queries proactively before changing code in the editor, import or copy-paste the custom instructions from the **[SKILL.md](SKILL.md)** profile.

### Cursor Setup
1. Go to **Settings → Models → MCP**.
2. Click **+ Add New MCP Server**.
3. Set the configuration details:
   * **Name**: `n3mo`
   * **Type**: `command`
   * **Command**: `n3mo mcp start` (or `uvx n3mo mcp start` to run directly)
   * **Environment Variables**: `TARGET_CODE_DIR=/absolute/path/to/your/active/workspace`
4. Click Save, and Cursor will instantly be able to index and query your workspace blast radius.

### 🏢 Team CI & Commercial Automation
*Using N3MO across team repositories or commercial developer tools?* Individual engineers and teams can run local zero-Docker SQLite indexing and MCP under **AGPL-3.0** with no setup overhead.

Teams wanting managed PR automation or devtool makers embedding N3MO inside commercial products without AGPL obligations can get a commercial license at **[n3mo.shop](https://n3mo.shop)** (see **[COMMERCIAL.md](COMMERCIAL.md)**).

### 🧰 Available MCP Tools

| Tool | Description |
|:---|:---|
| `n3mo_index` | Ingests and indexes the codebase |
| `n3mo_search_symbol` | Locates the definition of a symbol across the workspace (file path, line number) |
| `n3mo_get_dependencies` | Finds all external symbols that a given symbol calls (supports optional `file_path` disambiguation) |
| `n3mo_get_file_symbols` | Lists all classes and functions defined inside a specific file |
| `n3mo_get_blast_radius` | Traces the transitive impact/call graph of a symbol with call-site lines and Mermaid diagram (supports `file_path` disambiguation) |
| `n3mo_diff_impact` | Analyzes git diff hunks against a base branch/commit (`main`, `HEAD~1`) to compute exact blast radius |


---

---


## ☁️ Hosted PR Automation (`n3mo.shop`)

Running static AST checks locally is fast, and **[n3mo.shop](https://n3mo.shop)** packages the same PR diff engine as a managed GitHub webhook for teams that don't want to maintain CI glue.

* **Zero-Config Webhooks:** Connect a repository on `n3mo.shop` without YAML boilerplate.
* **Concise `◈ N3MO Verdict` Comments:** Posts reachable surfaces (CLI/MCP/API/worker), static test linkage, body vs. signature change classification, pinned `head_sha` call sites, and collapsible downstream ripples.
* **Ephemeral Checkouts & Privacy:** PR webhooks run against temporary git checkouts solely to parse AST structure, count LOC for plan quotas, and post the verdict comment—without sending your code to third-party LLM or embedding APIs. See [PRIVACY.md](PRIVACY.md) and [SECURITY.md](SECURITY.md).

**[Try the Free Tier at n3mo.shop →](https://n3mo.shop)**


---

## 📊 Benchmarks

All benchmarks measured on **Intel i5-13450HX, 24 GB RAM, NVMe SSD**.

### Django — Optimization History

Django is the primary benchmark target: **3,021 files**, **~43K symbols**, **~181K calls**.

```
Django Index Time (minutes)
═══════════════════════════════════════════════════════════════

v0.3 Baseline       ██████████████████████████████████████████████  23 min   1×
SPLIT_PART Fix      ██████████████████████                          11 min   2×
Batch Inserts       █████████                                        5 min   4.6×
+ Multiprocessing   ████                                           2.5 min   9× 🚀

═══════════════════════════════════════════════════════════════
```

| Optimization | Index Time | Speedup | What Changed |
|:---|:---|:---|:---|
| v0.3 baseline | 23 min | 1× | Per-symbol DB inserts, naive call resolution |
| + SPLIT_PART query fix | 11 min | 2× | Eliminated redundant string splitting in call resolution |
| + Batch inserts | 5 min | 4.6× | Symbols, imports, and calls batched per file (1 transaction) |
| + Multiprocessing | ~2.5 min | **~9×** | `ProcessPoolExecutor` distributes AST parsing across cores |

> ✅ All results are real measurements on the [Django](https://github.com/django/django) repository. Multiprocessing gains scale with core count.

### TensorFlow — Enterprise-Scale Monorepo

**Tested on [TensorFlow](https://github.com/tensorflow/tensorflow)** — a 36,000-file, multi-language (C++/Python) monorepo.

| Metric | Result |
|:---|:---|
| **Repo size (total files)** | ~36,000 |
| **Files processed & indexed** | **14,611** *(after filtering tests, configs, and non-source files)* |
| **Total symbols extracted** | **79,523** |
| **Total call edges extracted** | **480,851** |
| **Full index time (cold start)** | **14.06 minutes** |
| **Peak memory (Docker container)** | **185 MB RAM** |
| **CPU utilization** | **~5%** |

> N3MO scales from a 3K-file pure-Python repo (Django) to a 36K-file multi-language enterprise monorepo (TensorFlow) — roughly a **5× larger indexing job at near-linear throughput**, without significant resource overhead. Symbol/edge-per-file and incremental (warm) re-index numbers for TensorFlow are being finalized in the full benchmark report.

### ScanCode Toolkit — Large Codebase

**Tested on [ScanCode Toolkit](https://github.com/nexB/scancode-toolkit)** — ~600K lines of Python.

| Metric | Result |
|:---|:---|
| **Lines of code** | ~600,000 |
| **Full index time** | ~3 minutes |
| **Processing mode** | Single-threaded (v0.3) |

### Incremental Re-Indexing

N3MO uses SHA-256 file hashing to skip unchanged files on subsequent runs.

| Scenario | Time | Notes |
|:---|:---|:---|
| **Full index** (first run) | Baseline | All files parsed and inserted |
| **No changes** (re-run) | **< 1 second** | Hash comparison only, zero DB writes |
| **1 file modified** | **< 2 seconds** | Only the changed file is re-parsed and upserted |

> These results are from the built-in benchmark script on a 20-file synthetic repository. Real-world incremental performance is proportional to the number of changed files, not the total repository size.

### Query Performance

Impact analysis uses recursive CTEs (in both SQLite and PostgreSQL) with cycle guards. Query times depend primarily on the size of the result subgraph:

| Query Type | Typical Latency |
|:---|:---|
| Direct callers of a symbol | **< 10 ms** |
| Full blast radius (depth ≤ 5) | **< 50 ms** |
| Complete graph traversal | **< 200 ms** |

### Call-Graph Precision & Recall (Measured on Django)

Rather than claiming 100% accuracy, we benchmarked N3MO's Python call graph against **real runtime execution traces (`sys.setprofile`)** across **773 tests** in 5 Django suites (`view_tests`, `generic_views`, `model_forms`, `urls`, `middleware` — `3,937` observed Django→Django call edges; `605` indexed files, `9,750` symbols, `31,450` extracted calls):

| Resolver Version | Executed-Site Precision | Exact Fn Recall | Recall (+ Class `__init__`) | Notes |
|:---|:---|:---|:---|:---|
| **Baseline (`<= 2.0.4`, with global fallback)** | `78.7%` (`1,551 / 1,971`) | `31.5%` | `36.5%` (`1,438 / 3,937`) | Global name fallback hit only `34.5%` precision due to `super()` / `set()` / `tuple()` / `list()` / cross-language collisions |
| **Current (Strict Scope + MRO + `super()` + Typed Receivers)** | **`94.3%`** (`1,783 / 1,891`) | **`37.9%`** | **`42.2%`** (`1,660 / 3,937`) | Eliminated global fallback hallucinations (`A_super`: `99.3%`, `B_local`: `96.2%`, `A_class`: `93.8%`, `C_import`: `93.3%`, `D_qualified`: `81.5%`) |

Reproduce anytime on a local Django checkout:

```bash
python benchmarks/measure_accuracy.py --repo /path/to/django
```

### CI Test-Selection Selectivity & Runtime Savings

Measured with `python benchmarks/benchmark_test_selection.py` on N3MO (`9.16s` full suite, `8` test files) and `select_impacted_tests` across Django modules (`856` test files):

| Target / Scenario | Selected Tests | Time / Selectivity | Behavior |
|:---|:---|:---|:---|
| **N3MO: Docs edit (`README.md`)** | `0 / 8` files | `0.01s` (**`-99.9%` vs `9.16s` full**) | Skips tests on non-code diffs |
| **N3MO: Core resolver edit (`resolve_calls.py`)** | `5 / 8` files | `7.10s` (**`-22.4%`**) | Runs affected unit + integration tests |
| **N3MO: `setup.py` / Alembic migration edits** | `8 / 8` files | Full suite | Safe `full_suite_recommended=True` fallback |
| **Django: `django/middleware/common.py`** | `14 / 856` (`fast`, `.coverage`) · `27 / 856` (`balanced`) | **1.6% – 3.2%** of suite | Only middleware & coupled test apps (`1,397` ingested Django coverage rows) |
| **Django: `django/core/cache/backends/locmem.py`** | `46 / 856` files (`31` test apps) | **5.4%** of suite | Scoped cache + consumer test apps (static) |
| **Django: `django/views/generic/base.py`** | `20 / 856` (`fast`, `.coverage`) · `32 / 856` (`balanced`) | **2.3% – 3.7%** of suite | Generic views + admin/view consumers |
| **Django: `django/forms/models.py`** | `17 / 856` (`fast`, `.coverage`) · `18 / 856` (`balanced`) | **2.0% – 2.1%** of suite | Model forms, formsets & admin views |

### Running the Benchmarks

```bash
python benchmarks/benchmark_indexing.py
python benchmarks/benchmark_test_selection.py
python benchmarks/replay_prs.py
```


---

## ⚠️ Limitations

Honest boundaries of static AST analysis in N3MO today:

1. **Dynamic dispatch is not tracked:** Roughly `58%` of runtime calls observed in Django (`getattr`, signal/callback registries, decorators, ORM QuerySet chaining, and untyped `obj.method()` receivers) cannot be resolved without runtime tracing or full-program type inference. N3MO intentionally prioritizes **`94%+` precision** over guessing edges globally.
2. **Python-first depth:** Python has dedicated import, inheritance (MRO), `super()`, `self.attr`, and parameter-annotation resolution. JS/TS and Java have partial call resolution; the other Tree-sitter grammars are currently best suited for symbol inventory and direct file/local calls rather than full cross-module blast radius.
3. **Static test selection (`--tests-only`):** Maps diffs via production blast radius, test imports, helper modules under `tests/`, and `mock.patch` strings, with automatic full-suite fallback on `conftest.py`, `setup.py`, `pyproject.toml`, `requirements*.txt`, migrations, and workflow changes. Implicit runtime plugin discovery or fixture hooks outside those trigger files are not tracked statically.


---

## 📈 Project Status

N3MO's core architecture and distribution phases (Foundations, Performance, Correctness & Scaling, and Distribution) have been successfully completed. 
The project is currently stable, actively maintained, and ready for production use.


---

---


## 📝 Design Principles

**1. Structure before semantics**
Map the code skeleton (AST) before adding AI analysis. A correct graph is worth more than a smart but wrong one.

**2. Database as source of truth**
All graph state lives in SQLite (default, zero-Docker at `.n3mo/n3mo.db`) or PostgreSQL, enabling recursive CTE graph queries without keeping an application-level graph in memory.

**3. Correctness over speed**
The parser must handle syntax errors gracefully without corrupting the graph. A fast indexer that silently drops symbols is worse than a slow one that gets everything right.

**4. Idempotent operations**
Re-running ingestion produces identical results, enabling safe incremental updates and CI/CD integration.


---

---


## 🤝 Contributing

Contributions are welcome! Please read the **[CONTRIBUTING.md](CONTRIBUTING.md)** guide to get started with setting up the project, coding standards, and running checks locally.

### Development Setup

```bash
# Install with dev dependencies
pip install -e ".[dev]"

# Lint
ruff check n3mo/

# Type check
mypy n3mo/

# Tests
pytest tests/
```


---

---


## 📜 License & Dual Licensing

N3MO is **open source under [AGPL-3.0](LICENSE)** with commercial licensing available in **[COMMERCIAL.md](COMMERCIAL.md)**:

* ✅ **Free for individuals, open source, and internal company use** — run CLI queries, `n3mo diff`, local SQLite indexing, and local MCP inside your team with zero obligation to open-source your own codebase.
* 💳 **Commercial License Required ([n3mo.shop](https://n3mo.shop))** — embedding N3MO in proprietary products/devtools without AGPL-3.0, offering hosted multi-tenant services, or enterprise VPC/air-gapped support & SLAs.

See [LICENSE](LICENSE), [COMMERCIAL.md](COMMERCIAL.md), and [CHANGELOG.md](CHANGELOG.md) (which includes the full license history from v1.x to v2.x).


---

## ❤️ Sponsor

If N3MO saves you time during code reviews or helps your AI agents understand your codebase, consider sponsoring the project to support continued development.

[![Sponsor on GitHub](https://img.shields.io/badge/Sponsor_on_GitHub-❤-ea4aaa?style=for-the-badge&logo=githubsponsors&logoColor=white)](https://github.com/sponsors/RajX-dev)

Your sponsorship helps fund:
* 🔧 Continued maintenance and new language support
* 🚀 Performance improvements and scaling
* 📖 Better documentation and tutorials
* 🌍 Keeping the CLI and MCP server free for individual developers


---

## 👨‍💻 Author

**Raj Shekhar** — Delhi Technological University  
*Pre-incubated at **[DTU IIF](https://www.dtuiif.co.in)** (DTU Innovation & Incubation Foundation)*

[![GitHub](https://img.shields.io/badge/GitHub-RajX--dev-181717?logo=github)](https://github.com/RajX-dev)
[![Maintainer](https://img.shields.io/badge/GitHub-Maintainer_Community-2ea44f?logo=github&logoColor=white)](https://github.com/orgs/community/teams/maintainers)
[![LinkedIn](https://img.shields.io/badge/LinkedIn-Connect-0077B5?logo=linkedin)](https://linkedin.com/in/raj-shekhar349)


---

---


## 🔒 Security & Upgrading from `<= 2.0.3`

- Please report vulnerabilities privately per [SECURITY.md](SECURITY.md).
- **Upgrading existing Docker PostgreSQL installs (`<= 2.0.3`):** Earlier releases bound `5432:5432` on all interfaces with a default `n3mo` password. As of `2.0.4`, N3MO binds Postgres to `127.0.0.1:5432` only and generates a random password in `~/.n3mo/postgres.env`. If you already created a `n3mo-postgres` volume with `<= 2.0.3`, recreate the container with the updated compose file and rotate the role password:
  ```bash
  docker exec -it n3mo-postgres psql -U n3mo -d n3mo -c "ALTER ROLE n3mo WITH PASSWORD '<new-random-password>';"
  ```
  (Thanks to `@arhuman` / KwalitAI for the responsible disclosure.)

## 🙏 Acknowledgments

* **[Tree-sitter](https://tree-sitter.github.io/)** — for robust, incremental, error-tolerant parsing
* **[PostgreSQL](https://www.postgresql.org/)** — for making recursive graph queries possible without a graph database
* **[Docker](https://www.docker.com/)** — for reproducible, single-command environments
* **[vis.js](https://visjs.org/)** — for the interactive graph visualization
* **[FastAPI](https://fastapi.tiangolo.com/)** — for the high-performance REST layer


---

<div align="center">

**⭐ Star this repo if you find it useful — thanks for visiting!**

*Building tools for understanding code at scale.*

![Visitors](https://api.visitorbadge.io/api/visitors?path=https%3A%2F%2Fgithub.com%2FRajX-dev%2FN3MO&countColor=%233776AB)
![Alt](https://repobeats.axiom.co/api/embed/c4cb93bd38f8cf6cdc088bb8ad615ce5ba8a143d.svg "Repobeats analytics image")

<br><br>

<pre>
███╗   ██╗    ██████╗   ███╗   ███╗    ██████╗ 
████╗  ██║   ╚════██╗   ████╗ ████║   ██╔═══██╗
██╔██╗ ██║    █████╔╝   ██╔████╔██║   ██║   ██║
██║╚██╗██║    ╚═══██╗   ██║╚██╔╝██║   ██║   ██║
██║ ╚████║   ██████╔╝   ██║ ╚═╝ ██║   ╚██████╔╝
╚═╝  ╚═══╝    ╚═════╝   ╚═╝     ╚═╝    ╚═════╝ 
C O D E   I N T E L L I G E N C E   L A Y E R
</pre>

</div>
