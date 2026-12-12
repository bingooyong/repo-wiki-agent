"""Generation-aware page invalidation with git diff and hash fallback.

This module integrates:
- Git diff analysis for changed files
- Hash-based change detection when git unavailable
- Page-level invalidation based on generation state
- Scheduler integration for targeted regeneration

Phase 28 - Task 28.4: Page-level invalidation from git diff and hash fallback

Key features:
- Git diff parsing and file-to-page mapping
- Hash fallback for non-git repos
- Integration with generation state machine
- Impact analysis for selective regeneration
"""

from __future__ import annotations

import hashlib
import sqlite3
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from repo_wiki.generator.io import read_yamlish, stable_hash
from repo_wiki.orchestration.generation_state import (
    GenerationStateMachine,
    PageState,
)

# =============================================================================
# GIT DIFF ANALYSIS
# =============================================================================


@dataclass
class GitDiffResult:
    """Result of git diff analysis."""

    changed_files: list[str]
    deleted_files: list[str]
    renamed_files: dict[str, str]  # old_path -> new_path
    commit_range: tuple[str, str] | None
    is_clean: bool = True


def get_git_diff(
    root: Path,
    ref: str | None = None,
    file_filter: list[str] | None = None,
) -> GitDiffResult:
    """Get git diff for a repository.

    Args:
        root: Repository root
        ref: Git ref to diff against (default: HEAD)
        file_filter: Only include files matching these prefixes

    Returns:
        GitDiffResult with changed, deleted, and renamed files
    """
    try:
        # Get diff against ref or HEAD. Also include untracked files.
        base_ref = ref or "HEAD"

        # Get list of changed files
        result = subprocess.run(
            ["git", "-c", "core.quotepath=false", "diff", "--name-status", base_ref, "--"],
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=30,
        )

        if result.returncode != 0:
            return GitDiffResult(
                changed_files=[],
                deleted_files=[],
                renamed_files={},
                commit_range=None,
                is_clean=True,
            )

        changed_files: list[str] = []
        deleted_files = []
        renamed_files = {}

        for line in result.stdout.strip().split("\n"):
            if not line:
                continue
            parts = line.split("\t")
            if len(parts) < 2:
                continue

            status = parts[0]
            path = parts[1]

            # Apply filter
            if file_filter and not any(path.startswith(f) for f in file_filter):
                continue

            if status == "D":
                deleted_files.append(path)
            elif status.startswith("R"):
                # Renamed: parts[1]=old, parts[2]=new
                if len(parts) >= 3:
                    renamed_files[parts[1]] = parts[2]
            elif status.startswith("M") or status == "A":
                changed_files.append(path)

        untracked = subprocess.run(
            ["git", "-c", "core.quotepath=false", "ls-files", "--others", "--exclude-standard"],
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=30,
        )
        if untracked.returncode == 0:
            for line in untracked.stdout.strip().split("\n"):
                path = line.strip()
                if not path:
                    continue
                if file_filter and not any(path.startswith(f) for f in file_filter):
                    continue
                if path not in changed_files:
                    changed_files.append(path)

        return GitDiffResult(
            changed_files=changed_files,
            deleted_files=deleted_files,
            renamed_files=renamed_files,
            commit_range=(base_ref, "working tree"),
            is_clean=not bool(changed_files or deleted_files or renamed_files),
        )

    except (subprocess.TimeoutExpired, FileNotFoundError, Exception):
        return GitDiffResult(
            changed_files=[],
            deleted_files=[],
            renamed_files={},
            commit_range=None,
            is_clean=True,
        )


def page_dependency_files(
    pages: list[Any], bindings: dict[str, Any], snapshot: Any, file_hashes: dict[str, str]
) -> dict[str, set[str]]:
    """Index scanned module files, explicitly requested files and bound evidence by page."""
    by_module = {}
    for module in snapshot.modules:
        prefix = module.path.rstrip("/")
        by_module[module.name] = {
            path
            for path in file_hashes
            if prefix in {"", "."} or path == prefix or path.startswith(prefix + "/")
        }
    direct: dict[str, set[str]] = {}
    for page in pages:
        req = page.source_requirements
        paths = set(req.files)
        for name in req.modules:
            paths.update(by_module.get(name, ()))
        for endpoint in snapshot.endpoints:
            if (
                endpoint.path in req.endpoints
                or f"{endpoint.method} {endpoint.path}" in req.endpoints
            ):
                paths.add(endpoint.file_path)
        paths.update(
            model.file_path for model in snapshot.data_models if model.name in req.data_models
        )
        binding = bindings.get(page.page_id)
        if binding:
            paths.update(candidate.span.file_path for candidate in binding.candidates)
        direct[page.page_id] = paths
    # A category index depends on its descendants, including nested aggregates.
    parents = {page.page_id: page.parent for page in pages}
    dependencies = {key: set(paths) for key, paths in direct.items()}
    for page_id, paths in direct.items():
        parent = parents[page_id]
        seen = {page_id}
        while parent in parents and parent not in seen:
            dependencies[parent].update(paths)
            seen.add(parent)
            parent = parents[parent]
    return dependencies


