"""Shared IO helpers for generation, adapter, verifier, and orchestration."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any


def tool_source_root() -> Path:
    """Root of the checkout/installation that provides the running repo_wiki package."""
    return Path(__file__).resolve().parents[2]


_TOOL_CHECKOUT_MARKER = Path("repo_wiki") / "generator" / "io.py"
_TRACKED_CACHE: dict[Path, frozenset[str]] = {}


def _tracked_files(root: Path) -> frozenset[str]:
    cached = _TRACKED_CACHE.get(root)
    if cached is not None:
        return cached
    import subprocess

    try:
        proc = subprocess.run(
            ["git", "-C", str(root), "ls-files", "-z"],
            capture_output=True,
            check=False,
        )
        tracked = (
            frozenset(p for p in proc.stdout.decode("utf-8", "replace").split(chr(0)) if p)
            if proc.returncode == 0
            else frozenset()
        )
    except OSError:
        tracked = frozenset()
    _TRACKED_CACHE[root] = tracked
    return tracked


def find_tool_checkout_root(path: Path) -> Path | None:
    """Return the nearest ancestor that looks like a repo-wiki-agent git checkout.

    Detection is based on the *write target* tree, not on where the running
    package was imported from. That way an install from checkout A writing
    into checkout B still protects B's tracked docs.
    """
    try:
        cur = Path(path).resolve()
    except OSError:
        return None
    if cur.is_file():
        cur = cur.parent
    for parent in (cur, *cur.parents):
        if (parent / _TOOL_CHECKOUT_MARKER).is_file() and (
            (parent / ".git").exists() or (parent / ".git").is_file()
        ):
            return parent
    return None


def is_protected_self_checkout_file(path: Path) -> bool:
    """True when writing path would rewrite a tracked file in a tool checkout.

    Running init/index/generate against any repo-wiki-agent checkout must not
    modify that checkout's tracked files, even when the running repo-wiki
    binary/package comes from a different install or checkout. Normal target
    repositories (no tool marker) still receive generated docs.
    """
    root = find_tool_checkout_root(Path(path))
    if root is None:
        return False
    try:
        resolved = Path(path).resolve()
        rel = resolved.relative_to(root).as_posix()
    except (OSError, ValueError):
        return False
    if not resolved.exists():
        return False
    return rel in _tracked_files(root)


def ensure_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)


def read_text(path: Path, default: str = "") -> str:
    if not path.exists():
        return default
    return path.read_text(encoding="utf-8")


def write_text(path: Path, content: str) -> None:
    if is_protected_self_checkout_file(path):
        return
    ensure_dir(path.parent)
    path.write_text(content, encoding="utf-8")


def read_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return default


def write_json(path: Path, payload: Any) -> None:
    if is_protected_self_checkout_file(path):
        return
    ensure_dir(path.parent)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8"
    )


def read_yamlish(path: Path, default: Any) -> Any:
    """
    Read YAML-like content with robust fallback:
    1) PyYAML (if available)
    2) JSON-as-YAML (always supported)
    """
    if not path.exists():
        return default
    raw = path.read_text(encoding="utf-8").strip()
    if not raw:
        return default
    try:
        import yaml  # type: ignore

        parsed = yaml.safe_load(raw)
        return default if parsed is None else parsed
    except Exception:
        pass
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return default


def write_yamlish(path: Path, payload: Any) -> None:
    """
    Write deterministic YAML-like output.
    JSON is valid YAML 1.2 and keeps deterministic ordering.
    """
    write_json(path, payload)


def stable_hash(payload: Any) -> str:
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def list_repo_files(root: Path) -> list[Path]:
    out: list[Path] = []
    for base, dirs, files in os.walk(root):
        dirs[:] = [
            d for d in dirs if d not in {".git", ".repo-wiki", ".pytest_cache", "__pycache__"}
        ]
        for name in files:
            path = Path(base) / name
            if path.suffix in {".pyc"}:
                continue
            out.append(path)
    return sorted(out)


def relpath(path: Path, root: Path) -> str:
    try:
        return str(path.resolve().relative_to(root.resolve()))
    except Exception:
        return str(path)
