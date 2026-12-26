-- Copyright (C) 2026 Raj shekhar
--
-- This file is part of N3MO.
-- N3MO is licensed under the GNU Affero General Public License v3.0 (AGPL-3.0-or-later).
-- You may obtain a copy of the License at
-- https://www.gnu.org/licenses/agpl-3.0.html

-- db/schema.sql
-- This ensures every new user starts with the CORRECT database structure.

-- 1. Enable UUID extension
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";

-- 2. Projects Table
CREATE TABLE IF NOT EXISTS projects (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    name TEXT,
    repo_url TEXT NOT NULL,
    created_at TIMESTAMP DEFAULT NOW()
);

-- 3. Symbols Table (The Code Definitions)
CREATE TABLE IF NOT EXISTS symbols (
    id UUID PRIMARY KEY,
    project_id UUID REFERENCES projects(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    file_path TEXT NOT NULL,
    kind TEXT,
    signature TEXT,          -- ✅ Fixed: Added missing column
    start_line INT,
    end_line INT,
    parent_id UUID,
    created_at TIMESTAMP DEFAULT NOW(),
    
    -- ✅ Fixed: Matches Python's upsert logic (project + file + parent + name)
    CONSTRAINT unq_symbols UNIQUE NULLS NOT DISTINCT (project_id, file_path, parent_id, name)
);

-- 4. Calls Table (Who calls whom)
CREATE TABLE IF NOT EXISTS calls (
    id UUID PRIMARY KEY,
    project_id UUID REFERENCES projects(id) ON DELETE CASCADE,
    source_symbol_id UUID REFERENCES symbols(id) ON DELETE CASCADE,
    call_name TEXT NOT NULL,
    line_number INT,
    resolved_symbol_id UUID,
    confidence_tier TEXT DEFAULT 'DIRECT',
    created_at TIMESTAMP DEFAULT NOW()
);

-- 5. Imports Table (Dependencies)
CREATE TABLE IF NOT EXISTS imports (
    id UUID PRIMARY KEY,
    project_id UUID REFERENCES projects(id) ON DELETE CASCADE,
    file_path TEXT NOT NULL,
    module TEXT NOT NULL,
    name TEXT,
    alias TEXT,
    resolved_symbol_id UUID,
    created_at TIMESTAMP DEFAULT NOW(),

    -- ✅ Fixed: Matches Python's upsert logic (project + file + module + name)
    CONSTRAINT unq_imports UNIQUE NULLS NOT DISTINCT (project_id, file_path, module, name)
);

-- 6. Files Table (for incremental indexing)
CREATE TABLE IF NOT EXISTS files (
    project_id UUID REFERENCES projects(id) ON DELETE CASCADE,
    file_path TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    PRIMARY KEY (project_id, file_path)
);

-- 7. Dynamic Test Line Coverage Table (from pytest --cov-context=test)
CREATE TABLE IF NOT EXISTS test_line_coverage (
    id UUID PRIMARY KEY,
    project_id UUID REFERENCES projects(id) ON DELETE CASCADE,
    source_file TEXT NOT NULL,
    test_file TEXT NOT NULL,
    test_node TEXT,
    lines_json TEXT NOT NULL,
    commit_sha TEXT,
    updated_at TIMESTAMP DEFAULT NOW(),
    CONSTRAINT unq_test_line_cov UNIQUE NULLS NOT DISTINCT (project_id, source_file, test_file, test_node)
);

-- Indexes for Speed ⚡
CREATE INDEX IF NOT EXISTS idx_test_cov_proj_src ON test_line_coverage(project_id, source_file);
CREATE INDEX IF NOT EXISTS idx_symbols_name ON symbols(name);
CREATE INDEX IF NOT EXISTS idx_symbols_file ON symbols(file_path);
CREATE INDEX IF NOT EXISTS idx_calls_source ON calls(source_symbol_id);
CREATE INDEX IF NOT EXISTS idx_calls_resolved ON calls(resolved_symbol_id);
