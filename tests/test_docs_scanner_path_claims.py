"""Safe path-claim extraction so generate does not crash on changelog prose."""

from __future__ import annotations

from pathlib import Path

from repo_wiki.scanner import docs_scanner as ds
from repo_wiki.scanner.conflict_resolver import resolve_source_docs_conflicts
from repo_wiki.scanner.docs_scanner import (
    _extract_claims,
    scan_repository_docs_inventory,
)

# Flask CHANGES.rst-style backtick span: prose with '.' and '/' that is not a path.
# Keep a long first path-component (text before the first '/') so a naive
# (repo_root / excerpt).exists() raises ENAMETOOLONG on Linux.
LONG_CHANGELOG_EXCERPT = (
    "Flask 3.0 released with support for Python 3.8+. "
    + ("More notes about the release. " * 16)
    + "See also src/flask/app.py for the application object."
)


def _source_inventory() -> dict:
    return {
        "services": [],
        "api_surfaces": [],
        "data_models": [],
        "frontend_callers": [],
        "deployment_assets": [],
        "tests": [],
    }


def test_long_changelog_backtick_is_not_a_plausible_path() -> None:
    assert len(LONG_CHANGELOG_EXCERPT) > 300
    assert "." in LONG_CHANGELOG_EXCERPT
    assert "/" in LONG_CHANGELOG_EXCERPT
    assert not ds._is_plausible_rel_path(LONG_CHANGELOG_EXCERPT)


def test_extract_claims_skips_long_changelog_excerpt() -> None:
    text = f"See notes: `{LONG_CHANGELOG_EXCERPT}`\n"
    _names, path_like = _extract_claims(text)
    assert LONG_CHANGELOG_EXCERPT.lower() not in path_like
    assert not any(len(p) > 255 for p in path_like)


def test_short_source_path_still_extracts() -> None:
    text = "The app lives in `src/flask/app.py` and is imported at runtime.\n"
    _names, path_like = _extract_claims(text)
    assert "src/flask/app.py" in path_like
    assert ds._is_plausible_rel_path("src/flask/app.py")


def test_extract_claims_accepts_nonstandard_module_roots_and_skips_examples() -> None:
    text = """Keep `src/legacy/service.py` as a source claim.
Also keep `services/orders/handler.go` and `packages/ui/index.ts`.
Ignore `src/legacy`, `config.py`, and
`src/main/java/com/example/demo/App.java`.
"""
    _names, path_like = _extract_claims(text)
    assert path_like == {
        "src/legacy/service.py",
        "services/orders/handler.go",
        "packages/ui/index.ts",
    }


def test_extract_claims_ignores_fenced_example_paths_but_keeps_inline_reference() -> None:
    text = """Inline reference: `src/legacy/service.py`.

```bash
mkdir -p src/example/project
```

```text
docs/fictional/guide.md
```
"""
    _names, path_like = _extract_claims(text)
    assert "src/legacy/service.py" in path_like
    assert "src/example/project" not in path_like
    assert "docs/fictional/guide.md" not in path_like


def test_markdown_link_targets_exclude_runtime_artifacts_but_keep_broken_docs_and_source() -> None:
    targets = ds._extract_markdown_link_targets(
        "\n".join(
            [
                "[broken document](missing.md)",
                "[broken service](services/orders/missing.py)",
                "[process state](.repo-wiki/state.sqlite3)",
                "[run checkpoint](checkpoints/latest.json)",
                "[metadata](meta/source-inventory.json)",
                "[schema](repo_agent.source_inventory/1.0)",
            ]
        )
    )

    assert targets == {"missing.md", "services/orders/missing.py"}


