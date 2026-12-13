"""Regression tests for 2026-12-13 main@4620d1d morning acceptance failures."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from repo_wiki.adapter.service import AdapterService
from repo_wiki.core.config import RepoWikiConfig
from repo_wiki.generator.composer import create_composer
from repo_wiki.generator.contracts import module_document_contract
from repo_wiki.llm.config import LLMProviderConfig, resolve_llm_config
from repo_wiki.llm.providers import MockLLMProvider
from repo_wiki.scanner.repository_scanner import RepositoryScanner

REPO_ROOT = Path(__file__).resolve().parents[1]
_DECISION_SH = REPO_ROOT / "ci" / "scripts" / "decision.sh"


def _clear_llm_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in list(os.environ.keys()):
        if any(k in key for k in ["LLM_", "ANTHROPIC", "MINIMAX", "OPENAI", "APP_LLM"]):
            monkeypatch.delenv(key, raising=False)


class TestMinimaxKeyOnlyDefaults:
    """Only APP_LLM_MINIMAX_API_KEY set → working MiniMax-M3 defaults."""

    def test_key_only_defaults_to_minimax_m3_and_minimaxi_base_url(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _clear_llm_env(monkeypatch)
        monkeypatch.setenv("APP_LLM_MINIMAX_API_KEY", "test-minimax-key-not-real-0000")

        config, _warnings = resolve_llm_config(config={})

        assert config.provider == "minimax"
        assert config.api_key_env == "APP_LLM_MINIMAX_API_KEY"
        assert config.model == "MiniMax-M3"
        assert config.base_url == "https://api.minimaxi.com/v1"
        assert config.timeout >= 180.0
        assert config.max_tokens >= 16384

    def test_explicit_model_still_wins(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _clear_llm_env(monkeypatch)
        monkeypatch.setenv("APP_LLM_MINIMAX_API_KEY", "test-minimax-key-not-real-0000")
        monkeypatch.setenv("APP_LLM_MINIMAX_MODEL", "abab6-chat")

        config, _warnings = resolve_llm_config(config={})

        assert config.model == "abab6-chat"


class _NamedMockProvider(MockLLMProvider):
    @property
    def name(self) -> str:
        return self._config.provider


class TestReasoningModelOutputBudget:
    def test_minimax_m3_request_max_tokens_floor_allows_reasoning_and_content(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("REPO_WIKI_LLM_COMPOSER_MAX_TOKENS", raising=False)
        monkeypatch.delenv("REPO_WIKI_COMPACT_LLM_PROMPT", raising=False)
        llm_config = LLMProviderConfig(
            provider="minimax",
            model="MiniMax-M3",
            max_tokens=4096,  # legacy default that starved content
        )
        provider = _NamedMockProvider(config=llm_config)
        composer = create_composer(provider=provider, llm_config=llm_config)
        resolved = composer._resolve_request_max_tokens()
        # Reasoning models need headroom beyond 4096 so content is not empty.
        assert resolved >= 16384


class TestModuleDocPathMatchesGeneratedFile:
    def test_doc_path_uses_module_name_slug_not_full_path(self, tmp_path: Path) -> None:
        (tmp_path / "src").mkdir()
        (tmp_path / "src" / "config.py").write_text("DEBUG = True\n", encoding="utf-8")
        (tmp_path / "src" / "models").mkdir()
        (tmp_path / "src" / "models" / "user.py").write_text(
            "class User:\n    pass\n", encoding="utf-8"
        )

        cfg = RepoWikiConfig.model_validate({"project": {"root": str(tmp_path)}})
        snapshot = RepositoryScanner(cfg).scan()
        by_path = {m.path: m for m in snapshot.modules}

        # File module under src/ → name is basename; doc_path must match contract output
        file_mod = by_path.get("src/config.py") or next(
            (m for m in snapshot.modules if m.path.endswith("config.py")), None
        )
        assert file_mod is not None
        expected = module_document_contract(file_mod.name).output_path
        assert file_mod.doc_path == expected
        assert "src-" not in Path(file_mod.doc_path).name

        dir_mod = by_path.get("src/models") or next(
            (m for m in snapshot.modules if m.path.endswith("models")), None
        )
        if dir_mod is not None:
            assert dir_mod.doc_path == module_document_contract(dir_mod.name).output_path


class TestFlaskRestfulAddResource:
    def test_add_resource_routes_detected_with_resource_verbs(self, tmp_path: Path) -> None:
        routes = tmp_path / "src" / "routes"
        resources = tmp_path / "src" / "resources"
        routes.mkdir(parents=True)
        resources.mkdir(parents=True)
        (resources / "user.py").write_text(
            """
from flask_restful import Resource

class UserResource(Resource):
    def get(self, last_name, first_name):
        return {}
    def post(self, last_name, first_name):
        return {}
    def put(self, last_name, first_name):
        return {}
""".strip(),
            encoding="utf-8",
        )
        (routes / "user.py").write_text(
            """
from flask import Blueprint
from flask_restful import Api
from resources import UserResource

