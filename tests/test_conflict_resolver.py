from __future__ import annotations

import json
from pathlib import Path

from repo_wiki.scanner.conflict_resolver import (
    MISSING_SOURCE_CONFIRMATION,
    SOURCE_DOC_MISMATCH,
    STALE_DOC_REFERENCE,
    UNSUPPORTED_DOC_CLAIM,
    resolve_source_docs_conflicts,
    write_conflict_report,
)
from repo_wiki.scanner.docs_scanner import scan_repository_docs_inventory
from repo_wiki.verifier.qoder_strict_verifier import QoderLikeSeverityThreshold


def _source_inventory_fixture() -> dict:
    return {
        "services": [{"service_id": "orders-service", "name": "orders-service"}],
        "api_surfaces": [{"path": "/orders", "method": "GET", "service": "orders-service"}],
        "data_models": [{"name": "OrderModel"}],
        "frontend_callers": [],
        "deployment_assets": [],
        "tests": [],
    }


def test_conflict_resolver_requires_explicit_same_key_competition(tmp_path):
    docs_inventory = {
        "documents": [
            {
                "path": "docs/api.md",
                "doc_type": "api",
                "conflict_level": "conflicting",
                "stale_references": ["src/legacy/order_api.py"],
                "conflicting_claims": ["payment-service", "OrderV2Model"],
                "fact_conflicts": [
                    {
                        "fact_key": "api:/orders",
                        "source_value": "GET",
                        "doc_value": "POST",
                    }
                ],
            },
            {
                "path": "docs/phase-plan.md",
                "doc_type": "planning",
                "conflict_level": "stale",
                "stale_references": [],
                "conflicting_claims": ["future-service"],
            },
        ]
    }

    report = resolve_source_docs_conflicts(_source_inventory_fixture(), docs_inventory)
    all_items = report["resolved_items"] + report["deferred_items"] + report["flagged_items"]
    codes = {item["reason_code"] for item in all_items}

    assert SOURCE_DOC_MISMATCH in codes
    assert STALE_DOC_REFERENCE in codes
    assert MISSING_SOURCE_CONFIRMATION not in codes
    assert UNSUPPORTED_DOC_CLAIM not in codes

    classifications = {item["classification"] for item in all_items}
    assert "待确认" in classifications
    assert "historical" not in classifications

    out = write_conflict_report(report, tmp_path / "reports" / "source-docs-conflicts.json")
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["summary"]["total_items"] == 2


def test_reason_codes_are_blocking_in_strict_profile():
    threshold = QoderLikeSeverityThreshold()
    for code in (
        SOURCE_DOC_MISMATCH,
        STALE_DOC_REFERENCE,
        UNSUPPORTED_DOC_CLAIM,
        MISSING_SOURCE_CONFIRMATION,
    ):
        assert threshold.is_blocking(code) is True


def test_scanner_emits_same_key_runtime_conflict_with_source_evidence(tmp_path: Path):
    (tmp_path / "pyproject.toml").write_text(
        "[project]\nname = 'fixture'\nrequires-python = '>=3.11'\n", encoding="utf-8"
    )
    (tmp_path / "README.md").write_text(
        "# Fixture\n\nPython >=3.10 is required.\n", encoding="utf-8"
    )
    source = {
        **_source_inventory_fixture(),
        "configuration_facts": [
            {"fact_key": "runtime:python", "value": ">=3.11", "evidence_path": "pyproject.toml"}
        ],
    }

    docs = scan_repository_docs_inventory(tmp_path, source, incremental=False, persist_cache=False)
    conflict = docs["documents"][0]["fact_conflicts"]
    assert conflict == [
        {
            "fact_key": "runtime:python",
            "source_value": ">=3.11",
            "doc_value": ">=3.10",
            "evidence_path": "pyproject.toml",
        }
    ]
    report = resolve_source_docs_conflicts(source, docs)
    assert report["summary"]["deferred_count"] == 1
