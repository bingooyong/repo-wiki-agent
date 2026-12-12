from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from repo_wiki.core.contracts import RepositorySnapshot
from repo_wiki.generator.io import ensure_dir, read_yamlish, write_yamlish

_EXCLUDED_SOURCE_OF_TRUTH_PATH_PARTS = {
    ".trellis",
    ".omx",
    ".agents",
    ".qoder",
    ".repo-agent-eval",
    ".repo-wiki",
    "node_modules",
    "tests",
    "examples",
    "tutorials",
    "fixtures",
    "fixture",
    "__pycache__",
}

# Top-level trees that may be cited as 示例/docs/tests but are not product services.
_PATH_ROLE_BY_TOP_LEVEL: dict[str, tuple[str, str]] = {
    "tests": ("testing", "test-harness"),
    "test": ("testing", "test-harness"),
    "examples": ("examples", "sample-app"),
    "example": ("examples", "sample-app"),
    "tutorials": ("examples", "sample-app"),
    "docs": ("documentation", "docs"),
}


def path_role_for(path: str) -> tuple[str, str] | None:
    """Return ``(domain, runtime_role)`` for non-product trees, else ``None``."""
    parts = Path(path).parts
    if not parts:
        return None
    return _PATH_ROLE_BY_TOP_LEVEL.get(parts[0].lower())


def is_product_source_path(path: str) -> bool:
    """Return whether a file belongs in the product HTTP API / service inventory."""
    if not path:
        return True
    if path_role_for(path) is not None:
        return False
    return not _has_excluded_source_path(path)


_NON_PRODUCT_WIKI_PATH_PARTS = frozenset(
    {
        ".trellis",
        ".omx",
        ".agents",
        ".qoder",
        ".repo-agent-eval",
        ".repo-wiki",
        "tests",
        "test",
        "docs",
        "examples",
        "example",
        "tutorials",
        "fixtures",
        "fixture",
        "__pycache__",
        "node_modules",
    }
)
_NON_PRODUCT_WIKI_DOMAINS = frozenset({"testing", "documentation", "examples"})
_NON_PRODUCT_WIKI_ROLES = frozenset({"test-harness", "docs", "sample-app"})


def is_product_wiki_module(
    path: str,
    *,
    name: str = "",
    domain: str = "",
    runtime_role: str = "",
) -> bool:
    """Return whether a scanned module should get a product wiki service/API page."""
    if not path:
        return False
    if not is_product_source_path(path):
        return False
    parts = [part.lower() for part in Path(path).parts]
    if any(part in _NON_PRODUCT_WIKI_PATH_PARTS for part in parts):
        return False
    label = (name or Path(path).name).lower()
    if label in _NON_PRODUCT_WIKI_PATH_PARTS:
        return False
    stem = Path(label).stem
    if stem.startswith("test_") or stem.endswith("_test") or stem.endswith("_tests"):
        return False
    if domain in _NON_PRODUCT_WIKI_DOMAINS:
        return False
    return runtime_role not in _NON_PRODUCT_WIKI_ROLES


def has_frontend_wiki_surface(modules: Any) -> bool:
    """Return whether inventory has a real frontend surface (not an empty taxonomy slot)."""
    for module in modules or []:
        path = str(getattr(module, "path", "") or "")
        name = str(getattr(module, "name", "") or "")
        domain = str(getattr(module, "domain", "") or "")
        runtime_role = str(getattr(module, "runtime_role", "") or "")
        service_family = str(getattr(module, "service_family", "") or "")
        if not is_product_wiki_module(path, name=name, domain=domain, runtime_role=runtime_role):
            continue
        if domain == "frontend" or service_family == "typescript-frontend":
            return True
        if "frontend" in f"{name} {path}".lower():
            return True
    return False


_PARSER_PSEUDO_FACT_FILES = {
    "repo_wiki/scanner/repository_scanner.py",
    "repo_wiki/scanner/database_migrations.py",
}


def _source_fact_path(value: Any) -> str:
    if hasattr(value, "file_path"):
        return str(value.file_path or "")
    if isinstance(value, dict):
        return str(value.get("file_path") or value.get("path") or "")
    return ""


