"""Selective composition, manual edits and cost accounting across complete runs."""

import hashlib
import json
import subprocess
from pathlib import Path

import pytest
from test_llm_preflight_gate import _FakeProvider
from typer.testing import CliRunner

from repo_wiki.cli import app
from repo_wiki.core.config import RepoWikiConfig
from repo_wiki.generator.manual_regions import write_generated_markdown
from repo_wiki.llm.models import ChatRequest
from repo_wiki.orchestration.eval_layout import get_eval_profile
from repo_wiki.orchestration.service import RepoWikiService
from repo_wiki.planner.schema import (
    SourceRequirement,
    WikiPagePlan,
    WikiPlanManifest,
    WikiTaxonomyCategory,
)
from repo_wiki.verifier.qoder_strict_verifier import QoderLikeVerifierService


def test_module_commit_invalidates_its_aggregate_and_preserves_other_page(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "source"
    root.mkdir()

    def git(*args: str) -> None:
        subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)

    git("init", "-q")
    for name in ("orders", "billing"):
        directory = root / "src" / name
        directory.mkdir(parents=True)
        (directory / "service.py").write_text("def total():\n    return 1\n")
    git("add", ".")
    git("-c", "user.name=test", "-c", "user.email=test@example.org", "commit", "-qm", "initial")
    output = tmp_path / "eval"
    profile = get_eval_profile("qoder-like").model_copy(update={"root": str(output)})
    service = RepoWikiService(RepoWikiConfig.model_validate({"project": {"root": str(root)}}))
    # Freeze the editorial plan and evidence ranking; exercise the scanner, module/file
    # index, composer, SQLite cache, content writer and reporting through generate().
    pages = [
        WikiPagePlan(
            page_id=name,
            title=name,
            category=WikiTaxonomyCategory.CORE_SERVICES,
            output_path=f"docs/modules/{name}.md",
            parent=None if name == "all" else "all",
            source_requirements=SourceRequirement(
                files=[] if name == "all" else [f"src/{name}/service.py"]
            ),
        )
        for name in ("all", "orders", "billing")
    ]
    monkeypatch.setattr(
        service, "_build_qoder_like_page_plan", lambda snapshot: WikiPlanManifest(pages=pages)
    )
    monkeypatch.setattr(service, "_bind_evidence_to_plan", lambda *args: {})
    requests = []

    class Provider(_FakeProvider):
        async def chat(self, request: ChatRequest):
            requests.append(request)
            return await super().chat(request)

    provider = Provider()
    summary = {"effective_provider": "fake-real", "mode": "real"}
    monkeypatch.setattr(
        service, "_resolve_qoder_like_llm", lambda: (provider, provider._config, summary.copy())
    )
    from repo_wiki.llm.preflight import PreflightResult

    probes = []

    def preflight(config, *, probe, **kwargs):
        probes.append(probe)
        return PreflightResult(probe_attempted=probe)

    monkeypatch.setattr("repo_wiki.llm.preflight.run_preflight", preflight)

    def generate(run: str):
        result = service.generate(profile, run)
        manifest_path = Path(result["manifest_path"])
        manifest = json.loads(manifest_path.read_text())
        report = manifest["stats"]["incremental"]
        assert report == json.loads(
            (manifest_path.parent / "reports/incremental-update.json").read_text()
        )
        content = Path(manifest["content_root"])
        files = {
            m["source_path"]: content / m["relative_path"]
            for m in manifest["stats"]["content_layout"]["path_mappings"]
        }
        return report, files

    _, cold = generate("run-1")
    assert len(requests) == 3
    manual = b"<!-- repo-wiki:manual:start -->\r\nKeep spacing.  \r\n<!-- repo-wiki:manual:end -->"
    orders = "docs/modules/orders.md"
    billing = "docs/modules/billing.md"
    cold[orders].write_bytes(cold[orders].read_bytes() + manual + b"\n")
    initial_hash = hashlib.sha256(cold[billing].read_bytes()).digest()
    warm, files = generate("run-2")
    assert len(requests) == 3 and probes == [True, False]
    assert warm["skipped_pages"] == ["all", "billing", "orders"]
    assert warm["cost_comparison"]["incremental_page_calls"] == 0
    assert manual in files[orders].read_bytes()

    (root / "src/orders/service.py").write_text("def total():\n    return 2\n")
    git("add", "src/orders/service.py")
    git("-c", "user.name=test", "-c", "user.email=test@example.org", "commit", "-qm", "orders")
    report, files = generate("run-3")
    assert len(requests) == 5 and probes[-2:] == [False, False]
    assert report["git_changed_files"] == report["changed_files"] == ["src/orders/service.py"]
    assert set(report["invalidated_pages"]) == {"all", "orders"}
    assert report["skipped_pages"] == ["billing"]
    assert manual in files[orders].read_bytes()
    assert hashlib.sha256(files[billing].read_bytes()).digest() == initial_hash
    monkeypatch.chdir(root)
    for cmd in ("cost-estimate", "improve-status"):
        result = CliRunner().invoke(app, [cmd, "--output", str(output)])
        assert result.exit_code == 0, result.output
        assert json.loads(result.stdout)["cost_comparison"] == report["cost_comparison"]
    files[orders].write_bytes(files[orders].read_bytes() + b"<!-- repo-wiki:manual:end -->")
    verification = QoderLikeVerifierService(output / "run-3").verify()
    assert (
        verification["exit_code"] == 1
        and "MANUAL_MARKER_INVALID" in verification["hard_gate_codes"]
    )


