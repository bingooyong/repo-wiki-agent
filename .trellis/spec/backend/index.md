# Backend Development Guidelines

> Best practices for backend development in this project.

---

## Overview

These guides describe the Python CLI, its local SQLite stores, verification gates and published artifacts.

---

## Guidelines Index

| Guide | Description | Status |
|-------|-------------|--------|
| [Directory Structure](./directory-structure.md) | Module responsibilities and the page generation path | Active |
| [Database Guidelines](./database-guidelines.md) | SQLite migrations, queries and FTS updates | Active |
| [Error Handling](./error-handling.md) | CLI errors, verifier results and publish failures | Active |
| [Quality Guidelines](./quality-guidelines.md) | Tests, static checks and acceptance evidence | Active |
| [Logging Guidelines](./logging-guidelines.md) | Rich console output, CI diagnostics and redaction | Active |
| [Baseline Registry](./baseline-registry.md) | Read-only external Qoder baselines: registry format, fingerprint algorithm, metrics, compare limits | Active |
| [Docs Generation Purity](./docs-generation-purity.md) | Template/context contract, cache invalidation, curated-content protection, core-entity scoring, placeholder gate | Active |
| [LLM Preflight & Fallback Gate](./llm-preflight-gate.md) | Preflight reason codes, client-init failure classification, mock/fallback readiness, per-page generation_mode | Active |
| [Citation Granularity & Publish Gate](./citation-granularity.md) | Qoder-form links/section/diagram sources, scratch exclusion, granularity HARD gates, hallucination-risk publish refusal | Active |

---

## How to Fill These Guidelines

For each guideline file:

1. Document your project's **actual conventions** (not ideals)
2. Include **code examples** from your codebase
3. List **forbidden patterns** and why
4. Add **common mistakes** your team has made

The goal is to help AI assistants and new team members understand how YOUR project works.

---

**Language**: All documentation should be written in **English**.
