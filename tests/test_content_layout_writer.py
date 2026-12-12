"""Tests for content layout writer and Qoder-compatible output."""

import json
import sqlite3
from pathlib import Path
from urllib.parse import quote

from repo_wiki.orchestration.content_layout_writer import (
    TAXONOMY_ORDER,
    ContentLayoutWriter,
    build_navigation_tree,
    compute_stable_slug,
    get_taxonomy_category,
    organize_content_by_taxonomy,
    write_qoder_like_content,
)
from repo_wiki.orchestration.eval_layout import EvalOutputProfile, get_eval_profile
from repo_wiki.verifier.markdown_quality import broken_links


class TestComputeStableSlug:
    """Tests for stable slug computation."""

    def test_simple_title(self):
        assert compute_stable_slug("Hello World") == "hello-world"

    def test_with_underscores(self):
        assert compute_stable_slug("hello_world") == "hello-world"

    def test_with_special_chars(self):
        assert compute_stable_slug("API Reference (v2)!") == "api-reference-v2"

    def test_truncation(self):
        long_title = "a" * 100
        slug = compute_stable_slug(long_title, max_length=50)
        assert len(slug) <= 50


class TestGetTaxonomyCategory:
    """Tests for taxonomy category detection."""

    def test_overview(self):
        assert get_taxonomy_category("docs/00-overview.md") == "项目概述"

    def test_architecture(self):
        assert get_taxonomy_category("docs/01-architecture.md") == "架构设计"

    def test_module_map(self):
        assert get_taxonomy_category("docs/03-module-map.md") == "核心服务"

    def test_data_model(self):
        assert get_taxonomy_category("docs/05-data-model.md") == "数据模型"

    def test_api(self):
        assert get_taxonomy_category("docs/04-api-contracts.md") == "API参考"

    def test_security(self):
        assert get_taxonomy_category("docs/08-security.md") == "安全合规"

    def test_testing_quality(self):
        assert get_taxonomy_category("docs/pages/testing-quality/quality-gates.md") == "测试与质量"

    def test_frontend(self):
        assert get_taxonomy_category("docs/pages/frontend/app-shell.md") == "前端应用"


class TestOrganizeContentByTaxonomy:
    """Tests for content organization by taxonomy."""

    def test_empty_list(self):
        result = organize_content_by_taxonomy([], Path("."))
        assert len(result) > 0

    def test_organized_output(self):
        files = [
            "docs/00-overview.md",
            "docs/01-architecture.md",
            "docs/04-api-contracts.md",
        ]
        result = organize_content_by_taxonomy(files, Path("."))
        assert result["项目概述"] == ["docs/00-overview.md"]
        assert result["架构设计"] == ["docs/01-architecture.md"]
        assert result["API参考"] == ["docs/04-api-contracts.md"]


class TestContentLayoutWriter:
    """Tests for ContentLayoutWriter."""

    def test_writer_initialization(self):
        profile = get_eval_profile("qoder-like")
        writer = ContentLayoutWriter(profile, "run-123")
        assert writer.run_id == "run-123"
        expected_dir = Path(".repo-agent-eval/runs/run-123/repowiki/zh/content")
        assert writer.content_dir == expected_dir

    def test_get_output_path_with_content_subdir(self):
        profile = get_eval_profile("qoder-like")
        writer = ContentLayoutWriter(profile, "run-123")
        output = writer.get_output_path("docs/00-overview.md")
        assert output == Path(
            ".repo-agent-eval/runs/run-123/repowiki/zh/content/项目概述/项目概述.md"
        )

    def test_get_output_path_default_profile(self):
        profile = get_eval_profile("default")
        writer = ContentLayoutWriter(profile, "run-123")
        # Default profile preserves docs/ prefix
        output = writer.get_output_path("docs/00-overview.md")
        assert output == Path(".repo-agent-eval/run-123/docs/00-overview.md")

    def test_write_content(self, tmp_path):
        # Create source files
        source_dir = tmp_path / "source"
        source_dir.mkdir()
        (source_dir / "docs").mkdir()
        (source_dir / "docs" / "00-overview.md").write_text("# Overview")

        profile = get_eval_profile("qoder-like")
        writer = ContentLayoutWriter(profile, "test-run")

        files = ["docs/00-overview.md"]
        written, stats = writer.write_content(source_dir, files)

        assert len(written) == 1
        assert stats["files_written"] == 1
        assert "项目概述" in stats["by_category"]