def _has_excluded_source_path(path: str) -> bool:
    parts = Path(path).parts
    return any(part in _EXCLUDED_SOURCE_OF_TRUTH_PATH_PARTS for part in parts)


def _is_parser_pseudo_fact(path: str) -> bool:
    return path in _PARSER_PSEUDO_FACT_FILES


def is_product_fact_path(path: str) -> bool:
    """Return whether a path is eligible to contribute a product source fact."""
    return is_product_source_path(path) and not _is_parser_pseudo_fact(path)


def should_emit_source_fact(value: Any) -> bool:
    """Return whether an extracted endpoint/model is safe for source-of-truth output.

    Scanner regexes intentionally scan source text broadly. For repository-level
    source-of-truth artifacts, suppress facts extracted from test fixtures, vendored
    dependencies, and parser implementation examples so generated API/model indexes
    describe the product surface rather than the scanner's own test corpus.
    """
    path = _source_fact_path(value)
    if not path:
        return True
    return is_product_fact_path(path)


def _filtered_endpoints(snapshot: RepositorySnapshot) -> list[Any]:
    return [endpoint for endpoint in snapshot.endpoints if should_emit_source_fact(endpoint)]


def _filtered_data_models(snapshot: RepositorySnapshot) -> list[Any]:
    return [model for model in snapshot.data_models if should_emit_source_fact(model)]


def write_source_of_truth(root: Path, snapshot: RepositorySnapshot) -> dict[str, Path]:
    _validate_snapshot(snapshot)
    ai_dir = root / "ai" / "source-of-truth"
    ensure_dir(ai_dir / "prompt-fragments")

    # GEN-001 (minimal): when the fact layer declares itself curated-current,
    # scanner conclusions must not silently overwrite curated values. Keep the
    # curated files and surface disagreements as `source-conflict` diagnostics.
    existing_repo_map = read_yamlish(ai_dir / "repo-map.yaml", {})
    curated = _is_curated_repo_map(existing_repo_map)
    source_conflicts = _curated_source_conflicts(existing_repo_map, snapshot) if curated else []

    repo_map = {
        "repository": {
            "name": snapshot.repository.name,
            "root_path": snapshot.repository.root_path,
            "primary_language": snapshot.repository.language,
            "framework": snapshot.repository.framework,
            "package_manager": snapshot.repository.package_manager,
            "entry_points": snapshot.repository.entry_points,
            "key_directories": snapshot.repository.key_directories,
            "last_scanned": datetime.now(UTC).isoformat(),
        },
        "commands": snapshot.commands,
        "stats": snapshot.stats.model_dump(),
    }

    module_index = {
        "modules": [
            {
                "name": module.name,
                "path": module.path,
                "responsibility": module.responsibility,
                "exports": module.exports,
                "depends_on": module.depends_on,
                "depended_by": module.depended_by,
                "interfaces": module.interfaces,
                "data_models": module.data_models,
                "owner": module.owner,
                "doc_path": module.doc_path,
                # Business domain classification metadata (Phase 06)
                "domain": module.domain,
                "service_family": module.service_family,
                "runtime_role": module.runtime_role,
                "domain_confidence": module.domain_confidence,
                "domain_classification_reason": module.domain_classification_reason,
            }
            for module in snapshot.modules
        ]
    }

    api_index = {
        "endpoints": [
            {
                "method": endpoint.method,
                "path": endpoint.path,
                "module": endpoint.module,
                "handler": endpoint.handler,
                "file_path": endpoint.file_path,
                # Enriched metadata (Phase 25)
                "service_family": endpoint.service_family,
                "domain": endpoint.domain,
                "runtime_role": endpoint.runtime_role,
                "auth_type": endpoint.auth_type,
                "auth_required": endpoint.auth_required,
                "request_body": endpoint.request_body,
                "response_type": endpoint.response_type,
                "error_codes": endpoint.error_codes,
                "line_number": endpoint.line_number,
                "line_end": endpoint.line_end,
            }
            for endpoint in _filtered_endpoints(snapshot)
        ]
    }

    data_models = {
        "models": [
            {
                "name": model.name,
                "type": model.type,
                "module": model.module,
                "file_path": model.file_path,
            }
            for model in _filtered_data_models(snapshot)
        ]
    }

    task_catalog = {
        "tasks": [
            {
                "name": "init",
                "steps": ["scan", "index", "graph", "generate", "sync"],
                "verify": ["repo-wiki verify"],
            },
            {
                "name": "update",
                "steps": ["detect-changes", "resolve-impact", "regenerate", "sync"],
                "verify": ["repo-wiki verify"],
            },
        ]
    }

    outputs: dict[str, Any] = {
        "repo-map.yaml": repo_map,
        "module-index.yaml": module_index,
        "api-index.yaml": api_index,
        "data-models.yaml": data_models,
        "task-catalog.yaml": task_catalog,
    }

    paths: dict[str, Path] = {}
    for name, payload in outputs.items():
        path = ai_dir / name
        if curated and name in _CURATED_FACT_FILES and path.exists():
            # Keep the curated fact file byte-for-byte; conflicts are reported
            # through classification-diagnostics.json instead of overwriting.
            paths[name] = path
            continue
        write_yamlish(path, payload)
        paths[name] = path

    overview_path = ai_dir / "prompt-fragments" / "overview.txt"
    architecture_path = ai_dir / "prompt-fragments" / "architecture.txt"
    overview_path.write_text(
        f"{snapshot.repository.name} is a {snapshot.repository.language} repository with {len(snapshot.modules)} modules.",
        encoding="utf-8",
    )
    architecture_path.write_text(
        "Architecture summary is generated from module boundaries, dependencies, APIs, and data models.",
        encoding="utf-8",
    )
    paths["prompt-overview"] = overview_path
    paths["prompt-architecture"] = architecture_path

    # Generate classification diagnostics
    diagnostics_path = write_diagnostics_report(root, snapshot, source_conflicts=source_conflicts)
    paths["classification-diagnostics"] = diagnostics_path

    return paths


