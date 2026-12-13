"""Documentation scanner with authority/freshness/conflict classification.

Phase 42.2:
- discovers markdown/rst/asciidoc/txt docs
- classifies doc types
- scores authority/specificity/freshness
- cross-checks claims against source-inventory signals
- emits docs-inventory.json compatible with release_meta_schema.validate_docs_inventory
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import re
import tomllib
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PureWindowsPath
from typing import Any
from urllib.parse import unquote

from repo_wiki.orchestration.release_meta_schema import SCHEMA_VERSION_DOCS_INVENTORY

_DEFAULT_KNOWLEDGE_PLAN_PATH = Path(".repo-wiki/knowledge-plan.yaml")

_DOC_SUFFIXES = {".md", ".markdown", ".rst", ".adoc", ".asciidoc", ".txt"}
_CACHE_DIR = ".repo-wiki/cache"
_CACHE_FILE = "docs_scanner_state.json"
_CONFLICT_EXTRACTION_VERSION = "same-fact-key-v3"


def _normalize_rel_path(value: str | Path) -> str:
    normalized = str(value).replace("\\", "/").strip()
    while normalized.startswith("./"):
        normalized = normalized[2:]
    return normalized


def _has_glob_magic(pattern: str) -> bool:
    return any(ch in pattern for ch in "*?[")


def _glob_matches(pattern: str, rel: str) -> bool:
    pattern = _normalize_rel_path(pattern)
    rel = _normalize_rel_path(rel)
    if not pattern:
        return False
    if pattern.endswith("/"):
        return rel.startswith(pattern)
    return rel == pattern or fnmatch.fnmatch(rel, pattern) or Path(rel).match(pattern)


@dataclass(frozen=True)
class DocsAllowlistEntry:
    """Plan-derived documentation allowlist entry."""

    pattern: str
    doc_type: str | None = None
    authority_level: str | None = None
    authority_score: float | None = None

    @classmethod
    def from_raw(cls, raw: Any) -> DocsAllowlistEntry | None:
        if isinstance(raw, str):
            pattern = _normalize_rel_path(raw)
            return cls(pattern=pattern) if pattern else None
        if not isinstance(raw, dict):
            return None

        patterns = raw.get("paths") or raw.get("path_globs") or raw.get("globs")
        if isinstance(patterns, list) and patterns:
            # Multi-path entries are expanded by DocsScanFilter.from_plan; keep the first here
            # for direct construction fallback.
            path_value: Any = patterns[0]
        else:
            path_value = (
                raw.get("path")
                or raw.get("glob")
                or raw.get("pattern")
                or raw.get("include")
                or raw.get("file")
            )
        if not isinstance(path_value, str):
            return None

        score_raw = raw.get("authority_score")
        try:
            authority_score = float(score_raw) if score_raw is not None else None
        except (TypeError, ValueError):
            authority_score = None

        pattern = _normalize_rel_path(path_value)
        if not pattern:
            return None
        return cls(
            pattern=pattern,
            doc_type=raw.get("doc_type") or raw.get("type"),
            authority_level=raw.get("authority_level") or raw.get("authority"),
            authority_score=authority_score,
        )

    def matches(self, rel: str) -> bool:
        return _glob_matches(self.pattern, rel)


@dataclass(frozen=True)
class DocsScanFilter:
    """Include/exclude filter for documentation scanning.

    The adapter intentionally accepts loose knowledge-plan shapes without importing the
    knowledge-plan package: root- or docs-level ``include``/``exclude`` glob lists plus
    allowlist entries expressed as strings or dictionaries with ``path``/``glob`` and
    optional ``doc_type``/``authority`` metadata.
    """

    include: tuple[str, ...] = ()
    exclude: tuple[str, ...] = ()
    allowlist: tuple[DocsAllowlistEntry, ...] = ()

    @classmethod
    def from_plan(cls, raw: Any) -> DocsScanFilter | None:
        if raw is None:
            return None
        if isinstance(raw, DocsScanFilter):
            return raw
        if not isinstance(raw, dict):
            return None

        include: list[str] = []
        exclude: list[str] = []
        allowlist: list[DocsAllowlistEntry] = []

        sections: list[dict[str, Any]] = [raw]
        for key in ("docs", "documentation", "docs_filter"):
            value = raw.get(key)
            if isinstance(value, dict):
                sections.append(value)

        for section in sections:
            include.extend(_coerce_str_list(section.get("include") or section.get("includes")))
            include.extend(
                _coerce_str_list(section.get("include_globs") or section.get("path_globs"))
            )
            exclude.extend(_coerce_str_list(section.get("exclude") or section.get("excludes")))
            exclude.extend(_coerce_str_list(section.get("exclude_globs")))

            for key in ("docs_allowlist", "allowlist", "documentation_allowlist", "documents"):
                entries = section.get(key)
                if isinstance(entries, dict):
                    entries = entries.get("entries") or entries.get("items") or entries.get("paths")
                if not isinstance(entries, list):
                    continue
                for item in entries:
                    if isinstance(item, dict):
                        multi_paths = (
                            item.get("paths") or item.get("path_globs") or item.get("globs")
                        )
                        if isinstance(multi_paths, list):
                            for path_value in multi_paths:
                                if isinstance(path_value, str):
                                    expanded = dict(item)
                                    expanded["path"] = path_value
                                    entry = DocsAllowlistEntry.from_raw(expanded)
                                    if entry is not None:
                                        allowlist.append(entry)
                            continue
                    entry = DocsAllowlistEntry.from_raw(item)
                    if entry is not None:
                        allowlist.append(entry)

        normalized = cls(
            include=tuple(dict.fromkeys(_normalize_rel_path(p) for p in include if p)),
            exclude=tuple(dict.fromkeys(_normalize_rel_path(p) for p in exclude if p)),
            allowlist=tuple(allowlist),
        )
        if not normalized.include and not normalized.exclude and not normalized.allowlist:
            return None
        return normalized

    @property
    def has_positive_scope(self) -> bool:
        return bool(self.include or self.allowlist)

    def allows(self, rel: str) -> bool:
        if any(_glob_matches(pattern, rel) for pattern in self.exclude):
            return False
        if not self.has_positive_scope:
            return True
        return any(_glob_matches(pattern, rel) for pattern in self.include) or any(
            entry.matches(rel) for entry in self.allowlist
        )

    def overrides_for(self, rel: str) -> DocsAllowlistEntry | None:
        for entry in self.allowlist:
            if entry.matches(rel):
                return entry
        return None

    def fingerprint(self) -> str:
        payload = {
            "include": list(self.include),
            "exclude": list(self.exclude),
            "allowlist": [entry.__dict__ for entry in self.allowlist],
        }
        return _sha256_text(json.dumps(payload, sort_keys=True, ensure_ascii=False))


def _coerce_str_list(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [item for item in value if isinstance(item, str)]
    return []


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _safe_read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except Exception:
        return ""


def extract_repository_configuration_facts(repo_root: Path) -> list[dict[str, str]]:
    """Extract runtime requirements with a stable key and source-file evidence."""
    facts: list[dict[str, str]] = []
    pyproject = repo_root / "pyproject.toml"
    if pyproject.is_file():
        try:
            project = tomllib.loads(pyproject.read_text(encoding="utf-8")).get("project", {})
            requirement = project.get("requires-python") if isinstance(project, dict) else None
            if isinstance(requirement, str) and requirement.strip():
                facts.append(
                    {
                        "fact_key": "runtime:python",
                        "value": requirement.strip(),
                        "evidence_path": "pyproject.toml",
                    }
                )
        except (OSError, tomllib.TOMLDecodeError):
            pass
    package_json = repo_root / "package.json"
    if package_json.is_file():
        try:
            payload = json.loads(package_json.read_text(encoding="utf-8"))
            engines = payload.get("engines", {}) if isinstance(payload, dict) else {}
            requirement = engines.get("node") if isinstance(engines, dict) else None
            if isinstance(requirement, str) and requirement.strip():
                facts.append(
                    {
                        "fact_key": "runtime:node",
                        "value": requirement.strip(),
                        "evidence_path": "package.json",
                    }
                )
        except (OSError, json.JSONDecodeError):
            pass
    return facts


def _extract_document_runtime_facts(text: str) -> dict[str, str]:
    facts: dict[str, str] = {}
    for runtime, key in (("python", "runtime:python"), (r"node(?:\.js|js)?", "runtime:node")):
        match = re.search(
            rf"\b{runtime}\s*(?:version\s*)?(>=|==|~=|\^)?\s*(\d+(?:\.\d+){{1,2}}\+?)(?![\w.])",
            text,
            flags=re.IGNORECASE,
        )
        if match:
            operator, version = match.groups()
            facts[key] = (operator or (">=" if version.endswith("+") else "")) + version.rstrip("+")
    return facts


def _flatten_source_tokens(source_inventory: dict[str, Any]) -> tuple[set[str], set[str]]:
    names: set[str] = set()
    paths: set[str] = set()
    for key in (
        "services",
        "api_surfaces",
        "data_models",
        "frontend_callers",
        "deployment_assets",
        "tests",
    ):
        bucket = source_inventory.get(key, [])
        if not isinstance(bucket, list):
            continue
        for item in bucket:
            if not isinstance(item, dict):
                continue
            for field in ("name", "service", "service_id", "handler", "path", "evidence_path"):
                val = item.get(field)
                if isinstance(val, str) and val.strip():
                    token = val.strip()
                    if "/" in token or "." in token:
                        paths.add(token.lower())
                    for piece in re.findall(r"[A-Za-z_][A-Za-z0-9_-]{2,}", token):
                        names.add(piece.lower())
    return names, paths


def _source_file_paths(source_inventory: dict[str, Any]) -> set[str]:
    """Return normalized source-inventory file paths for module-relative lookup."""
    return {
        str(item.get("path")).replace("\\", "/").casefold()
        for item in source_inventory.get("files", [])
        if isinstance(item, dict) and isinstance(item.get("path"), str) and item["path"].strip()
    }


def _matches_source_file_reference(reference: str, source_files: set[str]) -> bool:
    """Resolve an exact or uniquely suffix-matched source path from inventory."""
    normalized = _local_reference(reference)
    if normalized is None:
        return False
    candidate = normalized.casefold()
    if candidate in source_files:
        return True
    matches = [path for path in source_files if path.endswith(f"/{candidate}")]
    return len(matches) == 1


def _classify_doc_type(rel: str, text: str) -> str:
    r = rel.lower()
    if Path(rel).name.lower().startswith("readme"):
        return "readme"
    if "changelog" in r or "release-notes" in r:
        return "changelog"
    if any(k in r for k in ("architecture", "adr", "架构")):
        return "architecture"
    if any(k in r for k in ("api", "openapi", "swagger", "接口")):
        return "api"
    if any(k in r for k in ("runbook", "ops", "operations", "deploy", "运维", "部署")):
        return "operations"
    if any(k in r for k in ("roadmap", "plan", "phase", "planning", "task_")):
        return "planning"
    if any(k in r for k in ("governance", "audit", "apm", "dossier", "review")):
        return "governance"
    if any(k in r for k in ("guide", "tutorial", "user", "manual", "usage")):
        return "user_guide"
    if re.search(r"^#\s*api\b", text, flags=re.I | re.M):
        return "api"
    return "overview"


def _authority_for_type(doc_type: str) -> tuple[str, float]:
    if doc_type in {"api", "architecture", "operations", "readme"}:
        return "source_backed", 0.9
    if doc_type in {"governance", "user_guide", "overview"}:
        return "design_doc", 0.65
    if doc_type in {"planning", "changelog"}:
        return "historical", 0.35
    return "design_doc", 0.5


def _specificity(text: str) -> float:
    score = 0.2
    if re.search(r"`[^`]+`", text):
        score += 0.2
    if re.search(r"/[a-zA-Z0-9/_-]+", text):
        score += 0.2
    if re.search(r"\b(class|function|endpoint|service|model|schema)\b", text, re.I):
        score += 0.2
    if re.search(r"\b([A-Z][A-Za-z0-9_]{2,})\b", text):
        score += 0.2
    return min(score, 1.0)


_PLAUSIBLE_REL_PATH = re.compile(r"^[A-Za-z0-9_./\\-]+$")
_EXTERNAL_URL = re.compile(r"https?://[^\s<>\]`\"|)]+", re.IGNORECASE)
_MARKDOWN_LINK_TARGET_RE = re.compile(r"(?<!!)\[[^\]\n]*\]\(([^)\s]+)(?:\s+[^)]*)?\)")
_VERSIONED_SCHEMA_REFERENCE_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]*/v?\d+(?:\.\d+)+$")

# These names describe generated run state, not repository source modules.
# Artifact workflows validate these destinations independently; they must not
# become hard source-document conflicts just because a guide formats them as
# inline code or a Markdown link.
_RUNTIME_ARTIFACT_DIRS = frozenset(
    {
        ".runs",
        "agent_loop",
        "cache",
        "checkpoints",
        "cycles",
        "index",
        "meta",
        "preflight",
        "result",
        "results",
        "state",
    }
)


def _is_plausible_rel_path(value: str) -> bool:
    """Return True when value looks like a relative filesystem path, not prose."""
    if not value or len(value) > 255:
        return False
    if "\0" in value or "\n" in value or "\r" in value:
        return False
    if not _PLAUSIBLE_REL_PATH.fullmatch(value):
        return False
    return "/" in value or "\\" in value or "." in value


def _local_reference(value: str) -> str | None:
    """Normalize a local Markdown/source reference, rejecting URLs and anchors."""
    normalized = unquote(value.strip().strip("<>").split("#", 1)[0]).replace("\\", "/")
    if not normalized or normalized.startswith(("/", "~", "mailto:")):
        return None
    if re.match(r"^[a-z][a-z0-9+.-]*://", normalized, flags=re.IGNORECASE):
        return None
    return normalized if _is_plausible_rel_path(normalized) else None


def _reference_candidates(repo_root: Path, doc_path: Path | None, reference: str) -> list[Path]:
    """Resolve a local reference from the repo root and its containing document."""
    normalized = _local_reference(reference)
    if normalized is None:
        return []
    relative = Path(normalized)
    candidates = [repo_root / relative]
    if doc_path is not None:
        candidates.append(doc_path.parent / relative)
    safe: list[Path] = []
    for candidate in candidates:
        try:
            resolved = candidate.resolve()
            resolved.relative_to(repo_root.resolve())
        except (OSError, ValueError):
            continue
        if resolved not in safe:
            safe.append(resolved)
    return safe


def _repo_path_exists(repo_root: Path, rel: str, doc_path: Path | None = None) -> bool:
    """Check root- and document-relative references without escaping the repository."""
    try:
        return any(path.exists() for path in _reference_candidates(repo_root, doc_path, rel))
    except OSError:
        return False


def _is_file_reference(value: str) -> bool:
    """Recognize a concrete multi-segment file reference without root allowlists."""
    normalized = _local_reference(value)
    if normalized is None:
        return False
    parts = [part for part in normalized.split("/") if part not in {"", ".", ".."}]
    return (
        len(parts) >= 2
        and "example" not in {part.casefold() for part in parts}
        and "." in parts[-1]
        and not parts[-1].startswith(".")
    )


def _without_fenced_code(text: str) -> str:
    """Mask fenced examples before extracting repository claims.

    Paths in snippets commonly describe a consumer's project layout rather
    than this repository.  They must not become stale-source conflicts.
    """
    lines: list[str] = []
    fence = ""
    for line in text.splitlines(keepends=True):
        stripped = line.lstrip()
        if fence:
            closing = stripped.rstrip()
            if closing.startswith(fence) and not closing.strip(fence[0]):
                fence = ""
            lines.append("\n" if line.endswith("\n") else "")
            continue
        marker = re.match(r"^(`{3,}|~{3,})", stripped)
        if marker:
            fence = marker.group(1)
            lines.append("\n" if line.endswith("\n") else "")
            continue
        lines.append(line)
    return "".join(lines)


# The publisher writes these paths relative to its output and manifest directories.
_RELEASE_ARTIFACTS = frozenset(
    {
        "repowiki/zh/manifest.json",
        "repowiki/knowledge/zh/_index.yaml",
        "../knowledge/zh/_index.yaml",
    }
)
_RELEASE_CONTEXT = re.compile(
    r"(?:发布|稳定|输出)目录|\b(?:release|published|run|output)\b", re.IGNORECASE
)
_LIST_MARKER = re.compile(r"(?:[-+*]|\d+[.)])\s+")
_PROPOSED_DOCS = re.compile(
    r"(?:后续|计划|拟新增)(?:文档|专题|页面)(?:产出|规划|清单)|建议(?:优先|新增)(?:专题|页面)|"
    r"\b(?:proposed|planned|future)\s+(?:docs|documentation|pages|topics)\b",
    re.IGNORECASE,
)
_PLANNED_OUTPUT_TABLE = re.compile(
    r"^\|\s*(?:文件路径|file path)\s*\|.*(?:生成方式|generation method)\s*\|",
    re.IGNORECASE,
)
_DOC_EXAMPLE_OR_PROPOSAL = re.compile(
    r"(?:(?:路径|\bpaths?)\s*[(（]\s*(?:如|例如|e\.g\.,?|for example,?)|"
    r"(?:后续|建议|计划|拟)(?:补充|新增|创建|编写)(?:一页|一份)?)\s*$",
    re.IGNORECASE,
)


def _inline_path_claims(text: str, *, planning: bool) -> set[str]:
    """Only a proposed output itself is hypothetical. Its inputs still need to exist."""
    paths: set[str] = set()
    proposed_list = False
    output_table = False
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            output_table = False
            continue
        if not _LIST_MARKER.match(line):
            proposed_list = bool(
                (line.startswith("#") or line.endswith((":", "："))) and _PROPOSED_DOCS.search(line)
            )
        if not line.startswith("|"):
            output_table = False
        elif planning and _PLANNED_OUTPUT_TABLE.match(line):
            output_table = True
        for match in re.finditer(r"`([^`]+)`", line):
            path = match.group(1)
            if not _is_file_reference(path):
                continue
            prefix = line[: match.start()]
            if _normalize_rel_path(path) in _RELEASE_ARTIFACTS and _RELEASE_CONTEXT.search(
                prefix[-64:]
            ):
                continue
            if Path(path).suffix.lower() in _DOC_SUFFIXES and (
                (proposed_list and _LIST_MARKER.fullmatch(prefix))
                or (output_table and prefix.strip() == "|")
                or _DOC_EXAMPLE_OR_PROPOSAL.search(prefix)
            ):
                continue
            paths.add(path)
    return paths


def _extract_claims(text: str, *, planning: bool = False) -> tuple[set[str], set[str]]:
    service_like: set[str] = set()
    text = _EXTERNAL_URL.sub(" ", _without_fenced_code(text))
    for m in re.findall(r"`([^`]+)`", text):
        for token in re.findall(r"[A-Za-z_][A-Za-z0-9_-]{2,}", m):
            service_like.add(token.lower())
    for token in re.findall(r"\b[A-Za-z_][A-Za-z0-9_-]{2,}\b", text):
        if token.lower().endswith(("service", "api", "model", "router")):
            service_like.add(token.lower())
    return service_like, _inline_path_claims(text, planning=planning)


def _extract_markdown_link_targets(text: str) -> set[str]:
    """Return local Markdown links, including doc-relative links without extensions."""
    targets: set[str] = set()
    for raw in _MARKDOWN_LINK_TARGET_RE.findall(_without_fenced_code(text)):
        normalized = _local_reference(raw)
        if normalized is not None and not _is_runtime_artifact_reference(normalized):
            targets.add(normalized)
    return targets


def _is_runtime_artifact_reference(reference: str) -> bool:
    """Return whether a local reference names generated process/run state.

    Source-document conflict checks own claims about repository source and normal
    documentation links. Generated run output is checked by its corresponding
    artifact workflows instead; treating it as a source claim creates hard
    release blocks for intentionally ephemeral paths.
    """
    normalized = _local_reference(reference)
    if normalized is None:
        return False
    if _VERSIONED_SCHEMA_REFERENCE_RE.fullmatch(normalized):
        return True
    parts = tuple(part for part in normalized.split("/") if part not in {"", ".", ".."})
    return any(part in PROCESS_SCRATCH_DIRS or part in _RUNTIME_ARTIFACT_DIRS for part in parts)


INIT_STUB_MARKER = "repo-wiki-init-stub"
_INIT_STUB_PHRASES = (
    "知识管理和文档生成平台",
    "知识管理平台",
    "RESTful API 接口（",
)
_INIT_STUB_EXACT_PATHS = frozenset(
    {
        "docs/00-overview.md",
        "docs/01-architecture.md",
        "docs/03-module-map.md",
        "docs/04-api-contracts.md",
        "docs/05-data-model.md",
    }
)


def is_init_generated_doc(rel: str, text: str) -> bool:
    """Return True for repo-wiki init placeholders, not the user's real docs."""
    rel_n = _normalize_rel_path(rel)
    if INIT_STUB_MARKER in text:
        return True
    if rel_n.startswith("docs/modules/") and text.startswith("# Module: "):
        return "## Context Strategy" in text and "### Retrieval Chunks" in text
    if rel_n in _INIT_STUB_EXACT_PATHS or rel_n.startswith("docs/sections/"):
        return any(phrase in text for phrase in _INIT_STUB_PHRASES)
    return False