class TestBuildNavigationTree:
    """Tests for navigation tree building."""

    def test_empty_files(self):
        tree = build_navigation_tree([], Path("."))
        assert len(tree) > 0
        labels = {node["label"] for node in tree}
        assert "项目概述" in labels
        assert "前端应用" in labels

    def test_navigation_tree_structure(self, tmp_path):
        # Create test files
        content_dir = tmp_path / "content"
        content_dir.mkdir(parents=True)
        (content_dir / "项目概述").mkdir()
        (content_dir / "项目概述" / "项目概述.md").write_text("# 项目概述")

        files = ["项目概述/项目概述.md"]
        tree = build_navigation_tree(files, content_dir)

        assert len(tree) >= 1
        # Find 项目概述 category
        overview_cat = next((c for c in tree if c["label"] == "项目概述"), None)
        assert overview_cat is not None
        assert len(overview_cat["children"]) >= 1
        assert overview_cat["children"][0]["label"] == "项目概述"


class TestWriteQoderLikeContent:
    """Tests for write_qoder_like_content convenience function."""

    def test_write_with_qoder_profile(self, tmp_path):
        # Create source directory and file
        source_dir = tmp_path / "source"
        source_dir.mkdir()
        (source_dir / "docs").mkdir()
        (source_dir / "docs" / "00-overview.md").write_text("# Test")

        profile = get_eval_profile("qoder-like")
        files = ["docs/00-overview.md"]

        written, stats = write_qoder_like_content(
            source_dir=source_dir,
            profile=profile,
            run_id="test-run",
            files=files,
        )

        assert len(written) == 1
        assert stats["files_written"] == 1
        assert written[0] == "项目概述/项目概述.md"

    def test_write_skips_non_docs_files_for_qoder_profile(self, tmp_path):
        source_dir = tmp_path / "source"
        source_dir.mkdir()
        (source_dir / "docs").mkdir()
        (source_dir / "docs" / "00-overview.md").write_text("# Test")
        (source_dir / "ai").mkdir()
        (source_dir / "ai" / "task-catalog.yaml").write_text("tasks: []")

        profile = EvalOutputProfile(
            name="qoder-like",
            root=str(tmp_path / ".repo-agent-eval"),
            create_subdirs=True,
            content_subdir="content",
        )
        writer = ContentLayoutWriter(profile, "test-run")

        written, stats = writer.write_content(
            source_dir=source_dir,
            files=["docs/00-overview.md", "ai/task-catalog.yaml"],
        )

        assert written == ["项目概述/项目概述.md"]
        assert stats["files_written"] == 1
        assert (tmp_path / ".repo-agent-eval/test-run/content/项目概述/项目概述.md").exists()
        assert not (tmp_path / ".repo-agent-eval/test-run/content/ai/task-catalog.yaml").exists()

    def test_manifest_content_points_to_real_files(self, tmp_path):
        source_dir = tmp_path / "source"
        source_dir.mkdir()
        (source_dir / "docs").mkdir()
        (source_dir / "docs" / "00-overview.md").write_text("# Project Overview")

        profile = EvalOutputProfile(
            name="qoder-like",
            root=str(tmp_path / ".repo-agent-eval"),
            create_subdirs=True,
            content_subdir="content",
        )
        writer = ContentLayoutWriter(profile, "test-run")
        written, _ = writer.write_content(source_dir, ["docs/00-overview.md"])
        manifest_content = writer.build_manifest_content(written)

        assert manifest_content["content_root"] == str(writer.content_dir.resolve())
        assert manifest_content["page_registry"][0]["path"] == "项目概述/项目概述.md"
        assert Path(manifest_content["page_registry"][0]["absolutePath"]).exists()

    def test_write_markdown_pages_uses_qoder_like_chinese_layout(self, tmp_path):
        profile = EvalOutputProfile(
            name="qoder-like",
            root=str(tmp_path / ".repo-agent-eval"),
            create_subdirs=True,
            content_subdir="content",
        )
        writer = ContentLayoutWriter(profile, "test-run")

        written, _ = writer.write_markdown_pages(
            [
                ("docs/pages/api/api-overview.md", "# API参考\n"),
                ("docs/pages/api/doc-parser-service-api-reference.md", "# 文档解析服务API\n"),
                ("docs/pages/data-models/core-data-models.md", "# 核心数据模型\n"),
                ("docs/pages/services/doc-parser-service.md", "# 文档解析服务\n"),
            ]
        )

        assert "API参考/API参考.md" in written
        assert "API参考/Python服务API/文档解析服务/文档解析服务API.md" in written
        assert "数据模型/核心数据模型/核心数据模型.md" in written
        assert "Python服务/文档解析服务/文档解析服务.md" in written

    def test_write_markdown_pages_deduplicates_colliding_display_names(self, tmp_path):
        profile = EvalOutputProfile(
            name="qoder-like",
            root=str(tmp_path / ".repo-agent-eval"),
            create_subdirs=True,
            content_subdir="content",
        )
        writer = ContentLayoutWriter(profile, "test-run")

        written, _ = writer.write_markdown_pages(
            [
                ("docs/pages/api/alpha.md", "# 同名 API\n"),
                ("docs/pages/api/beta.md", "# 同名 API\n"),
            ]
        )

        assert len(written) == 2
        assert len(set(written)) == 2
        assert all((writer.content_dir / path).is_file() for path in written)

    def test_write_markdown_pages_preserves_manual_region_from_previous_layout(self, tmp_path):
        profile = EvalOutputProfile(
            name="qoder-like",
            root=str(tmp_path / ".repo-agent-eval"),
            create_subdirs=True,
            content_subdir="content",
        )
        writer = ContentLayoutWriter(profile, "test-run")
        source = "docs/pages/api/api-overview.md"
        previous = tmp_path / "prior" / "api.md"
        previous.parent.mkdir(parents=True)
        previous.write_text(
            "# API\n<!-- repo-wiki:manual:start -->keep me<!-- repo-wiki:manual:end -->\n",
            encoding="utf-8",
        )

        written, _ = writer.write_markdown_pages(
            [
                (
                    source,
                    "# API\n<!-- repo-wiki:manual:start -->default<!-- repo-wiki:manual:end -->\n",
                )
            ],
            previous_pages={source: previous},
        )

        assert "keep me" in (writer.content_dir / written[0]).read_text(encoding="utf-8")

    def test_relocates_planned_pages_and_existing_source_files_only(self, tmp_path):
        repository = tmp_path / "repository"
        (repository / "src").mkdir(parents=True)
        (repository / "src" / "actual.py").write_text("pass\n", encoding="utf-8")
        profile = EvalOutputProfile(
            name="qoder-like",
            root=str(tmp_path / ".repo-agent-eval"),
            create_subdirs=True,
            content_subdir="content",
        )
        writer = ContentLayoutWriter(profile, "test-run", source_root=repository)
        source = "docs/pages/development/alpha.md"
        target = "docs/pages/development/beta.md"
        written, stats = writer.write_markdown_pages(
            [
                (
                    source,
                    "# Alpha\n"
                    "[Wiki](beta.md#section)\n"
                    "[Source](src/actual.py#L1)\n"
                    "[Broken](missing.py)\n"
                    "```md\n[Code](beta.md)\n```\n"
                    "<!-- repo-wiki:manual:start -->[Manual](beta.md)<!-- repo-wiki:manual:end -->\n",
                ),
                (target, "# Beta\n## section\n"),
            ]
        )
        mapping = {item["source_path"]: item["relative_path"] for item in stats["path_mappings"]}
        content = (writer.content_dir / mapping[source]).read_text(encoding="utf-8")

        assert quote(Path(mapping[target]).name) + "#section" in content
        assert "[Source](file://src/actual.py#L1)" in content
        assert "[Broken](missing.py)" in content
        assert "[Code](beta.md)" in content
        assert "[Manual](beta.md)" in content
        assert "missing.py" in list(
            broken_links(writer.content_dir / mapping[source], writer.content_dir)
        )

    def test_write_markdown_pages_filters_by_manifest_plan(self, tmp_path):
        profile = EvalOutputProfile(
            name="qoder-like",
            root=str(tmp_path / ".repo-agent-eval"),
            create_subdirs=True,
            content_subdir="content",
        )
        writer = ContentLayoutWriter(profile, "test-run")
        manifest_path = writer.run_dir / "manifest.json"
        writer.run_dir.mkdir(parents=True, exist_ok=True)
        manifest_path.write_text(
            json.dumps(
                {
                    "pages": [
                        {"output_path": "docs/pages/api/api-overview.md"},
                    ]
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        selected = writer.load_selected_paths_from_manifest(manifest_path)
        written, stats = writer.write_markdown_pages(
            [
                ("docs/pages/api/api-overview.md", "# API参考\n"),
                ("docs/pages/services/api-gateway.md", "# API网关\n"),
            ],
            selected_source_paths=selected,
        )

        assert selected == {"docs/pages/api/api-overview.md"}
        assert written == ["API参考/API参考.md"]
        assert stats["files_written"] == 1

    def test_load_selected_paths_from_sqlite_normalizes_absolute_paths(self, tmp_path):
        """doc_hierarchy often stores absolute paths; plan uses repo-relative keys."""
        profile = EvalOutputProfile(
            name="qoder-like",
            root=str(tmp_path / ".repo-agent-eval"),
            create_subdirs=True,
            content_subdir="content",
        )
        writer = ContentLayoutWriter(profile, "test-run")
        repo = tmp_path / "target-repo"
        api_dir = repo / "docs" / "pages" / "api"
        api_dir.mkdir(parents=True)
        md_file = api_dir / "api-overview.md"
        md_file.write_text("# API参考\n")
        sqlite_path = tmp_path / ".repo-wiki" / "index" / "runtime.sqlite3"
        sqlite_path.parent.mkdir(parents=True, exist_ok=True)
        abs_path = str(md_file.resolve())
        with sqlite3.connect(sqlite_path) as conn:
            conn.execute("CREATE TABLE doc_hierarchy (doc_path TEXT NOT NULL)")
            conn.execute("INSERT INTO doc_hierarchy(doc_path) VALUES (?)", (abs_path,))
            conn.commit()

        raw_only = writer.load_selected_paths_from_sqlite(sqlite_path)
        assert raw_only != {"docs/pages/api/api-overview.md"}

        normalized = writer.load_selected_paths_from_sqlite(sqlite_path, project_root=repo)
        assert normalized == {"docs/pages/api/api-overview.md"}

    def test_write_markdown_pages_filters_by_sqlite_plan(self, tmp_path):
        profile = EvalOutputProfile(
            name="qoder-like",
            root=str(tmp_path / ".repo-agent-eval"),
            create_subdirs=True,
            content_subdir="content",
        )
        writer = ContentLayoutWriter(profile, "test-run")
        sqlite_path = tmp_path / ".repo-wiki" / "index" / "runtime.sqlite3"
        sqlite_path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(sqlite_path) as conn:
            conn.execute("CREATE TABLE doc_hierarchy (doc_path TEXT NOT NULL)")
            conn.execute(
                "INSERT INTO doc_hierarchy(doc_path) VALUES (?)",
                ("docs/pages/services/doc-parser-service.md",),
            )
            conn.execute(
                "INSERT INTO doc_hierarchy(doc_path) VALUES (?)",
                ("docs/pages/data-models/core-data-models.md",),
            )
            conn.commit()

        selected = writer.load_selected_paths_from_sqlite(sqlite_path)
        written, stats = writer.write_markdown_pages(
            [
                ("docs/pages/services/doc-parser-service.md", "# 文档解析服务\n"),
                ("docs/pages/data-models/core-data-models.md", "# 核心数据模型\n"),
                ("docs/pages/api/api-overview.md", "# API参考\n"),
            ],
            selected_source_paths=selected,
        )

        assert selected == {
            "docs/pages/services/doc-parser-service.md",
            "docs/pages/data-models/core-data-models.md",
        }
        assert "Python服务/文档解析服务/文档解析服务.md" in written
        assert "数据模型/核心数据模型/核心数据模型.md" in written
        assert "API参考/API参考.md" not in written
        assert stats["files_written"] == 2

    def test_qoder_like_layout_preserves_taxonomy_hierarchy(self, tmp_path):
        profile = EvalOutputProfile(
            name="qoder-like",
            root=str(tmp_path / ".repo-agent-eval"),
            create_subdirs=True,
            content_subdir="content",
        )
        writer = ContentLayoutWriter(profile, "test-run")

        pages = [
            ("docs/00-overview.md", "# 项目概述\n"),
            ("docs/01-architecture.md", "# 架构设计\n"),
            ("docs/pages/services/api-gateway.md", "# API网关\n"),
            ("docs/pages/python-services/python-services-index.md", "# Python服务\n"),
            ("docs/pages/frontend/app-shell.md", "# 前端应用\n"),
            ("docs/pages/data-models/core-data-models.md", "# 核心数据模型\n"),
            ("docs/pages/api/api-overview.md", "# API参考\n"),
            ("docs/pages/deployment/deployment-overview.md", "# 部署运维\n"),
            ("docs/pages/development/development-guide.md", "# 开发指南\n"),
            ("docs/pages/testing-quality/testing-quality.md", "# 测试与质量\n"),
            ("docs/pages/security/security-overview.md", "# 安全合规\n"),
            ("docs/pages/troubleshooting/troubleshooting-overview.md", "# 故障排除\n"),
        ]
        writer.write_markdown_pages(pages)

        for category in TAXONOMY_ORDER:
            category_dir = writer.content_dir / category
            category_file = writer.content_dir / f"{category}.md"
            assert category_dir.exists() or category_file.exists()


class TestEvalProfileContentDir:
    """Tests for eval profile content directory handling."""

    def test_qoder_like_profile_content_dir(self):
        profile = get_eval_profile("qoder-like")
        content_dir = profile.get_content_dir("run-456")
        assert content_dir == Path(".repo-agent-eval/runs/run-456/repowiki/zh/content")

    def test_default_profile_content_dir(self):
        profile = get_eval_profile("default")
        content_dir = profile.get_content_dir("run-456")
        assert content_dir == Path(".repo-agent-eval/run-456")

    def test_ci_profile_content_dir(self):
        profile = get_eval_profile("ci")
        content_dir = profile.get_content_dir("run-456")
        assert content_dir == Path(".repo-agent-eval-ci")
