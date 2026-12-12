"""Production generate/verify contract with an offline OpenAI HTTP fixture."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import httpx
import pytest
from test_llm_preflight_gate import (
    DUMMY_KEY_ENV,
    HEALTHY_MARKDOWN,
    _write_sample_repo,
)
from test_llm_preflight_gate import (
    _hermetic_env as _hermetic_env,
)
from test_llm_preflight_gate import (
    _no_real_network as _no_real_network,
)
from typer.testing import CliRunner

from repo_wiki.cli import app


def test_cli_isolated_run_metadata_and_live_target_status(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = tmp_path / "source"
    repo.mkdir()
    _write_sample_repo(repo)
    source = repo / "src/app.py"
    source.write_text(
        source.read_text()
        .replace("class Item:", "class Item(BaseModel):")
        .replace(
            "from fastapi import FastAPI",
            "from fastapi import FastAPI\nfrom pydantic import BaseModel",
        ),
        encoding="utf-8",
    )
    (repo / "README.md").write_text(
        "# Sample Service\n\nRead the API at `/docs`, and configure a local `.env`.\n"
        "[Badge](https://github.com/acme/example-app/blob/main/docs/license)\n"
        "The source is `src/app.py`.\n",
        encoding="utf-8",
    )
    (repo / ".trellis").mkdir()
    (repo / ".trellis/notes.md").write_text("Example: `src/removed.py`\n")
    (repo / "pyproject.toml").write_text('[project.scripts]\nsample = "src.app:app"\n')

    def git(*args: str) -> None:
        subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)

    git("init", "-q")
    git("add", ".")
    git("-c", "user.name=Test", "-c", "user.email=test@example.test", "commit", "-qm", "source")
    output = repo / ".repo-agent-eval"
    output.mkdir()
    (output / "release-history.json").write_text("{}")
    monkeypatch.chdir(repo)
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("LLM_BASE_URL", "https://offline.example.test/v1")
    monkeypatch.setenv("LLM_API_KEY_ENV", DUMMY_KEY_ENV)
    monkeypatch.setenv("REPO_WIKI_QODER_LIKE_MIN_PAGES", "11")
    monkeypatch.setenv("REPO_WIKI_QODER_LIKE_MAX_PAGES", "11")
    calls: list[str] = []

    def offline_reply(_transport, request: httpx.Request) -> httpx.Response:
        assert request.url.host == "offline.example.test"
        calls.append(request.url.path)
        return httpx.Response(200, json={"choices": [{"message": {"content": HEALTHY_MARKDOWN}}]})

    async def offline_async_reply(transport, request: httpx.Request) -> httpx.Response:
        return offline_reply(transport, request)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", offline_reply)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", offline_async_reply)

    runner = CliRunner()

    def generate(out: Path, run_id: str, *, ci: bool = False) -> Path:
        run = out / "runs" / run_id
        args = ["generate", "--profile", "qoder-like", "--output", str(out), "--run-id", run_id]
        if ci:
            args.append("--ci")
        result = runner.invoke(app, args)
        expected_code = 0
        if ci:
            report_path = run / "reports/strict-verify-output.json"
            assert report_path.is_file(), (result.exception, result.output)
            report = json.loads(report_path.read_text())
            assert Path(report["verify_root"]) == run.resolve()
            expected_code = int(report["grade"] != "PASS")
        assert result.exit_code == expected_code, (result.exception, result.output)
        return run

    def strict_checks(out: Path, run: Path) -> dict:
        runner.invoke(app, ["verify", "--profile", "qoder-like", "--ci", "--output", str(out)])
        report = json.loads((run / "reports/strict-verify-output.json").read_text())
        return {entry["name"]: entry for entry in report["checks"]}

    run = generate(output, "contract")
    manifest = json.loads((run / "manifest.json").read_text())
    assert calls and set(calls) == {"/v1/chat/completions"}
    assert manifest["readiness_state"] == "READY"
    assert manifest["target_dirty"] is False
    assert manifest["metadata"]["llm_mode"] == "real"
    inventory = json.loads((run / "repowiki/zh/meta/source-inventory.json").read_text())
    assert any(item["path"] == "/health" for item in inventory["api_surfaces"])
    assert any(item["name"] == "Item" for item in inventory["data_models"])
    assert all(page["quality_state"] in {"PASS", "READY"} for page in manifest["page_registry"])

    checks = strict_checks(output, run)
    for name in (
        "qoder-manifest-readiness",
        "qoder-quality-artifacts",
        "qoder-unresolved-fact-conflicts",
        "qoder-critical-false-facts",
        "qoder-dirty-worktree",
        "qoder-stale-commit",
    ):
        assert checks[name]["status"] == "PASS", checks[name]

    external = tmp_path / "external"
    external_run = generate(external, "external-contract", ci=True)
    checks = strict_checks(external, external_run)
    assert checks["qoder-manifest-readiness"]["status"] == "PASS"
    assert checks["qoder-dirty-worktree"]["status"] == "PASS"

    external_manifest = external_run / "manifest.json"
    payload = json.loads(external_manifest.read_text())
    relative_payload = {
        **payload,
        "eval_root": ".",
        "candidate_repowiki_zh_root": "repowiki/zh",
        "candidate_content_root": "repowiki/zh/content",
        "candidate_meta_root": "repowiki/zh/meta",
    }
    external_manifest.write_text(json.dumps(relative_payload))
    assert strict_checks(external, external_run)["qoder-manifest-readiness"]["status"] == "PASS"

    wrong_root = repo / ".repo-agent-eval" / "runs" / external_run.name / "repowiki" / "zh"
    wrong_payload = {
        **payload,
        "candidate_repowiki_zh_root": str(wrong_root),
        "candidate_content_root": str(wrong_root / "content"),
        "candidate_meta_root": str(wrong_root / "meta"),
    }
    external_manifest.write_text(json.dumps(wrong_payload))
    assert strict_checks(external, external_run)["qoder-manifest-readiness"]["reason_code"] == (
        "QODER_MANIFEST_PATH_INVALID"
    )
    external_manifest.write_text(json.dumps(payload))

    source.write_text(source.read_text() + "\n# real working-tree change\n")
    assert strict_checks(external, external_run)["qoder-dirty-worktree"]["status"] == "FAIL"
    git("add", "src/app.py")
    git("-c", "user.name=Test", "-c", "user.email=test@example.test", "commit", "-qm", "change")
    assert strict_checks(external, external_run)["qoder-stale-commit"]["status"] == "FAIL"

    meta = external_run / "repowiki/zh/meta"
    (meta / "source-inventory.json").write_text("{}")
    assert strict_checks(external, external_run)["qoder-critical-false-facts"]["reason_code"] == (
        "QODER_REQUIRED_INVENTORY_MISSING"
    )
    quality_file = meta / "quality-report.json"
    quality = json.loads(quality_file.read_text())
    quality["page_quality"][0]["quality_state"] = "DEGRADED"
    quality_file.write_text(json.dumps(quality))
    assert strict_checks(external, external_run)["qoder-quality-artifacts"]["reason_code"] == (
        "QODER_PAGE_QUALITY_STATE_MISSING"
    )

    # Genuine stale source references still block strict verification.
    readme = repo / "README.md"
    readme.write_text(readme.read_text() + "\nThe removed code is in `src/removed.py`.\n")
    conflict_run = generate(external, "with-conflict")
    assert strict_checks(external, conflict_run)["qoder-unresolved-fact-conflicts"][
        "reason_code"
    ] == ("QODER_UNRESOLVED_FACT_CONFLICT")
