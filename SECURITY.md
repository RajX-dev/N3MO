# Security Policy

## Supported Versions

| Version | Supported |
| --- | --- |
| `>= 2.0.4` (and `main`) | Yes |
| `<= 2.0.3` | Upgrade to `>= 2.0.4` |

## Reporting a Vulnerability

Please report security vulnerabilities privately rather than opening a public GitHub issue:

- **Email:** `raj_shekhar@n3mo.shop`
- **GitHub Private Vulnerability Reporting:** Use the **Security -> Advisories -> Report a vulnerability** button on `RajX-dev/N3MO` (when enabled).

Please include:
- Affected file(s) / version
- Reproduction steps or proof of concept
- Potential impact

We aim to acknowledge reports within 48 hours and coordinate a fix before public disclosure.

## Acknowledgments

- **Arnaud ASSAD (`@arhuman`, KwalitAI)** — reported default Postgres credentials and `0.0.0.0:5432` port binding in `<= 2.0.3`.