def test_scanner_flags_missing_paths_for_any_existing_project_module_root(tmp_path: Path) -> None:
    for root in ("services", "packages", "lib", "internal", "extensions", "cmd"):
        (tmp_path / root / "module").mkdir(parents=True)
    (tmp_path / "docs" / "nested").mkdir(parents=True)
    (tmp_path / "docs" / "nested" / "existing.md").write_text("# Existing\n", encoding="utf-8")
    (tmp_path / "docs" / "guide.md").write_text(
        "\n".join(
            [
                "[existing](nested/existing.md)",
                "[broken local link](missing.md)",
                "[broken module link](../services/module/missing.py)",
                "[run checkpoint](checkpoints/latest.json)",
                "`checkpoints/inline-state.json`",
                "`packages/module/missing.ts`",
                "`lib/module/missing.rb`",
                "`internal/module/missing.go`",
                "`extensions/module/missing.ts`",
                "`cmd/module/missing.go`",
            ]
        ),
        encoding="utf-8",
    )

    inventory = scan_repository_docs_inventory(
        tmp_path, _source_inventory(), incremental=False, persist_cache=False
    )
    guide = next(doc for doc in inventory["documents"] if doc["path"] == "docs/guide.md")
    assert set(guide["stale_references"]) == {
        "../services/module/missing.py",
        "cmd/module/missing.go",
        "extensions/module/missing.ts",
        "internal/module/missing.go",
        "lib/module/missing.rb",
        "missing.md",
        "packages/module/missing.ts",
    }
    report = resolve_source_docs_conflicts(_source_inventory(), inventory)
    assert report["summary"]["flagged_count"] == 1
    assert report["flagged_items"][0]["doc_path"] == "docs/guide.md"


def test_scanner_resolves_unique_module_relative_source_path(tmp_path: Path) -> None:
    (tmp_path / "extensions" / "plugin" / "src").mkdir(parents=True)
    (tmp_path / "extensions" / "plugin" / "src" / "extension.ts").write_text(
        "export {};\n", encoding="utf-8"
    )
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "guide.md").write_text(
        "Module entry: `src/extension.ts`\n", encoding="utf-8"
    )
    source = {
        **_source_inventory(),
        "files": [{"path": "extensions/plugin/src/extension.ts"}],
    }

    inventory = scan_repository_docs_inventory(
        tmp_path, source, incremental=False, persist_cache=False
    )
    guide = next(doc for doc in inventory["documents"] if doc["path"] == "docs/guide.md")
    assert guide["stale_references"] == []


def test_scan_with_changelog_excerpt_does_not_raise(tmp_path: Path) -> None:
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "changes.md").write_text(
        f"# Changes\n\n`{LONG_CHANGELOG_EXCERPT}`\n",
        encoding="utf-8",
    )
    (tmp_path / "src" / "flask").mkdir(parents=True)
    (tmp_path / "src" / "flask" / "app.py").write_text("app = True\n", encoding="utf-8")
    (tmp_path / "README.md").write_text(
        "Entry: `src/flask/app.py`\n",
        encoding="utf-8",
    )

    naive_raised = False
    try:
        (tmp_path / LONG_CHANGELOG_EXCERPT).exists()
    except OSError:
        naive_raised = True
    assert naive_raised

    inv = scan_repository_docs_inventory(
        tmp_path, _source_inventory(), incremental=False, persist_cache=False
    )
    assert inv["documents"]
    readme = next(d for d in inv["documents"] if d["path"].endswith("README.md"))
    assert "src/flask/app.py" not in readme["stale_references"]
    assert (tmp_path / "src" / "flask" / "app.py").exists()


def test_repo_path_exists_swallows_enametoolong(tmp_path: Path) -> None:
    huge = "a" * 300 + ".rst"
    raised = False
    try:
        (tmp_path / huge).exists()
    except OSError:
        raised = True
    assert raised
    assert ds._repo_path_exists(tmp_path, huge) is False


def test_repo_path_exists_oserror_on_plausible_path_is_missing(tmp_path: Path, monkeypatch) -> None:
    real_exists = Path.exists

    def wrapped(self: Path) -> bool:
        if str(self).endswith("app.py"):
            raise OSError(36, "File name too long")
        return real_exists(self)

    monkeypatch.setattr(Path, "exists", wrapped)
    assert ds._repo_path_exists(tmp_path, "src/flask/app.py") is False
