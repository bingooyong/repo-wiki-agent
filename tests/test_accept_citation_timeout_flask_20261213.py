"""Offline regressions for PR #138 accept round3: binding, cites, owners, retries."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from repo_wiki.core.config import RepoWikiConfig
from repo_wiki.evidence.ranking import (
    _score_by_title_or_page_id,
    _within_evidence_roots,
)
from repo_wiki.orchestration.quality_artifacts import _owner_unidentified_warnings
from repo_wiki.orchestration.runtime_store import EvidenceSpanRecord
from repo_wiki.orchestration.service import RepoWikiService
from repo_wiki.planner.schema import WikiTaxonomyCategory
from repo_wiki.scanner.source_spans import _extract_python
from repo_wiki.verifier.qoder_strict_verifier import QoderLikeVerifierService

FLASK_USER_RESOURCE = """
from flask import Flask
from flask_restful import Api, Resource

app = Flask(__name__)
api = Api(app)

class UserResource(Resource):
    def get(self, last_name, first_name):
        return {"ok": True}

    def post(self, last_name, first_name):
        return {"ok": True}

    def put(self, last_name, first_name):
        return {"ok": True}

api.add_resource(UserResource, "/user/<string:last_name>/<string:first_name>")
"""

MANAGE_PY = """
from flask import Flask
from flask_migrate import Migrate, MigrateCommand
from flask_script import Manager

import config
from models import db

server = Flask(__name__)
server.debug = config.DEBUG
db.init_app(server)
migrate = Migrate(server, db)
manager = Manager(server)
manager.add_command("db", MigrateCommand)

if __name__ == "__main__":
    manager.run()
"""

CONFIG_PY = """
import os

DEBUG = os.getenv("ENVIRONEMENT") == "DEV"
HOST = os.getenv("APPLICATION_HOST")
PORT = int(os.getenv("APPLICATION_PORT", "3000"))
DB_URI = "postgresql://user:pw@db:5432/postgres"
"""

ROUTES_USER = """
from flask import Blueprint
from flask_restful import Api
from resources import UserResource