_AGENT_INSTRUCTION_NAMES = frozenset({"AGENTS.md", "CLAUDE.md", "GEMINI.md"})
_EVAL_REPORT_NAME_RE = re.compile(r"^round\d+-report\.md$", re.IGNORECASE)

# Agent/process scratch directories that must never serve as product citation evidence.
# Shared by evidence extraction (service), citation whitelist (ranking) and the
# granularity gate (citation_metrics) so the deny list cannot drift between layers.
PROCESS_SCRATCH_DIRS = frozenset(
    {
        ".omx",
        ".apm",
        ".trellis",
        ".agents",
        ".claude",
        ".codex",
        ".cursor",
        ".trae",
        ".opencode",
        ".tmp",
        "tmp",
        ".devkit",
        ".repo-agent-eval",
        ".qoder",
        ".repo-wiki",
    }
)


def is_eval_or_agent_instruction_doc(rel: str) -> bool:
    """Return True for agent instruction files and eval reports, not product docs."""
    rel_n = _normalize_rel_path(rel)
    if not rel_n:
        return False
    parts = Path(rel_n).parts
    if any(part == ".repo-agent-eval" for part in parts):
        return True
    if len(parts) >= 2 and parts[:2] == ("docs", "eval"):
        return True
    name = Path(rel_n).name
    if name in _AGENT_INSTRUCTION_NAMES:
        return True
    return _EVAL_REPORT_NAME_RE.fullmatch(name) is not None