def dependency_fingerprint(paths: set[str], file_hashes: dict[str, str]) -> str:
    return stable_hash({path: file_hashes.get(path) for path in sorted(paths)})


def finalize_knowledge_card_cache(
    run_dir: Path,
    previous_dir: Path | None,
    source_hashes: dict[str, str],
    cache_path: Path,
    project_root: Path,
) -> dict[str, Any] | None:
    """Materialize deterministic card bodies from the exported module/source index.

    Cards are rendered from facts locally. Record their reuse separately so a card
    hit or miss never inflates the number of page-provider calls.
    """
    from repo_wiki.generator.composer_cache import ComposerCache
    from repo_wiki.generator.manual_regions import preserve_manual_regions, write_generated_markdown

    relative_root = Path("repowiki/knowledge/zh")
    root = run_dir / relative_root
    if not (root / "_index.yaml").is_file():
        return None
    if root.resolve() != run_dir.resolve() / relative_root:
        raise ValueError("Knowledge cards must be inside the selected run")
    cache = ComposerCache(cache_path)
    hit_ids, miss_ids = [], []
    for module_path in sorted(root.rglob("_module.yaml")):
        if not module_path.resolve().is_relative_to(root.resolve()):
            raise ValueError(f"Knowledge module escapes content root: {module_path}")
        module = read_yamlish(module_path, {})
        sources = set(module.get("source_files", []))
        evidence = dependency_fingerprint(sources, source_hashes)
        for path in sorted(module_path.parent.glob("*.md")):
            if not path.resolve().is_relative_to(root.resolve()):
                raise ValueError(f"Knowledge card escapes content root: {path}")
            relative = path.relative_to(root)
            card_id = f"knowledge/{relative.as_posix()}"
            body = path.read_bytes().decode("utf-8")
            key = stable_hash([str(project_root), "knowledge-card-v1", evidence, body])
            record = cache.get(card_id, key)
            if record is None or record.output_markdown is None:
                cache.put(card_id, key, body, 0, model_name="rule", doc_type="knowledge-card")
                miss_ids.append(card_id)
            else:
                body = record.output_markdown
                hit_ids.append(card_id)
            previous = previous_dir / relative_root / relative if previous_dir else None
            if (
                previous
                and previous_dir
                and previous.resolve().is_relative_to(previous_dir.resolve())
                and previous.is_file()
                and previous.resolve() != path.resolve()
            ):
                body = preserve_manual_regions(previous.read_bytes().decode("utf-8"), body)
            write_generated_markdown(path, body)
    return {"cache_hits": hit_ids, "cache_misses": miss_ids, "llm_call_count": 0}