USER_BLUEPRINT = Blueprint("user", __name__)
Api(USER_BLUEPRINT).add_resource(
    UserResource, "/user/<string:last_name>/<string:first_name>"
)
"""


def test_python_module_level_span_for_script_files() -> None:
    spans = _extract_python(Path("src/manage.py"), MANAGE_PY)
    assert spans, "script-style manage.py must emit a module-level span"
    assert spans[0].symbol == "manage"
    assert spans[0].line_start >= 1
    assert spans[0].line_end >= spans[0].line_start

    config_spans = _extract_python(Path("src/config.py"), CONFIG_PY)
    assert config_spans and config_spans[0].symbol == "config"

    route_spans = _extract_python(Path("src/routes/user.py"), ROUTES_USER)
    assert route_spans and route_spans[0].symbol == "user"


def test_evidence_roots_match_filename_modules() -> None:
    assert _within_evidence_roots("src/manage.py", ["manage.py"])
    assert _within_evidence_roots("src/config.py", ["config.py"])
    assert _within_evidence_roots("src/routes/user.py", ["routes"])


def test_title_score_matches_manage_module_span() -> None:
    page = SimpleNamespace(
        title="Manage.py", page_id="manage.py", category=WikiTaxonomyCategory.CORE_SERVICES
    )
    # WikiPagePlan-like: ranking helpers expect .title/.page_id
    span = EvidenceSpanRecord(
        digest="d",
        file_path="src/manage.py",
        line_start=1,
        line_end=18,
        language="python",
        symbol="manage",
        span_text=MANAGE_PY,
        confidence=1.0,
    )
    score = _score_by_title_or_page_id(page, span)  # type: ignore[arg-type]
    assert score > 0


def test_sanitize_removes_prose_cite_without_unrelated_fallback() -> None:
    svc = RepoWikiService(RepoWikiConfig.model_validate({"project": {"root": "."}}))
    span = SimpleNamespace(
        file_path="src/routes/user.py",
        line_start=10,
        line_end=20,
        symbol="UserResource",
        span_text="class UserResource",
    )
    binding = SimpleNamespace(candidates=[SimpleNamespace(span=span)], insufficient_evidence=False)
    dirty = (
        "# T\n\n正文。<cite>用户提供的路由扫描结果：GET /user/<string:last_name></cite>\n"
        "更多。<cite>src/routes/user.py:10-20</cite>\n"
    )
    cleaned = svc._sanitize_invalid_repository_cites(dirty, binding)
    assert "用户提供的" not in cleaned
    assert "src/routes/user.py:10-20" in cleaned
    # Must not invent support by swapping prose for an unrelated candidate alone
    assert cleaned.count("<cite>") == 1


def test_ensure_binding_citations_when_page_has_none() -> None:
    svc = RepoWikiService(RepoWikiConfig.model_validate({"project": {"root": "."}}))
    span = SimpleNamespace(
        file_path="src/manage.py",
        line_start=1,
        line_end=18,
        symbol="manage",
        span_text="x",
    )
    binding = SimpleNamespace(candidates=[SimpleNamespace(span=span)], insufficient_evidence=False)
    out = svc._ensure_binding_citations("# Manage.py\n\n说明。\n", binding)
    assert "src/manage.py" in out
    assert "<cite>" in out


def test_empty_composer_placeholder_replaced_with_fallback() -> None:
    svc = RepoWikiService(RepoWikiConfig.model_validate({"project": {"root": "."}}))
    page = SimpleNamespace(
        title="Git工作流",
        page_id="git-workflow",
        category=WikiTaxonomyCategory.DEVELOPMENT_GUIDE,
        diagram_requirements={"required": False},
        source_requirements=None,
        output_path="开发指南/Git工作流.md",
    )
    span = SimpleNamespace(
        file_path="README.md",
        line_start=1,
        line_end=5,
        symbol="README",
        span_text="Flask Api",
    )
    binding = SimpleNamespace(
        candidates=[SimpleNamespace(span=span)],
        insufficient_evidence=False,
        bound_count=1,
    )
    out = svc._replace_empty_composer_placeholder(
        page, "# Git工作流\n\nLLM composer did not return content.\n", binding
    )
    assert "LLM composer did not return content." not in out
    assert "README.md" in out


def test_strip_unlisted_api_paths_is_noop() -> None:
    svc = RepoWikiService(RepoWikiConfig.model_validate({"project": {"root": "."}}))
    content = "flow GET /application/spec and GET /user/<string:last_name>/<string:first_name>"
    out = svc._strip_unlisted_api_method_paths(content, [])
    assert out == content
    assert "UNRESOLVED_API_PATH" not in out


def test_false_facts_keeps_flask_paths_and_mermaid_claims() -> None:
    verifier = QoderLikeVerifierService.__new__(QoderLikeVerifierService)
    path = "/user/<string:last_name>/<string:first_name>"
    text = (
        f"# API\n\n- GET {path}\n\n"
        f"```mermaid\nsequenceDiagram\n  A->>B: GET /application/spec\n```\n"
    )
    claims = verifier._iter_api_method_path_claims(text)
    assert ("GET", path) in claims
    assert ("GET", "/application/spec") in claims


def test_owner_warnings_skip_mapped_services(tmp_path: Path) -> None:
    meta = tmp_path / "meta"
    meta.mkdir()
    content = tmp_path / "content"
    content.mkdir()
    (meta / "source-inventory.json").write_text(
        '{"services":[{"kind":"docker_compose_service","name":"server","evidence_path":"docker-compose.yml"},'
        '{"kind":"docker_compose_service","name":"db","evidence_path":"docker-compose.yml"}]}',
        encoding="utf-8",
    )
    (content / "deploy.md").write_text(
        "# Deploy\n\nserver 归属：部署运维页\n",
        encoding="utf-8",
    )
    warnings = _owner_unidentified_warnings(meta, content)
    ids = {w["identifier"] for w in warnings}
    assert "server" not in ids
    assert "db" in ids


def test_is_transient_compose_failure_detects_timeout_and_disconnect() -> None:
    svc = RepoWikiService(RepoWikiConfig.model_validate({"project": {"root": "."}}))
    assert svc._is_transient_compose_failure("LLM page timeout after 180.0s")
    assert svc._is_transient_compose_failure(
        "Composition error: Server disconnected without sending a response."
    )
    assert not svc._is_transient_compose_failure("NonRetryableError: HTTP 401")


@pytest.mark.asyncio
async def test_compose_retries_timeout_before_fallback() -> None:
    svc = RepoWikiService(RepoWikiConfig.model_validate({"project": {"root": "."}}))
    calls = {"n": 0}

    async def flaky_compose(_input_data):  # noqa: ANN001
        calls["n"] += 1
        if calls["n"] < 2:
            raise TimeoutError("simulated")
        return SimpleNamespace(
            markdown="# Ok\n\nEnough prose content here for the page body.\n",
            tokens_used=12,
            rejected=False,
            rejection_reason=None,
            citations_preserved=True,
            headings_preserved=True,
            low_confidence=False,
            uncertainty_reasons=[],
        )

    job = {
        "attempt_no": 1,
        "page_idx": 0,
        "page": SimpleNamespace(page_id="p1", title="T"),
        "binding": None,
        "input_data": object(),
        "input_hash": "h",
    }
    result = await svc._compose_job_with_transient_retries(
        job,
        compose_once=flaky_compose,
        page_timeout_seconds=30.0,
        max_transient_retries=2,
    )
    assert result["status"] == "ok"
    assert calls["n"] == 2


def test_flask_restful_surfaces_include_converter_paths() -> None:
    from repo_wiki.scanner.multi_runtime_scanner_v3 import _extract_flask_api_surfaces

    surfaces = _extract_flask_api_surfaces([("src/routes/user.py", FLASK_USER_RESOURCE)])
    keys = {(s["method"], s["path"]) for s in surfaces}
    assert ("GET", "/user/<string:last_name>/<string:first_name>") in keys


def test_fallback_binding_matches_existing_span() -> None:
    svc = RepoWikiService(RepoWikiConfig.model_validate({"project": {"root": "."}}))
    page = SimpleNamespace(page_id="manage", title="Manage", source_requirements=None)
    span = SimpleNamespace(file_path="app/manage.py", id=7)
    candidates = svc._fallback_candidates_from_repo_files(page, [span])
    assert len(candidates) == 1
    assert candidates[0].evidence_id == 7
    assert candidates[0].match_signals == ["repo_file_fallback"]


def test_fallback_binding_synthesizes_source_file(tmp_path: Path) -> None:
    (tmp_path / "config.py").write_text("DEBUG = True\n", encoding="utf-8")
    svc = RepoWikiService(RepoWikiConfig.model_validate({"project": {"root": str(tmp_path)}}))
    page = SimpleNamespace(page_id="config", title="Config", source_requirements=None)
    candidates = svc._fallback_candidates_from_repo_files(page, [])
    assert len(candidates) == 1
    assert candidates[0].span.file_path == "config.py"
    assert candidates[0].span.line_end == 1


def test_fallback_binding_ignores_index_without_tokens() -> None:
    svc = RepoWikiService(RepoWikiConfig.model_validate({"project": {"root": "."}}))
    page = SimpleNamespace(page_id="index", title="Overview", source_requirements=None)
    assert svc._fallback_candidates_from_repo_files(page, []) == []


def test_source_spans_emit_module_span_for_script() -> None:
    span = _extract_python(Path("config.py"), "# settings\nDEBUG = True\n")
    assert len(span) == 1
    assert span[0].symbol == "config"
    assert span[0].line_start == 2
    assert span[0].is_valid()


def test_flask_restful_surfaces_include_all_declared_verbs() -> None:
    from repo_wiki.scanner.multi_runtime_scanner_v3 import _extract_flask_api_surfaces

    surfaces = _extract_flask_api_surfaces([("routes.py", FLASK_USER_RESOURCE)])
    methods = {surface["method"] for surface in surfaces}
    assert {"GET", "POST", "PUT"}.issubset(methods)


def test_self_checkout_protection_only_matches_tracked_existing_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from repo_wiki.generator.io import is_protected_self_checkout_file

    (tmp_path / ".git").mkdir()
    (tmp_path / "repo_wiki/generator").mkdir(parents=True)
    (tmp_path / "repo_wiki/generator/io.py").write_text("", encoding="utf-8")
    tracked = tmp_path / "README.md"
    tracked.write_text("old\n", encoding="utf-8")
    import repo_wiki.generator.io as io_module

    monkeypatch.setitem(io_module._TRACKED_CACHE, tmp_path.resolve(), frozenset({"README.md"}))
    assert is_protected_self_checkout_file(tracked)
    assert not is_protected_self_checkout_file(tmp_path / "new.md")


@pytest.mark.asyncio
async def test_compose_non_transient_failure_returns_immediately() -> None:
    svc = RepoWikiService(RepoWikiConfig.model_validate({"project": {"root": "."}}))
    calls = 0

    async def fail(_input_data):  # noqa: ANN001
        nonlocal calls
        calls += 1
        raise ValueError("invalid prompt")

    job = {"attempt_no": 1, "page": SimpleNamespace(page_id="p", title="T"), "input_data": object()}
    result = await svc._compose_job_with_transient_retries(
        job, compose_once=fail, page_timeout_seconds=1, max_transient_retries=2
    )
    assert result["status"] == "error"
    assert "ValueError" in result["reason"]
    assert calls == 1


@pytest.mark.asyncio
async def test_compose_transient_failure_exhausts_retries() -> None:
    svc = RepoWikiService(RepoWikiConfig.model_validate({"project": {"root": "."}}))
    calls = 0

    async def disconnect(_input_data):  # noqa: ANN001
        nonlocal calls
        calls += 1
        raise ConnectionError("server disconnected")

    job = {"attempt_no": 1, "page": SimpleNamespace(page_id="p", title="T"), "input_data": object()}
    result = await svc._compose_job_with_transient_retries(
        job, compose_once=disconnect, page_timeout_seconds=1, max_transient_retries=1
    )
    assert result["status"] == "error"
    assert calls == 2
    assert "ConnectionError" in result["reason"]


def test_sanitize_accepts_file_uri_and_markdown_cite() -> None:
    svc = RepoWikiService(RepoWikiConfig.model_validate({"project": {"root": "."}}))
    content = "<cite>file:///tmp/src/app.py:1</cite> <cite>[app](file:///tmp/src/app.py#L1)</cite>"
    assert svc._sanitize_invalid_repository_cites(content, None) == content


def test_flask_surface_merge_adds_orphan_and_deduplicates() -> None:
    from repo_wiki.scanner.multi_runtime_scanner_v3 import _with_full_repo_flask_surfaces

    source = (
        """class Item(Resource):\n    def get(self): pass\napi.add_resource(Item, '/items')\n"""
    )
    merged = _with_full_repo_flask_surfaces({}, [("routes.py", source)])
    assert "routes.py" in merged
    assert merged["routes.py"]["api_surfaces"][0]["method"] == "GET"
    cached = {"routes.py": {"api_surfaces": merged["routes.py"]["api_surfaces"]}}
    again = _with_full_repo_flask_surfaces(cached, [("routes.py", source)])
    assert len(again["routes.py"]["api_surfaces"]) == 1


@pytest.mark.parametrize(
    ("path", "text"),
    [
        ("app.ts", "fetch('/api/items');\n"),
        ("main.go", "package main\nfunc main() {}\n"),
        ("openapi.json", '{"openapi":"3.0","paths":{"/items":{"get":{}}}}'),
        ("schema.prisma", "model User { id Int @id }\n"),
        ("Dockerfile", "FROM python:3.13\n"),
        ("docker-compose.yml", "services:\n  api:\n    image: app\n"),
    ],
)
def test_multi_runtime_scanner_handles_changed_file_types(path: str, text: str) -> None:
    from repo_wiki.scanner.multi_runtime_scanner_v3 import scan_single_file

    record = scan_single_file(Path(path), text)
    assert record.path == path
    assert record.content_sha256
    assert record.language


@pytest.mark.parametrize(
    "category",
    [WikiTaxonomyCategory.API_REFERENCE, WikiTaxonomyCategory.DATA_MODELS],
)
def test_fallback_markdown_covers_truthful_category_sections(
    category: WikiTaxonomyCategory,
) -> None:
    svc = RepoWikiService(RepoWikiConfig.model_validate({"project": {"root": "."}}))
    page = SimpleNamespace(
        title="Fallback",
        page_id="fallback",
        output_path="fallback.md",
        category=category,
        diagram_requirements={"required": False},
        source_requirements=None,
    )
    out = svc._fallback_markdown_for_failed_page(page, None)
    assert "Fallback" in out
    assert "## 详细组件分析" in out


def test_enforce_page_contract_adds_api_truth_markers() -> None:
    svc = RepoWikiService(RepoWikiConfig.model_validate({"project": {"root": "."}}))
    page = SimpleNamespace(
        title="API",
        page_id="api",
        output_path="api/API.md",
        category=WikiTaxonomyCategory.API_REFERENCE,
        diagram_requirements={"required": False},
    )
    out = svc._enforce_qoder_page_contract(
        page, "API text", None, False, SimpleNamespace(models=[])
    )
    assert "## API 分组" in out
    assert "API 证据状态" in out
    assert "## 目录" in out


def test_enforce_page_contract_adds_data_model_sections() -> None:
    svc = RepoWikiService(RepoWikiConfig.model_validate({"project": {"root": "."}}))
    page = SimpleNamespace(
        title="Models",
        page_id="models",
        output_path="models.md",
        category=WikiTaxonomyCategory.DATA_MODELS,
        diagram_requirements={"required": False},
    )
    out = svc._enforce_qoder_page_contract(
        page, "# Models\n\nBody", None, False, SimpleNamespace(models=[])
    )
    assert "## 核心实体族" in out
    assert "## 服务模型聚合" in out
    assert "## 数据库与迁移摘要" in out


def test_provider_disabled_reason_distinguishes_call_budget() -> None:
    svc = RepoWikiService(RepoWikiConfig.model_validate({"project": {"root": "."}}))
    assert "real-provider attempts" in svc._provider_disabled_reason(2, 3, 3)
    assert "consecutive failures" in svc._provider_disabled_reason(2, None, 1)


def test_summarize_evidence_for_fallback_deduplicates_and_truncates() -> None:
    svc = RepoWikiService(RepoWikiConfig.model_validate({"project": {"root": "."}}))
    span = SimpleNamespace(
        file_path="src/app.py", symbol="App", line_start=1, line_end=4, span_text="x " * 200
    )
    candidate = SimpleNamespace(span=span)
    result = svc._summarize_evidence_for_fallback(
        SimpleNamespace(candidates=[candidate, candidate])
    )
    assert result["files"] and len(result["files"]) == 1
    assert result["snippets"][0]["summary"].endswith("...")


def test_list_summary_preserves_items_and_anchors_before_first_section() -> None:
    svc = RepoWikiService(RepoWikiConfig.model_validate({"project": {"root": "."}}))
    span = SimpleNamespace(file_path="src/manage.py", line_start=2, line_end=8, symbol="main")
    binding = SimpleNamespace(candidates=[SimpleNamespace(span=span)])
    section = "## Commands\n- init\n- index\n- generate\n- verify"
    page = f"# Usage\n{section}"
    enriched = svc._enrich_list_heavy_prose(page, binding)
    assert enriched.startswith("# Usage\n")
    assert enriched.endswith(section)
    assert "`src/manage.py:2-8` (main)" in enriched
    assert svc._enrich_list_heavy_prose("", None) == ""
    assert svc._enrich_list_heavy_prose(enriched, binding) == enriched


def test_owner_hints_require_evidence_on_page_and_are_idempotent() -> None:
    svc = RepoWikiService(RepoWikiConfig.model_validate({"project": {"root": "."}}))
    context = SimpleNamespace(
        services=[
            None,
            {"service_id": "web", "file_path": "src/web.py"},
            {"name": "worker", "evidence_path": "src/worker.py"},
            {"id": "missing"},
        ]
    )
    page = "# Web\n<cite>src/web.py:1-4</cite>"
    result = svc._ensure_service_owner_hints(page, context)
    assert result.startswith(page)
    assert "`web` 归属" in result and "`src/web.py`" in result
    assert "worker" not in result and "missing" not in result
    assert svc._ensure_service_owner_hints(result, context) == result
    assert svc._ensure_service_owner_hints("# Other", context) == "# Other"


@pytest.mark.parametrize("inventory", ["{", "[]", '{"services":{}}'])
def test_invalid_inventory_does_not_invent_owner_warnings(tmp_path: Path, inventory: str) -> None:
    (tmp_path / "source-inventory.json").write_text(inventory, encoding="utf-8")
    assert _owner_unidentified_warnings(tmp_path) == []


def test_owner_warnings_filter_invalid_and_duplicate_services(tmp_path: Path) -> None:
    (tmp_path / "source-inventory.json").write_text(
        '{"services":[null,{}, {"name":" "},{"service_id":"web"},{"id":"web"}]}', encoding="utf-8"
    )
    assert _owner_unidentified_warnings(tmp_path) == [
        {"code": "UNIDENTIFIED_OWNER", "kind": "service", "identifier": "web"}
    ]


def test_flask_overlay_reconciles_converter_paths_and_preserves_cached_routes() -> None:
    from repo_wiki.scanner.multi_runtime_scanner_v3 import _with_full_repo_flask_surfaces

    source = """
