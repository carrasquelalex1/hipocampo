# Changelog

## [6.1.0] — 2026-12-12

### Added
- Structured search lanes + summary/chunks + automatic rerank (MCP search phases 1–3).
- TypeSafe/classifier judgment pipeline with secret scrubbing, injection screening, judgment cache and pre-filter.
- Embedding self-healing: md5 signature, retries and periodic sweeper timer.
- Source layer (author, read fingerprint, repetition) and nightly glymphatic maintenance cycle.
- `get_hipocampo`, `review_automatica`, `validate_immune_rule`, `rollback_checkpoint`.
- `SECURITY.md`, private vulnerability reporting and Dependabot configuration.

### Fixed
- Date filters by argument (`29d`/`30d` returned 0; `14d` did not filter).
- Idempotent indexer by `(rel_path, content_hash)`; exact dedup with `memory_links`/`memory_access` remapping.
- Search ranking: `code_snippet` attenuation, identical-content collapse and type-aware time decay.
- CI: least privilege, SHA-pinned actions and pinned `huggingface_hub`.

### Changed
- Default embeddings: Ollama `qwen3-embedding:0.6b` (1024d); NVIDIA NIM remains optional.
- Installer: review timer uses the install-dir venv; portable glymphatic launcher.
- README/bilingual docs updated (Python 3.11–3.13, tool list, env defaults).

### Security
- Removed a historical credential from the README and documented rotation guidance.
- Added `SECURITY.md` and enabled private vulnerability reporting.