# Fact files protected from scanner overwrite while the fact layer is curated.
_CURATED_FACT_FILES = {
    "repo-map.yaml",
    "module-index.yaml",
    "api-index.yaml",
    "data-models.yaml",
    "task-catalog.yaml",
}

# Repository fields compared between scanner conclusions and curated values.
_CURATED_CONFLICT_FIELDS = (
    ("name", "name"),
    ("primary_language", "language"),
    ("framework", "framework"),
    ("package_manager", "package_manager"),
)


def _is_curated_repo_map(repo_map: Any) -> bool:
    if not isinstance(repo_map, dict):
        return False
    repository = repo_map.get("repository", {})
    if not isinstance(repository, dict):
        return False
    status = str(repository.get("source_of_truth_status", ""))
    return status.startswith("curated")


def _curated_source_conflicts(
    repo_map: dict[str, Any], snapshot: RepositorySnapshot
) -> list[dict[str, Any]]:
    """Record scanner-vs-curated disagreements without overwriting curated values."""
    repository = repo_map.get("repository", {})
    conflicts: list[dict[str, Any]] = []
    for curated_field, scanned_attr in _CURATED_CONFLICT_FIELDS:
        curated_value = str(repository.get(curated_field, "") or "")
        scanned_value = str(getattr(snapshot.repository, scanned_attr, "") or "")
        if curated_value and scanned_value and curated_value != scanned_value:
            conflicts.append(
                {
                    "label": "source-conflict",
                    "field": f"repository.{curated_field}",
                    "curated_value": curated_value,
                    "scanned_value": scanned_value,
                    "resolution": "kept-curated",
                }
            )
    return conflicts


def _validate_snapshot(snapshot: RepositorySnapshot) -> None:
    required = ("name", "path", "responsibility", "owner", "doc_path")
    for module in snapshot.modules:
        payload = module.model_dump()
        missing = [field for field in required if not str(payload.get(field, "")).strip()]
        if missing:
            raise ValueError(f"Invalid module '{module.name}': missing required fields {missing}")


REQUIRED_SOURCE_OF_TRUTH_FILES = [
    "repo-map.yaml",
    "module-index.yaml",
    "api-index.yaml",
    "data-models.yaml",
    "task-catalog.yaml",
    "prompt-fragments/overview.txt",
    "prompt-fragments/architecture.txt",
]


