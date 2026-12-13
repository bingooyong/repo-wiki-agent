"""Regression cases for published Qoder pages and the strict verification entry point."""

from pathlib import Path
from urllib.parse import quote

from repo_wiki.core.config import RepoWikiConfig
from repo_wiki.orchestration.content_layout_writer import ContentLayoutWriter
from repo_wiki.orchestration.eval_layout import EvalOutputProfile
from repo_wiki.orchestration.service import RepoWikiService
from repo_wiki.planner.schema import DEFAULT_READING_PATHS, WikiPagePlan, WikiTaxonomyCategory
from repo_wiki.scanner.repository_scanner import RepositoryScanner
from repo_wiki.verifier.markdown_quality import prose_counts
from repo_wiki.verifier.qoder_strict_verifier import QoderLikeVerifierService


def writer(root: Path, plan=None, source_root=None) -> ContentLayoutWriter:
    return ContentLayoutWriter(
        EvalOutputProfile(
            name="qoder-like", root=str(root), create_subdirs=True, content_subdir="content"
        ),
        "run",
        plan=plan,
        source_root=source_root,
    )


def test_reading_routes_resolve_after_planning_and_layout(tmp_path):
    (tmp_path / "README.md").write_text("# Sample\n")
    config = RepoWikiConfig.model_validate({"project": {"root": str(tmp_path)}})
    plan = RepoWikiService(config)._build_qoder_like_page_plan(RepositoryScanner(config).scan())
    output = writer(tmp_path, plan)
    written, stats = output.write_markdown_pages(
        [(p.output_path, f"# {p.title}\n") for p in plan.pages]
    )
    overview_path = output.content_dir / "项目概述/项目概述.md"
    overview = overview_path.read_text()
    assert [r["title"] for r in stats["reading_paths"]] == [r.title for r in DEFAULT_READING_PATHS]
    assert all(r.title in overview for r in DEFAULT_READING_PATHS)
    assert all(step["path"] in written for r in stats["reading_paths"] for step in r["steps"])
    assert "测试与质量/测试与质量.md" in written
    checks = QoderLikeVerifierService(output.content_dir)
    assert checks._check_qoder_file_refs().status == "PASS"
    assert checks._check_qoder_ia_paths().status == "PASS"
    troubles = [p for p in plan.pages if p.category == WikiTaxonomyCategory.TROUBLESHOOTING]
    assert [page.page_id for page in troubles if not page.parent] == ["troubleshooting-overview"]
    assert len({page.output_path for page in troubles}) == len(troubles)


def test_legacy_troubleshooting_root_is_normalized_with_its_children(tmp_path):
    service = RepoWikiService(RepoWikiConfig.model_validate({"project": {"root": str(tmp_path)}}))
    plan = service._build_qoder_like_page_plan(RepositoryScanner(service.config).scan())
    root = plan.page_by_id("troubleshooting-overview")
    legacy = root.model_copy(update={"page_id": "troubleshooting-maintenance-overview"})
    child = next(page for page in plan.pages if page.parent == root.page_id)
    child = child.model_copy(update={"parent": legacy.page_id})
    for roots in [[legacy], [legacy, root]]:
        normalized = service._normalize_qoder_like_plan(
            plan.model_copy(update={"pages": [*roots, child]}), minimum_pages=0
        )
        assert normalized.page_by_id(legacy.page_id) is None
        assert normalized.page_by_id(root.page_id).output_path == root.output_path
        assert normalized.page_by_id(child.page_id).parent == root.page_id


def test_old_plan_receives_api_contract():
    page = WikiPagePlan.model_validate(
        {"page_id": "orders", "title": "Orders", "output_path": "orders.md", "category": "API参考"}
    )
    payload = page.model_dump()
    assert payload["page_type"] == "api"
    assert len(set(payload["required_sections"]) - {"## 目录"}) == 10
    assert payload["evidence_requirements"]["require_file_line_refs"]
    assert payload["diagram_requirements"] == {
        "required": True,
        "source": "diagram_plan",
        "allow_unverified": False,
    }
    assert payload["fallback_policy"]["generation_mode"] == "fallback"
    assert WikiPagePlan.model_validate(payload).model_dump() == payload


def test_title_collision_and_links_are_stable_across_order(tmp_path):
    a = "docs/pages/development/alpha.md"
    b = "docs/pages/development/beta.md"
    pages = [
        (a, "# 标题\n[下一页](beta.md#摘要)"),
        (b, "# 标题\n## 摘要\n[上一页][prev]\n\n[prev]: alpha.md"),
    ]
    output = writer(tmp_path)
    _, stats = output.write_markdown_pages(pages)
    mapping = {row["source_path"]: row["relative_path"] for row in stats["path_mappings"]}
    _, reversed_stats = output.write_markdown_pages(list(reversed(pages)))
    assert mapping == {
        row["source_path"]: row["relative_path"] for row in reversed_stats["path_mappings"]
    }
    assert len(set(mapping.values())) == 2
    assert all(not Path(name).stem.endswith("-2") for name in mapping.values())
    assert quote(Path(mapping[b]).name) in (output.content_dir / mapping[a]).read_text()
    assert QoderLikeVerifierService(output.content_dir)._check_qoder_file_refs().status == "PASS"


