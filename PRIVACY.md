# N3MO Privacy Policy

N3MO ("we", "our", or "us") builds deterministic static code analysis tooling for local developer workflows and pull request review automation.

## 1. Code Privacy and Data Practices
* **Local CLI & MCP Server:** When using `n3mo` locally (default SQLite backend in `.n3mo/n3mo.db` or your own PostgreSQL instance), all Tree-sitter parsing, AST graph construction, and impact queries run entirely on your own machine. No source code, symbols, or index metadata are uploaded or sent to external servers.
* **No Third-Party AI / Embedding APIs:** N3MO does not send source code to external LLM or embedding APIs during indexing or graph queries.
* **GitHub Webhook Integration (`n3mo.shop`):** When configured on a repository, the worker performs a temporary checkout during PR analysis to index AST structure, count lines of code for plan limits, and post the PR impact comment. Minimal repository/account identifiers and subscription metadata are stored for billing and webhook verification; source files are not shared with third parties.

## 2. Information We Collect on `n3mo.shop`
We store minimal account and repository configuration metadata required for GitHub authentication, webhook HMAC verification, and subscription/LOC quota checks (such as GitHub account IDs, repository names, and plan status).

## 3. Security & Vulnerability Reporting
Please report security issues privately following [SECURITY.md](SECURITY.md).

## 4. Contact
For privacy questions, please open an issue on [GitHub Issues](https://github.com/RajX-dev/N3MO/issues).
