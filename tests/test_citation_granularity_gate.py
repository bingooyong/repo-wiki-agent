"""Citation granularity gate tests (task: evidence-citation-gate, design D1-D7).

Covers render forms, section/diagram source emission, conservative 待确认 behavior,
scratch/out-of-bounds/missing target HARD failures, configurable thresholds,
manifest citation metadata, parity granularity metrics, and a negative candidate
run that must be NOT_READY with explicit reason codes. Mock/local data only.
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

from repo_wiki.core.config import CitationGranularityConfig, RepoWikiConfig
from repo_wiki.evidence.citation_metrics import (
    citation_stats,
    granularity_coverages,
)
from repo_wiki.evidence.citation_renderer import (
    CiteBlock,
    DiagramSource,
    SectionSource,
    normalize_citation_ref,
    render_page_cite_block,
)
from repo_wiki.evidence.ranking import (
    EvidenceCandidate,
    PageEvidenceBinding,
    filter_ranked_candidates_by_ownership,
)
from repo_wiki.generator.composer import ComposerContext
from repo_wiki.orchestration.readiness_schema import evaluate_replacement_readiness_v2
from repo_wiki.orchestration.runtime_store import EvidenceSpanRecord
from repo_wiki.orchestration.service import RepoWikiService
from repo_wiki.planner.schema import SourceRequirement, WikiPagePlan, WikiTaxonomyCategory
from repo_wiki.scanner.docs_scanner import is_product_citation_source
from repo_wiki.verifier.citation_fact_coverage import build_claim_coverage
from repo_wiki.verifier.qoder_parity_metrics import PARITY_METRICS, create_parity_report
from repo_wiki.verifier.qoder_strict_verifier import (
    QoderLikeVerifierService,
    verify_qoder_like,
)


def _span(
    file_path: str = "src/billing/service.py",
    symbol: str = "process_payment",
    start: int = 1,
    end: int = 3,
) -> EvidenceSpanRecord:
    return EvidenceSpanRecord(
        digest="d1",
        file_path=file_path,
        line_start=start,
        line_end=end,
        language="python",
        symbol=symbol,
        span_text="def process_payment():\n    return True\n",
        confidence=1.0,
    )


def _binding(candidates: list[EvidenceCandidate], insufficient: bool = False) -> PageEvidenceBinding:
    return PageEvidenceBinding(
        page_id="billing-service",
        doc_type="module",
        candidates=candidates,
        insufficient_evidence=insufficient,
        bound_count=len(candidates),
    )


def _candidate(span: EvidenceSpanRecord | None = None) -> EvidenceCandidate:
    return EvidenceCandidate(
        evidence_id=1,
        span=span or _span(),
        score=5.0,
        match_signals=["module_match"],
        citation_order=0,
    )


def _service(tmp_path: Path) -> RepoWikiService:
    cfg = RepoWikiConfig()
    cfg.project.root = str(tmp_path)
    return RepoWikiService(cfg)


def _page(category=WikiTaxonomyCategory.CORE_SERVICES, **kwargs) -> WikiPagePlan:
    defaults = {
        "page_id": "billing-service",
        "title": "Billing Service",
        "category": category,
        "output_path": "docs/pages/services/billing-service.md",
    }
    defaults.update(kwargs)
    return WikiPagePlan(**defaults)


def _candidate_run(tmp_path: Path, pages: dict[str, str], src_files: dict[str, str]):
    """Build a release-candidate run root + target source repo (mock data only)."""
    src = tmp_path / "src-repo"
    src.mkdir()
    for rel, text in src_files.items():
        path = src / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    run = tmp_path / "run"
    content = run / "content"
    content.mkdir(parents=True)
    for name, text in pages.items():
        (content / name).write_text(text, encoding="utf-8")
    (run / "manifest.json").write_text(
        json.dumps({"target_repo": str(src), "page_registry": []}), encoding="utf-8"
    )
    return run, src


# =============================================================================
# D2 render forms
# =============================================================================


class TestQoderRenderForms:
    def test_cite_block_render_qoder_link(self):
        cite = CiteBlock("src/billing/service.py", 10, 20, symbol="process_payment")
        rendered = cite.render_qoder_link()
        assert rendered == (
            "[src/billing/service.py:10-20 (process_payment)]"
            "(file://src/billing/service.py#L10-L20)"
        )

    def test_section_source_render_qoder(self):
        cite = CiteBlock("src/billing/service.py", 1, 3, symbol="process_payment")
        section = SectionSource("intro", "page", "section", [cite])
        rendered = section.render_qoder()
        assert rendered.startswith("**章节来源**")
        assert "- [src/billing/service.py:1-3 (process_payment)]" in rendered
        assert "file://src/billing/service.py#L1-L3" in rendered

    def test_section_source_render_qoder_pending_without_citations(self):
        rendered = SectionSource("intro", "page", "section", []).render_qoder()
        assert "**章节来源**" in rendered
        assert "待确认（本节无直接证据）" in rendered

    def test_diagram_source_render_qoder(self):
        cite = CiteBlock("src/billing/service.py", 1, 3)
        diagram = DiagramSource("d1", "mermaid", evidence_spans=[cite])
        rendered = diagram.render_qoder()
        assert rendered.startswith("**图表来源**")
        assert "file://src/billing/service.py#L1-L3" in rendered

    def test_diagram_source_render_qoder_pending(self):
        rendered = DiagramSource("d1", "mermaid").render_qoder()
        assert "**图表来源**" in rendered
        assert "待确认（本图无直接证据）" in rendered

    def test_page_cite_block_is_file_level_link_list(self):
        rendered = render_page_cite_block(["src/a.py", "src/b.py", "src/a.py"])
        assert rendered.startswith("<cite>")
        assert "**本文引用的文件**" in rendered
        assert "- [src/a.py](file://src/a.py)" in rendered
        assert "- [src/b.py](file://src/b.py)" in rendered
        assert rendered.endswith("</cite>")
        assert rendered.count("src/a.py]") == 1

    def test_normalize_citation_ref_parses_file_uri_with_range(self):
        assert (
            normalize_citation_ref("file://src/a.py#L10-L20") == "src/a.py:10-20"
        )
        assert normalize_citation_ref("file://src/a.py#L7") == "src/a.py:7-7"
        assert normalize_citation_ref("file://src/a.py") == "src/a.py"


# =============================================================================
# D1 metrics single source of truth
# =============================================================================


class TestCitationStats:
    def test_partial_sections_and_fenced_examples_are_not_coverage(self):
        markdown = """# Wiki