def test_relative_links_copied_from_cited_docs_follow_published_pages(tmp_path):
    root = tmp_path / "repo"
    (root / "docs/operations").mkdir(parents=True)
    (root / "README.md").write_text("# Project\n")
    (root / "docs/configuration.md").write_text("# Configuration\n")
    links = "[项目 README](../../README.md) 和 [`docs/configuration.md`](../configuration.md)"
    (root / "docs/operations/guide.md").write_text(links)
    config = RepoWikiConfig.model_validate({"project": {"root": str(root)}})
    plan = RepoWikiService(config)._build_qoder_like_page_plan(RepositoryScanner(config).scan())
    output = writer(tmp_path, plan, source_root=root)
    guide = plan.page_by_id("debug-guide").output_path
    readme = plan.page_by_id("readme").output_path
    configuration = plan.page_by_id("configuration").output_path
    body = (
        f"# 调试指南\n{links}\n<cite>docs/operations/guide.md:1</cite>\n"
        "[配置][config]\n\n[config]: ../configuration.md?view=1#install\n"
    )
    pages = [(guide, body), (readme, "# 自述文件\n"), (configuration, "# 配置指南\n")]
    _, stats = output.write_markdown_pages(pages)
    paths = {row["source_path"]: row["relative_path"] for row in stats["path_mappings"]}
    rendered = (output.content_dir / paths[guide]).read_text()
    assert f"[项目 README](../{quote(paths[readme])})" in rendered
    assert f"[`docs/configuration.md`](../{quote(paths[configuration])})" in rendered
    assert f"[config]: ../{quote(paths[configuration])}?view=1#install" in rendered
    assert "file://" not in rendered
    assert QoderLikeVerifierService(output.content_dir)._check_qoder_file_refs().status == "PASS"

    # A missing destination or multiple possible document roots must stay visible to strict.
    (root / "docs/extra/operations").mkdir(parents=True)
    (root / "docs/extra/operations/guide.md").write_text(links)
    (root / "docs/extra/configuration.md").touch()
    ambiguous = body + "<cite>docs/extra/operations/guide.md:1</cite>\n"
    output.write_markdown_pages([(guide, ambiguous), (configuration, "# 配置指南\n")])
    assert links in (output.content_dir / paths[guide]).read_text()
    assert QoderLikeVerifierService(output.content_dir)._check_qoder_file_refs().status == "FAIL"

    # Multiple generated pages pointing at one source must not resolve by plan order.
    duplicate = plan.page_by_id("quick-start")
    duplicate.source_requirements.files = ["README.md"]
    output.write_markdown_pages([*pages, (duplicate.output_path, "# 快速开始\n")])
    assert "[项目 README](../../README.md)" in (output.content_dir / paths[guide]).read_text()


def test_strict_gates_and_page_volume_are_independent(tmp_path):
    root = tmp_path / "content"
    (root / "安全合规").mkdir(parents=True)
    (root / "安全合规.md").write_text("# 概览\n")
    page = root / "安全合规" / "重复-2.md"
    page.write_text(
        "# 标题\n\n~~~sh\n${shell}\n[example](missing.sh)\n~~~\n"
        "`inline ${code}`\n${missing_field}\n[坏链接](../docs/modules/bad.md)\n"
        "[越界](../../exists.md)\n[引用][missing]\n\n[missing]: bad.md\n"
    )
    (tmp_path / "exists.md").touch()
    report = QoderLikeVerifierService(tmp_path).verify(ci=True)
    assert report["exit_code"] == 1
    assert {
        "QODER_IA_PATH_COLLISION",
        "QODER_FILE_REF_BROKEN",
        "CONTENT_UNRESOLVED_PLACEHOLDER",
    } <= set(report["hard_gate_codes"])
    assert report["page_volume"] == {"pages": 2, "min_lines": 1, "median_lines": 7, "max_lines": 13}
    checks = {c["name"]: c for c in report["checks"]}
    assert checks["qoder-unresolved-placeholders"]["details"]["unresolved_placeholders"] == [
        {"path": "安全合规/重复-2.md", "line": 8, "placeholder": "${missing_field}"}
    ]
    assert len(checks["qoder-file-refs"]["details"]["broken"]) == 3


def test_fenced_code_excluded_from_both_density_counts(tmp_path):
    narrative = "# 标题\n\n这里解释模块之间如何交换数据。\n"
    fence = "````mermaid\n" + "A --> B\n" * 300 + "```\n\n````\n"
    assert prose_counts(narrative + fence) == prose_counts(narrative)
    content = tmp_path / "content"
    content.mkdir()
    (content / "page.md").write_text(fence)
    assert (
        QoderLikeVerifierService(tmp_path)._check_qoder_prose_density().reason_code
        == "QODER_PROSE_TOO_LOW"
    )