def test_manual_blocks_replace_slots_and_unpaired_input_survives(tmp_path: Path) -> None:
    page = tmp_path / "page.md"
    block = "<!-- repo-wiki:manual:start -->edited<!-- repo-wiki:manual:end -->"
    page.write_text("old\n" + block)
    write_generated_markdown(page, "new\n" + block.replace("edited", "default") + "\nend")
    assert page.read_text() == "new\n" + block + "\nend"
    page.write_text(block.split("edited")[0])
    original = page.read_bytes()
    with pytest.raises(ValueError, match="Unclosed"):
        write_generated_markdown(page, "new")
    assert page.read_bytes() == original


def test_knowledge_card_contract_uses_module_dependencies_and_zero_page_calls(
    tmp_path: Path,
) -> None:
    from repo_wiki.orchestration.generation_invalidation import finalize_knowledge_card_cache

    cache = tmp_path / "cache.sqlite"
    hashes = {"a.py": "1", "b.py": "1"}
    for run_number in range(1, 4):
        run = tmp_path / str(run_number)
        cards = run / "repowiki/knowledge/zh"
        cards.mkdir(parents=True)
        (cards / "_index.yaml").write_text("schema_version: 1\n")
        for module in ("a", "b"):
            directory = cards / module
            directory.mkdir()
            (directory / "_module.yaml").write_text(f"source_files: [{module}.py]")
            (directory / "overview.md").write_text(f"# {module}\n")
        if run_number == 3:
            hashes["a.py"] = "2"
        previous = tmp_path / str(run_number - 1)
        result = finalize_knowledge_card_cache(run, previous, hashes, cache, tmp_path)
        assert result is not None and result["llm_call_count"] == 0
        if run_number == 1:
            assert len(result["cache_misses"]) == 2
            (cards / "a/overview.md").write_text(
                "# a\n<!-- repo-wiki:manual:start -->edit<!-- repo-wiki:manual:end -->\n"
            )
        elif run_number == 2:
            assert len(result["cache_hits"]) == 2
        else:
            assert result["cache_hits"] == ["knowledge/b/overview.md"]
            assert result["cache_misses"] == ["knowledge/a/overview.md"]
            assert "manual:start -->edit" in (cards / "a/overview.md").read_text()