def is_product_citation_source(rel: str, text: str = "") -> bool:
    """Return whether a doc may be used as product identity or citation evidence."""
    rel_n = _normalize_rel_path(rel)
    if any(part in PROCESS_SCRATCH_DIRS for part in Path(rel_n).parts):
        return False
    if is_eval_or_agent_instruction_doc(rel):
        return False
    if text and is_init_generated_doc(rel, text):
        return False
    return True


@dataclass
class _DocScanRecord:
    path: str
    doc_type: str
    authority_level: str
    authority_score: float
    freshness_score: float
    specificity_score: float
    conflict_level: str
    stale_references: list[str]
    conflicting_claims: list[str]
    fact_conflicts: list[dict[str, str]]
    content_sha256: str
    line_count: int
    last_modified: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "doc_type": self.doc_type,
            "authority_level": self.authority_level,
            "authority_score": round(self.authority_score, 3),
            "freshness_score": round(self.freshness_score, 3),
            "specificity_score": round(self.specificity_score, 3),
            "conflict_level": self.conflict_level,
            "stale_references": self.stale_references,
            "conflicting_claims": self.conflicting_claims,
            "fact_conflicts": self.fact_conflicts,
            "content_sha256": self.content_sha256,
            "line_count": self.line_count,
            "last_modified": self.last_modified,
        }


