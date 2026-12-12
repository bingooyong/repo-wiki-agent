"""Source-docs conflict resolver for repository knowledge compilation.

Policy:
- Prefer source/config/OpenAPI for current implementation facts.
- Use docs for intent, background, terminology, and historical context.
- Mark disagreements as 待确认 or historical instead of inventing current facts.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SOURCE_DOC_MISMATCH = "SOURCE_DOC_MISMATCH"
STALE_DOC_REFERENCE = "STALE_DOC_REFERENCE"
UNSUPPORTED_DOC_CLAIM = "UNSUPPORTED_DOC_CLAIM"
MISSING_SOURCE_CONFIRMATION = "MISSING_SOURCE_CONFIRMATION"


def _now_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _source_values_by_fact_key(source_inventory: dict[str, Any]) -> dict[str, str]:
    """Return only source-derived values that can be compared by a stable key."""
    values: dict[str, str] = {}
    for item in source_inventory.get("api_surfaces", []):
        if not isinstance(item, dict):
            continue
        path = item.get("path") or item.get("endpoint")
        method = item.get("method")
        if isinstance(path, str) and path and isinstance(method, str) and method:
            values[f"api:{path}"] = method.upper()
    for item in source_inventory.get("configuration_facts", []):
        if not isinstance(item, dict):
            continue
        key, value = item.get("fact_key"), item.get("value")
        if isinstance(key, str) and key and isinstance(value, str) and value:
            values[key] = value
    return values


@dataclass(frozen=True)
class ConflictItem:
    doc_path: str
    reason_code: str
    status: str
    classification: str
    message: str
    evidence: list[str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "doc_path": self.doc_path,
            "reason_code": self.reason_code,
            "status": self.status,
            "classification": self.classification,
            "message": self.message,
            "evidence": self.evidence,
        }


def resolve_source_docs_conflicts(
    source_inventory: dict[str, Any],
    docs_inventory: dict[str, Any],
) -> dict[str, Any]:
    """Resolve source/docs conflicts into resolved/deferred/flagged buckets."""
    source_values = _source_values_by_fact_key(source_inventory)
    documents = docs_inventory.get("documents", [])
    if not isinstance(documents, list):
        documents = []

    items: list[ConflictItem] = []
    for doc in documents:
        if not isinstance(doc, dict):
            continue
        path = str(doc.get("path", "unknown"))
        conflict_level = str(doc.get("conflict_level", "aligned")).lower()
        stale_refs = [str(v) for v in doc.get("stale_references", []) if isinstance(v, str)]
        fact_conflicts = [v for v in doc.get("fact_conflicts", []) if isinstance(v, dict)]

        if stale_refs:
            items.append(
                ConflictItem(
                    doc_path=path,
                    reason_code=STALE_DOC_REFERENCE,
                    status="flagged",
                    classification="待确认",
                    message="Doc references source artifacts that no longer exist.",
                    evidence=stale_refs,
                )
            )
        # Only a structured, same-key comparison can establish a factual
        # contradiction.  Legacy string claims are deliberately informational:
        # they do not prove which source fact they compete with.
        for claim in fact_conflicts:
            fact_key = claim.get("fact_key")
            source_value = claim.get("source_value")
            doc_value = claim.get("doc_value")
            if not (
                isinstance(fact_key, str)
                and isinstance(source_value, str)
                and isinstance(doc_value, str)
            ):
                continue
            if not all(value.strip() for value in (fact_key, source_value, doc_value)):
                continue
            authoritative_value = source_values.get(fact_key.strip())
            if authoritative_value != source_value.strip():
                continue
            if authoritative_value != doc_value.strip():
                items.append(
                    ConflictItem(
                        doc_path=path,
                        reason_code=SOURCE_DOC_MISMATCH,
                        status="deferred",
                        classification="待确认",
                        message="Explicit documentation and source values disagree for the same fact key.",
                        evidence=[
                            f"{fact_key} source={authoritative_value}",
                            f"{fact_key} documentation={doc_value}",
                        ],
                    )
                )

    resolved: list[dict[str, Any]] = []
    deferred: list[dict[str, Any]] = []
    flagged: list[dict[str, Any]] = []
    for item in items:
        encoded = item.to_dict()
        if item.status == "resolved":
            resolved.append(encoded)
        elif item.status == "deferred":
            deferred.append(encoded)
        else:
            flagged.append(encoded)

    return {
        "schema_version": "source-docs-conflict-resolver-v1",
        "generated_at": _now_iso(),
        "policy": {
            "implementation_facts_preferred_from": ["source", "config", "openapi"],
            "docs_used_for": ["intent", "background", "terminology", "historical_decisions"],
            "conflict_marking": ["待确认", "historical"],
        },
        "reason_codes": [
            SOURCE_DOC_MISMATCH,
            STALE_DOC_REFERENCE,
            UNSUPPORTED_DOC_CLAIM,
            MISSING_SOURCE_CONFIRMATION,
        ],
        "summary": {
            "resolved_count": len(resolved),
            "deferred_count": len(deferred),
            "flagged_count": len(flagged),
            "total_items": len(items),
        },
        "resolved_items": resolved,
        "deferred_items": deferred,
        "flagged_items": flagged,
    }


def write_conflict_report(
    report: dict[str, Any],
    output_path: Path,
) -> Path:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return output_path
