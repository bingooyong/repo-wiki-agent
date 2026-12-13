"""Offline scanner regressions; run with python -m pytest tests/test_flask_route_inventory.py."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from repo_wiki.core.config import RepoWikiConfig
from repo_wiki.scanner.multi_runtime_scanner_v3 import (
    MultiRuntimeSourceScannerV3,
    _with_full_repo_flask_surfaces,
)
from repo_wiki.scanner.repository_scanner import RepositoryScanner


def _write(root: Path, files: dict[str, str]) -> RepoWikiConfig:
    for path, text in files.items():
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    return RepoWikiConfig.model_validate({"project": {"root": str(root)}})


def _routes(config: RepoWikiConfig, scanner: str) -> list[dict[str, Any]]:
    if scanner == "repository":
        return [endpoint.model_dump() for endpoint in RepositoryScanner(config).scan().endpoints]
    return MultiRuntimeSourceScannerV3(config).scan()["api_surfaces"]


SPLIT_FILES = {
    "src/resources/user.py": """
from flask_restful import Resource

class UserResource(Resource):
    def get(self): pass
    def post(self): pass
    def put(self): pass

class Unregistered(Resource):
    def delete(self): pass
""",
    "src/routes/user.py": """
from flask import Blueprint
from flask_restful import Api
from resources.user import UserResource

bp = Blueprint("users", __name__)
Api(bp).add_resource(
    UserResource,
    "/users",
    "/users/<string:last_name>/<string:first_name>",
    "/users",
    endpoint="user_endpoint",
    resource_class_kwargs={"url": "/not-a-route", "label": "ignored"},
)
""",
}


@pytest.mark.parametrize("scanner", ["repository", "v3"])
def test_split_resource_registration_options_and_duplicate_paths(
    tmp_path: Path, scanner: str
) -> None:
    routes = _routes(_write(tmp_path, SPLIT_FILES), scanner)
    expected = {
        (method, path)
        for method in ("GET", "POST", "PUT")
        for path in ("/users", "/users/<string:last_name>/<string:first_name>")
    }
    assert {(route["method"], route["path"]) for route in routes} == expected
    assert len(routes) == len(expected)
    assert {route["handler"] for route in routes} == {"UserResource"}
    assert {route.get("evidence_path", route.get("file_path")) for route in routes} == {
        "src/routes/user.py"
    }


@pytest.mark.parametrize("scanner", ["repository", "v3"])
def test_route_options_and_converter_parentheses_keep_exact_paths_and_handlers(
    tmp_path: Path, scanner: str
) -> None:
    config = _write(
        tmp_path,
        {
            "app.py": """
from flask import Flask, Blueprint
app = Flask(__name__)
bp = Blueprint("items", __name__)

@app.route("/health", endpoint="health_endpoint")
def health(): pass

@bp.route(
    '/items/<any("draft", "live"):state>',
    endpoint="item_endpoint", methods=("get", "GET", "PATCH", "INVALID"),
)
def item(state): pass

@app.route(rule="/status", strict_slashes=False)
def status(): pass
"""
        },
    )
    routes = _routes(config, scanner)
    assert {(route["method"], route["path"], route["handler"]) for route in routes} == {
        ("GET", "/health", "health"),
        ("GET", '/items/<any("draft", "live"):state>', "item"),
        ("PATCH", '/items/<any("draft", "live"):state>', "item"),
        ("GET", "/status", "status"),
    }
    assert len(routes) == 4


@pytest.mark.parametrize("scanner", ["repository", "v3"])
def test_import_aliases_do_not_mix_same_named_resource_methods(
    tmp_path: Path, scanner: str
) -> None:
    config = _write(
        tmp_path,
        {
            "src/users.py": "class Item(Resource):\n    def post(self): pass\n",
            "src/orders.py": "class Item(Resource):\n    def delete(self): pass\n",
            "src/routes.py": """
from .users import Item as UserItem
from . import orders
api.add_resource(UserItem, "/users", endpoint="user")
api.add_resource(orders.Item, "/orders", endpoint="order")
api.add_resource(ExternalResource, "/external", endpoint="external")
""",
        },
    )
    routes = _routes(config, scanner)
    assert {(route["method"], route["path"]) for route in routes} == {
        ("POST", "/users"),
        ("DELETE", "/orders"),
        ("GET", "/external"),
    }


@pytest.mark.parametrize("scanner", ["repository", "v3"])
def test_resource_options_and_strings_are_not_route_arguments(tmp_path: Path, scanner: str) -> None:
    config = _write(
        tmp_path,
        {
            "app.py": """
class Item(Resource):
    def get(self): pass
    def post(self): pass

api.add_resource(Item, '/items/<any("a", "b"):kind>', methods=["POST"],
                 endpoint="/not-an-endpoint-path", resource_class_args=("/ignored",))