@app.route("/items/<int:id>", methods=["get", "GET", "PATCH", "INVALID"])
def item(id): pass
@app.route("/health")
def health(): pass
"""
    cached = {
        "app.py": {
            "api_surfaces": [
                {"runtime": "python", "path": "/items/<int:id>", "method": "GET"},
                {"runtime": "python", "path": "/status", "method": "GET"},
            ]
        },
        "other.py": {"api_surfaces": []},
    }
    result = _with_full_repo_flask_surfaces(cached, [("app.py", source)])
    routes = result["app.py"]["api_surfaces"]
    assert sorted((item["method"], item["path"]) for item in routes) == [
        ("GET", "/health"),
        ("GET", "/items/<int:id>"),
        ("GET", "/status"),
        ("PATCH", "/items/<int:id>"),
    ]
    assert result["other.py"] == cached["other.py"]
    assert len(cached["app.py"]["api_surfaces"]) == 2


def test_python_module_span_distinguishes_blank_and_comment_only_files() -> None:
    path = Path("config.py")
    assert _extract_python(path, " \n\n") == []
    (span,) = _extract_python(path, "\n# configuration\n\n# defaults\n")
    assert span.citation() == "config.py:2-4"


def test_fallback_uses_only_sanitized_scoped_snapshot(tmp_path: Path) -> None:
    from repo_wiki.planner.schema import SourceRequirement
    from repo_wiki.scanner.repository_scanner import ScannedFile

    service = RepoWikiService(RepoWikiConfig.model_validate({"project": {"root": str(tmp_path)}}))
    (tmp_path / "app").mkdir()
    (tmp_path / "app/config.py").write_text("raw input", encoding="utf-8")
    page = SimpleNamespace(
        title="Config",
        page_id="config",
        source_requirements=SourceRequirement(files=["app/config.py"]),
    )
    outside = SimpleNamespace(file_path="elsewhere/config.py", id=1)
    assert not _within_evidence_roots("elsewhere/config.py", ["app/config.py"])
    assert not _within_evidence_roots("other/app/config.py", ["app/config.py"])
    assert not _within_evidence_roots("app/../app/config.py", ["app/config.py"])
    assert _within_evidence_roots(r"app\config.py", ["app/config.py"])
    assert not service._fallback_candidates_from_repo_files(page, [outside], [])
    snapshot = [
        ScannedFile(Path(".omx/config.py"), "scratch"),
        ScannedFile(Path("tests/config.py"), "test"),
        ScannedFile(Path("app/config.py"), "sanitized\n" * 100),
        ScannedFile(Path("app/config.py"), "\n"),
    ]
    candidates = service._fallback_candidates_from_repo_files(page, [outside], snapshot)
    assert len(candidates) == 1
    assert candidates[0].span.span_text.splitlines() == ["sanitized"] * 80
    assert candidates[0].span.line_end == 80
    page.source_requirements = None
    assert not service._fallback_candidates_from_repo_files(page, [], snapshot[:2])


def test_service_hints_match_only_the_cited_declaration(tmp_path: Path) -> None:
    from repo_wiki.generator.composer import ComposerContext

    service = RepoWikiService(RepoWikiConfig.model_validate({"project": {"root": str(tmp_path)}}))
    context = ComposerContext(
        "project",
        "python",
        "flask",
        str(tmp_path),
        services=[{"name": name, "evidence_path": "compose.yml"} for name in ("app", "worker")],
    )
    span = SimpleNamespace(
        file_path="compose.yml", line_start=1, line_end=3, span_text="services:\n  app:\n  worker:"
    )
    binding = SimpleNamespace(candidates=[SimpleNamespace(span=span)])
    page = "# Application\n<cite>compose.yml:2</cite>"
    result = service._ensure_service_owner_hints(page, context, binding)
    assert "`app` 归属" in result and "worker" not in result
    assert "file://compose.yml#L2" in result
    assert (
        service._ensure_service_owner_hints("unrelated-compose.yml", context, binding)
        == "unrelated-compose.yml"
    )
    assert (
        service._enrich_list_heavy_prose("# Test\n- a\n- b\n- c", None) == "# Test\n- a\n- b\n- c"
    )


def test_list_summary_uses_bound_docstring_and_skips_partial_definition(tmp_path: Path) -> None:
    service = RepoWikiService(RepoWikiConfig.model_validate({"project": {"root": str(tmp_path)}}))
    page = "# Worker\n- start\n- poll\n- stop"
    span = SimpleNamespace(
        file_path="worker.py",
        line_start=2,
        line_end=3,
        symbol="poll",
        span_text='def poll():\n    """Fetch pending jobs."""',
    )
    binding = SimpleNamespace(candidates=[SimpleNamespace(span=span)])
    enriched = service._enrich_list_heavy_prose(page, binding)
    assert "Fetch pending jobs." in enriched and "file://worker.py#L2-L3" in enriched
    span.span_text = "def poll("
    assert service._enrich_list_heavy_prose(page, binding) == page