## Implemented
**章节来源**
- [source](file://src/main.py#L1-L2)
## Unresolved
**章节来源**
- 待确认
## Missing
```markdown
## Example heading
**章节来源**
- [example](file://made-up.py#L1-L8)
```
## 目录
"""
        stats = citation_stats(markdown)
        assert stats["eligible_section_count"] == 3
        assert stats["sourced_section_count"] == 1
        assert stats["section_source_pending_count"] == 1
        assert stats["cited_files"] == ["src/main.py"]

    def test_plain_cites_have_presence_but_zero_granularity(self):
        md = "# T\n\n<cite>src/a.py:1-3</cite>\n"
        stats = citation_stats(md)
        assert stats["cited_files"] == ["src/a.py"]
        assert stats["link_form_count"] == 0
        assert stats["line_anchor_count"] == 0
        assert stats["section_source_count"] == 0

    def test_source_label_variants_normalized(self):
        cite = CiteBlock("src/a.py", 1, 3).render_qoder_link()
        for label in ("章节来源", "本节来源", "分节来源", "Section sources"):
            md = f"# T\n\n**{label}**\n- {cite}\n"
            assert citation_stats(md)["section_source_count"] == 1, label
        for label in ("图表来源", "图示来源", "Diagram sources"):
            md = f"# T\n\n**{label}**\n- {cite}\n"
            assert citation_stats(md)["diagram_source_count"] == 1, label

    def test_pending_blocks_do_not_count_as_covered(self):
        md = "# T\n\n**章节来源**\n- 待确认（本节无直接证据）\n"
        stats = citation_stats(md)
        assert stats["section_source_count"] == 0
        assert stats["section_source_pending_count"] == 1

    def test_scratch_missing_and_out_of_bounds_targets(self, tmp_path):
        (tmp_path / "src").mkdir()
        (tmp_path / "src" / "short.py").write_text("a\nb\nc\n", encoding="utf-8")
        md = (
            "# T\n\n"
            "<cite>.omx/tmp/scratch.py:1-2</cite>\n"
            "[x](file://src/missing.py#L1-L2)\n"
            "[y](file://src/short.py#L50-L90)\n"
        )
        stats = citation_stats(md, tmp_path)
        assert stats["scratch_targets"] == [".omx/tmp/scratch.py:1-2"]
        assert stats["missing_targets"] == ["file://src/missing.py#L1-L2"]
        assert stats["out_of_bounds_targets"] == ["file://src/short.py#L50-L90"]

    def test_ignores_rich_text_and_incomplete_cite_markup(self, tmp_path):
        (tmp_path / "src").mkdir()
        (tmp_path / "src" / "present.py").write_text("ok\n", encoding="utf-8")
        markdown = """# T

<cite>src/missing.py:1</cite>
<cite>待确认（本节无直接证据）</cite>
<cite>src/present.py:1</
This prose includes `GET /path: response_type=json` and a `repo` placeholder.
<cite>src/present.py:1</cite>

```mermaid
<cite>examples/not-a-source.py:1</cite>
```
"""
        stats = citation_stats(markdown, tmp_path)
        assert stats["missing_targets"] == ["src/missing.py:1"]
        assert stats["out_of_bounds_targets"] == []

    def test_url_encoded_file_uri_resolves_and_caches_line_count(self, tmp_path):
        source_dir = tmp_path / "src"
        source_dir.mkdir()
        source = source_dir / "with space.py"
        source.write_text("one\ntwo\n", encoding="utf-8")
        markdown = (
            "[first](file://src/with%20space.py#L1)\n"
            "[second](file://src/with%20space.py#L2)\n"
        )
        original_open = Path.open
        opened_paths: list[Path] = []

        def counting_open(path: Path, *args, **kwargs):
            opened_paths.append(path)
            return original_open(path, *args, **kwargs)

        with patch.object(Path, "open", counting_open):
            stats = citation_stats(markdown, tmp_path)
        assert stats["missing_targets"] == []
        assert stats["out_of_bounds_targets"] == []
        assert opened_paths == [source]

    def test_granularity_coverages_page_level(self):
        good = citation_stats(
            "**章节来源**\n- [a](file://src/a.py#L1-L2)\n"
        )
        bad = citation_stats("<cite>src/a.py:1-2</cite>")
        coverages = granularity_coverages([good, bad])
        assert coverages["link_form_coverage"] == 0.5
        assert coverages["line_anchor_coverage"] == 0.5
        assert coverages["section_source_coverage"] == 0.5
        assert coverages["diagram_source_coverage"] == 1.0  # no mermaid on either page


# =============================================================================
# D4 scratch exclusion
# =============================================================================


class TestScratchExclusion:
    def test_is_product_citation_source_rejects_process_dirs(self):
        for rel in (
            ".omx/tmp/openai-plugins/config_preflight.py",
            ".trellis/tasks/x.md",
            ".agents/notes.md",
            ".trae/x.py",
            ".devkit/x.py",
            "tmp/scratch.py",
            ".tmp/scratch.py",
        ):
            assert is_product_citation_source(rel) is False, rel
        assert is_product_citation_source("src/billing/service.py") is True

    def test_extract_evidence_spans_denies_scratch_dirs(self, tmp_path):
        scratch = tmp_path / ".omx" / "tmp"
        scratch.mkdir(parents=True)
        (scratch / "leak.py").write_text("def leaked():\n    pass\n", encoding="utf-8")
        (tmp_path / "src").mkdir()
        (tmp_path / "src" / "real.py").write_text("def real():\n    pass\n", encoding="utf-8")
        spans = _service(tmp_path)._extract_evidence_spans()
        assert all(not span.file_path.startswith(".omx") for span in spans)


# =============================================================================
# D3 production wiring + conservative 待确认
# =============================================================================


class TestPageContractWiring:
    def test_page_level_cite_uses_file_links(self, tmp_path):
        rendered = _service(tmp_path)._enforce_qoder_page_contract(
            page=_page(),
            markdown="# Billing Service\n\n## 简介\n\n计费服务说明。",
            binding=_binding([_candidate()]),
            add_mermaid=False,
        )
        assert "**本文引用的文件**" in rendered
        assert "- [src/billing/service.py](file://src/billing/service.py)" in rendered

    def test_section_sources_match_own_section_only(self, tmp_path):
        markdown = (
            "# Billing Service\n\n"
            "## 支付处理\n\n本节说明 process_payment 的扣款流程与重试边界。\n\n"
            "## 无关章节\n\n本节讨论与证据完全无关的主题，没有任何符号或文件名命中。\n"
        )
        rendered = _service(tmp_path)._enforce_qoder_page_contract(
            page=_page(),
            markdown=markdown,
            binding=_binding([_candidate()]),
            add_mermaid=False,
        )
        # The contract scaffolds extra H2 sections (目录/正文); assert per-section.
        assert rendered.count("**章节来源**") >= 2
        payment_part = rendered.split("## 支付处理")[1].split("## 无关章节")[0]
        unrelated_part = rendered.split("## 无关章节")[1].split("\n## ")[0]
        assert "file://src/billing/service.py#L1-L3" in payment_part
        # Conservative: the unmatched section must not borrow the other section's evidence.
        assert "待确认（本节无直接证据）" in unrelated_part
        assert "file://" not in unrelated_part

    def test_section_cite_selects_only_the_named_source_range(self, tmp_path):
        candidates = [
            _candidate(_span("src/billing/service.py", "lookup", 1, 3)),
            _candidate(_span("src/billing/service.py", "settle", 10, 15)),
        ]
        render = _service(tmp_path)._append_section_sources
        selected = render("## 结算\n结算完成。<cite>src/billing/service.py:12-14</cite>", candidates)
        assert "file://src/billing/service.py#L12-L14" in selected
        assert "file://src/billing/service.py#L1-L3" not in selected
        outside = render("## 结算\n结算完成。<cite>src/billing/service.py:14-18</cite>", candidates)
        assert "待确认" in outside
        assert "file://" not in outside
        unrelated = render("## 集成\n文中只提到 microservices。", candidates)
        assert "待确认" in unrelated

    def test_mermaid_blocks_get_diagram_sources(self, tmp_path):
        markdown = (
            "# Billing Service\n\n## 架构\n\n"
            "```mermaid\nflowchart TD\n  A[process_payment] --> B[ledger]\n```\n\n"
            "```mermaid\nflowchart TD\n  X[占位] --> Y[占位]\n```\n"
        )
        rendered = _service(tmp_path)._enforce_qoder_page_contract(
            page=_page(),
            markdown=markdown,
            binding=_binding([_candidate()]),
            add_mermaid=False,
        )
        assert rendered.count("**图表来源**") == 2
        assert "file://src/billing/service.py#L1-L3" in rendered
        assert "待确认（本图无直接证据）" in rendered

    def test_planner_mermaid_blocks_cite_planner_spans(self, tmp_path):
        service = _service(tmp_path)
        context = ComposerContext(
            repository_name="repo",
            primary_language="python",
            framework="fastapi",
            repository_root=str(tmp_path),
            endpoints=[{"method": "GET", "path": "/billing/items", "handler": "list_items"}],
        )
        blocks = service._build_mermaid_blocks_from_planner(
            page=_page(WikiTaxonomyCategory.API_REFERENCE),
            binding=_binding([_candidate()]),
            composition_context=context,
        )
        assert blocks
        assert any("**图表来源**" in block for block in blocks)
        assert any("file://src/billing/service.py#L1-L3" in block for block in blocks)

    def test_insufficient_evidence_adds_pending_section_and_marker(self, tmp_path):
        rendered = _service(tmp_path)._enforce_qoder_page_contract(
            page=_page(),
            markdown="# Billing Service\n\n## 简介\n\n说明。",
            binding=_binding([], insufficient=True),
            add_mermaid=False,
        )
        assert "## 证据状态" in rendered
        assert "待确认" in rendered
        assert "<!-- repo-wiki:low-confidence -->" in rendered


# =============================================================================
# D7 ownership for non-service pages
# =============================================================================


class TestNonServiceOwnership:
    def test_roots_filter_cross_domain_candidates(self):
        page = _page(
            WikiTaxonomyCategory.API_REFERENCE,
            page_id="api-overview",
            source_requirements=SourceRequirement(modules=["src/billing"]),
        )
        inside = _candidate(_span("src/billing/api.py", "BillingApi"))
        outside = _candidate(_span("src/auth/login.py", "AuthLogin"))
        filtered = filter_ranked_candidates_by_ownership(page, [inside, outside])
        assert [c.span.file_path for c in filtered] == ["src/billing/api.py"]

    def test_empty_roots_do_not_invent_ownership(self):
        page = _page(WikiTaxonomyCategory.API_REFERENCE, page_id="api-overview")
        candidate = _candidate(_span("src/any/path.py", "AnySymbol"))
        assert filter_ranked_candidates_by_ownership(page, [candidate]) == [candidate]


# =============================================================================
# D5 verifier HARD gates
# =============================================================================


class TestGranularityGate:
    def _good_page(self) -> str:
        cite = CiteBlock("src/a.py", 1, 3, symbol="handle").render_qoder_link()
        return (
            "# Overview\n\n## 简介\n\n"
            "This page describes the billing service implementation in detail. "
            "It explains responsibilities and boundaries.\n\n"
            f"**章节来源**\n- {cite}\n\n"
            "```mermaid\nflowchart TD\n  A-->B\n```\n\n"
            f"**图表来源**\n- {cite}\n\n"
            "## 源码引用\n\n" + render_page_cite_block(["src/a.py"]) + "\n"
        )

    def test_granularity_passes_with_qoder_forms(self, tmp_path):
        run, _ = _candidate_run(
            tmp_path,
            {"overview.md": self._good_page()},
            {"src/a.py": "def handle():\n    return 1\n# end\n"},
        )
        verifier = QoderLikeVerifierService(run, strict=True)
        check = verifier._check_qoder_citation_granularity()
        assert check.status == "PASS", check.message

    def test_strict_scope_checks_secondary_citations_and_range_end(self, tmp_path):
        markdown = (
            "## Sources\n\n"
            "The supported implementation uses `handle`. <cite>src/a.py:1</cite>\n\n"
            "**章节来源**\n"
            "- [wider span](file://src/a.py#L1-L2)\n"
            "- [different service](file://src/b.py#L1-L1)\n"
        )
        run, _ = _candidate_run(
            tmp_path,
            {"sources.md": markdown},
            {"src/a.py": "def handle():\n    pass\n", "src/b.py": "elsewhere\n"},
        )
        manifest_path = run / "manifest.json"
        manifest = json.loads(manifest_path.read_text())
        manifest["metadata"] = {"citation_provenance_version": 1}
        manifest["page_registry"] = [
            {
                "path": "sources.md",
                "evidence_roots": ["src/a.py"],
                "evidence_spans": [{"path": "src/a.py", "line_start": 1, "line_end": 1}],
            }
        ]
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        verifier = QoderLikeVerifierService(run, strict=True)
        check = verifier._check_qoder_citation_evidence_scope()
        assert check.reason_code == "QODER_CITATION_EVIDENCE_SCOPE"
        assert check.details["invalid_count"] == 2
        assert verifier._check_qoder_claim_citation_coverage().status == "PASS"

    def test_duplicate_sources_cannot_cover_another_diagram_or_section(self, tmp_path):
        anchor = "[valid](file://src/a.py#L1-L1)"
        diagram = "```mermaid\ngraph LR\nA-->B\n```\n\n"
        markdown = (
            f"## Supported\n\n{diagram}**图表来源**\n- {anchor}\n\n"
            f"**图表来源**\n- {anchor}\n\n**章节来源**\n- {anchor}\n\n"
            f"## Pending\n\n{diagram}**章节来源**\n- 待确认\n"
        )
        run, source = _candidate_run(tmp_path, {"two.md": markdown}, {"src/a.py": "example\n"})
        stats = citation_stats(markdown, source)
        assert stats["mermaid_block_count"] == stats["eligible_section_count"] == 2
        assert stats["sourced_diagram_count"] == stats["sourced_section_count"] == 1
        assert stats["diagram_source_missing_count"] == 1
        check = QoderLikeVerifierService(run, strict=True)._check_qoder_citation_granularity()
        assert check.reason_code == "QODER_CITATION_GRANULARITY_LOW"
        assert check.details["coverages"]["section_source_coverage"] == 0.5
        assert check.details["coverages"]["diagram_source_coverage"] == 0.5

    def test_claim_support_requires_literal_in_bound_excerpt(self):
        markdown = (
            "# T\n\n## 简介\n\n"
            "The `Thing` service implements the repository contract in detail.\n"
            "<cite>src/a.py:1-2</cite>\n"
        )
        unsupported = build_claim_coverage(
            markdown,
            page="t",
            valid_repo_citation_lines={5},
            cited_source_lines={5: ["class Other: pass"]},
        )
        supported = build_claim_coverage(
            markdown,
            page="t",
            valid_repo_citation_lines={5},
            cited_source_lines={5: ["class Thing: pass"]},
        )
        assert unsupported["ratio"] == 0
        assert supported["ratio"] == 1

    def test_plain_cites_fail_granularity(self, tmp_path):
        page = (
            "# Overview\n\n## 简介\n\n"
            "This page describes the billing service implementation in detail.\n\n"
            "<cite>src/a.py:1-3</cite>\n"
        )
        run, _ = _candidate_run(tmp_path, {"overview.md": page}, {"src/a.py": "x\ny\nz\n"})
        verifier = QoderLikeVerifierService(run, strict=True)
        check = verifier._check_qoder_citation_granularity()
        assert check.status == "FAIL"
        assert check.reason_code == "QODER_CITATION_GRANULARITY_LOW"
        assert check.gate_type.value == "HARD"

    def test_thresholds_configurable_via_constructor(self, tmp_path):
        page = "# Overview\n\n## 简介\n\n描述。\n\n<cite>src/a.py:1-3</cite>\n"
        run, _ = _candidate_run(tmp_path, {"overview.md": page}, {"src/a.py": "x\ny\nz\n"})
        relaxed = CitationGranularityConfig(
            min_link_form_coverage=0.0,
            min_line_anchor_coverage=0.0,
            min_section_source_coverage=0.0,
            min_diagram_source_coverage=0.0,
        )
        verifier = QoderLikeVerifierService(run, strict=True, granularity_config=relaxed)
        assert verifier._check_qoder_citation_granularity().status == "PASS"

    def test_thresholds_configurable_via_profile_yaml(self, tmp_path):
        page = "# Overview\n\n## 简介\n\n描述。\n\n<cite>src/a.py:1-3</cite>\n"
        run, src = _candidate_run(tmp_path, {"overview.md": page}, {"src/a.py": "x\ny\nz\n"})
        (src / "repo-wiki.yaml").write_text(
            "qoder_like:\n"
            "  citation_granularity:\n"
            "    min_link_form_coverage: 0.0\n"
            "    min_line_anchor_coverage: 0.0\n"
            "    min_section_source_coverage: 0.0\n"
            "    min_diagram_source_coverage: 0.0\n",
            encoding="utf-8",
        )
        verifier = QoderLikeVerifierService(run, strict=True)
        assert verifier._check_qoder_citation_granularity().status == "PASS"

    def test_default_thresholds_are_zero_point_nine(self):
        defaults = CitationGranularityConfig()
        assert defaults.min_link_form_coverage == 0.9
        assert defaults.min_line_anchor_coverage == 0.9
        assert defaults.min_section_source_coverage == 0.9
        assert defaults.min_diagram_source_coverage == 0.9

    def test_scratch_cite_hard_fails(self, tmp_path):
        page = (
            "# API\n\n## 简介\n\n描述。\n\n"
            "<cite>.omx/tmp/openai-plugins/config_preflight.py:265-266</cite>\n"
        )
        run, _ = _candidate_run(tmp_path, {"api.md": page}, {})
        verifier = QoderLikeVerifierService(run, strict=True)
        check = verifier._check_qoder_citation_scratch_sources()
        assert check.status == "FAIL"
        assert check.reason_code == "QODER_CITATION_SCRATCH_SOURCE"

    def test_out_of_bounds_anchor_fails(self, tmp_path):
        page = "# API\n\n## 简介\n\n描述。\n\n[x](file://src/short.py#L50-L90)\n"
        run, _ = _candidate_run(tmp_path, {"api.md": page}, {"src/short.py": "a\nb\nc\n"})
        verifier = QoderLikeVerifierService(run, strict=True)
        check = verifier._check_qoder_citation_targets()
        assert check.status == "FAIL"
        assert check.reason_code == "QODER_CITATION_INVALID"

    def test_missing_target_fails(self, tmp_path):
        page = "# API\n\n## 简介\n\n描述。\n\n[x](file://src/missing.py#L1-L2)\n"
        run, _ = _candidate_run(tmp_path, {"api.md": page}, {})
        verifier = QoderLikeVerifierService(run, strict=True)
        check = verifier._check_qoder_citation_targets()
        assert check.status == "FAIL"
        assert check.reason_code == "QODER_CITATION_INVALID"

    def test_negative_candidate_run_not_ready_with_reason_codes(self, tmp_path):
        page = (
            "# API\n\n## 简介\n\n"
            "This page asserts implementation facts without valid evidence backing.\n\n"
            "<cite>.omx/tmp/scratch.py:1-2</cite>\n"
            "<cite>src/missing.py:1-2</cite>\n"
            "[x](file://src/short.py#L50-L90)\n"
        )
        run, _ = _candidate_run(tmp_path, {"api.md": page}, {"src/short.py": "a\nb\nc\n"})
        result = verify_qoder_like(run, ci=True, strict=True)
        assert result["exit_code"] == 1
        hard_codes = set(result["hard_gate_codes"])
        assert "QODER_CITATION_SCRATCH_SOURCE" in hard_codes
        assert "QODER_CITATION_INVALID" in hard_codes
        assert "QODER_CITATION_GRANULARITY_LOW" in hard_codes
        readiness = evaluate_replacement_readiness_v2(
            strict_verify=result, comparison_result=None, manual_review_result=None
        )
        assert readiness["readiness_state"] == "NOT_READY"
        assert "STRICT_VERIFY_NOT_PASS" in readiness["readiness_reasons"]


# =============================================================================
# D6 manifest + parity
# =============================================================================


class TestManifestAndParity:
    def test_manifest_citation_fields_populated(self, tmp_path):
        (tmp_path / "src").mkdir()
        (tmp_path / "src/a.py").write_text("def f():\n    return 1\n# end\n")
        cite = CiteBlock("src/a.py", 1, 3).render_qoder_link()
        markdown = (
            "# T\n\n**章节来源**\n- " + cite + "\n\n"
            + render_page_cite_block(["src/a.py"]) + "\n"
        )
        page_file = tmp_path / "page.md"
        page_file.write_text(markdown, encoding="utf-8")
        registry = [
            {
                "path": "pages/t.md",
                "slug": "t",
                "type": "markdown",
                "title": "T",
                "absolutePath": str(page_file),
            }
        ]
        attached = RepoWikiService._attach_page_generation_modes(
            registry,
            composition={"page_metadata": []},
            content_stats={"path_mappings": []},
            workspace_root=tmp_path,
        )
        entry = attached[0]
        assert entry["cited_files"] == ["src/a.py"]
        assert entry["line_anchor_count"] == 1
        assert entry["section_source_count"] == 1

    def test_parity_granularity_metrics_present_and_measured(self, tmp_path):
        for name in ("link_form_coverage", "line_anchor_coverage", "section_source_coverage"):
            assert name in PARITY_METRICS
            assert PARITY_METRICS[name].severity.value == "major"
        assert abs(sum(m.weight for m in PARITY_METRICS.values()) - 1.0) < 0.01

        content = tmp_path / "content"
        content.mkdir()
        cite = CiteBlock("src/a.py", 1, 3).render_qoder_link()
        (content / "overview.md").write_text(
            "# T\n\n**章节来源**\n- " + cite + "\n\n"
            + render_page_cite_block(["src/a.py"]) + "\n",
            encoding="utf-8",
        )
        (content / "plain.md").write_text(
            "# T\n\n<cite>src/a.py:1-3</cite>\n", encoding="utf-8"
        )
        report = create_parity_report(tmp_path)
        by_name = {m.metric_name: m for m in report.metrics}
        assert by_name["link_form_coverage"].measured_value == 0.5
        assert by_name["line_anchor_coverage"].measured_value == 0.5
        assert by_name["section_source_coverage"].measured_value == 0.5
        assert by_name["link_form_coverage"].status.value == "fail"
        # Presence metric stays blind by itself: both pages have citation markers.
        assert by_name["citation_coverage"].measured_value == 1.0

    def test_compare_markdown_surfaces_granularity_columns(self):
        from repo_wiki.cli import _render_compare_markdown

        report = {
            "status": "NOT_READY",
            "metrics": {
                "link_form_coverage": {"score": 0.0, "status": "fail", "threshold": 0.9},
                "line_anchor_coverage": {"score": 0.0, "status": "fail", "threshold": 0.9},
                "section_source_coverage": {"score": 0.0, "status": "fail", "threshold": 0.9},
            },
        }
        rendered = _render_compare_markdown(report)
        assert "file:// 链接覆盖（粒度）" in rendered
        assert "#L 行号锚点覆盖（粒度）" in rendered
        assert "章节来源覆盖（粒度）" in rendered
