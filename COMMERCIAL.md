# Licensing & Commercial Exceptions

N3MO is source-available under the **[PolyForm Noncommercial License 1.0.0](LICENSE)**, supplemented by the explicit permissions and commercial terms below granted by copyright holder **Raj Shekhar**.

---

## 1. Free Usage & Additional Written Exceptions

In addition to all noncommercial rights granted by **PolyForm Noncommercial 1.0.0**, the copyright holder grants permission to use the unmodified N3MO CLI (`n3mo`), local SQLite indexer, and local MCP server **at no charge** for:

1. **Individual Developer Workstation Evaluation & Local Use:** Individual engineers may run `n3mo` locally on their own workstation (including at a commercial company) via CLI or MCP against repositories they are editing or evaluating.
2. **Public Open-Source Repositories:** Running N3MO CI/PR checks (`n3mo diff` / GitHub Action) against public open-source repositories is **free forever** with no PR or line-of-code limits.
3. **Personal, Academic, & Research Use:** Unbounded noncommercial use in personal projects, university coursework, DTU IIF research, and academic benchmarks.

---

## 2. When a Commercial License or N3MO API Key Is Required

A paid commercial license (`N3MO_LICENSE_KEY`, verified offline via RS256 signature) or hosted subscription at **[n3mo.shop](https://n3mo.shop)** is required when N3MO is used for:

1. **Private Commercial CI/CD & Team Automation:** Running automated N3MO PR checks, merge gates, or shared multi-developer graph infrastructure across private organizational repositories.
2. **Commercial Devtool / OEM Embedding (N3MO API & SDK):** Invoking `n3mo`, `n3mo serve-api`, or N3MO's AST/contract/verification engines inside any commercial software product, IDE extension, AI coding agent, hosted CI product, or paid developer platform.
3. **Enterprise / Regulated / Air-Gapped Deployments:** Multi-repo org deployments, VPC or offline PostgreSQL HA topologies, SAML/audit controls, and custom language support.

---

## 3. Licensing Tracks

| Track | Deployment | Pricing Direction | Contact / Self-Serve |
|---|---|---|---|
| **OSS & Local Eval** | Zero-Docker SQLite CLI/MCP & Public Repo PR Checks | **$0 Forever** | `pip install n3mo` |
| **Team CI (Private Repos)** | Offline `N3MO_LICENSE_KEY` inside your GitHub Runner + optional `n3mo.shop` PR graphs | Flat per org (no per-seat fee) | [n3mo.shop](https://n3mo.shop) |
| **Devtool Maker / OEM SDK** | Local `n3mo` API/SDK inside your commercial devtool or hosted API | Monthly / Annual OEM License | [n3mo.shop](https://n3mo.shop) |
| **Enterprise / Bank / Gov** | Strict air-gapped on-prem / offline RS256 + PostgreSQL | Custom Annual Contract (PO/Invoice) | Direct engagement |
