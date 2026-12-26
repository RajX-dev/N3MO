-- Copyright (C) 2026 Raj shekhar
--
-- This file is part of N3MO.
-- N3MO is licensed under the GNU Affero General Public License v3.0 (AGPL-3.0-or-later).
-- You may obtain a copy of the License at
-- https://www.gnu.org/licenses/agpl-3.0.html

-- SQLite schema for N3MO zero-Docker local indexing and CI execution.

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY,
    name TEXT,
    repo_url TEXT NOT NULL,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS symbols (
    id TEXT PRIMARY KEY,
    project_id TEXT REFERENCES projects(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    file_path TEXT NOT NULL,
    kind TEXT,
    signature TEXT,
    start_line INTEGER,
    end_line INTEGER,
    parent_id TEXT,
    is_test INTEGER DEFAULT 0,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE UNIQUE INDEX IF NOT EXISTS unq_symbols
    ON symbols(project_id, file_path, COALESCE(parent_id, ''), name);

CREATE TABLE IF NOT EXISTS calls (
    id TEXT PRIMARY KEY,
    project_id TEXT REFERENCES projects(id) ON DELETE CASCADE,
    source_symbol_id TEXT REFERENCES symbols(id) ON DELETE CASCADE,
    call_name TEXT NOT NULL,
    line_number INTEGER,
    resolved_symbol_id TEXT,
    confidence_tier TEXT DEFAULT 'DIRECT',
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS imports (
    id TEXT PRIMARY KEY,
    project_id TEXT REFERENCES projects(id) ON DELETE CASCADE,
    file_path TEXT NOT NULL,
    module TEXT NOT NULL,
    name TEXT,
    alias TEXT,
    resolved_symbol_id TEXT,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE UNIQUE INDEX IF NOT EXISTS unq_imports
    ON imports(project_id, file_path, module, COALESCE(name, ''));

CREATE TABLE IF NOT EXISTS files (
    project_id TEXT REFERENCES projects(id) ON DELETE CASCADE,
    file_path TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    is_test INTEGER DEFAULT 0,
    PRIMARY KEY (project_id, file_path)
);

CREATE TABLE IF NOT EXISTS test_line_coverage (
    id TEXT PRIMARY KEY,
    project_id TEXT REFERENCES projects(id) ON DELETE CASCADE,
    source_file TEXT NOT NULL,
    test_file TEXT NOT NULL,
    test_node TEXT,
    lines_json TEXT NOT NULL,
    commit_sha TEXT,
    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE UNIQUE INDEX IF NOT EXISTS unq_test_line_cov
    ON test_line_coverage(project_id, source_file, test_file, COALESCE(test_node, ''));
CREATE INDEX IF NOT EXISTS idx_test_cov_proj_src ON test_line_coverage(project_id, source_file);
CREATE INDEX IF NOT EXISTS idx_symbols_name ON symbols(name);
CREATE INDEX IF NOT EXISTS idx_symbols_file ON symbols(file_path);
CREATE INDEX IF NOT EXISTS idx_calls_source ON calls(source_symbol_id);
CREATE INDEX IF NOT EXISTS idx_calls_resolved ON calls(resolved_symbol_id);
