"""Offline regressions for PR #138 accept: citations, false-facts, retries, Flask inventory."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from repo_wiki.core.config import RepoWikiConfig
from repo_wiki.orchestration.service import RepoWikiService
from repo_wiki.scanner.multi_runtime_scanner_v3 import (
    _extract_flask_api_surfaces,
    _with_full_repo_flask_surfaces,
)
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


def test_flask_restful_surfaces_include_converter_paths() -> None:
    surfaces = _extract_flask_api_surfaces([("src/routes/user.py", FLASK_USER_RESOURCE)])
    keys = {(s["method"], s["path"]) for s in surfaces}
    assert ("GET", "/user/<string:last_name>/<string:first_name>") in keys
    assert ("POST", "/user/<string:last_name>/<string:first_name>") in keys
    assert ("PUT", "/user/<string:last_name>/<string:first_name>") in keys


def test_full_repo_flask_overlay_replaces_python_surfaces() -> None:
    cached = {
        "src/routes/user.py": {
            "path": "src/routes/user.py",
            "services": [{"kind": "python_flask_app", "evidence_path": "src/server.py"}],
            "api_surfaces": [],
        }
    }
    out = _with_full_repo_flask_surfaces(cached, [("src/routes/user.py", FLASK_USER_RESOURCE)])
    surfaces = out["src/routes/user.py"]["api_surfaces"]
    assert any(s["method"] == "GET" and "last_name" in s["path"] for s in surfaces)


def test_false_facts_api_regex_keeps_flask_converter_segments() -> None:
    verifier = QoderLikeVerifierService.__new__(QoderLikeVerifierService)
    path = "/user/<string:last_name>/<string:first_name>"
    text = f"# API\n\n- GET {path}\n- POST {path}\n- PUT {path}\n"
    claims = verifier._iter_api_method_path_claims(text)
    assert ("GET", path) in claims
    assert ("POST", path) in claims
    assert ("PUT", path) in claims
    assert all(not c[1].endswith("/user/") or "<" in c[1] for c in claims)


def test_sanitize_strips_prose_cite_tags() -> None:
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
        "# T\n\n正文。<cite>用户提供的路由扫描结果：GET /user/</cite>\n"
        "更多。<cite>src/routes/user.py:10-20</cite>\n"
    )
    cleaned = svc._sanitize_invalid_repository_cites(dirty, binding)
    assert "用户提供的" not in cleaned
    assert "src/routes/user.py:10-20" in cleaned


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