USER_BLUEPRINT = Blueprint("user", __name__)
Api(USER_BLUEPRINT).add_resource(
    UserResource, "/user/<string:last_name>/<string:first_name>"
)
""".strip(),
            encoding="utf-8",
        )

        cfg = RepoWikiConfig.model_validate({"project": {"root": str(tmp_path)}})
        endpoints = RepositoryScanner(cfg).scan().endpoints
        pairs = {(e.method, e.path) for e in endpoints}
        assert ("GET", "/user/<string:last_name>/<string:first_name>") in pairs
        assert ("POST", "/user/<string:last_name>/<string:first_name>") in pairs
        assert ("PUT", "/user/<string:last_name>/<string:first_name>") in pairs


class TestDecisionGateWithoutBc:
    def test_strict_rejects_low_score_even_without_bc(self, tmp_path: Path) -> None:
        if not shutil.which("bash"):
            pytest.skip("bash not available")
        v_path = tmp_path / "verify-result.json"
        c_path = tmp_path / "compare-result.json"
        v_path.write_text(
            json.dumps(
                {
                    "exit_code": 0,
                    "grade": "PASS",
                    "summary": {"hard_gate_failures": 0, "soft_gate_failures": 0},
                }
            ),
            encoding="utf-8",
        )
        c_path.write_text(json.dumps({"summary": {"overall_score": 0.84}}), encoding="utf-8")

        # Prepend a fake empty bin so `bc` is not found even if installed on the host.
        fake_bin = tmp_path / "nobc-bin"
        fake_bin.mkdir()
        env = os.environ.copy()
        env["PATH"] = f"{fake_bin}:{env.get('PATH', '')}"

        result = subprocess.run(
            [
                "bash",
                str(_DECISION_SH),
                "--profile",
                "strict",
                "--verify",
                str(v_path),
                "--compare",
                str(c_path),
                "--evidence",
                str(tmp_path),
            ],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            check=False,
            env=env,
        )
        assert result.returncode == 1, result.stdout + result.stderr
        assert "REJECTED" in result.stdout or "score" in result.stdout.lower()


class TestSelfRepoAndEggInfoHygiene:
    def test_egg_info_is_gitignored(self) -> None:
        ignore = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8")
        assert "egg-info" in ignore

    def test_adapter_skips_existing_agents_md_on_self_repo(self, tmp_path: Path) -> None:
        # Simulate tool source tree marker
        marker = tmp_path / "repo_wiki" / "adapter"
        marker.mkdir(parents=True)
        (marker / "service.py").write_text("# marker\n", encoding="utf-8")
        (tmp_path / "ai" / "source-of-truth").mkdir(parents=True)
        for name in (
            "repo-map.yaml",
            "module-index.yaml",
            "api-index.yaml",
            "data-models.yaml",
            "task-catalog.yaml",
        ):
            (tmp_path / "ai" / "source-of-truth" / name).write_text(
                "modules: []\n", encoding="utf-8"
            )

        original = "# Existing AGENTS\n\nDo not clobber.\n"
        agents = tmp_path / "AGENTS.md"
        agents.write_text(original, encoding="utf-8")

        result = AdapterService(tmp_path).sync()
        assert agents.read_text(encoding="utf-8") == original
        assert "AGENTS.md" in result.get("skipped_existing", []) or "AGENTS.md" not in result.get(
            "written_files", []
        )


class TestMinimaxOpenAICompatibleRouting:
    """api.minimaxi.com/v1 must use /chat/completions, not native chatcompletion_v2."""

    @pytest.mark.asyncio
    async def test_minimax_m3_default_base_url_posts_chat_completions(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from repo_wiki.llm.minimax import MinimaxProvider

        _clear_llm_env(monkeypatch)
        monkeypatch.setenv("APP_LLM_MINIMAX_API_KEY", "test-minimax-key-not-real-0000")
        cfg, _ = resolve_llm_config(config={})
        assert cfg.base_url == "https://api.minimaxi.com/v1"

        posted: dict[str, object] = {}

        class _FakeResponse:
            status_code = 200
            content = b"{}"

            def json(self):
                return {
                    "choices": [
                        {
                            "message": {
                                "content": "# Hello\n\nReal wiki prose.",
                                "role": "assistant",
                            },
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 20, "total_tokens": 30},
                }

        class _FakeClient:
            async def post(self, url, json=None):
                posted["url"] = url
                posted["json"] = json
                return _FakeResponse()

            async def aclose(self):
                return None

        provider = MinimaxProvider(cfg)
        provider._client = _FakeClient()  # type: ignore[assignment]
        from repo_wiki.llm.models import ChatMessage, ChatRequest

        resp = await provider.chat(
            ChatRequest(
                messages=[ChatMessage(role="user", content="hi")],
                model=cfg.model,
                max_tokens=cfg.max_tokens,
                temperature=0.1,
                timeout=cfg.timeout,
            )
        )
        assert posted["url"] == "/chat/completions"
        assert "chatcompletion_v2" not in str(posted["url"])
        assert "Real wiki prose" in (resp.content or "")