class DocumentationScanner:
    """Scans docs and emits docs-inventory + conflict diagnostics."""

    def __init__(self, repo_root: Path) -> None:
        self.repo_root = Path(repo_root).resolve()
        self.cache_path = self.repo_root / _CACHE_DIR / _CACHE_FILE

    def _load_cache(self) -> dict[str, Any]:
        if not self.cache_path.exists():
            return {}
        try:
            data = json.loads(self.cache_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
        return {}

    def _save_cache(self, data: dict[str, Any]) -> None:
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        self.cache_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    _SKIP_DIRS = frozenset({".git", "node_modules", ".venv"}) | PROCESS_SCRATCH_DIRS

    def _is_skipped_path(self, path: Path) -> bool:
        try:
            rel_parts = path.relative_to(self.repo_root).parts
        except ValueError:
            rel_parts = path.parts
        return any(part in self._SKIP_DIRS for part in rel_parts)

    def _discover_docs(self, docs_filter: DocsScanFilter | None = None) -> list[Path]:
        out: dict[str, Path] = {}
        for suf in _DOC_SUFFIXES:
            for p in self.repo_root.rglob(f"*{suf}"):
                if self._is_skipped_path(p):
                    continue
                rel = str(p.relative_to(self.repo_root)).replace("\\", "/")
                if is_eval_or_agent_instruction_doc(rel):
                    continue
                if docs_filter is None or docs_filter.allows(rel):
                    out[rel] = p
        for p in self.repo_root.rglob("README*"):
            if self._is_skipped_path(p) or not p.is_file():
                continue
            rel = str(p.relative_to(self.repo_root)).replace("\\", "/")
            if is_eval_or_agent_instruction_doc(rel):
                continue
            if docs_filter is None or docs_filter.allows(rel):
                out[rel] = p

        if docs_filter is not None and docs_filter.has_positive_scope:
            for pattern in [
                *docs_filter.include,
                *(entry.pattern for entry in docs_filter.allowlist),
            ]:
                for p in self._expand_filter_pattern(pattern):
                    if self._is_skipped_path(p) or not p.is_file():
                        continue
                    if p.suffix.lower() not in _DOC_SUFFIXES and not p.name.lower().startswith(
                        "readme"
                    ):
                        continue
                    rel = str(p.relative_to(self.repo_root)).replace("\\", "/")
                    if is_eval_or_agent_instruction_doc(rel):
                        continue
                    if docs_filter.allows(rel):
                        out[rel] = p
        return [out[key] for key in sorted(out)]

    def _expand_filter_pattern(self, pattern: str) -> list[Path]:
        pattern = _normalize_rel_path(pattern)
        if not pattern or _is_unsafe_filter_pattern(pattern):
            return []
        if _has_glob_magic(pattern):
            return [
                p for p in self.repo_root.glob(pattern) if p.is_file() and self._is_under_repo(p)
            ]
        path = self.repo_root / pattern
        return [path] if path.is_file() and self._is_under_repo(path) else []

    def _is_under_repo(self, path: Path) -> bool:
        try:
            path.resolve().relative_to(self.repo_root)
            return True
        except ValueError:
            return False

    def scan(
        self,
        source_inventory: dict[str, Any],
        *,
        incremental: bool = True,
        docs_filter: DocsScanFilter | dict[str, Any] | None = None,
        persist_cache: bool = True,
    ) -> dict[str, Any]:
        _names, paths = _flatten_source_tokens(source_inventory)
        source_files = _source_file_paths(source_inventory)
        source_facts = {
            str(item.get("fact_key")): str(item.get("value"))
            for item in source_inventory.get("configuration_facts", [])
            if isinstance(item, dict)
            and isinstance(item.get("fact_key"), str)
            and isinstance(item.get("value"), str)
        }
        active_filter = DocsScanFilter.from_plan(docs_filter)
        filter_fingerprint = active_filter.fingerprint() if active_filter is not None else ""
        previous = self._load_cache() if incremental else {}
        next_cache: dict[str, Any] = {}
        docs: list[dict[str, Any]] = []
        rescanned = 0
        cached = 0

        for doc in self._discover_docs(active_filter):
            rel = str(doc.relative_to(self.repo_root)).replace("\\", "/")
            text = _safe_read(doc)
            digest = _sha256_text(text)
            prev_item = previous.get(rel)
            prev_filter_fingerprint = "" if isinstance(prev_item, dict) else None
            if isinstance(prev_item, dict):
                prev_filter_fingerprint = str(prev_item.get("_scan_filter_fingerprint", ""))
            if (
                incremental
                and isinstance(prev_item, dict)
                and prev_item.get("content_sha256") == digest
                and prev_filter_fingerprint == filter_fingerprint
                and prev_item.get("_conflict_extraction_version") == _CONFLICT_EXTRACTION_VERSION
            ):
                public_item = {k: v for k, v in prev_item.items() if not k.startswith("_")}
                docs.append(public_item)
                next_cache[rel] = dict(prev_item)
                cached += 1
                continue

            override = active_filter.overrides_for(rel) if active_filter is not None else None
            doc_type = (
                override.doc_type
                if override is not None and override.doc_type
                else _classify_doc_type(rel, text)
            )
            authority_level, authority_base = _authority_for_type(doc_type)
            authority_score_overridden = False
            if override is not None and override.authority_level:
                authority_level = override.authority_level
            if override is not None and override.authority_score is not None:
                authority_base = override.authority_score
                authority_score_overridden = True
            spec_score = _specificity(text)
            if is_init_generated_doc(rel, text):
                _claim_names: set[str] = set()
                claim_paths: set[str] = set()
                authority_level = "historical"
                authority_base = 0.1
                authority_score_overridden = True
            else:
                _claim_names, claim_paths = _extract_claims(text, planning=doc_type == "planning")
                claim_paths.update(_extract_markdown_link_targets(text))
                claim_paths = {
                    path for path in claim_paths if not _is_runtime_artifact_reference(path)
                }

            stale_refs = sorted(
                [
                    p
                    for p in claim_paths
                    if (
                        p.casefold() not in paths
                        and not _matches_source_file_reference(p, source_files)
                        and not _repo_path_exists(self.repo_root, p, doc)
                    )
                ]
            )
            # A bare term such as ``UserService`` or ``API`` is not a competing
            # fact: it has neither an authoritative key nor a contradictory
            # value.  Treating every unrecognised term in plans, tests, and
            # historical docs as a source conflict creates false release blocks.
            # Real value conflicts must be supplied as structured same-key facts
            # to the conflict resolver; this scanner only establishes stale paths.
            conflicting_claims: list[str] = []
            fact_conflicts = [
                {
                    "fact_key": key,
                    "source_value": source_facts[key],
                    "doc_value": value,
                    "evidence_path": next(
                        (
                            str(item.get("evidence_path"))
                            for item in source_inventory.get("configuration_facts", [])
                            if isinstance(item, dict) and item.get("fact_key") == key
                        ),
                        "",
                    ),
                }
                for key, value in _extract_document_runtime_facts(text).items()
                if key in source_facts and source_facts[key] != value
            ]
            freshness = max(0.0, 1.0 - (0.2 * len(stale_refs)))

            if stale_refs or fact_conflicts:
                conflict = "conflicting"
            elif freshness < 0.75:
                conflict = "stale"
            else:
                conflict = "aligned"

            record = _DocScanRecord(
                path=rel,
                doc_type=doc_type,
                authority_level=authority_level,
                authority_score=max(
                    0.0,
                    min(
                        1.0,
                        authority_base
                        if authority_score_overridden
                        else authority_base + (0.1 if freshness > 0.85 else 0.0),
                    ),
                ),
                freshness_score=freshness,
                specificity_score=spec_score,
                conflict_level=conflict,
                stale_references=stale_refs,
                conflicting_claims=conflicting_claims,
                fact_conflicts=fact_conflicts,
                content_sha256=digest,
                line_count=text.count("\n") + (1 if text else 0),
                last_modified=datetime.fromtimestamp(doc.stat().st_mtime, tz=UTC).isoformat(),
            ).to_dict()
            docs.append(record)
            cached_record = dict(record)
            cached_record["_scan_filter_fingerprint"] = filter_fingerprint
            cached_record["_conflict_extraction_version"] = _CONFLICT_EXTRACTION_VERSION
            next_cache[rel] = cached_record
            rescanned += 1

        if persist_cache:
            self._save_cache(next_cache)
        return {
            "schema_version": SCHEMA_VERSION_DOCS_INVENTORY,
            "generated_at": _now_iso(),
            "documents": docs,
            "scanner": {
                "version": "docs_scanner_v1",
                "stats": {
                    "files_total": len(docs),
                    "files_rescanned": rescanned,
                    "files_cached": cached,
                },
                "docs_filter_active": active_filter is not None,
            },
        }


def scan_repository_docs_inventory(
    repo_root: Path,
    source_inventory: dict[str, Any],
    *,
    incremental: bool = True,
    docs_filter: DocsScanFilter | dict[str, Any] | None = None,
    persist_cache: bool = True,
) -> dict[str, Any]:
    """Convenience function for docs-inventory scanning."""
    active_filter = (
        docs_filter
        if docs_filter is not None
        else _load_default_knowledge_plan_filter(Path(repo_root))
    )
    return DocumentationScanner(repo_root).scan(
        source_inventory,
        incremental=incremental,
        docs_filter=active_filter,
        persist_cache=persist_cache,
    )


def write_docs_inventory_json(
    repo_root: Path,
    source_inventory: dict[str, Any],
    output_path: Path | None = None,
    *,
    incremental: bool = True,
    docs_filter: DocsScanFilter | dict[str, Any] | None = None,
) -> Path:
    """Write docs-inventory JSON under `.repo-agent-eval/repowiki/zh/meta` by default."""
    inv = scan_repository_docs_inventory(
        repo_root, source_inventory, incremental=incremental, docs_filter=docs_filter
    )
    out = output_path or (
        Path(repo_root) / ".repo-agent-eval" / "repowiki" / "zh" / "meta" / "docs-inventory.json"
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(inv, ensure_ascii=False, indent=2), encoding="utf-8")
    return out


def _is_unsafe_filter_pattern(pattern: str) -> bool:
    normalized = pattern.replace("\\", "/").strip()
    parts = [part for part in normalized.split("/") if part not in {"", "."}]
    return (
        not normalized
        or "\x00" in normalized
        or normalized.startswith("~")
        or Path(normalized).is_absolute()
        or PureWindowsPath(normalized).is_absolute()
        or any(part == ".." for part in parts)
        or "$" in normalized
        or "%" in normalized
    )


def _load_default_knowledge_plan_filter(repo_root: Path) -> dict[str, Any] | None:
    plan_path = Path(repo_root) / _DEFAULT_KNOWLEDGE_PLAN_PATH
    if not plan_path.exists():
        return None
    try:
        from repo_wiki.knowledge_plan import load_plan, validate_plan

        plan = load_plan(plan_path)
        issues = [issue for issue in validate_plan(plan) if issue.severity == "error"]
        if issues:
            summary = "; ".join(f"{issue.path}: {issue.message}" for issue in issues[:3])
            raise ValueError(f"Default knowledge plan is invalid: {plan_path}: {summary}")
        return plan
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(f"Default knowledge plan could not be loaded: {plan_path}: {exc}") from exc
