"""Item 8: running init/index against the tool's own checkout must not rewrite tracked files."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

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
    dest.mkdir(parents=True)
    # Use the committed tree, not the working tree, so local edits cannot hide rewrites.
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


@pytest.fixture
def fake_tool_checkout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    checkout = _copy_tool_checkout(tmp_path / "tool")
    # Treat the copy as the tool's own source checkout.
    from repo_wiki.generator import io as gen_io

    monkeypatch.setattr(gen_io, "tool_source_root", lambda: checkout.resolve(), raising=False)
    return checkout


def test_init_on_tool_own_checkout_keeps_tracked_files(fake_tool_checkout: Path) -> None:
    _service(fake_tool_checkout).init()
    status = _git(fake_tool_checkout, "status", "--porcelain", "--untracked-files=no")
    assert status.strip() == "", status


def test_index_on_tool_own_checkout_keeps_tracked_files(fake_tool_checkout: Path) -> None:
    _service(fake_tool_checkout).index()
    status = _git(fake_tool_checkout, "status", "--porcelain", "--untracked-files=no")
    assert status.strip() == "", status


def test_init_on_normal_target_repo_still_writes_docs(tmp_path: Path) -> None:
    target = _make_target_repo(tmp_path / "target")
    _service(target).init()
    assert (target / "docs" / "03-module-map.md").is_file()
    assert (target / "docs" / "01-architecture.md").is_file()
    assert list((target / "docs" / "modules").glob("*.md"))