def incremental_run_report(
    root: Path, previous: dict[str, Any], hashes: dict[str, str], composition: dict[str, Any]
) -> dict[str, Any]:
    previous_stats = previous.get("stats", {})
    old_hashes = previous_stats.get("source_hashes", {})
    changed = {
        name
        for name in hashes.keys() | old_hashes.keys()
        if hashes.get(name) != old_hashes.get(name)
    }
    revision = previous.get("target_git_commit")
    diff = (
        get_git_diff(root, revision)
        if revision and previous.get("target_revision_source") == "git"
        else None
    )
    git_paths = set()
    if diff and diff.commit_range:
        git_paths.update(diff.changed_files + diff.deleted_files)
        git_paths.update(diff.renamed_files)
        git_paths.update(diff.renamed_files.values())
    invalidated: dict[str, Any] = {}
    skipped = []
    old_deps = previous_stats.get("incremental", {}).get("page_sources", {})
    dependencies = composition["dependencies"]
    for page in composition["page_metadata"]:
        page_id = page["page_id"]
        if "cache_hit" in page.get("reasons", []):
            skipped.append(page_id)
        else:
            sources = (dependencies[page_id] | set(old_deps.get(page_id, ()))) & changed
            invalidated[page_id] = {
                "reason": "source_changed" if sources and previous else "cache_miss",
                "changed_sources": sorted(sources),
                "generation_mode": page["generation_mode"],
            }
    usage = composition["llm"]
    return {
        "baseline_run_id": previous.get("run_id"),
        "changed_files": sorted(changed),
        "git_changed_files": sorted(git_paths & (hashes.keys() | old_hashes.keys())),
        "change_source": "git+hash" if diff and diff.commit_range else "hash",
        "invalidated_pages": invalidated,
        "skipped_pages": sorted(skipped),
        "skip_reason": "cache_hit",
        "page_sources": {key: sorted(paths) for key, paths in dependencies.items()},
        "cost_comparison": {
            "full_estimated_page_calls": len(composition["page_metadata"]),
            "full_estimated_cost_usd": usage["estimated_cost_usd"],
            "incremental_page_calls": usage["llm_call_count"],
            "incremental_estimated_cost_usd": usage["actual_cost_usd"],
            "previous_page_calls": previous_stats.get("llm", {}).get("llm_call_count"),
            "previous_estimated_cost_usd": previous_stats.get("llm", {}).get("actual_cost_usd"),
            "cache_hits": usage["cache_hits"],
            "cache_misses": usage["cache_misses"],
        },
    }


