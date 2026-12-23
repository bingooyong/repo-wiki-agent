# repo-wiki

**Local-first repository wiki generator** — generate structured Wiki documentation for any project without a `.qoder` directory.

English | [简体中文](README.zh-CN.md)

[![Python](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org/downloads/)
[![License](https://img.shields.io/badge/license-Apache%202.0-blue.svg)](LICENSE)
[![CI](https://github.com/bingooyong/repo-wiki-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/bingooyong/repo-wiki-agent/actions/workflows/ci.yml)
[![codecov](https://codecov.io/gh/bingooyong/repo-wiki-agent/branch/main/graph/badge.svg)](https://codecov.io/gh/bingooyong/repo-wiki-agent)

## Core capabilities

- **Qoder-like output** — provides isolated generation, a release manifest, and configurable strict quality gates
- **Local-first** — no external database required; SQLite+FTS is always available. Chroma is optional (`pip install 'repo-wiki[vector]'`); when it is not installed, the semantic index falls back to a local `vectors.json`
- **Isolated output** — `--profile qoder-like` writes to `.repo-agent-eval/` and does not pollute the target repository
- **Incremental updates** — page-level invalidation and selective regeneration based on git diff
- **Strict Verify** — 13 quality gates (prose density, citations, Mermaid, stale commit, etc.)

## Quick start

### 1. Install the `repo-wiki` CLI

```bash
git clone https://github.com/bingooyong/repo-wiki-agent.git
cd repo-wiki-agent
uv venv .venv && source .venv/bin/activate
uv pip install -e .
```

Confirm the command is available in a new project:

```bash
cd /path/to/your-repo
repo-wiki --help
```

### 2. Configure the LLM in the target project

We recommend configuring it from the VS Code/Cursor extension sidebar: activity bar **Repo Wiki** → **Configure LLM Settings** / **Set LLM API Key** / **Test LLM Configuration**. The key goes into VS Code SecretStorage and is not written to YAML or ordinary settings. The component that actually calls the LLM is still the Python CLI.

YAML + environment variables still work (CI, a terminal-only setup, or an older VSIX). The UI above is available only after you run `vsce package` again from this repository.

Create `repo-wiki.yaml` in the target project root, and put only non-sensitive configuration in it:

```yaml
project:
  name: auto
  root: .

llm:
  provider: openai
  model: gpt-4o-mini
  base_url: https://api.example.com/v1
  api_key_env: REPO_WIKI_LLM_API_KEY
```

Without a YAML file, the defaults are `provider=openai` and `model=gpt-4o-mini`. To use Anthropic, explicitly set `provider: anthropic` in the YAML.

Then set the real API key in the current VS Code integrated terminal or shell:

```bash
export REPO_WIKI_LLM_API_KEY="<your-api-key>"
```

Do not write a real API key into `repo-wiki.yaml`, VS Code settings, command strings, logs, documentation, or committed files. In the extension, use **Set LLM API Key** to store it in SecretStorage; for terminal use, use a temporary environment variable. Use a shell profile or an uncommitted `.env` only if you accept the risk of storing it on the local disk.

You can also skip the YAML and use environment variables directly:

```bash
export LLM_PROVIDER="openai"
export LLM_MODEL="gpt-4o-mini"
export LLM_BASE_URL="https://api.example.com/v1"
export LLM_API_KEY_ENV="REPO_WIKI_LLM_API_KEY"
export REPO_WIKI_LLM_API_KEY="<your-api-key>"
```

### 3. Diagnose, generate, verify, and publish

```bash
# Check the LLM configuration. On FAIL it returns a non-zero exit code, but still prints the JSON diagnostics.
repo-wiki config --ci

# Initialize and index
repo-wiki init
repo-wiki index

# Generate the Wiki (qoder-like mode, isolated output)
repo-wiki generate --profile qoder-like --output .repo-agent-eval

# Verify quality
repo-wiki verify --profile qoder-like --ci --output .repo-agent-eval

# Publish a READY release for the VS Code/Cursor extension to read
repo-wiki release-publish --output .repo-agent-eval
```

The VS Code / Cursor extension opens long-form navigation from the following published manifest:

```text
.repo-agent-eval/repowiki/zh/manifest.json
```

`generate` creates a **run**, which stores the intermediate artifacts of this generation. **strict verify** decides whether this candidate passes the quality gates. `release-publish` publishes a candidate that passes the release gates as a stable **READY release**. The sidebar can read the candidate manifest and the strict report to suggest the next step; the content it browses comes from the published release.

Here, a `run` is the intermediate output of generation, `strict verify` judges candidate quality, and a `release` is the stable READY
publication surface; the extension only reads `.repo-agent-eval/repowiki/zh/manifest.json` and its published content, and does not
fall back to scanning run directories or `docs/`.

## Codex plugin

The repository includes a skills-only `repo-wiki` Codex plugin. It reuses `repo_wiki.main` from the current Python environment and
requires `repo-wiki >= 0.1.0` to be installed in the same interpreter; it does not install dependencies, modify the
shell profile, or store API keys. v1 does not include an MCP server; consider adding MCP only if you need a host without a shell, typed tools,
or a progress UI.

After completing the CLI installation above, add the local marketplace to Codex from the repository root. The command output shows the
marketplace name; use that name in the second command:

```bash
codex plugin marketplace add <repo-root>
codex plugin add repo-wiki@<marketplace-name>
```

In a new Codex conversation, use the `repo-wiki`, `repo-wiki-generate`,
`repo-wiki-maintain`, or `repo-wiki-verify` skill. Generating or improving a run only goes as far as a candidate that has passed
verification; the local READY release is replaced only after complete G005 quality evidence is provided, inspect passes,
and the same run ID is explicitly confirmed.

Example requests:

```text
Use repo-wiki to inspect the current repository and tell me whether I should initialize, generate, or verify next.
Use repo-wiki-generate to generate a verification candidate with run ID review-2026-08-13 for the current repository.
Use repo-wiki-verify to verify run review-2026-08-13; do not publish.
```

When developing plugin updates, first update the cachebuster, then upgrade or reinstall the marketplace/plugin, refresh Codex,
and complete a smoke test in a new conversation:

```bash
python ~/.codex/skills/.system/plugin-creator/scripts/update_plugin_cachebuster.py \
  plugins/repo-wiki
codex plugin marketplace add <repo-root>
codex plugin add repo-wiki@<marketplace-name>
```

Before a local release, run the official package validator and, when available, the isolated Codex smoke test. If there is no local
Codex binary, the smoke test is explicitly skipped; that installation check remains a manual verification gap.

```bash
python ~/.codex/skills/.system/plugin-creator/scripts/validate_plugin.py plugins/repo-wiki
python scripts/smoke_codex_plugin.py
```

Removing the plugin does not delete a generated Wiki or a READY release:

```bash
codex plugin remove repo-wiki@<marketplace-name>
codex plugin marketplace remove repo-wiki-local
```

The second command is optional; keeping the marketplace allows a later reinstall. Rollback of a READY replacement is still handled by the
backup/restore behavior of the existing atomic publisher.

## CLI commands

| Command | Description |
|------|------|
| `repo-wiki init` | Initialize the repository index |
| `repo-wiki index` | Build the search index |
| `repo-wiki generate [--profile qoder-like]` | Generate Wiki documentation |
| `repo-wiki update` | Incremental update (based on git diff) |
| `repo-wiki verify --ci --profile qoder-like` | Quality verification |
| `repo-wiki release-publish --output .repo-agent-eval` | Publish a READY release for the extension to read |
| `repo-wiki config --ci` | LLM configuration diagnostics |
| `repo-wiki search "<query>"` | Semantic search |
| `repo-wiki graph` | Module dependency graph |
| `repo-wiki cost-estimate` | LLM cost estimate |

## Architecture
```
┌─────────────────────────────────────────────────────────────┐
│                        CLI Layer                            │
│         init | index | generate | verify | search | ...     │
└─────────────────────────────────────────────────────────────┘
                              │
┌─────────────────────────────────────────────────────────────┐
│                    Orchestration Layer                      │
│   Service │ GenerationStateMachine │ GenerationScheduler       │
└─────────────────────────────────────────────────────────────┘
                              │
┌─────────────────────────────────────────────────────────────┐
│                      Agent Layer                            │
│  Scanner │ IndexGraph │ DocGen │ AdapterGovernance │ QA      │
└─────────────────────────────────────────────────────────────┘
                              │
┌─────────────────────────────────────────────────────────────┐
│                      Storage Layer                          │
│     SQLite/FTS5      │      ChromaDB      │    Files       │
└─────────────────────────────────────────────────────────────┘
```

## Output modes

| Mode | Output location | Characteristics |
|------|----------|------|
| **qoder-like run** | `.repo-agent-eval/runs/<run>/repowiki/zh/**` | Isolated run artifacts; does not touch the target project |
| **qoder-like release** | `.repo-agent-eval/repowiki/zh/{manifest.json,content,meta}` | Stable READY publication surface; read by the VS Code/Cursor extension by default |
| **standard** | `docs/`, `.repo-wiki/` | Written directly into the target project |

## VS Code / Cursor extension

Extension directory: `extensions/repo-wiki-browser`.

Current extension capabilities:

- When browsing is unavailable, the sidebar distinguishes not yet generated, not yet verified, verified but not published, release not READY, READY navigation empty, or page unreadable, and offers generate, verify, or publish buttons.
- Open long-form pages from the READY navigation and view per-page freshness, verification, citation, and generation information. Clicking a source citation jumps to the file and line number. When the published output declares a knowledge-card index, "Browse knowledge cards" can open a card preview.
- Trigger `Repo Wiki: Update Wiki`, which sends `repoWikiBrowser.generateCommand` to the integrated terminal and injects non-empty `LLM_*` according to the source policy;
- Visually configure provider / model / base URL / `api_key_env` (Configure LLM Settings);
- Save/clear the API key with SecretStorage (Set / Clear LLM API Key);
- Run `Repo Wiki: Test LLM Configuration` (`repo-wiki config --ci`, output is redacted);
- Show the LLM summary from `repo-wiki.yaml` / `.repo-wiki.yaml`.

Current extension limitations:

- The extension does not bundle Python and does not call the LLM directly;
- Older VSIX packages may not have the LLM UI; you need to repackage from this repository following the steps below.

Repackage the extension:

```bash
cd extensions/repo-wiki-browser
npm ci
npm run compile
npx @vscode/vsce package --out repo-wiki-browser-0.1.0.vsix
code --install-extension repo-wiki-browser-0.1.0.vsix --force
```

## Strict Verify gates (qoder-like)

| Check | Description | Gate |
|--------|------|------|
| `qoder-page-dumps` | No list-heavy pages | HARD |
| `qoder-prose-density` | prose density >= 30% | HARD |
| `qoder-stale-commit` | git commit is up to date | HARD |
| `qoder-content-empty` | content is not empty | HARD |
| `qoder-toc` | has a table of contents | SOFT |
| `qoder-citations` | has citations | SOFT |
| `qoder-mermaid` | has diagrams | SOFT |
| `qoder-api-aggregation` | API aggregation quality | HARD |
| `qoder-dm-aggregation` | Data model aggregation quality | HARD |
| `qoder-citation-relevance` | citation relevance | HARD |
| `qoder-dirty-worktree` | worktree is clean | HARD |

## Documentation

- [Manual LLM configuration guide for new projects / the VS Code extension](./docs/operations/vscode-extension-manual-llm-configuration.md)
- [LLM end-user configuration guide](./docs/configuration.md)
- [VS Code LLM configuration capability spec](./docs/specs/vscode-llm-configuration-spec.md)
- [VS Code LLM configuration implementation plan](./docs/plans/vscode-llm-configuration-implementation-plan.md)
- [Display layer and Wiki generation layer optimization roadmap](./docs/plans/display-and-wiki-generation-optimization-roadmap.md)
- [Project delivery documentation package](./docs/delivery/index.md) — the complete set of 14+4 delivery documents
- [User manual](./docs/delivery/user-manual.md) — detailed CLI usage
- [Deployment guide](./docs/delivery/deployment-guide.md) — installation and CI/CD integration
- [Configuration guide](./docs/delivery/configuration-guide.md) — YAML configuration in detail

## Project status

| Metric | Status |
|------|------|
| Strict Verify | Can be reproduced with `repo-wiki verify --profile qoder-like --ci` |
| Release Gate | Publishes only READY artifacts that pass the current gates |
| Tests | Refer to the public CI results |

## Tech stack

- **Python 3.11+** with `uv` package manager
- **SQLite/FTS5** — local state and full-text search
- **ChromaDB** — optional semantic vector store (`repo-wiki[vector]`); JSON fallback when not installed
- **LLM** — OpenAI-compatible / Minimax
- **VS Code/Cursor Extension** — TypeScript sidebar for browsing READY Wiki releases

## License

Apache License 2.0 - see [LICENSE](LICENSE)
