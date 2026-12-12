"""Isolated evaluation output layout policy and manifest schema for target repos.

This module provides:
- EvalOutputProfile: Configuration profiles for eval output destinations
- EvalManifest: Manifest schema describing generated eval artifacts
- Path safety validation: Ensures eval outputs don't pollute baseline directories
- Manifest generator: Creates machine-readable manifests for tool consumption

The `.repo-agent-eval` directory is the isolated output root for evaluation results.
It MUST NOT overlap with baseline directories like `.repo-wiki`, `docs/`, or `ai/`.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, field_validator

from repo_wiki.core.errors import ErrorCategory, RepoWikiError

# =============================================================================
# EVAL OUTPUT PROFILES (Configuration)
# =============================================================================

PROTECTED_DIRS: frozenset[str] = frozenset(
    [
        "docs/",
        ".repo-wiki/",
        "ai/",
        ".apm/",
        ".claude/",
        ".codex/",
        ".opencode/",
        "scripts/",
        "templates/",
        ".github/",
        ".vscode/",
        "node_modules/",
        "dist/",
        "build/",
        "coverage/",
        ".venv/",
        "venv/",
        ".qoder/",
    ]
)


class EvalOutputProfile(BaseModel):
    """Configuration profile for eval output destination.

    Attributes:
        name: Profile name (e.g., 'default', 'ci', 'local', 'qoder-like')
        root: Root directory for eval outputs (relative to project root or absolute)
        create_subdirs: Whether to create timestamped run subdirectories
        content_subdir: Subdirectory for content outputs (e.g., 'content' for qoder-like)
        max_manifest_size_kb: Maximum manifest file size in KB
    """

    name: str = "default"
    root: str = ".repo-agent-eval"
    create_subdirs: bool = True
    content_subdir: str | None = None
    max_manifest_size_kb: int = 512

    @field_validator("root")
    @classmethod
    def validate_root_not_protected(cls, v: str) -> str:
        """Reject output roots that overlap with protected directories."""
        normalized = v.rstrip("/")
        for protected in PROTECTED_DIRS:
            protected_stripped = protected.rstrip("/")
            if normalized == protected_stripped:
                raise ValueError(
                    f"Eval output root '{v}' overlaps with protected directory '{protected}'. "
                    f"Eval outputs must be isolated from baseline directories."
                )
            if normalized.startswith(protected_stripped + "/"):
                raise ValueError(
                    f"Eval output root '{v}' is inside protected directory '{protected}'. "
                    f"Eval outputs must be isolated from baseline directories."
                )
        return v

    def get_run_dir(self, run_id: str | None = None) -> Path:
        """Get the run directory for this profile.

        If create_subdirs is True and run_id is provided, creates:
            <root>/<run_id>/ (e.g. .repo-agent-eval/<run_id>/ or .repo-agent-eval/runs/<run_id>/)
        Otherwise returns the root directory.
        """
        if self.create_subdirs and run_id:
            return Path(self.root) / run_id
        return Path(self.root)

    def get_content_dir(self, run_id: str | None = None) -> Path:
        """Get the content directory for this profile.

        For qoder-like profile with content_subdir, returns:
            .repo-agent-eval/runs/<run_id>/repowiki/zh/content/
        """
        base = self.get_run_dir(run_id)
        if self.content_subdir:
            return base / self.content_subdir
        return base

    def resolve_root(self, repo_root: Path | str) -> EvalOutputProfile:
        """Return a profile whose relative root is resolved against repo_root."""
        root_path = Path(self.root)
        if root_path.is_absolute():
            return self
        return self.model_copy(update={"root": str(Path(repo_root).resolve() / root_path)})

    def validate_path_safety(self, output_path: str) -> tuple[bool, str]:
        """Validate that an output path is safe (doesn't escape eval root).

        Args:
            output_path: The intended output path relative to eval root

        Returns:
            (is_safe, reason) tuple
        """
        # Disallow absolute paths that point outside eval root
        if output_path.startswith("/"):
            return False, f"Absolute path '{output_path}' not allowed in eval output"

        # Disallow path traversal attempts - resolve the full target path
        eval_root = Path(self.root).resolve()
        # Build target path by joining output_path to eval root
        target_path = (eval_root / output_path).resolve()

        try:
            target_path.relative_to(eval_root)
        except ValueError:
            return False, f"Path '{output_path}' escapes eval root boundary"

        return True, "Path is safe"


# =============================================================================
# EVAL OUTPUT PROFILES REGISTRY
# =============================================================================

EVAL_PROFILES: dict[str, EvalOutputProfile] = {
    "default": EvalOutputProfile(name="default", root=".repo-agent-eval", create_subdirs=True),
    "ci": EvalOutputProfile(name="ci", root=".repo-agent-eval-ci", create_subdirs=False),
    "local": EvalOutputProfile(name="local", root="eval-output", create_subdirs=True),
    "qoder-like": EvalOutputProfile(
        name="qoder-like",
        root=".repo-agent-eval/runs",
        create_subdirs=True,
        content_subdir="repowiki/zh/content",
    ),
}


def get_eval_profile(name: str) -> EvalOutputProfile:
    """Get an eval profile by name, or return default if not found."""
    return EVAL_PROFILES.get(name, EVAL_PROFILES["default"])


def override_eval_profile_root(profile: EvalOutputProfile, output: str) -> EvalOutputProfile:
    """Keep the CLI output root separate from the qoder-like runs directory."""
    root = Path(output)
    if profile.name == "qoder-like" and root.name != "runs":
        root /= "runs"
    return EvalOutputProfile.model_validate({**profile.model_dump(), "root": str(root)})


def register_eval_profile(profile: EvalOutputProfile) -> None:
    """Register or update an eval profile."""
    EVAL_PROFILES[profile.name] = profile


# =============================================================================
# EVAL MANIFEST SCHEMA
# =============================================================================


class EvalManifestFile(BaseModel):
    """A file entry in the eval manifest."""

    path: str = Field(description="Relative path from eval root")
    size_bytes: int = Field(description="File size in bytes")
    content_type: str = Field(default="text/markdown", description="MIME type hint")
    hash_sha256: str = Field(description="SHA256 hash of file content")


class EvalManifestEvidence(BaseModel):
    """Evidence file entry in the eval manifest."""

    path: str = Field(description="Relative path to evidence file")
    evidence_type: str = Field(description="Type: 'verify-result', 'diff', 'report'")
    description: str = Field(description="Human-readable description")
    created_at: str = Field(description="ISO timestamp")


class EvalManifest(BaseModel):
    """Manifest schema for isolated eval outputs.

    This manifest is written to `.repo-agent-eval/<run_id>/manifest.json` and
    describes all generated artifacts for human and tool consumption.
    """

    version: str = Field(default="1.1", description="Manifest schema version")
    run_id: str = Field(description="Unique run identifier")
    generated_at: str = Field(description="ISO timestamp of manifest creation")
    profile: str = Field(description="Eval profile name used")
    target_repo: str = Field(description="Target repository path")
    eval_root: str = Field(description="Root directory for this eval run")

    # Git commit information
    target_git_commit: str | None = Field(
        default=None, description="Git commit hash of target repository at generation time"
    )
    wiki_git_commit: str | None = Field(
        default=None, description="Git commit hash where wiki content was generated from"
    )
    target_head_before: str | None = Field(
        default=None, description="Full target repository HEAD before generation"
    )
    target_head_after: str | None = Field(
        default=None, description="Full target repository HEAD after generation"
    )
    target_dirty: bool = Field(
        default=False,
        description="Whether target repository had uncommitted changes during generation",
    )
    target_revision_source: str = Field(
        default="git", description="How target_git_commit was resolved: git or hash-fallback"
    )
    wiki_revision_source: str = Field(
        default="git", description="How wiki_git_commit was resolved: git or hash-fallback"
    )
    stale_detection: dict[str, Any] = Field(
        default_factory=dict,
        description="Stale detection metadata derived from revision comparison",
    )
    git_fresh: bool = Field(
        default=True,
        description="Whether manifest git metadata indicates fresh (not stale) generation",
    )

    # Readiness contract (Phase 36)
    readiness_state: str = Field(
        default="REVIEW_ONLY",
        description="Readiness state: READY, NOT_READY, REVIEW_ONLY",
    )
    readiness_reasons: list[str] = Field(
        default_factory=list,
        description="Deterministic reasons for non-READY state",
    )
    report_paths: dict[str, str] = Field(
        default_factory=dict,
        description="Named report artifacts used by readiness checks",
    )
    candidate_repowiki_zh_root: str | None = Field(
        default=None,
        description="Candidate run root for repowiki zh contract",
    )
    candidate_content_root: str | None = Field(
        default=None,
        description="Candidate content root under repowiki/zh/content",
    )
    candidate_meta_root: str | None = Field(
        default=None,
        description="Candidate meta root under repowiki/zh/meta",
    )

    # Directory structure
    content_root: str | None = Field(
        default=None, description="Root directory for generated content files"
    )
    runtime_root: str | None = Field(
        default=None, description="Root directory for runtime files (cache, index, etc.)"
    )

    # Navigation
    navigation_tree: list[dict[str, Any]] = Field(
        default_factory=list, description="Hierarchical navigation tree structure"
    )

    # Page registry
    page_registry: list[dict[str, Any]] = Field(
        default_factory=list, description="Registry of all generated pages with metadata"
    )

    files: list[EvalManifestFile] = Field(
        default_factory=list, description="All generated output files"
    )
    evidence: list[EvalManifestEvidence] = Field(
        default_factory=list, description="Evidence files (verify results, diffs, reports)"
    )

    stats: dict[str, Any] = Field(default_factory=dict, description="Statistics about the eval run")

    quality_summary: dict[str, Any] = Field(
        default_factory=dict,
        description=(
            "Per-run hallucination-risk summary (low_confidence/uncertainty/rejected pages, "
            "invalid citation targets, HARD citation codes, derived hallucination_risk level). "
            "Empty for legacy runs; the publisher treats an absent summary as unknown."
        ),
    )

    metadata: dict[str, Any] = Field(default_factory=dict, description="Additional metadata")


# =============================================================================
# MANIFEST GENERATOR
# =============================================================================

import hashlib


def compute_file_hash(path: Path) -> str:
    """Compute SHA256 hash of a file."""
    if not path.exists():
        return ""
    content = path.read_bytes()
    return hashlib.sha256(content).hexdigest()


def guess_content_type(path: Path) -> str:
    """Guess content type based on file extension."""
    suffix = path.suffix.lower()
    type_map: dict[str, str] = {
        ".md": "text/markdown",
        ".json": "application/json",
        ".yaml": "text/yaml",
        ".yml": "text/yaml",
        ".html": "text/html",
        ".txt": "text/plain",
        ".sqlite": "application/x-sqlite3",
        ".db": "application/x-sqlite3",
    }
    return type_map.get(suffix, "application/octet-stream")


def _llm_readiness_reasons(
    stats: dict[str, Any] | None,
    page_registry: list[dict[str, Any]] | None,
    min_llm_success_ratio: float,
) -> list[str]:
    """Deterministic NOT_READY reasons from how the run's pages were actually produced.

    A run whose pages are all rule/fallback prose (or whose provider circuit-broke, or
    which used the mock LLM) must never be published as READY. Runs without LLM compose
    stats (e.g. the rule-first ``default`` profile) are not gated here.
    """
    llm_stats = (stats or {}).get("llm")
    if not isinstance(llm_stats, dict) or not llm_stats:
        return []

    reasons: list[str] = []
    ratio = _resolve_llm_success_ratio(llm_stats, page_registry)

    if llm_stats.get("mode") == "mock":
        reasons.append("MOCK_LLM_RUN")
    if llm_stats.get("provider_disabled_after_failures"):
        reasons.append("LLM_PROVIDER_DISABLED")
    if ratio is not None and ratio < min_llm_success_ratio:
        reasons.append("FALLBACK_ONLY_RUN" if ratio <= 0 else "LLM_SUCCESS_RATIO_BELOW_MIN")
    return reasons


def _resolve_llm_success_ratio(
    llm_stats: dict[str, Any],
    page_registry: list[dict[str, Any]] | None,
) -> float | None:
    """Share of pages composed by a real LLM, or None when the run reports no evidence.

    Priority: explicit composer ratio → per-page ``generation_mode`` → composed vs
    fallback page counts. Returning None (instead of 0.0) keeps manifests that carry
    no generation evidence at all from being falsely branded FALLBACK_ONLY_RUN.
    """
    ratio = llm_stats.get("llm_success_ratio")
    if isinstance(ratio, (int, float)):
        return float(ratio)

    modes = [
        str(entry.get("generation_mode") or "")
        for entry in (page_registry or [])
        if isinstance(entry, dict) and entry.get("generation_mode")
    ]
    if modes:
        return sum(1 for mode in modes if mode == "llm") / len(modes)

    composed = llm_stats.get("composed_page_count")
    fallback = llm_stats.get("fallback_page_count")
    if isinstance(composed, int) and composed > 0 and isinstance(fallback, int):
        return max(0.0, (composed - fallback) / composed)
    return None


def generate_manifest(
    run_id: str,
    profile: EvalOutputProfile,
    target_repo: str,
    output_dir: Path,
    evidence_files: list[dict[str, str]] | None = None,
    stats: dict[str, Any] | None = None,
    metadata: dict[str, Any] | None = None,
    navigation_tree: list[dict[str, Any]] | None = None,
    page_registry: list[dict[str, Any]] | None = None,
    target_git_commit: str | None = None,
    wiki_git_commit: str | None = None,
    target_head_before: str | None = None,
    target_head_after: str | None = None,
    target_dirty: bool = False,
    target_revision_source: str = "git",
    wiki_revision_source: str = "git",
    content_root: str | None = None,
    runtime_root: str | None = None,
    min_llm_success_ratio: float = 0.5,
    quality_summary: dict[str, Any] | None = None,
) -> EvalManifest:
    """Generate an eval manifest by scanning the output directory.

    Args:
        run_id: Unique run identifier
        profile: Eval profile used
        target_repo: Target repository path
        output_dir: Directory to scan for outputs
        evidence_files: Optional list of evidence file descriptors
        stats: Optional statistics dictionary
        metadata: Optional metadata dictionary
        navigation_tree: Optional hierarchical navigation tree
        page_registry: Optional registry of generated pages
        target_git_commit: Optional git commit hash of target repo
        wiki_git_commit: Optional git commit hash of wiki content
        content_root: Optional content root directory path
        runtime_root: Optional runtime root directory path
        min_llm_success_ratio: Minimum real-LLM page share required for READY; below it
            (or on provider circuit-break / mock LLM) the run is NOT_READY
        quality_summary: Optional hallucination-risk summary built by
            :func:`repo_wiki.orchestration.hallucination_risk.build_quality_summary`;
            consumed by the release publish gate (high risk => refuse to publish)

    Returns:
        Populated EvalManifest instance
    """
    files: list[EvalManifestFile] = []
    evidence: list[EvalManifestEvidence] = []

    # Scan output directory for files
    if output_dir.exists():
        for path in sorted(output_dir.rglob("*")):
            if path.is_file():
                rel_path = str(path.relative_to(output_dir))
                files.append(
                    EvalManifestFile(
                        path=rel_path,
                        size_bytes=path.stat().st_size,
                        content_type=guess_content_type(path),
                        hash_sha256=compute_file_hash(path),
                    )
                )

    # Add evidence files
    if evidence_files:
        for ev in evidence_files:
            evidence.append(
                EvalManifestEvidence(
                    path=ev.get("path", ""),
                    evidence_type=ev.get("type", "unknown"),
                    description=ev.get("description", ""),
                    created_at=ev.get("created_at", ""),
                )
            )

    # Resolve content_root from profile if not provided
    if content_root is None:
        content_root = str(profile.get_content_dir(run_id))

    # Resolve runtime_root if not provided
    if runtime_root is None:
        runtime_root = str(Path(target_repo) / ".repo-wiki")

    stale_detection = {
        "strategy": "git-or-hash",
        "target_revision_source": target_revision_source,
        "wiki_revision_source": wiki_revision_source,
        "is_stale": bool(
            target_git_commit and wiki_git_commit and target_git_commit != wiki_git_commit
        ),
    }
    git_fresh = not stale_detection["is_stale"]

    actual_zh = Path(output_dir) / "repowiki" / "zh"
    canonical_zh = Path(target_repo) / ".repo-agent-eval" / "runs" / run_id / "repowiki" / "zh"
    candidate_repowiki_zh_root = actual_zh if profile.content_subdir else canonical_zh
    candidate_content_root = candidate_repowiki_zh_root / "content"
    candidate_meta_root = candidate_repowiki_zh_root / "meta"

    report_paths: dict[str, str] = {}
    for evidence_item in evidence:
        if evidence_item.evidence_type == "report":
            report_name = Path(evidence_item.path).name or f"report-{len(report_paths) + 1}"
            report_paths[report_name] = evidence_item.path

    readiness_reasons: list[str] = []
    if target_dirty:
        readiness_reasons.append("target_dirty=true")
    if not git_fresh:
        readiness_reasons.append("git_not_fresh")
    if not candidate_content_root.exists():
        readiness_reasons.append("missing_candidate_content_root")
    if not candidate_meta_root.exists():
        readiness_reasons.append("missing_candidate_meta_root")
    llm_reasons = _llm_readiness_reasons(stats, page_registry, min_llm_success_ratio)
    readiness_reasons.extend(llm_reasons)

    if target_dirty or not git_fresh or llm_reasons:
        readiness_state = "NOT_READY"
    elif readiness_reasons:
        readiness_state = "REVIEW_ONLY"
    else:
        readiness_state = "READY"

    return EvalManifest(
        version="1.1",
        run_id=run_id,
        generated_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        profile=profile.name,
        target_repo=target_repo,
        eval_root=str(output_dir),
        target_git_commit=target_git_commit,
        wiki_git_commit=wiki_git_commit,
        target_head_before=target_head_before,
        target_head_after=target_head_after,
        target_dirty=target_dirty,
        target_revision_source=target_revision_source,
        wiki_revision_source=wiki_revision_source,
        stale_detection=stale_detection,
        git_fresh=git_fresh,
        readiness_state=readiness_state,
        readiness_reasons=readiness_reasons,
        report_paths=report_paths,
        candidate_repowiki_zh_root=str(candidate_repowiki_zh_root),
        candidate_content_root=str(candidate_content_root),
        candidate_meta_root=str(candidate_meta_root),
        content_root=content_root,
        runtime_root=runtime_root,
        navigation_tree=navigation_tree or [],
        page_registry=page_registry or [],
        files=files,
        evidence=evidence,
        stats=stats or {},
        quality_summary=quality_summary or {},
        metadata=metadata or {},
    )


def write_manifest(manifest: EvalManifest, output_dir: Path) -> Path:
    """Write manifest to JSON file.

    Args:
        manifest: The manifest to write
        output_dir: Directory to write manifest into

    Returns:
        Path to the written manifest file
    """
    import repo_wiki.generator.io as io

    manifest_path = output_dir / "manifest.json"
    io.write_json(manifest_path, json.loads(manifest.model_dump_json()))
    return manifest_path


# =============================================================================
# GIT COMMIT DETECTION
# =============================================================================

import subprocess


def get_git_commit(repo_path: Path | str) -> str | None:
    """Get the current git commit hash for a repository.

    Args:
        repo_path: Path to the repository

    Returns:
        Git commit hash (first 12 characters) or None if not a git repo
    """
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=str(repo_path),
            capture_output=True,
            text=True,
            timeout=5,
        )
        if result.returncode == 0:
            commit = result.stdout.strip()
            return commit[:12] if commit else None
    except Exception:
        pass
    return None


def get_git_commit_full(repo_path: Path | str) -> str | None:
    """Get the full git commit hash for a repository.

    Args:
        repo_path: Path to the repository

    Returns:
        Full git commit hash or None if not a git repo
    """
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=str(repo_path),
            capture_output=True,
            text=True,
            timeout=5,
        )
        if result.returncode == 0:
            return result.stdout.strip()
    except Exception:
        pass
    return None


def compute_revision_fallback(path: Path | str) -> str:
    """Compute deterministic hash fallback when git metadata is unavailable."""
    candidate = Path(path)
    hasher = hashlib.sha256()
    if candidate.is_file():
        hasher.update(candidate.read_bytes())
        return hasher.hexdigest()

    if not candidate.exists():
        hasher.update(str(candidate).encode("utf-8"))
        return hasher.hexdigest()

    ignored_roots = {
        ".git",
        ".repo-agent-eval",
        ".qoder",
        ".repo-wiki",
        ".venv",
        "node_modules",
        "dist",
        "build",
    }

    for item in sorted(candidate.rglob("*")):
        try:
            rel = item.relative_to(candidate).as_posix()
        except ValueError:
            rel = str(item)
        if not rel:
            continue
        root_part = rel.split("/", 1)[0]
        if root_part in ignored_roots:
            continue
        hasher.update(rel.encode("utf-8"))
        if item.is_file():
            try:
                hasher.update(item.read_bytes())
            except OSError:
                hasher.update(str(item.stat().st_size).encode("utf-8"))
    return hasher.hexdigest()


def resolve_revision_with_fallback(path: Path | str) -> tuple[str, str]:
    """Resolve revision from git, falling back to deterministic hash."""
    commit = get_git_commit_full(path) or get_git_commit(path)
    if commit:
        return commit, "git"
    return compute_revision_fallback(path), "hash-fallback"


def is_git_dirty(repo_path: Path | str, *, isolated_output: Path | None = None) -> bool:
    """Include all tracked changes and untracked files outside the isolated runs bucket."""
    try:
        git_root = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            cwd=str(repo_path),
            capture_output=True,
            text=True,
            timeout=5,
        )
        if git_root.returncode != 0:
            return False
        root = Path(git_root.stdout.rstrip("\n")).resolve()
        excluded = [root / ".repo-agent-eval"]
        if isolated_output is not None:
            output = isolated_output.resolve()
            if output.name == "runs":
                output = output.parent
            if output != root and output.is_relative_to(root):
                excluded.append(output)
        result = subprocess.run(
            ["git", "status", "--porcelain", "-z", "--untracked-files=all"],
            cwd=root,
            capture_output=True,
            timeout=5,
        )
        if result.returncode != 0:
            return True
        for entry in result.stdout.split(b"\0"):
            if not entry:
                continue
            if not entry.startswith(b"?? "):
                return True
            path = root / os.fsdecode(entry[3:])
            if not any(path.is_relative_to(directory) for directory in excluded):
                return True
    except (OSError, subprocess.TimeoutExpired):
        return is_git_repository(repo_path)
    return False


def get_git_branch(repo_path: Path | str) -> str | None:
    """Get the current git branch name.

    Args:
        repo_path: Path to the repository

    Returns:
        Branch name or None if not a git repo or detached HEAD
    """
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            cwd=str(repo_path),
            capture_output=True,
            text=True,
            timeout=5,
        )
        if result.returncode == 0:
            branch = result.stdout.strip()
            return branch if branch != "HEAD" else None
    except Exception:
        pass
    return None


def is_git_repository(repo_path: Path | str) -> bool:
    """Check if a path is a git repository.

    Args:
        repo_path: Path to check

    Returns:
        True if path is inside a git repository
    """
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--is-inside-work-tree"],
            cwd=str(repo_path),
            capture_output=True,
            text=True,
            timeout=5,
        )
        return result.returncode == 0 and result.stdout.strip() == "true"
    except Exception:
        return False


# =============================================================================
# PATH SAFETY VALIDATION
# =============================================================================


def validate_eval_root_safety(root: Path | str) -> tuple[bool, str, list[str]]:
    """Validate that an eval root is safe (doesn't overlap with protected dirs).

    Args:
        root: The eval root path to validate

    Returns:
        (is_safe, reason, list of warnings)
    """
    warnings: list[str] = []
    root_str = str(root).rstrip("/")
    root_path = Path(root).resolve()

    # Check for direct overlap with protected directories
    for protected in sorted(PROTECTED_DIRS):
        protected_path = Path(protected).resolve()
        try:
            root_path.relative_to(protected_path)
            return False, f"Eval root '{root}' is inside protected directory '{protected}'", []
        except ValueError:
            pass

    # Check if protected dir is inside eval root
    for protected in sorted(PROTECTED_DIRS):
        protected_path = Path(protected).resolve()
        try:
            protected_path.relative_to(root_path)
            warnings.append(f"Protected directory '{protected}' is inside eval root '{root}'")
        except ValueError:
            pass

    return True, "Eval root is safe", warnings


def reject_unsafe_output_root(root: Path | str) -> None:
    """Reject unsafe eval output roots with clear error messages.

    Raises:
        RepoWikiError: If the root overlaps with protected directories
    """
    is_safe, reason, _ = validate_eval_root_safety(root)
    if not is_safe:
        raise RepoWikiError(
            f"Unsafe eval output root: {reason}",
            ErrorCategory.CONFIG,
            {"root": str(root), "protected_dirs": sorted(PROTECTED_DIRS)},
        )


# =============================================================================
# OUTPUT LAYOUT CONTRACT
# =============================================================================

EVAL_OUTPUT_LAYOUT_CONTRACT: dict[str, Any] = {
    "version": "1.0",
    "description": "Isolated eval output layout for repo-agent evaluation runs",
    "root": ".repo-agent-eval",
    "structure": {
        "<run_id>/": {
            "description": "Timestamped run directory (when create_subdirs=true)",
            "files": {
                "manifest.json": "Machine-readable manifest of all outputs",
                "verify-result.json": "Verification results if verify was run",
                "*.md": "Generated documentation outputs",
                "*.sqlite": "Runtime database snapshot",
            },
        },
        "latest/": {
            "description": "Symlink or copy of most recent run (optional)",
        },
    },
    "protected_directories": sorted(PROTECTED_DIRS),
    "boundary_rules": [
        ".repo-agent-eval/ must NOT be inside .repo-wiki/, docs/, ai/, or any protected dir",
        "Baseline outputs (.repo-wiki/, docs/, ai/) must NOT be inside .repo-agent-eval/",
        "Eval outputs should be completely isolated from governance outputs",
    ],
}


def get_eval_output_layout_contract() -> dict[str, Any]:
    """Return the eval output layout contract as a dictionary."""
    return EVAL_OUTPUT_LAYOUT_CONTRACT