# api.add_resource(Item, "/comment")
example = "api.add_resource(Item, '/documentation')"
"""
        },
    )
    routes = _routes(config, scanner)
    assert [(route["method"], route["path"]) for route in routes] == [
        ("POST", '/items/<any("a", "b"):kind>')
    ]


@pytest.mark.parametrize("scanner", ["repository", "v3"])
def test_resource_reexports_and_inherited_methods(tmp_path: Path, scanner: str) -> None:
    config = _write(
        tmp_path,
        {
            "src/resources/base.py": "class Base(Resource):\n    def get(self): pass\n",
            "src/resources/item.py": (
                "from .base import Base\nclass Item(Base):\n    def post(self): pass\n"
            ),
            "src/resources/__init__.py": "from .item import Item as ExportedItem\n",
            "src/routes.py": (
                "from resources import ExportedItem as RegisteredItem\n"
                "api.add_resource(RegisteredItem, '/items', endpoint='items')\n"
            ),
        },
    )
    routes = _routes(config, scanner)
    assert {(route["method"], route["path"]) for route in routes} == {
        ("GET", "/items"),
        ("POST", "/items"),
    }


@pytest.mark.parametrize("scanner", ["repository", "v3"])
def test_duplicate_registration_paths_keep_each_evidence_file(tmp_path: Path, scanner: str) -> None:
    registration = "api.add_resource(Item, '/items', endpoint='items')\n"
    config = _write(
        tmp_path,
        {
            "resources.py": "class Item(Resource):\n    def get(self): pass\n",
            "first.py": "from resources import Item\n" + registration * 2,
            "second.py": "from resources import Item\n" + registration,
        },
    )
    routes = _routes(config, scanner)
    assert len(routes) == 2
    assert {route.get("evidence_path", route.get("file_path")) for route in routes} == {
        "first.py",
        "second.py",
    }


def test_v3_incremental_registration_rechecks_unchanged_files(tmp_path: Path) -> None:
    config = _write(tmp_path, SPLIT_FILES)
    scanner = MultiRuntimeSourceScannerV3(config)
    first = scanner.scan()
    assert {route["method"] for route in first["api_surfaces"]} == {"GET", "POST", "PUT"}
    (tmp_path / "src/resources/user.py").write_text(
        "class UserResource(Resource):\n    def get(self): pass\n    def delete(self): pass\n",
        encoding="utf-8",
    )
    second = scanner.scan()
    assert {route["method"] for route in second["api_surfaces"]} == {"GET", "DELETE"}
    assert len(second["api_surfaces"]) == 4
    assert second["scanner"]["stats"]["files_cached"] == 1
    assert second["scanner"]["stats"]["files_rescanned"] == 1
    assert scanner.scan(incremental=False)["api_surfaces"] == second["api_surfaces"]


def test_flask_overlay_preserves_unrelated_cached_converter_route() -> None:
    existing = {"runtime": "python", "method": "GET", "path": "/legacy/<int:id>"}
    cached = {"app.py": {"api_surfaces": [existing]}}
    merged = _with_full_repo_flask_surfaces(
        cached, [("app.py", '@app.route("/health")\ndef health(): pass\n')]
    )
    assert merged["app.py"]["api_surfaces"] == [
        existing,
        {
            "runtime": "python",
            "method": "GET",
            "path": "/health",
            "handler": "health",
            "evidence_path": "app.py",
            "file_path": "app.py",
        },
    ]
    assert cached == {"app.py": {"api_surfaces": [existing]}}


@pytest.mark.parametrize("scanner", ["repository", "v3"])
def test_scanner_cli_reproduction_uses_public_scan_entrypoints(
    tmp_path: Path, scanner: str
) -> None:
    """Fresh-process reproduction needs no Flask installation, key, or LLM call."""
    _write(tmp_path, SPLIT_FILES)
    script = """
import json
import sys
from repo_wiki.core.config import RepoWikiConfig
from repo_wiki.scanner.repository_scanner import RepositoryScanner
from repo_wiki.scanner.multi_runtime_scanner_v3 import MultiRuntimeSourceScannerV3
config = RepoWikiConfig.model_validate({"project": {"root": sys.argv[1]}})
if sys.argv[2] == "repository":
    routes = [e.model_dump() for e in RepositoryScanner(config).scan().endpoints]
else:
    routes = MultiRuntimeSourceScannerV3(config).scan(persist_state=False)["api_surfaces"]
print(json.dumps(sorted((r["method"], r["path"]) for r in routes)))
"""
    result = subprocess.run(
        [sys.executable, "-c", script, str(tmp_path), scanner],
        cwd=Path(__file__).resolve().parents[1],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert json.loads(result.stdout) == sorted(
        [method, path]
        for method in ("GET", "POST", "PUT")
        for path in ("/users", "/users/<string:last_name>/<string:first_name>")
    )


def test_split_resource_citations_preserve_the_multiline_registration(tmp_path: Path) -> None:
    _write(tmp_path, SPLIT_FILES)
    config = RepoWikiConfig.model_validate({"project": {"root": str(tmp_path)}})
    endpoints = RepositoryScanner(config).scan().endpoints
    assert len(endpoints) == 6
    for endpoint in endpoints:
        lines = (tmp_path / endpoint.file_path).read_text().splitlines()
        assert 1 <= endpoint.line_number <= endpoint.line_end <= len(lines)
        assert "add_resource(" in lines[endpoint.line_number - 1]
        assert lines[endpoint.line_end - 1].strip() == ")"
        assert endpoint.path in "\n".join(lines[endpoint.line_number - 1 : endpoint.line_end])
