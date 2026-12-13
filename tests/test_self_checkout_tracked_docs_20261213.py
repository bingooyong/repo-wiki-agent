"""Item 8: tool-checkout targets must keep tracked files even across installs."""

from __future__ import annotations

import subprocess
from pathlib import Path

from repo_wiki.core.config import RepoWikiConfig
from repo_wiki.orchestration.service import RepoWikiService

TOOL_ROOT = Path(__file__).resolve().parents[1]


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True
    ).stdout


def _init_git(root: Path) -> None:
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "test@example.test")
    _git(root, "config", "user.name", "test")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "baseline")


def _service(root: Path) -> RepoWikiService:
    return RepoWikiService(RepoWikiConfig.model_validate({"project": {"root": str(root)}}))


def _copy_tool_checkout(dest: Path) -> Path:
    """Materialize a committed tool tree as its own git checkout (no monkeypatch)."""
    dest.mkdir(parents=True)
    archive = subprocess.run(
        ["git", "-C", str(TOOL_ROOT), "archive", "HEAD"], check=True, capture_output=True
    ).stdout
    subprocess.run(["tar", "-x", "-C", str(dest)], input=archive, check=True)
    _init_git(dest)
    return dest


def _make_target_repo(root: Path) -> Path:
    (root / "src").mkdir(parents=True)
    (root / "src" / "app.py").write_text(
        "from flask import Flask\n\napp = Flask(__name__)\n\n"
        "@app.route('/health')\ndef health():\n    return 'ok'\n",
        encoding="utf-8",
    )
    (root / "requirements.txt").write_text("flask\n", encoding="utf-8")
    _init_git(root)
    return root


def test_init_on_tool_copy_keeps_tracked_files_without_monkeypatch(tmp_path: Path) -> None:
    """A separate tool checkout used as the target must keep tracked docs.

    The running package comes from TOOL_ROOT (editable install / pytest path).
    The target is a different directory. Protection must not depend on swapping
    tool_source_root via monkeypatch.
    """
    target = _copy_tool_checkout(tmp_path / "other-tool-copy")
    _service(target).init()
    status = _git(target, "status", "--porcelain", "--untracked-files=no")
    assert status.strip() == "", status


def test_index_on_tool_copy_keeps_tracked_files_without_monkeypatch(tmp_path: Path) -> None:
    target = _copy_tool_checkout(tmp_path / "other-tool-copy")
    _service(target).index()
    status = _git(target, "status", "--porcelain", "--untracked-files=no")
    assert status.strip() == "", status


def test_init_on_normal_target_repo_still_writes_docs(tmp_path: Path) -> None:
    target = _make_target_repo(tmp_path / "target")
    _service(target).init()
    assert (target / "docs" / "03-module-map.md").is_file()
    assert (target / "docs" / "01-architecture.md").is_file()
    assert list((target / "docs" / "modules").glob("*.md"))
