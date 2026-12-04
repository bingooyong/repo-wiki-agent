"""Hallucination-risk summary + release publish gate (PRD evidence-citation-gate).

Acceptance criterion: 幻觉风险摘要进入 manifest ``quality_summary``，发布器对高风险候选拒绝发布。

Covers the deterministic risk rule boundaries, summary aggregation from composer
metadata + final written markdown, manifest wiring on a mock run (no network, no
real keys), and publisher refusal/acceptance including legacy manifests without a
summary. Mock/local data only.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import repo_wiki.verifier.qoder_strict_verifier as strict_verifier
import repo_wiki.verifier.review_attestation as review_attestation
from repo_wiki.core.config import RepoWikiConfig
from repo_wiki.evidence.citation_renderer import CiteBlock, render_page_cite_block
from repo_wiki.orchestration.eval_layout import EvalOutputProfile, generate_manifest
from repo_wiki.orchestration.hallucination_risk import (
    RELEASE_HALLUCINATION_RISK_HIGH,
    RISK_LEVELS,
    build_quality_summary,
    citation_hard_codes,
    classify_hallucination_risk,
    release_risk_decision,
    risk_inputs_from_summary,
)
from repo_wiki.orchestration.release_publisher import (
    ReleasePublishError,
    _enforce_hallucination_risk_gate,
    publish_ready_run,
)
from repo_wiki.orchestration.service import RepoWikiService


def _summary(**overrides) -> dict:
    payload = {
        "page_count": 4,
        "low_confidence_page_count": 0,
        "uncertainty_page_count": 0,
        "rejected_page_count": 0,
        "scratch_target_count": 0,
        "out_of_bounds_target_count": 0,
        "missing_target_count": 0,
        "hard_citation_codes": [],
        "hallucination_risk": "low",
    }
    payload.update(overrides)
    return payload


def _write_page(tmp_path: Path, name: str, markdown: str) -> dict:
    page = tmp_path / "content" / name
    page.parent.mkdir(parents=True, exist_ok=True)
    page.write_text(markdown, encoding="utf-8")
    return {
        "path": f"content/{name}",
        "page_id": Path(name).stem,
        "title": Path(name).stem,
        "absolutePath": str(page),
    }


# =============================================================================
# Deterministic risk rule (single source shared by manifest writer and publisher)
# =============================================================================


class TestRiskRule:
    @pytest.mark.parametrize(
        ("kwargs", "expected"),
        [
            ({}, "low"),
            ({"page_count": 5, "low_confidence_page_count": 1}, "medium"),  # exactly 0.2
            ({"page_count": 10, "low_confidence_page_count": 2}, "medium"),  # exactly 0.2
            ({"page_count": 9, "low_confidence_page_count": 2}, "high"),  # 0.2222 > 0.2
            ({"page_count": 4, "low_confidence_page_count": 1}, "high"),  # 0.25
            ({"page_count": 5, "low_confidence_page_count": 2}, "high"),
            ({"page_count": 0, "low_confidence_page_count": 0}, "low"),
            ({"page_count": 3, "uncertainty_page_count": 1}, "medium"),
            ({"page_count": 3, "rejected_page_count": 1}, "medium"),
            ({"page_count": 3, "scratch_target_count": 1}, "high"),
            ({"page_count": 3, "out_of_bounds_target_count": 1}, "high"),
            ({"page_count": 3, "missing_target_count": 1}, "high"),
            ({"page_count": 3, "hard_citation_codes": ["QODER_CITATION_INVALID"]}, "high"),
            ({"page_count": 3, "hard_citation_codes": ["QODER_CITATION_SCRATCH_SOURCE"]}, "high"),
            ({"page_count": 3, "hard_citation_codes": ["qoder_citation_invalid"]}, "high"),
            # Non-citation hard codes are not this rule's signal (strict gates own them).
            ({"page_count": 3, "hard_citation_codes": ["QODER_CONTENT_EMPTY"]}, "low"),
            ({"page_count": 3, "hard_citation_codes": ["QODER_CITATION_NOT_A_CODE"]}, "low"),
            # Legacy manifest without quality_summary => unknown, never silently "low".
            ({"summary_present": False}, "medium"),
            (
                {"summary_present": False, "hard_citation_codes": ["QODER_CITATION_MISSING"]},
                "high",
            ),
        ],
    )
    def test_rule_boundaries(self, kwargs, expected):
        assert classify_hallucination_risk(**kwargs) == expected

    def test_invalid_targets_outrank_a_clean_confidence_share(self):
        assert (
            classify_hallucination_risk(
                page_count=100, low_confidence_page_count=0, missing_target_count=1
            )
            == "high"
        )

    def test_every_verifier_citation_hard_code_is_high(self):
        codes = citation_hard_codes()
        assert codes
        assert all(code.startswith("QODER_CITATION") for code in codes)
        for code in sorted(codes):
            assert classify_hallucination_risk(page_count=1, hard_citation_codes=[code]) == "high"

    def test_rule_is_shared_with_release_decision(self):
        summary = _summary(page_count=5, low_confidence_page_count=2, hallucination_risk="low")
        level, refuse = release_risk_decision({"quality_summary": summary})
        assert level == classify_hallucination_risk(**risk_inputs_from_summary(summary)) == "high"
        assert refuse is True


# =============================================================================
# Summary aggregation (composer metadata + final written markdown)
# =============================================================================


class TestQualitySummaryAggregation:
    def test_clean_run_is_low(self, tmp_path):
        cite = CiteBlock("src/a.py", 1, 2).render_qoder_link()
        entry = _write_page(
            tmp_path,
            "overview.md",
            "# T\n\n**章节来源**\n- " + cite + "\n\n" + render_page_cite_block(["src/a.py"]),
        )
        (tmp_path / "src").mkdir()
        (tmp_path / "src" / "a.py").write_text("x\ny\n", encoding="utf-8")
        summary = build_quality_summary(
            page_registry=[entry],
            page_metadata=[{"page_id": "overview", "generation_mode": "llm"}],
            workspace_root=tmp_path,
        )
        assert summary["hallucination_risk"] == "low"
        assert summary["page_count"] == 1
        assert summary["low_confidence_share"] == 0.0
        assert summary["hard_citation_codes"] == []
        assert summary["scratch_target_count"] == 0

    def test_invalid_targets_measured_from_final_markdown(self, tmp_path):
        (tmp_path / "src").mkdir()
        (tmp_path / "src" / "short.py").write_text("a\nb\nc\n", encoding="utf-8")
        markdown = (
            "# API\n\n## 简介\n\n描述。\n\n"
            "[ok](file://src/short.py#L1-L2)\n"
            "[oob](file://src/short.py#L50-L90)\n"
            "[gone](file://src/missing.py#L1-L2)\n"
            "[scratch](file://.omx/tmp/config_preflight.py#L1-L2)\n"
        )
        entry = _write_page(tmp_path, "api.md", markdown)
        summary = build_quality_summary(page_registry=[entry], workspace_root=tmp_path)
        assert summary["out_of_bounds_target_count"] == 1
        assert summary["missing_target_count"] == 1
        assert summary["scratch_target_count"] == 1
        assert summary["hallucination_risk"] == "high"

    def test_stored_registry_counts_are_reused_without_reparsing(self, tmp_path):
        entry = {
            "path": "content/api.md",
            "page_id": "api",
            "absolutePath": str(tmp_path / "does-not-exist.md"),
            "scratch_target_count": 2,
            "out_of_bounds_target_count": 1,
            "missing_target_count": 3,
        }
        summary = build_quality_summary(page_registry=[entry], workspace_root=tmp_path)
        assert summary["scratch_target_count"] == 2
        assert summary["out_of_bounds_target_count"] == 1
        assert summary["missing_target_count"] == 3
        assert summary["hallucination_risk"] == "high"

    def test_composer_confidence_signals_are_aggregated(self, tmp_path):
        entries = [
            _write_page(tmp_path, f"p{idx}.md", f"# P{idx}\n\n正文。\n") for idx in range(5)
        ]
        metadata = [
            {
                "page_id": "p0",
                "low_confidence": True,
                "uncertainty_reasons": ["NO_EVIDENCE_BINDING"],
            },
            {"page_id": "p1", "low_confidence": False, "uncertainty_reasons": []},
            {"page_id": "p2"},
            {"page_id": "p3"},
            {"page_id": "p4"},
        ]
        summary = build_quality_summary(
            page_registry=entries, page_metadata=metadata, workspace_root=tmp_path
        )
        assert summary["page_count"] == 5
        assert summary["low_confidence_page_count"] == 1
        assert summary["low_confidence_share"] == 0.2
        assert summary["uncertainty_page_count"] == 1
        # Exactly 0.2 is the documented medium boundary, not high.
        assert summary["hallucination_risk"] == "medium"

    def test_metadata_only_population_when_registry_empty(self):
        summary = build_quality_summary(
            page_metadata=[
                {"page_id": "p1", "low_confidence": True},
                {"page_id": "p2", "low_confidence": True},
                {"page_id": "p3"},
            ]
        )
        assert summary["page_count"] == 3
        assert summary["low_confidence_share"] == 0.6667
        assert summary["hallucination_risk"] == "high"

    def test_rejected_pages_counted_once_across_sources(self):
        summary = build_quality_summary(
            page_registry=[{"path": "content/p1.md", "page_id": "p1", "rejection_reason": "x"}],
            page_metadata=[{"page_id": "p1", "rejection_reason": "x"}],
            failed_pages=[{"page_id": "p1", "reason": "x"}, {"page_id": "p2", "reason": "y"}],
        )
        assert summary["rejected_page_count"] == 2
        assert summary["hallucination_risk"] == "medium"

    def test_verification_hard_codes_raise_risk(self):
        summary = build_quality_summary(
            page_metadata=[{"page_id": "p1"}],
            hard_citation_codes=["QODER_CITATION_GRANULARITY_LOW", "QODER_CONTENT_EMPTY"],
        )
        assert summary["hard_citation_codes"] == ["QODER_CITATION_GRANULARITY_LOW"]
        assert summary["hallucination_risk"] == "high"

    def test_empty_run_summary_is_deterministic(self):
        summary = build_quality_summary()
        assert summary["page_count"] == 0
        assert summary["hallucination_risk"] == "low"
        assert summary["hallucination_risk"] in RISK_LEVELS


# =============================================================================
# Manifest wiring
# =============================================================================


class TestManifestWiring:
    def test_attach_carries_confidence_and_invalid_target_counts(self, tmp_path):
        (tmp_path / "src").mkdir()
        (tmp_path / "src" / "short.py").write_text("a\nb\nc\n", encoding="utf-8")
        entry = _write_page(
            tmp_path,
            "api.md",
            "# API\n\n[oob](file://src/short.py#L50-L90)\n[scratch](file://.omx/tmp/x.py#L1-L2)\n",
        )
        attached = RepoWikiService._attach_page_generation_modes(
            [entry],
            composition={
                "page_metadata": [
                    {
                        "page_id": "api",
                        "source_path": "docs/pages/api.md",
                        "generation_mode": "llm",
                        "low_confidence": True,
                        "uncertainty_reasons": ["NO_EVIDENCE_BINDING"],
                    }
                ]
            },
            content_stats={
                "path_mappings": [
                    {"source_path": "docs/pages/api.md", "relative_path": "content/api.md"}
                ]
            },
            workspace_root=tmp_path,
        )
        assert attached[0]["page_id"] == "api"
        assert attached[0]["low_confidence"] is True
        assert attached[0]["uncertainty_reasons"] == ["NO_EVIDENCE_BINDING"]
        assert attached[0]["out_of_bounds_target_count"] == 1
        assert attached[0]["scratch_target_count"] == 1
        assert attached[0]["missing_target_count"] == 0

        summary = build_quality_summary(page_registry=attached, workspace_root=tmp_path)
        assert summary["hallucination_risk"] == "high"

    def test_generate_manifest_round_trips_quality_summary(self, tmp_path):
        profile = EvalOutputProfile(
            name="qoder-like",
            root=str(tmp_path / "eval"),
            create_subdirs=True,
            content_subdir="repowiki/zh/content",
        )
        summary = build_quality_summary(page_metadata=[{"page_id": "p1", "low_confidence": True}])
        manifest = generate_manifest(
            run_id="run-summary",
            profile=profile,
            target_repo=str(tmp_path),
            output_dir=tmp_path / "eval" / "run-summary",
            content_root=str(tmp_path / "eval" / "run-summary" / "repowiki" / "zh" / "content"),
            quality_summary=summary,
        )
        assert manifest.quality_summary == summary
        assert json.loads(manifest.model_dump_json())["quality_summary"] == summary

        legacy = generate_manifest(
            run_id="run-legacy",
            profile=profile,
            target_repo=str(tmp_path),
            output_dir=tmp_path / "eval" / "run-legacy",
        )
        assert legacy.quality_summary == {}

    def test_mock_run_manifest_has_quality_summary(self, tmp_path):
        repo_root = tmp_path / "target"
        (repo_root / "pkg").mkdir(parents=True)
        (repo_root / "pkg" / "service.py").write_text(
            "class UserService:\n    def list_users(self):\n        return []\n", encoding="utf-8"
        )
        (repo_root / "README.md").write_text("# Summary Fixture\n", encoding="utf-8")
        config = RepoWikiConfig.model_validate(
            {
                "project": {
                    "name": "summary-fixture",
                    "root": str(repo_root),
                    "include": ["**/*"],
                    "exclude": [".repo-agent-eval/**", ".qoder/**", ".repo-wiki/**"],
                },
                # Mock only: no network probe, no real credential anywhere.
                "llm": {"force_mock_llm": True},
            }
        )
        profile = EvalOutputProfile(
            name="qoder-like",
            root=str(repo_root / ".repo-agent-eval"),
            create_subdirs=True,
            content_subdir="content",
        )
        RepoWikiService(config).generate(eval_profile=profile, run_id="mock-run")

        manifest = json.loads(
            (repo_root / ".repo-agent-eval" / "mock-run" / "manifest.json").read_text(
                encoding="utf-8"
            )
        )
        summary = manifest["quality_summary"]
        assert summary["page_count"] == len(manifest["page_registry"]) > 0
        assert summary["hallucination_risk"] in RISK_LEVELS
        for key in (
            "low_confidence_page_count",
            "low_confidence_share",
            "uncertainty_page_count",
            "rejected_page_count",
            "scratch_target_count",
            "out_of_bounds_target_count",
            "missing_target_count",
            "hard_citation_codes",
        ):
            assert key in summary
        # Stored level must equal the single rule re-applied to the stored counts.
        assert summary["hallucination_risk"] == classify_hallucination_risk(
            **risk_inputs_from_summary(summary),
            hard_citation_codes=summary["hard_citation_codes"],
        )
        for page in manifest["page_registry"]:
            assert isinstance(page["scratch_target_count"], int)
            assert isinstance(page["missing_target_count"], int)
            assert isinstance(page["out_of_bounds_target_count"], int)
            assert isinstance(page["low_confidence"], bool)
        assert manifest["metadata"]["is_mock_run"] is True


# =============================================================================
# Release publish gate
# =============================================================================


@pytest.fixture
def publish_fixtures():
    """Reuse the full READY-candidate builders from the G005 publish-gate tests."""
    import test_release_publish_quality_gates as fixtures

    return fixtures


@pytest.fixture
def strict_pass(monkeypatch: pytest.MonkeyPatch, publish_fixtures) -> None:
    def pass_verify(_root: Path, *, ci: bool = True, strict: bool = True) -> dict:
        return publish_fixtures._strict_pass_report()

    monkeypatch.setattr(strict_verifier, "verify_qoder_like", pass_verify)
    monkeypatch.setattr(review_attestation, "_verify_openssh_signature", lambda **_kwargs: None)


def _candidate_with_summary(eval_root: Path, run_id: str, summary: dict | None, fixtures) -> Path:
    run_dir = fixtures._create_candidate(eval_root, f"runs/{run_id}", run_id=run_id)
    manifest_path = run_dir / "manifest.json"
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    if summary is None:
        payload.pop("quality_summary", None)
    else:
        payload["quality_summary"] = summary
    manifest_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    fixtures._refresh_g005_bundle_after_artifact_edit(run_dir)
    return run_dir


class TestPublishGateDecision:
    def test_high_summary_refuses_with_classified_code(self):
        with pytest.raises(ReleasePublishError) as excinfo:
            _enforce_hallucination_risk_gate(
                {"quality_summary": _summary(hallucination_risk="high")}
            )
        assert excinfo.value.reason_code == RELEASE_HALLUCINATION_RISK_HIGH
        assert RELEASE_HALLUCINATION_RISK_HIGH in str(excinfo.value)

    def test_forged_low_label_cannot_mask_invalid_targets(self):
        forged = _summary(hallucination_risk="low", scratch_target_count=1)
        level, refuse = release_risk_decision({"quality_summary": forged})
        assert (level, refuse) == ("high", True)
        with pytest.raises(ReleasePublishError, match=RELEASE_HALLUCINATION_RISK_HIGH):
            _enforce_hallucination_risk_gate({"quality_summary": forged})

    def test_verification_codes_raise_a_recorded_low_summary(self):
        payload = {"quality_summary": _summary(hallucination_risk="low")}
        level, refuse = release_risk_decision(payload, ["QODER_CITATION_INVALID"])
        assert (level, refuse) == ("high", True)

    def test_absent_summary_is_unknown_medium_not_clean_low(self):
        assert release_risk_decision({}) == ("medium", False)
        assert release_risk_decision({"quality_summary": {}}) == ("medium", False)
        assert _enforce_hallucination_risk_gate({}) == "medium"

    def test_absent_summary_with_citation_hard_codes_is_high(self):
        assert release_risk_decision({}, ["QODER_CITATION_SCRATCH_SOURCE"]) == ("high", True)
        with pytest.raises(ReleasePublishError) as excinfo:
            _enforce_hallucination_risk_gate({}, ["QODER_CITATION_SCRATCH_SOURCE"])
        assert excinfo.value.reason_code == RELEASE_HALLUCINATION_RISK_HIGH

    def test_medium_and_low_remain_publishable(self):
        medium = _summary(
            hallucination_risk="medium", page_count=5, low_confidence_page_count=1
        )
        assert release_risk_decision({"quality_summary": medium}) == ("medium", False)
        assert release_risk_decision({"quality_summary": _summary()}) == ("low", False)

    def test_stale_non_high_label_is_rederived_from_counts(self):
        # A "medium" label with clean counts re-derives to low; neither refuses.
        stale = _summary(hallucination_risk="medium")
        assert release_risk_decision({"quality_summary": stale}) == ("low", False)


class TestPublishGateEndToEnd:
    def test_high_risk_candidate_refused_and_no_release_written(
        self, tmp_path, strict_pass, publish_fixtures
    ):
        eval_root = tmp_path / ".repo-agent-eval"
        _candidate_with_summary(
            eval_root,
            "run-high",
            _summary(hallucination_risk="high", missing_target_count=2),
            publish_fixtures,
        )
        with pytest.raises(ReleasePublishError) as excinfo:
            publish_ready_run(eval_root, "run-high")
        assert excinfo.value.reason_code == RELEASE_HALLUCINATION_RISK_HIGH
        assert not (eval_root / "repowiki" / "zh").exists()

    def test_high_risk_refused_even_in_inspect_only_dry_run(
        self, tmp_path, strict_pass, publish_fixtures
    ):
        eval_root = tmp_path / ".repo-agent-eval"
        _candidate_with_summary(
            eval_root, "run-dry", _summary(hallucination_risk="high"), publish_fixtures
        )
        with pytest.raises(ReleasePublishError, match=RELEASE_HALLUCINATION_RISK_HIGH):
            publish_ready_run(eval_root, "run-dry", dry_run=True)

    def test_high_risk_refusal_preserves_previous_release(
        self, tmp_path, strict_pass, publish_fixtures
    ):
        eval_root = tmp_path / ".repo-agent-eval"
        _candidate_with_summary(eval_root, "run-good", _summary(), publish_fixtures)
        assert publish_ready_run(eval_root, "run-good")["status"] == "PUBLISHED"
        before = (eval_root / "repowiki" / "zh" / "manifest.json").read_bytes()

        _candidate_with_summary(
            eval_root,
            "run-bad",
            _summary(hallucination_risk="high", scratch_target_count=1),
            publish_fixtures,
        )
        with pytest.raises(ReleasePublishError, match=RELEASE_HALLUCINATION_RISK_HIGH):
            publish_ready_run(eval_root, "run-bad")
        assert (eval_root / "repowiki" / "zh" / "manifest.json").read_bytes() == before

    @pytest.mark.parametrize("level", ["low", "medium"])
    def test_low_and_medium_ready_candidates_still_publish(
        self, tmp_path, strict_pass, publish_fixtures, level
    ):
        eval_root = tmp_path / ".repo-agent-eval"
        summary = _summary(
            hallucination_risk=level,
            page_count=5,
            low_confidence_page_count=1 if level == "medium" else 0,
        )
        _candidate_with_summary(eval_root, f"run-{level}", summary, publish_fixtures)
        result = publish_ready_run(eval_root, f"run-{level}")
        assert result["status"] == "PUBLISHED"
        published = json.loads(
            (eval_root / "repowiki" / "zh" / "manifest.json").read_text(encoding="utf-8")
        )
        assert published["quality_summary"]["hallucination_risk"] == level

    def test_legacy_candidate_without_summary_still_publishes(
        self, tmp_path, strict_pass, publish_fixtures
    ):
        eval_root = tmp_path / ".repo-agent-eval"
        _candidate_with_summary(eval_root, "run-legacy", None, publish_fixtures)
        assert publish_ready_run(eval_root, "run-legacy")["status"] == "PUBLISHED"

    def test_existing_readiness_gate_not_weakened_by_low_summary(
        self, tmp_path, strict_pass, publish_fixtures
    ):
        eval_root = tmp_path / ".repo-agent-eval"
        run_dir = _candidate_with_summary(eval_root, "run-not-ready", _summary(), publish_fixtures)
        manifest_path = run_dir / "manifest.json"
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
        payload["readiness_state"] = "NOT_READY"
        manifest_path.write_text(json.dumps(payload), encoding="utf-8")
        publish_fixtures._refresh_g005_bundle_after_artifact_edit(run_dir)
        with pytest.raises(ReleasePublishError, match="not READY"):
            publish_ready_run(eval_root, "run-not-ready")

    def test_existing_strict_gate_not_weakened_by_low_summary(
        self, tmp_path, strict_pass, publish_fixtures, monkeypatch
    ):
        eval_root = tmp_path / ".repo-agent-eval"
        _candidate_with_summary(eval_root, "run-strict-fail", _summary(), publish_fixtures)

        def fail_verify(_root: Path, *, ci: bool = True, strict: bool = True) -> dict:
            return {
                "grade": "FAIL",
                "exit_code": 1,
                "summary": {"hard_gate_failures": 1},
                "gate_summary": {"hard_gate_blocking": True},
                "hard_gate_codes": ["QODER_CITATION_INVALID"],
            }

        monkeypatch.setattr(strict_verifier, "verify_qoder_like", fail_verify)
        with pytest.raises(ReleasePublishError):
            publish_ready_run(eval_root, "run-strict-fail")
        assert not (eval_root / "repowiki" / "zh").exists()