# Diagnostic thresholds
_LOW_CONFIDENCE_THRESHOLD = 0.3
_FALLBACK_DIAGNOSTIC_TYPES = ("unknown", "core-platform")


def emit_classification_diagnostics(
    snapshot: RepositorySnapshot,
    source_conflicts: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Emit diagnostics for low-confidence or fallback classifications.

    Returns a dictionary with diagnostic information about modules that have
    low confidence scores or are using fallback classifications. When the fact
    layer is curated, ``source_conflicts`` carries GEN-001 `source-conflict`
    records for scanner conclusions that disagree with curated values.
    """
    diagnostics: dict[str, Any] = {
        "total_modules": len(snapshot.modules),
        "low_confidence_modules": [],
        "fallback_classifications": [],
        "service_family_coverage": {},
        "runtime_role_coverage": {},
        "source_conflicts": list(source_conflicts or []),
        "summary": {
            "high_confidence_count": 0,
            "low_confidence_count": 0,
            "fallback_count": 0,
            "source_conflict_count": len(source_conflicts or []),
        },
    }

    for module in snapshot.modules:
        # Track low confidence modules
        if module.domain_confidence < _LOW_CONFIDENCE_THRESHOLD:
            diagnostics["low_confidence_modules"].append(
                {
                    "module": module.name,
                    "path": module.path,
                    "domain": module.domain,
                    "confidence": module.domain_confidence,
                    "reason": module.domain_classification_reason,
                }
            )
            diagnostics["summary"]["low_confidence_count"] += 1

        # Track fallback classifications
        if module.domain in _FALLBACK_DIAGNOSTIC_TYPES and module.domain_confidence < 0.5:
            diagnostics["fallback_classifications"].append(
                {
                    "module": module.name,
                    "path": module.path,
                    "domain": module.domain,
                    "confidence": module.domain_confidence,
                    "reason": module.domain_classification_reason,
                    "suggestion": _get_fallback_suggestion(module),
                }
            )
            diagnostics["summary"]["fallback_count"] += 1

        # Track coverage
        diagnostics["service_family_coverage"][module.service_family] = (
            diagnostics["service_family_coverage"].get(module.service_family, 0) + 1
        )
        diagnostics["runtime_role_coverage"][module.runtime_role] = (
            diagnostics["runtime_role_coverage"].get(module.runtime_role, 0) + 1
        )

    # Count high confidence
    diagnostics["summary"]["high_confidence_count"] = (
        len(snapshot.modules) - diagnostics["summary"]["low_confidence_count"]
    )

    return diagnostics


def _get_fallback_suggestion(module: Any) -> str:
    """Generate suggestions for modules with fallback classifications."""
    suggestions = []

    if not module.exports:
        suggestions.append("add-exports")
    if not module.interfaces:
        suggestions.append("add-api-endpoints")
    if not module.data_models:
        suggestions.append("add-data-models")

    path_hints = {
        "ai": "consider-ai-services-domain",
        "indexer": "consider-ai-services-domain",
        "embedding": "consider-ai-services-domain",
        "api": "consider-api-gateway-domain",
        "router": "consider-api-gateway-domain",
        "db": "consider-persistence-domain",
        "storage": "consider-persistence-domain",
    }

    path_lower = module.path.lower()
    for hint, suggestion in path_hints.items():
        if hint in path_lower and suggestion not in suggestions:
            suggestions.append(suggestion)

    return "|".join(suggestions) if suggestions else "no-obvious-signals"


def write_diagnostics_report(
    root: Path,
    snapshot: RepositorySnapshot,
    source_conflicts: list[dict[str, Any]] | None = None,
) -> Path:
    """Write a diagnostics report for classification analysis.

    Returns the path to the written diagnostics file.
    """
    diagnostics = emit_classification_diagnostics(snapshot, source_conflicts=source_conflicts)
    ai_dir = root / "ai" / "source-of-truth"
    ensure_dir(ai_dir)

    import json

    diagnostics_path = ai_dir / "classification-diagnostics.json"
    diagnostics_path.write_text(
        json.dumps(diagnostics, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    return diagnostics_path
