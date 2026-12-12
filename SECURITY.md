# Security Policy

## Supported versions

| Version | Supported |
|---------|-----------|
| 6.1.x   | ✅        |
| < 6.1   | ❌ (upgrade to 6.1.x) |

## Reporting a vulnerability

**Do not open a public issue for security problems or leaked credentials.**

Use GitHub's **Private Vulnerability Reporting**:

https://github.com/carrasquelalex1/hipocampo/security/advisories/new

Please include:

- Affected version and component (MCP server, search/indexing, PostgreSQL schema, embeddings, installer, CI).
- Reproduction steps and impact.
- Any suggested fix or mitigation.
- Do **not** paste real secrets: share only the last 4 characters and rotate the credential first.

We aim to acknowledge reports within 7 days.

## If a secret was exposed

1. **Revoke/rotate the credential at the provider first** (NVIDIA, Hugging Face, GitHub, database, etc.).
2. Update every consumer: `.env` files, systemd units, CI secrets and other machines.
3. Open a private advisory with the impact and the rotated credential's last 4 characters.
4. A `force-push` removes a commit from the branch but **does not purge GitHub blobs**; request a purge from GitHub Support if the object must disappear.

## Scope

The MCP server, hybrid search and indexing pipeline, PostgreSQL schema and migrations, embedding integrations, install scripts, systemd units and CI workflows.

## Good practices for deployments

- Keep `.env` files at `chmod 600` and outside the repository.
- Use the installer's generated database password; never commit real credentials.
- Pin third-party GitHub Actions by SHA (see `.github/workflows/`).
- Keep `secret_scanning` and `push_protection` enabled on the repository.