def get_file_hash(file_path: Path) -> str | None:
    """Get SHA256 hash of a file.

    Args:
        file_path: Path to file

    Returns:
        Hex digest of file hash, or None if file doesn't exist
    """
    if not file_path.exists():
        return None

    try:
        with open(file_path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except Exception:
        return None


def get_directory_hashes(
    root: Path,
    relative_to: Path | str,
    patterns: list[str] | None = None,
) -> dict[str, str]:
    """Get hashes of all files in a directory tree.

    Args:
        root: Repository root
        relative_to: Base directory for relative paths (relative to root, or absolute)
        patterns: File patterns to include (e.g., ["*.py", "*.md"])

    Returns:
        Dictionary mapping relative paths to hashes
    """
    hashes: dict[str, str] = {}
    # Handle both absolute paths and relative paths
    if Path(relative_to).is_absolute():
        base = Path(relative_to)
    else:
        base = root / relative_to

    if not base.exists():
        return hashes

    for file_path in base.rglob("*"):
        if not file_path.is_file():
            continue

        rel_path = str(file_path.relative_to(base))

        # Apply pattern filter
        if patterns:
            if not any(file_path.match(p) for p in patterns):
                continue

        file_hash = get_file_hash(file_path)
        if file_hash:
            hashes[rel_path] = file_hash

    return hashes


# =============================================================================
# HASH-BASED CHANGE DETECTION
# =============================================================================


@dataclass
class HashChangeResult:
    """Result of hash-based change detection."""

    changed_files: list[str]
    deleted_files: list[str]
    new_files: list[str]
    is_clean: bool


class HashBasedChangeDetector:
    """Detects file changes using content hashes when git is unavailable."""

    def __init__(
        self,
        root: Path,
        baseline_hashes: dict[str, str] | None = None,
    ) -> None:
        """Initialize change detector.

        Args:
            root: Repository root
            baseline_hashes: Previous file hashes for comparison
        """
        self.root = root
        self.baseline_hashes = baseline_hashes or {}

    def compute_current_hashes(
        self,
        patterns: list[str] | None = None,
    ) -> dict[str, str]:
        """Compute current file hashes.

        Args:
            patterns: File patterns to include

        Returns:
            Dictionary of relative paths to hashes
        """
        return get_directory_hashes(self.root, self.root, patterns)

    def detect_changes(
        self,
        current_hashes: dict[str, str] | None = None,
    ) -> HashChangeResult:
        """Detect changes compared to baseline.

        Args:
            current_hashes: Current hashes (computed if None)

        Returns:
            HashChangeResult with changed files
        """
        if current_hashes is None:
            current_hashes = self.compute_current_hashes()

        baseline = self.baseline_hashes
        current = current_hashes

        changed = []
        deleted = []
        new = []

        # Find changed and new files
        for path, hash_val in current.items():
            if path not in baseline:
                new.append(path)
            elif baseline[path] != hash_val:
                changed.append(path)

        # Find deleted files
        for path in baseline:
            if path not in current:
                deleted.append(path)

        return HashChangeResult(
            changed_files=sorted(changed),
            deleted_files=sorted(deleted),
            new_files=sorted(new),
            is_clean=not (changed or deleted or new),
        )


# =============================================================================
# PAGE INVALIDATION INTEGRATION
# =============================================================================


class GenerationAwareInvalidator:
    """Invalidates pages in generation state machine based on file changes."""

    def __init__(
        self,
        state_machine: GenerationStateMachine,
        root: Path,
    ) -> None:
        """Initialize invalidator.

        Args:
            state_machine: Generation state machine
            root: Repository root
        """
        self.state_machine = state_machine
        self.root = root
        self._runtime_db_path = root / ".repo-wiki" / "index" / "runtime.sqlite3"

    def invalidate_from_git_diff(
        self,
        run_id: str,
        ref: str | None = None,
        file_filter: list[str] | None = None,
    ) -> tuple[list[str], list[str]]:
        """Invalidate pages based on git diff.

        Args:
            run_id: Generation run ID
            ref: Git ref to diff against
            file_filter: Only invalidate pages affected by files with these prefixes

        Returns:
            Tuple of (invalidated_slugs, skipped_slugs)
        """
        diff = get_git_diff(self.root, ref, file_filter)

        if diff.is_clean:
            return [], []

        # Map files to doc_slugs via evidence spans + path heuristics.
        all_affected = set()

        for changed_file in diff.changed_files:
            affected = self._map_file_to_pages(changed_file)
            affected.extend(self._map_file_to_pages_via_evidence(changed_file))
            all_affected.update(affected)

        for deleted_file in diff.deleted_files:
            affected = self._map_file_to_pages(deleted_file)
            affected.extend(self._map_file_to_pages_via_evidence(deleted_file))
            all_affected.update(affected)

        # Mark affected pages for regeneration
        invalidated = []
        skipped = []

        for doc_slug in all_affected:
            # Only invalidate pages that can be safely re-queued.
            page_state = self.state_machine.get_page_state(run_id, doc_slug)
            if page_state and page_state.state in (
                PageState.PENDING,
                PageState.COMPLETED,
                PageState.RETRYABLE,
                PageState.FAILED,
            ):
                self.state_machine.reset_page_for_regeneration(
                    run_id, doc_slug, "Invalidated by git diff"
                )
                invalidated.append(doc_slug)
            else:
                skipped.append(doc_slug)

        return invalidated, skipped

    def invalidate_from_hash_comparison(
        self,
        run_id: str,
        baseline_hashes: dict[str, str],
        current_hashes: dict[str, str] | None = None,
    ) -> tuple[list[str], list[str]]:
        """Invalidate pages based on hash comparison.

        Args:
            run_id: Generation run ID
            baseline_hashes: Baseline file hashes
            current_hashes: Current hashes (computed if None)

        Returns:
            Tuple of (invalidated_slugs, skipped_slugs)
        """
        detector = HashBasedChangeDetector(self.root, baseline_hashes)
        changes = detector.detect_changes(current_hashes)

        if changes.is_clean:
            return [], []

        all_affected = set()

        for changed_file in changes.changed_files + changes.new_files:
            affected = self._map_file_to_pages(changed_file)
            affected.extend(self._map_file_to_pages_via_evidence(changed_file))
            all_affected.update(affected)

        for deleted_file in changes.deleted_files:
            affected = self._map_file_to_pages(deleted_file)
            affected.extend(self._map_file_to_pages_via_evidence(deleted_file))
            all_affected.update(affected)

        invalidated = []
        skipped = []

        for doc_slug in all_affected:
            page_state = self.state_machine.get_page_state(run_id, doc_slug)
            if page_state and page_state.state in (
                PageState.PENDING,
                PageState.COMPLETED,
                PageState.RETRYABLE,
                PageState.FAILED,
            ):
                self.state_machine.reset_page_for_regeneration(
                    run_id, doc_slug, "Invalidated by hash fallback"
                )
                invalidated.append(doc_slug)
            else:
                skipped.append(doc_slug)

        return invalidated, skipped

    def invalidate_from_input_hashes(
        self,
        run_id: str,
        current_input_hashes: dict[str, str],
    ) -> tuple[list[str], list[str]]:
        """Invalidate completed pages whose composer input hash changed.

        This uses persisted page input hashes rather than filename heuristics, so
        callers with composer/page input hashes can deterministically re-queue
        only pages whose generation inputs changed.
        """
        changed_pages = self.state_machine.get_pages_needing_regeneration(
            run_id, current_input_hashes
        )
        invalidated: list[str] = []
        skipped: list[str] = []

        for page in changed_pages:
            page_state = self.state_machine.get_page_state(run_id, page.doc_slug)
            if page_state and page_state.state in (
                PageState.PENDING,
                PageState.COMPLETED,
                PageState.RETRYABLE,
                PageState.FAILED,
            ):
                self.state_machine.reset_page_for_regeneration(
                    run_id,
                    page.doc_slug,
                    "Invalidated by input hash change",
                    input_hash=current_input_hashes[page.doc_slug],
                )
                invalidated.append(page.doc_slug)
            else:
                skipped.append(page.doc_slug)

        return sorted(invalidated), sorted(skipped)

    def invalidate_with_git_or_hash_fallback(
        self,
        run_id: str,
        *,
        git_ref: str | None = None,
        file_filter: list[str] | None = None,
        baseline_hashes: dict[str, str] | None = None,
        current_hashes: dict[str, str] | None = None,
    ) -> tuple[list[str], list[str], str]:
        """Invalidate pages using git diff first, hash comparison as fallback."""
        diff = get_git_diff(self.root, git_ref, file_filter)
        if not diff.is_clean:
            invalidated, skipped = self.invalidate_from_git_diff(
                run_id=run_id,
                ref=git_ref,
                file_filter=file_filter,
            )
            return invalidated, skipped, "git-diff"

        if baseline_hashes is not None:
            invalidated, skipped = self.invalidate_from_hash_comparison(
                run_id=run_id,
                baseline_hashes=baseline_hashes,
                current_hashes=current_hashes,
            )
            return invalidated, skipped, "hash-fallback"

        return [], [], "no-change"

    def _map_file_to_pages(self, file_path: str) -> list[str]:
        """Map a file path to affected doc_slugs.

        Args:
            file_path: Changed file path

        Returns:
            List of affected doc_slug values
        """
        # Simple mapping: derive doc_slug from file path
        # docs/00-overview.md -> 00-overview
        # docs/architecture.md -> 01-architecture
        # modules/my-service/index.md -> my-service

        affected = []
        path_str = str(file_path)

        # Map docs/*.md files to their slug
        if path_str.startswith("docs/"):
            if path_str.endswith(".md"):
                # docs/00-overview.md -> 00-overview
                stem = Path(path_str).stem
                affected.append(stem)

        # Map modules/* to module slugs
        if "modules/" in path_str or "services/" in path_str:
            parts = Path(path_str).parts
            if len(parts) >= 2:
                module_name = parts[1]  # modules/<name>/...
                affected.append(module_name)

        return affected

    def _map_file_to_pages_via_evidence(self, file_path: str) -> list[str]:
        """Map changed source file to pages through evidence span/source map tables."""
        if not self._runtime_db_path.exists():
            return []
        try:
            with sqlite3.connect(self._runtime_db_path) as conn:
                rows = conn.execute(
                    """
                    SELECT DISTINCT psm.doc_slug
                    FROM evidence_span es
                    JOIN page_source_map psm ON psm.evidence_id = es.id
                    WHERE es.file_path = ? OR es.file_path LIKE ?
                    """,
                    (file_path, f"%{file_path}"),
                ).fetchall()
            return [str(row[0]) for row in rows if row and row[0]]
        except sqlite3.DatabaseError:
            return []

    def get_page_impact_summary(
        self,
        run_id: str,
    ) -> dict[str, Any]:
        """Get a summary of page impact for a run.

        Args:
            run_id: Generation run ID

        Returns:
            Dictionary with impact statistics
        """
        pages = self.state_machine.get_pages_for_run(run_id)

        by_state: dict[str, int] = {}
        for page in pages:
            state = page.state.value
            by_state[state] = by_state.get(state, 0) + 1

        return {
            "run_id": run_id,
            "total_pages": len(pages),
            "by_state": by_state,
            "pending_count": by_state.get("pending", 0),
            "completed_count": by_state.get("completed", 0),
            "running_count": by_state.get("running", 0),
            "failed_count": by_state.get("failed", 0),
            "skipped_count": by_state.get("skipped", 0),
            "retryable_count": by_state.get("retryable", 0),
            "regeneration_queue_count": by_state.get("pending", 0) + by_state.get("retryable", 0),
        }


def create_generation_invalidator(
    state_machine: GenerationStateMachine,
    root: Path,
) -> GenerationAwareInvalidator:
    """Create a generation-aware invalidator.

    Args:
        state_machine: Generation state machine
        root: Repository root

    Returns:
        GenerationAwareInvalidator instance
    """
    return GenerationAwareInvalidator(state_machine, root)
