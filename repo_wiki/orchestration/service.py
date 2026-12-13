from __future__ import annotations

import asyncio
import hashlib
import importlib.resources
import json
import math
import os
import re
import sqlite3
import time
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Any

from repo_wiki.adapter.service import AdapterService
from repo_wiki.core.config import RepoWikiConfig
from repo_wiki.core.errors import ErrorCategory, RepoWikiError
from repo_wiki.core.logging import info
from repo_wiki.core.runtime import bootstrap
from repo_wiki.generator.contracts import (
    CORE_DOCUMENT_CONTRACTS,
    SECTION_DEFINITIONS,
    get_canonical_slug,
)
from repo_wiki.generator.engine import GenerationConfig, GenerationEngine
from repo_wiki.generator.io import read_json, read_text, read_yamlish
from repo_wiki.graph.service import build_graph_artifacts
from repo_wiki.indexer.indexing import SemanticIndexer
from repo_wiki.orchestration.runtime_store import (
    DocHierarchyRecord,
    SectionRegistryRecord,
    create_runtime_store,
)
from repo_wiki.retrieval.service import RetrievalService
from repo_wiki.scanner.artifacts import has_frontend_wiki_surface, write_source_of_truth
from repo_wiki.scanner.repository_scanner import RepositoryScanner, ScannedFile
from repo_wiki.verifier.service import VerifierService

if TYPE_CHECKING:
    from repo_wiki.evidence.ranking import PageEvidenceBinding
    from repo_wiki.llm.config import LLMProviderConfig
    from repo_wiki.orchestration.runtime_store import EvidenceSpanRecord


def _packaged_template_root() -> Path:
    """Templates shipped with the installed repo_wiki package (not site-packages/templates)."""
    resource = importlib.resources.files("repo_wiki").joinpath("templates")
    return Path(str(resource))


class RepoWikiService:
    _LOCAL_LINK_PATTERN = re.compile(r"\[[^\]\n]+\]\(([^)\n]+)\)")
    _CITE_PATTERN = re.compile(r"<cite>[^<]+</cite>")
    _HEADING_L2_PATTERN = re.compile(r"^##\s+(.+)$", re.MULTILINE)

    def __init__(self, config: RepoWikiConfig) -> None:
        self.config = config
        self.root = Path(config.project.root).resolve()

    def init(self) -> dict[str, Any]:
        stage = StageTimer()
        boot = bootstrap(self.config)

        stage.start("scan")
        scanner = RepositoryScanner(self.config)
        snapshot = scanner.scan()
        stage.stop("scan")

        stage.start("source_of_truth")
        source_paths = write_source_of_truth(self.root, snapshot)
        stage.stop("source_of_truth")

        stage.start("index")
        indexer = SemanticIndexer(self.root, self.config)
        indexing_result = indexer.rebuild(snapshot)
        stage.stop("index")

        stage.start("graph")
        graph_result = build_graph_artifacts(self.root, snapshot)
        stage.stop("graph")

        stage.start("retrieval")
        retrieval = RetrievalService(self.root, self.config)
        retrieval_candidates = retrieval.build_retrieval_candidates(
            [module.name for module in snapshot.modules]
        )
        stage.stop("retrieval")

        stage.start("generate")
        generation = self._generation_engine()
        generated = generation.generate_full()
        stage.stop("generate")

        stage.start("sync")
        sync_result = AdapterService(self.root).sync()
        stage.stop("sync")

        stage.start("runtime_sync")
        runtime_sync = self._sync_runtime_store()
        stage.stop("runtime_sync")

        return {
            "warnings": boot.warnings,
            "scan": {
                "modules": len(snapshot.modules),
                "endpoints": len(snapshot.endpoints),
                "data_models": len(snapshot.data_models),
                "security_warnings": len(scanner.last_security_warnings),
            },
            "source_of_truth": {key: str(path) for key, path in source_paths.items()},
            "index": {
                "indexed_files": indexing_result.indexed_files,
                "changed_files": indexing_result.changed_files,
                "deleted_files": indexing_result.deleted_files,
                "exports": indexing_result.exported,
            },
            "graph": graph_result,
            "retrieval": {"candidates_path": str(retrieval_candidates)},
            "generate": {
                "written_files": generated.written_files,
                "cache_hits": generated.cache_hits,
                "cache_misses": generated.cache_misses,
            },
            "sync": sync_result,
            "runtime_sync": runtime_sync,
            "timings": stage.timings,
        }

    def index(self) -> dict[str, Any]:
        stage = StageTimer()
        bootstrap(self.config)

        stage.start("scan")
        scanner = RepositoryScanner(self.config)
        snapshot = scanner.scan()
        stage.stop("scan")

        stage.start("source_of_truth")
        source_paths = write_source_of_truth(self.root, snapshot)
        stage.stop("source_of_truth")

        stage.start("index")
        indexer = SemanticIndexer(self.root, self.config)
        indexing_result = indexer.rebuild(snapshot)
        stage.stop("index")

        stage.start("graph")
        graph_result = build_graph_artifacts(self.root, snapshot)
        stage.stop("graph")

        stage.start("retrieval")
        retrieval = RetrievalService(self.root, self.config)
        retrieval_candidates = retrieval.build_retrieval_candidates(
            [module.name for module in snapshot.modules]
        )
        stage.stop("retrieval")

        stage.start("runtime_sync")
        runtime_sync = self._sync_runtime_store()
        stage.stop("runtime_sync")

        return {
            "scan": {
                "modules": len(snapshot.modules),
                "endpoints": len(snapshot.endpoints),
                "data_models": len(snapshot.data_models),
                "security_warnings": len(scanner.last_security_warnings),
            },
            "source_of_truth": {key: str(path) for key, path in source_paths.items()},
            "index": {
                "indexed_files": indexing_result.indexed_files,
                "changed_files": indexing_result.changed_files,
                "deleted_files": indexing_result.deleted_files,
                "exports": indexing_result.exported,
            },
            "graph": graph_result,
            "retrieval": {"candidates_path": str(retrieval_candidates)},
            "runtime_sync": runtime_sync,
            "timings": stage.timings,
        }

    def update(self) -> dict[str, Any]:
        stage = StageTimer()
        bootstrap(self.config)

        stage.start("impact")
        retrieval = RetrievalService(self.root, self.config)
        impact = retrieval.analyze_incremental_impact()
        stage.stop("impact")

        stage.start("scan")
        scanner = RepositoryScanner(self.config)
        snapshot = scanner.scan()
        stage.stop("scan")

        stage.start("source_of_truth")
        source_paths = write_source_of_truth(self.root, snapshot)
        stage.stop("source_of_truth")

        stage.start("index")
        indexer = SemanticIndexer(self.root, self.config)
        indexing_result = indexer.rebuild(snapshot)
        stage.stop("index")

        stage.start("graph")
        graph_result = build_graph_artifacts(self.root, snapshot)
        stage.stop("graph")

        stage.start("retrieval")
        retrieval_candidates = retrieval.build_retrieval_candidates(
            [module.name for module in snapshot.modules]
        )
        stage.stop("retrieval")

        stage.start("generate")
        generator = self._generation_engine()
        if impact.global_doc_regeneration_triggers or not impact.impacted_modules:
            generation_result = generator.generate_full()
            generation_mode = "full"
        else:
            generation_result = generator.generate_incremental(impact.impacted_modules)
            generation_mode = "incremental"
        stage.stop("generate")

        stage.start("sync")
        sync_result = AdapterService(self.root).sync()
        stage.stop("sync")

        stage.start("runtime_sync")
        runtime_sync = self._sync_runtime_store()
        stage.stop("runtime_sync")

        return {
            "impact": impact.to_dict(),
            "scan": {
                "modules": len(snapshot.modules),
                "endpoints": len(snapshot.endpoints),
                "data_models": len(snapshot.data_models),
                "security_warnings": len(scanner.last_security_warnings),
            },
            "source_of_truth": {key: str(path) for key, path in source_paths.items()},
            "index": {
                "indexed_files": indexing_result.indexed_files,
                "changed_files": indexing_result.changed_files,
                "deleted_files": indexing_result.deleted_files,
                "exports": indexing_result.exported,
            },
            "graph": graph_result,
            "retrieval": {"candidates_path": str(retrieval_candidates)},
            "generate": {
                "mode": generation_mode,
                "written_files": generation_result.written_files,
                "cache_hits": generation_result.cache_hits,
                "cache_misses": generation_result.cache_misses,
            },
            "sync": sync_result,
            "runtime_sync": runtime_sync,
            "timings": stage.timings,
        }

    def sync(self) -> dict[str, Any]:
        bootstrap(self.config)
        return AdapterService(self.root).sync()

    def generate(
        self,
        eval_profile: Any = None,
        run_id: str | None = None,
    ) -> dict[str, Any]:
        """Generate wiki content with optional eval profile.

        Args:
            eval_profile: Optional EvalOutputProfile for qoder-like output
            run_id: Optional run identifier

        Returns:
            Generation result with file counts and manifest path
        """
        from repo_wiki.orchestration.content_layout_writer import (
            build_navigation_tree,
            compute_stable_slug,
        )
        from repo_wiki.orchestration.eval_layout import (
            generate_manifest,
            get_eval_profile,
            resolve_revision_with_fallback,
            write_manifest,
        )

        stage = StageTimer()

        # Resolve profile
        if eval_profile is None:
            eval_profile = get_eval_profile("default")
        eval_profile = eval_profile.resolve_root(self.root)

        # Generate run_id if not provided
        if run_id is None:
            run_id = f"run-{int(time.time() * 1000)}"

        if eval_profile.content_subdir:
            return self._generate_isolated_eval(eval_profile=eval_profile, run_id=run_id)

        bootstrap(self.config)

        # Resolve target repository revision (git first, hash fallback)
        target_git_commit, target_revision_source = resolve_revision_with_fallback(self.root)

        stage.start("scan")
        scanner = RepositoryScanner(self.config)
        snapshot = scanner.scan()
        stage.stop("scan")

        stage.start("source_of_truth")
        source_paths = write_source_of_truth(self.root, snapshot)
        stage.stop("source_of_truth")

        stage.start("generate")
        generator = self._generation_engine()
        generation_result = generator.generate_full()
        stage.stop("generate")

        # Write manifest for eval profiles
        manifest_path = None
        if eval_profile.name != "default":
            output_dir = eval_profile.get_run_dir(run_id)
            content_dir = eval_profile.get_content_dir(run_id)

            # Build navigation tree from generated files
            written_files = generation_result.written_files
            navigation_tree = build_navigation_tree(written_files, content_dir)

            # Build page registry
            page_registry = []
            for file_path in written_files:
                if file_path.endswith(".md"):
                    slug = compute_stable_slug(Path(file_path).stem)
                    page_registry.append(
                        {
                            "path": file_path,
                            "slug": slug,
                            "type": "markdown",
                        }
                    )

            manifest = generate_manifest(
                run_id=run_id,
                profile=eval_profile,
                target_repo=str(self.root),
                output_dir=output_dir,
                stats={
                    "files_written": generation_result.written_files,
                    "cache_hits": generation_result.cache_hits,
                    "cache_misses": generation_result.cache_misses,
                },
                navigation_tree=navigation_tree,
                page_registry=page_registry,
                target_git_commit=target_git_commit,
                wiki_git_commit=target_git_commit,  # Wiki and target are same at generation
                target_revision_source=target_revision_source,
                wiki_revision_source=target_revision_source,
                content_root=str(content_dir),
                runtime_root=str(self.root / ".repo-wiki"),
            )
            manifest_path = write_manifest(manifest, output_dir)

        stage.start("runtime_sync")
        runtime_sync = self._sync_runtime_store()
        stage.stop("runtime_sync")

        return {
            "scan": {
                "modules": len(snapshot.modules),
                "endpoints": len(snapshot.endpoints),
                "data_models": len(snapshot.data_models),
            },
            "source_of_truth": {key: str(path) for key, path in source_paths.items()},
            "generate": {
                "profile": eval_profile.name,
                "run_id": run_id,
                "written_files": generation_result.written_files,
                "cache_hits": generation_result.cache_hits,
                "cache_misses": generation_result.cache_misses,
            },
            "manifest_path": str(manifest_path) if manifest_path else None,
            "runtime_sync": runtime_sync,
            "timings": stage.timings,
        }

    def _generate_isolated_eval(self, eval_profile: Any, run_id: str) -> dict[str, Any]:
        """Generate qoder-like eval output without mutating target docs/runtime dirs."""
        from repo_wiki.orchestration.content_layout_writer import (
            ContentLayoutWriter,
            build_navigation_tree,
        )
        from repo_wiki.orchestration.eval_layout import (
            generate_manifest,
            get_git_commit_full,
            is_git_dirty,
            resolve_revision_with_fallback,
            write_manifest,
        )

        stage = StageTimer()
        if not self.root.exists() or not self.root.is_dir():
            raise RepoWikiError(
                "Project root does not exist or is not a directory.",
                ErrorCategory.BOOTSTRAP,
                {"root": str(self.root)},
            )

        # Preflight before scan/plan/compose: a bad endpoint, credential or proxy env
        # must abort here, not after every page has been written as fallback.
        output_dir = eval_profile.get_run_dir(run_id)
        warm_cache = self._resolve_composer_cache_path(output_dir).is_file()
        llm_bundle, preflight = self._preflight_qoder_like_llm(probe=not warm_cache)

        target_head_before = get_git_commit_full(self.root)
        target_git_commit, target_revision_source = resolve_revision_with_fallback(self.root)
        target_dirty = is_git_dirty(self.root, isolated_output=Path(eval_profile.root))
        info(f"qoder-like generation started run_id={run_id} root={self.root}")

        info("stage scan started")
        stage.start("scan")
        from repo_wiki.scanner.multi_runtime_scanner_v3 import MultiRuntimeSourceScannerV3

        scanner = RepositoryScanner(self.config)
        snapshot, scanned_files = scanner.scan_with_files()
        source_inventory = MultiRuntimeSourceScannerV3(self.config).scan(
            incremental=False, persist_state=False
        )
        source_hashes = {
            item.path.as_posix(): hashlib.sha256(item.text.encode()).hexdigest()
            for item in scanned_files
        }
        stage.stop("scan")
        info(
            "stage scan completed "
            f"modules={len(snapshot.modules)} endpoints={len(snapshot.endpoints)} "
            f"data_models={len(snapshot.data_models)} elapsed={stage.timings.get('scan')}s"
        )

        info("stage plan started")
        stage.start("plan")
        plan = self._build_qoder_like_page_plan(snapshot)
        stage.stop("plan")
        info(
            f"stage plan completed planned_pages={len(plan.pages)} elapsed={stage.timings.get('plan')}s"
        )

        info("stage evidence started")
        stage.start("evidence")
        evidence_spans = self._extract_evidence_spans(scanned_files)
        evidence_bindings = self._bind_evidence_to_plan(plan, evidence_spans, scanned_files)
        stage.stop("evidence")
        info(
            "stage evidence completed "
            f"spans={len(evidence_spans)} bound_pages={len(evidence_bindings)} "
            f"elapsed={stage.timings.get('evidence')}s"
        )

        info("stage compose started")
        stage.start("compose")
        writer = ContentLayoutWriter(
            profile=eval_profile, run_id=run_id, plan=plan, source_root=self.root
        )
        output_dir = writer.run_dir
        content_dir = writer.content_dir
        composition = asyncio.run(
            self._compose_qoder_like_pages(
                plan=plan,
                evidence_bindings=evidence_bindings,
                snapshot=snapshot,
                output_dir=output_dir,
                llm_bundle=llm_bundle,
                preflight=preflight,
                source_hashes=source_hashes,
                services=source_inventory.get("services", []),
            )
        )
        stage.stop("compose")
        info(
            "stage compose completed "
            f"pages={len(composition['pages'])} llm_calls={composition['llm'].get('llm_call_count')} "
            f"fallback_pages={composition['llm'].get('fallback_page_count')} elapsed={stage.timings.get('compose')}s"
        )

        info("stage content started")
        stage.start("content")
        plan_md_paths = {
            page.output_path for page in plan.pages if page.output_path.endswith(".md")
        }
        selected_paths = writer.load_selected_paths_from_sqlite(
            self.root / ".repo-wiki" / "index" / "runtime.sqlite3",
            project_root=self.root,
        )
        overlap = selected_paths & plan_md_paths if selected_paths else set()
        if not selected_paths or not overlap:
            # Empty DB, or nothing in common after normalizing absolute sqlite paths to relative.
            selected_paths = plan_md_paths
        elif len(overlap) < len(plan_md_paths):
            # Runtime doc_hierarchy lists existing docs (often docs/*.md, docs/modules/*.md).
            # Qoder-like plans target docs/pages/** — partial accidental overlap must not
            # suppress most composed pages.
            selected_paths = plan_md_paths
        else:
            selected_paths = overlap
        from repo_wiki.orchestration.generation_invalidation import incremental_run_report
        from repo_wiki.orchestration.latest_run_selector import discover_runs

        prior = [
            (rid, directory, data)
            for rid, directory, data in discover_runs(Path(eval_profile.root))
            if data.get("target_repo") == str(self.root)
            and data.get("profile") == eval_profile.name
        ]
        baseline = max(prior, key=lambda item: (item[1] == output_dir, item[0]), default=None)
        previous_pages: dict[str, Path] = {}
        previous = baseline[2] if baseline else {}
        if baseline:
            old_content = eval_profile.get_content_dir(baseline[1].name).resolve()
            for item in (
                previous.get("stats", {}).get("content_layout", {}).get("path_mappings", [])
            ):
                path = (old_content / item["relative_path"]).resolve()
                if path.is_relative_to(old_content):
                    previous_pages[item["source_path"]] = path
        written_content, content_stats = writer.write_markdown_pages(
            composition["pages"],
            selected_source_paths=selected_paths,
            previous_pages=previous_pages,
        )
        navigation_tree = build_navigation_tree(written_content, content_dir)
        from repo_wiki.evidence.ranking import _evidence_roots_for_non_service_page

        page_registry = self._attach_page_generation_modes(
            writer.build_page_registry(written_content),
            composition=composition,
            content_stats=content_stats,
            workspace_root=self.root,
            evidence_roots_by_source={
                page.output_path: _evidence_roots_for_non_service_page(page) for page in plan.pages
            },
            evidence_spans_by_source={
                page.output_path: [
                    {
                        "path": candidate.span.file_path,
                        "line_start": candidate.span.line_start,
                        "line_end": candidate.span.line_end,
                    }
                    for candidate in evidence_bindings[page.page_id].candidates
                ]
                for page in plan.pages
                if page.page_id in evidence_bindings
            },
        )
        stage.stop("content")
        info(
            f"stage content completed files={len(written_content)} elapsed={stage.timings.get('content')}s"
        )

        stage.start("knowledge")
        from repo_wiki.knowledge_cards import export_knowledge_cards

        knowledge_result = export_knowledge_cards(
            self.root,
            snapshot,
            scanned_files,
            output_dir,
            commit=target_git_commit,
        )
        stage.stop("knowledge")
        info(
            "stage knowledge completed "
            f"modules={knowledge_result['module_count']} cards={knowledge_result['card_count']} "
            f"elapsed={stage.timings.get('knowledge')}s"
        )

        info("stage manifest started")
        stage.start("manifest")
        repowiki_meta_dir = output_dir / "repowiki" / "zh" / "meta"
        reports_dir = output_dir / "reports"
        repowiki_meta_dir.mkdir(parents=True, exist_ok=True)
        reports_dir.mkdir(parents=True, exist_ok=True)
        incremental = incremental_run_report(self.root, previous, source_hashes, composition)
        from repo_wiki.orchestration.generation_invalidation import finalize_knowledge_card_cache

        card_cache = finalize_knowledge_card_cache(
            output_dir,
            baseline[1] if baseline else None,
            source_hashes,
            self._resolve_composer_cache_path(output_dir),
            self.root,
        )
        if card_cache is not None:
            incremental["knowledge_cards"] = card_cache
        from repo_wiki.generator.io import write_json

        write_json(reports_dir / "incremental-update.json", incremental)
        navigation_json = repowiki_meta_dir / "navigation.json"
        navigation_json.write_text(
            json.dumps(
                {
                    "schema_version": "repo_agent.navigation/1.0",
                    "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    "navigation_tree": navigation_tree,
                    "reading_paths": content_stats["reading_paths"],
                    "taxonomy_version": "qoder-like-zh/1.0",
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        from repo_wiki.orchestration.quality_artifacts import (
            write_generation_conflict_artifacts,
            write_generation_quality_artifacts,
        )

        conflict_artifact_paths = write_generation_conflict_artifacts(
            config=self.config,
            repo_root=self.root,
            meta_dir=repowiki_meta_dir,
            reports_dir=reports_dir,
            persist_scanner_cache=False,
            source_inventory=source_inventory,
        )
        quality_artifact_paths = write_generation_quality_artifacts(
            meta_dir=repowiki_meta_dir,
            run_id=run_id,
            profile_name=eval_profile.name,
            content_dir=content_dir,
            plan_pages=list(plan.pages),
            written_files=written_content,
            content_stats=content_stats,
            composition_page_metadata=composition["page_metadata"],
            failed_pages=composition["failed_pages"],
            quality_warnings=composition["quality_warnings"],
            llm_summary=composition["llm"],
            manifest_page_registry=page_registry,
        )
        from repo_wiki.orchestration.hallucination_risk import build_quality_summary

        # Hallucination-risk summary: composer confidence signals + the citation
        # measurements already attached to the final written pages (no second parse).
        # Verification has not run yet at manifest time, so HARD citation codes are
        # empty here; the publisher re-checks them from the strict verify reports.
        quality_summary = build_quality_summary(
            page_registry=page_registry,
            page_metadata=composition["page_metadata"],
            failed_pages=composition["failed_pages"],
            workspace_root=self.root,
        )
        info(
            "hallucination risk summary "
            f"level={quality_summary['hallucination_risk']} "
            f"pages={quality_summary['page_count']} "
            f"low_confidence={quality_summary['low_confidence_page_count']} "
            f"uncertainty={quality_summary['uncertainty_page_count']} "
            f"rejected={quality_summary['rejected_page_count']} "
            f"scratch={quality_summary['scratch_target_count']} "
            f"out_of_bounds={quality_summary['out_of_bounds_target_count']} "
            f"missing={quality_summary['missing_target_count']}"
        )
        manifest = generate_manifest(
            run_id=run_id,
            profile=eval_profile,
            target_repo=str(self.root),
            output_dir=output_dir,
            stats={
                "planned_pages": len(plan.pages),
                "content_files": written_content,
                "content_file_count": len(written_content),
                "content_layout": content_stats,
                "source_hashes": source_hashes,
                "incremental": incremental,
                "evidence_spans": len(evidence_spans),
                "failed_pages": composition["failed_pages"],
                "quality_warnings": composition["quality_warnings"],
                "cache_hits": composition["cache_hits"],
                "cache_misses": composition["cache_misses"],
                "llm": composition["llm"],
                "isolated": True,
                "quality_artifacts": quality_artifact_paths,
                "conflict_artifacts": conflict_artifact_paths,
                "knowledge_cards": knowledge_result,
            },
            metadata={
                "generation_mode": "isolated-qoder-like-llm-composer",
                "target_dirs_modified": False,
                "wiki_plan_profile": plan.profile,
                "repository_identity": plan.repository_identity.model_dump()
                if plan.repository_identity
                else None,
                "effective_provider": composition["llm"].get("effective_provider"),
                "llm_mode": composition["llm"].get("mode"),
                "mock_reason": composition["llm"].get("mock_reason"),
                "is_mock_run": composition["llm"].get("mode") == "mock",
                "preflight_status": preflight.status,
                "preflight_reason_code": preflight.reason_code,
                "llm_success_ratio": composition["llm"].get("llm_success_ratio"),
                "min_llm_success_ratio": self._resolve_min_llm_success_ratio(),
                "knowledge_index": "repowiki/knowledge/zh/_index.yaml",
                "citation_provenance_version": 1,
            },
            min_llm_success_ratio=self._resolve_min_llm_success_ratio(),
            quality_summary=quality_summary,
            navigation_tree=navigation_tree,
            page_registry=page_registry,
            target_git_commit=target_git_commit,
            wiki_git_commit=target_git_commit,
            target_head_before=target_head_before,
            target_head_after=get_git_commit_full(self.root),
            target_dirty=target_dirty,
            target_revision_source=target_revision_source,
            wiki_revision_source=target_revision_source,
            content_root=str(content_dir),
            runtime_root=str(output_dir / "runtime"),
        )
        manifest.version = "1.2"
        manifest_path = write_manifest(manifest, output_dir)
        stage.stop("manifest")
        info(
            f"stage manifest completed path={manifest_path} elapsed={stage.timings.get('manifest')}s"
        )

        return {
            "scan": {
                "modules": len(snapshot.modules),
                "endpoints": len(snapshot.endpoints),
                "data_models": len(snapshot.data_models),
            },
            "generate": {
                "profile": eval_profile.name,
                "run_id": run_id,
                "written_files": written_content,
                "content_root": str(content_dir),
                "incremental": incremental,
                "planned_pages": len(plan.pages),
                "cache_hits": composition["cache_hits"],
                "cache_misses": composition["cache_misses"],
                "llm": composition["llm"],
                "failed_pages": composition["failed_pages"],
                "isolated": True,
                "knowledge_cards": knowledge_result,
            },
            "manifest_path": str(manifest_path),
            "timings": stage.timings,
        }

    def _build_qoder_like_page_plan(self, snapshot: Any) -> Any:
        """Build the qoder-like page plan used by the isolated LLM composer path."""
        from repo_wiki.planner.identity import detect_package_manager, resolve_repository_identity
        from repo_wiki.planner.llm_planner import MockLLMProvider, enhance_plan_with_llm
        from repo_wiki.planner.rule_first import RuleFirstPlanner

        identity = resolve_repository_identity(self.root)
        package_manager = detect_package_manager(self.root)
        identity = identity.model_copy(
            update={
                "language": snapshot.repository.language,
                "framework": snapshot.repository.framework,
                "package_manager": package_manager,
            }
        )
        base_plan = RuleFirstPlanner(identity, snapshot).generate()
        enhanced = enhance_plan_with_llm(base_plan, MockLLMProvider())
        max_budget = self._resolve_qoder_like_max_pages()
        min_budget = min(self._resolve_qoder_like_min_pages(), max_budget)
        return self._normalize_qoder_like_plan(
            enhanced, minimum_pages=min_budget, snapshot=snapshot
        )

    def _normalize_qoder_like_plan(
        self, plan: Any, minimum_pages: int, snapshot: Any = None
    ) -> Any:
        from repo_wiki.planner.llm_planner import _RebuildPlanner
        from repo_wiki.planner.schema import (
            DEFAULT_READING_PATHS,
            STABLE_IA_ROOTS,
            GenerationMode,
            SourceRequirement,
            WikiPagePlan,
        )

        pages = []
        legacy_id = "troubleshooting-maintenance-overview"
        current_id = "troubleshooting-overview"
        has_current = any(page.page_id == current_id for page in plan.pages)
        for page in plan.pages:
            if page.page_id == legacy_id:
                if has_current:
                    continue
                page = page.model_copy(
                    update={
                        "page_id": current_id,
                        "output_path": self._qoder_output_path_for(page.category, current_id),
                    }
                )
            if page.parent == legacy_id:
                page = page.model_copy(update={"parent": current_id})
            pages.append(page)
        pages = self._filter_qoder_like_pages(pages)
        page_ids = {p.page_id for p in pages}

        required_roots = [
            (category, page_id, title) for page_id, title, category in STABLE_IA_ROOTS
        ]
        if not has_frontend_wiki_surface(getattr(snapshot, "modules", None)):
            required_roots = [
                row for row in required_roots if row[1] != "frontend-applications-index"
            ]

        for sort_order, (category, page_id, title) in enumerate(required_roots):
            if page_id in page_ids:
                continue
            pages.append(
                WikiPagePlan(
                    page_id=page_id,
                    title=title,
                    category=category,
                    parent=None,
                    output_path=self._qoder_output_path_for(category, page_id),
                    source_requirements=SourceRequirement(),
                    generation_mode=GenerationMode.RULE_FIRST,
                    sort_order=sort_order,
                    tags=["taxonomy-root"],
                )
            )
            page_ids.add(page_id)

        if len(pages) < minimum_pages:
            filler_count = minimum_pages - len(pages)
            ordered_categories = [row[0] for row in required_roots]
            for idx in range(filler_count):
                category = ordered_categories[idx % len(ordered_categories)]
                page_id = f"deep-dive-{idx + 1:03d}"
                if page_id in page_ids:
                    continue
                pages.append(
                    WikiPagePlan(
                        page_id=page_id,
                        title=f"{category.value}专题 {idx + 1}",
                        category=category,
                        parent=required_roots[idx % len(required_roots)][1],
                        output_path=self._qoder_output_path_for(category, page_id),
                        source_requirements=SourceRequirement(),
                        generation_mode=GenerationMode.LLM_ASSISTED,
                        sort_order=5000 + idx,
                        tags=["llm-suggested", "coverage-topup"],
                    )
                )
                page_ids.add(page_id)

        max_pages = self._resolve_qoder_like_max_pages()
        if len(pages) > max_pages:
            required_page_ids = {row[1] for row in required_roots}
            required_page_ids.update(
                step for route in DEFAULT_READING_PATHS for step in route.page_ids
            )
            pages = self._cap_qoder_like_pages(
                pages=pages,
                required_page_ids=required_page_ids,
                ordered_categories=[row[0] for row in required_roots],
                max_pages=max_pages,
            )

        nav_tree = _RebuildPlanner(plan.repository_identity, pages)._build_navigation_tree()
        return plan.model_copy(update={"pages": pages, "navigation_tree": nav_tree})

    def _filter_qoder_like_pages(self, pages: list[Any]) -> list[Any]:
        """Remove low-value planner artifacts from the Qoder-like profile."""
        import os

        include_endpoint_pages = os.environ.get(
            "REPO_WIKI_INCLUDE_ENDPOINT_PAGES", ""
        ).strip().lower() in {
            "1",
            "true",
            "yes",
        }
        include_raw_model_pages = os.environ.get(
            "REPO_WIKI_INCLUDE_RAW_MODEL_PAGES", ""
        ).strip().lower() in {
            "1",
            "true",
            "yes",
        }
        filtered: list[Any] = []
        seen: set[str] = set()
        method_title = re.compile(r"^(GET|POST|PUT|PATCH|DELETE|OPTIONS|HEAD)\s+", re.IGNORECASE)
        for page in pages:
            title = str(getattr(page, "title", ""))
            page_id = str(getattr(page, "page_id", ""))
            tags = set(getattr(page, "tags", []) or [])

            if not include_endpoint_pages and ("endpoint" in tags or method_title.match(title)):
                continue
            if not include_raw_model_pages and (
                "raw-model" in tags or "model" in tags and page.category.value == "数据模型"
            ):
                continue
            if title.lower().startswith("consider adding"):
                continue
            if page_id in seen:
                continue
            filtered.append(page)
            seen.add(page_id)
        return filtered

    def _cap_qoder_like_pages(
        self,
        pages: list[Any],
        required_page_ids: set[str],
        ordered_categories: list[Any],
        max_pages: int,
    ) -> list[Any]:
        """Keep qoder-like output curated instead of dumping every discovered entity."""
        selected: list[Any] = []
        selected_ids: set[str] = set()

        for page in sorted(pages, key=lambda p: (p.sort_order, p.title)):
            if len(selected) == max_pages:
                break
            if page.page_id in required_page_ids and page.page_id not in selected_ids:
                selected.append(page)
                selected_ids.add(page.page_id)

        remaining_by_category: dict[Any, list[Any]] = {
            category: [] for category in ordered_categories
        }
        overflow: list[Any] = []
        for page in sorted(pages, key=lambda p: (p.sort_order, p.title)):
            if page.page_id in selected_ids:
                continue
            bucket = remaining_by_category.get(page.category)
            if bucket is None:
                overflow.append(page)
            else:
                bucket.append(page)

        while len(selected) < max_pages and any(remaining_by_category.values()):
            made_progress = False
            for category in ordered_categories:
                bucket = remaining_by_category.get(category) or []
                while bucket:
                    candidate = bucket.pop(0)
                    if candidate.page_id in selected_ids:
                        continue
                    selected.append(candidate)
                    selected_ids.add(candidate.page_id)
                    made_progress = True
                    break
                if len(selected) >= max_pages:
                    break
            if not made_progress:
                break

        for page in overflow:
            if len(selected) >= max_pages:
                break
            if page.page_id in selected_ids:
                continue
            selected.append(page)
            selected_ids.add(page.page_id)

        return sorted(selected, key=lambda p: (p.sort_order, p.title))

    def _clamp_qoder_page_budget(self, value: int) -> int:
        """Keep page-plan sizes within a sane band (matches YAML `le=2000`)."""
        return max(1, min(int(value), 2000))

    def _resolve_qoder_like_min_pages(self) -> int:
        """Minimum planned pages (taxonomy fill). Env overrides YAML `qoder_like.min_pages`."""
        import os

        raw = os.environ.get("REPO_WIKI_QODER_LIKE_MIN_PAGES")
        if raw:
            try:
                return self._clamp_qoder_page_budget(int(raw))
            except ValueError:
                pass
        return self._clamp_qoder_page_budget(self.config.qoder_like.min_pages)

    def _resolve_qoder_like_max_pages(self) -> int:
        """Curated cap for qoder-like runs; env overrides YAML ``qoder_like.max_pages`` (no legacy 120 floor)."""
        import os

        raw = os.environ.get("REPO_WIKI_QODER_LIKE_MAX_PAGES")
        if raw:
            try:
                return self._clamp_qoder_page_budget(int(raw))
            except ValueError:
                pass
        return self._clamp_qoder_page_budget(self.config.qoder_like.max_pages)

    def _resolve_min_llm_success_ratio(self) -> float:
        """READY gate floor for real-LLM page share. Env overrides YAML ``qoder_like``."""
        import os

        raw = os.environ.get("REPO_WIKI_QODER_LIKE_MIN_LLM_SUCCESS_RATIO")
        if raw:
            try:
                value = float(raw)
            except ValueError:
                value = self.config.qoder_like.min_llm_success_ratio
            if 0.0 <= value <= 1.0:
                return value
        return self.config.qoder_like.min_llm_success_ratio

    def _qoder_output_path_for(self, category: Any, page_id: str) -> str:
        from repo_wiki.planner.schema import WikiTaxonomyCategory

        category_paths = {
            WikiTaxonomyCategory.PROJECT_OVERVIEW: "docs/pages/overview",
            WikiTaxonomyCategory.ARCHITECTURE_DESIGN: "docs/pages/architecture",
            WikiTaxonomyCategory.CORE_SERVICES: "docs/pages/services",
            WikiTaxonomyCategory.PYTHON_SERVICES: "docs/pages/python-services",
            WikiTaxonomyCategory.FRONTEND_APPLICATIONS: "docs/pages/frontend",
            WikiTaxonomyCategory.DATA_MODELS: "docs/pages/data-models",
            WikiTaxonomyCategory.API_REFERENCE: "docs/pages/api",
            WikiTaxonomyCategory.DEPLOYMENT_OPERATIONS: "docs/pages/deployment",
            WikiTaxonomyCategory.DEVELOPMENT_GUIDE: "docs/pages/development",
            WikiTaxonomyCategory.TESTING_QUALITY: "docs/pages/quality",
            WikiTaxonomyCategory.SECURITY_COMPLIANCE: "docs/pages/security",
            WikiTaxonomyCategory.TROUBLESHOOTING: "docs/pages/troubleshooting",
        }
        base = category_paths.get(category, "docs/pages")
        return f"{base}/{page_id}.md"

    def _extract_evidence_spans(
        self, scanned_files: list[ScannedFile] | None = None
    ) -> list[EvidenceSpanRecord]:
        """Build composer evidence from the same sanitized inputs as the source inventory."""
        from repo_wiki.orchestration.runtime_store import EvidenceSpanRecord
        from repo_wiki.scanner.docs_scanner import is_product_citation_source
        from repo_wiki.scanner.source_spans import SourceSpanExtractor

        files = (
            scanned_files
            if scanned_files is not None
            else list(RepositoryScanner(self.config).iter_scanned_files())
        )
        extractor = SourceSpanExtractor()
        spans: list[EvidenceSpanRecord] = []

        # Reserve evidence for product code before large documentation and test trees.
        def priority(item: ScannedFile) -> tuple[bool, bool, str]:
            path = item.path
            return (
                any(p in {"tests", "test", "fixtures"} for p in path.parts),
                path.suffix.lower() in {".md", ".rst"},
                path.as_posix(),
            )

        for item in sorted(files, key=priority):
            if not is_product_citation_source(item.path.as_posix(), item.text):
                continue
            lines = item.text.splitlines()
            for span in extractor.extract_from_file(item.path, item.text):
                spans.append(
                    EvidenceSpanRecord(
                        digest=span.digest,
                        file_path=span.file,
                        line_start=span.line_start,
                        line_end=span.line_end,
                        language=span.language,
                        symbol=span.symbol,
                        span_text="\n".join(lines[span.line_start - 1 : span.line_end]),
                        confidence=1.0,
                    )
                )
                if len(spans) == 3000:
                    return spans
        return spans

    def _bind_evidence_to_plan(
        self,
        plan: Any,
        evidence_spans: list[EvidenceSpanRecord],
        scanned_files: list[ScannedFile] | None = None,
    ) -> dict[str, PageEvidenceBinding]:
        from repo_wiki.evidence.ranking import (
            PageEvidenceBinding,
            rank_evidence_for_page,
        )

        bindings: dict[str, PageEvidenceBinding] = {}
        for page in plan.pages:
            candidates = rank_evidence_for_page(page, evidence_spans)
            if not candidates:
                candidates = self._fallback_candidates_from_repo_files(
                    page, evidence_spans, scanned_files
                )
            bindings[page.page_id] = PageEvidenceBinding(
                page_id=page.page_id,
                doc_type=page.category.value,
                candidates=candidates,
                insufficient_evidence=not candidates,
                bound_count=len(candidates),
            )
        return bindings

    def _fallback_candidates_from_repo_files(
        self,
        page: Any,
        evidence_spans: list[EvidenceSpanRecord],
        scanned_files: list[ScannedFile] | None = None,
    ) -> list[Any]:
        """Bind module pages only to sanitized product evidence in the declared scope."""
        from repo_wiki.evidence.ranking import (
            EvidenceCandidate,
            filter_ranked_candidates_by_ownership,
        )
        from repo_wiki.orchestration.runtime_store import EvidenceSpanRecord
        from repo_wiki.scanner.docs_scanner import is_product_citation_source

        tokens = {
            str(getattr(page, "page_id", "") or "").lower(),
            str(getattr(page, "title", "") or "").lower().replace(" ", ""),
        }
        sr = getattr(page, "source_requirements", None)
        if sr and getattr(sr, "modules", None):
            tokens.update(str(m).lower() for m in sr.modules)
        tokens = {t for t in tokens if t and t not in {"index", "overview"}}
        if not tokens:
            return []

        def matches(path: Path, text: str) -> bool:
            if any(part in {"tests", "test", "fixtures", "node_modules"} for part in path.parts):
                return False
            names = {
                path.stem.lower(),
                path.as_posix().lower(),
                *(part.lower() for part in path.parts),
            }
            return bool(tokens & names) and is_product_citation_source(path.as_posix(), text)

        def owned(spans: list[EvidenceSpanRecord]) -> list[EvidenceCandidate]:
            candidates = [
                EvidenceCandidate(
                    evidence_id=int(getattr(span, "id", 0) or 0),
                    span=span,
                    score=0.5,
                    match_signals=["repo_file_fallback"],
                    citation_order=rank,
                )
                for rank, span in enumerate(spans)
            ]
            return filter_ranked_candidates_by_ownership(page, candidates)[:5]

        existing = owned(
            [
                span
                for span in evidence_spans
                if matches(Path(span.file_path), getattr(span, "span_text", "") or "")
            ]
        )
        if existing:
            return existing

        files = (
            scanned_files
            if scanned_files is not None
            else RepositoryScanner(self.config).iter_scanned_files()
        )
        matched: list[EvidenceSpanRecord] = []
        for item in files:
            if not matches(item.path, item.text):
                continue
            lines = item.text.splitlines()[:80]
            excerpt = "\n".join(lines)
            if not excerpt.strip():
                continue
            rel = item.path.as_posix()
            matched.append(
                EvidenceSpanRecord(
                    digest=hashlib.sha256(f"{rel}\n{excerpt}".encode()).hexdigest(),
                    file_path=rel,
                    line_start=1,
                    line_end=len(lines),
                    language=item.path.suffix.lstrip(".") or "text",
                    symbol=item.path.stem,
                    span_text=excerpt,
                    confidence=0.6,
                )
            )
        return owned(matched)

    def _resolve_qoder_like_llm(self) -> tuple[Any, LLMProviderConfig, dict[str, Any]]:
        """Resolve real HTTP provider when API key is set and mock is not forced; else mock.

        See :func:`repo_wiki.llm.qoder_like_provider.resolve_qoder_like_llm` for rules.
        """
        from repo_wiki.llm.qoder_like_provider import resolve_qoder_like_llm

        return resolve_qoder_like_llm(
            llm_config_dict=self.config.llm.model_dump(),
            force_mock_llm_config=bool(self.config.llm.force_mock_llm),
        )

    @staticmethod
    def _attach_page_generation_modes(
        page_registry: list[dict[str, Any]],
        *,
        composition: dict[str, Any],
        content_stats: dict[str, Any],
        workspace_root: str | Path | None = None,
        evidence_roots_by_source: dict[str, list[str]] | None = None,
        evidence_spans_by_source: dict[str, list[dict[str, object]]] | None = None,
    ) -> list[dict[str, Any]]:
        """Join composer per-page mode/reason onto manifest ``page_registry`` entries.

        Downstream badges and release gates need to tell LLM prose from rule/fallback
        prose per page, not just per run. ``cited_files`` / ``line_anchor_count`` /
        ``section_source_count`` are measured from the final written markdown via
        :func:`repo_wiki.evidence.citation_metrics.citation_stats` (design D6).
        The same measurement supplies the invalid-target counts and the composer
        confidence signals consumed by the manifest ``quality_summary``
        (:mod:`repo_wiki.orchestration.hallucination_risk`), so citations are parsed once.
        """
        from repo_wiki.evidence.citation_metrics import citation_stats

        meta_by_source = {
            str(item.get("source_path")): item
            for item in composition.get("page_metadata", [])
            if isinstance(item, dict)
        }
        meta_by_relative: dict[str, dict[str, Any]] = {}
        roots_by_relative: dict[str, list[str]] = {}
        spans_by_relative: dict[str, list[dict[str, object]]] = {}
        for mapping in content_stats.get("path_mappings", []):
            if not isinstance(mapping, dict):
                continue
            source_path = str(mapping.get("source_path"))
            relative_path = str(mapping.get("relative_path"))
            meta = meta_by_source.get(source_path)
            if meta is not None:
                meta_by_relative[relative_path] = meta
            if evidence_roots_by_source and source_path in evidence_roots_by_source:
                roots_by_relative[relative_path] = list(evidence_roots_by_source[source_path])
            if evidence_spans_by_source is not None:
                spans_by_relative[relative_path] = evidence_spans_by_source.get(source_path, [])
        for entry in page_registry:
            meta = meta_by_relative.get(str(entry.get("path")))
            entry["generation_mode"] = (
                str(meta.get("generation_mode") or "UNIDENTIFIED") if meta else "UNIDENTIFIED"
            )
            entry["rejection_reason"] = (meta or {}).get("rejection_reason") or None
            entry["page_id"] = (meta or {}).get("page_id") or None
            entry["low_confidence"] = bool((meta or {}).get("low_confidence", False))
            entry["uncertainty_reasons"] = list((meta or {}).get("uncertainty_reasons") or [])
            stats: dict[str, Any] = {}
            spans = spans_by_relative.get(str(entry.get("path")), [])
            abs_path = entry.get("absolutePath")
            if isinstance(abs_path, str) and abs_path:
                try:
                    markdown = Path(abs_path).read_text(encoding="utf-8", errors="ignore")
                    stats = citation_stats(
                        markdown,
                        workspace_root,
                        evidence_spans=spans if evidence_spans_by_source is not None else None,
                    )
                except OSError:
                    stats = {}
            entry["cited_files"] = list(stats.get("cited_files", []))
            entry["line_anchor_count"] = int(stats.get("line_anchor_count", 0))
            entry["section_source_count"] = int(stats.get("section_source_count", 0))
            entry["eligible_section_count"] = int(stats.get("eligible_section_count", 0))
            entry["sourced_section_count"] = int(stats.get("sourced_section_count", 0))
            entry["section_source_pending_count"] = int(
                stats.get("section_source_pending_count", 0)
            )
            entry["scratch_target_count"] = len(stats.get("scratch_targets", []))
            entry["out_of_bounds_target_count"] = len(stats.get("out_of_bounds_targets", []))
            entry["missing_target_count"] = len(stats.get("missing_targets", []))
            entry["evidence_roots"] = roots_by_relative.get(str(entry.get("path")), [])
            if evidence_spans_by_source is not None:
                entry["evidence_spans"] = spans
            entry["mermaid_block_count"] = int(stats.get("mermaid_block_count", 0))
            entry["sourced_diagram_count"] = int(stats.get("sourced_diagram_count", 0))
        return page_registry

    def _preflight_qoder_like_llm(
        self,
        *,
        probe: bool = True,
        bundle: tuple[Any, LLMProviderConfig, dict[str, Any]] | None = None,
    ) -> tuple[tuple[Any, LLMProviderConfig, dict[str, Any]], Any]:
        """Resolve the LLM bundle and preflight it *before* any compose work.

        A protocol/credential/client-init failure aborts the run instead of burning
        every page into fallback. Mock-forced runs are exempt from the probe.

        Returns:
            ``((provider, llm_config, llm_summary), PreflightResult)``

        Raises:
            RepoWikiError: CONFIG category, with a classified, secret-free reason.
        """
        from repo_wiki.llm.preflight import run_preflight

        bundle = bundle or self._resolve_qoder_like_llm()
        _provider, llm_config, llm_summary = bundle
        force_mock = llm_summary.get("mode") == "mock"
        result = run_preflight(llm_config, force_mock=force_mock, probe=probe)
        info(
            "llm preflight "
            f"status={result.status} reason_code={result.reason_code or 'none'} "
            f"effective_provider={result.effective_provider} probe={result.probe_attempted} "
            f"http_status={result.http_status or 'n/a'}"
        )
        for warning in result.warnings:
            info(f"llm preflight warning: {warning}")
        if result.failed:
            raise RepoWikiError(
                f"LLM preflight failed ({result.reason_code}): {result.message}",
                ErrorCategory.CONFIG,
                {
                    "reason_code": result.reason_code,
                    "preflight_status": result.status,
                    "effective_provider": result.effective_provider,
                    "api_key_env": llm_config.api_key_env,
                    "base_url": llm_config.base_url,
                    "provider": llm_config.provider,
                    "model": llm_config.model,
                    "http_status": result.http_status,
                    "hint": result.hint,
                    "message": result.message,
                },
            )
        return bundle, result

    async def _compose_qoder_like_pages(
        self,
        plan: Any,
        evidence_bindings: dict[str, PageEvidenceBinding],
        snapshot: Any,
        output_dir: Path,
        llm_bundle: tuple[Any, LLMProviderConfig, dict[str, Any]] | None = None,
        preflight: Any | None = None,
        source_hashes: dict[str, str] | None = None,
        services: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        from repo_wiki.generator.composer import (
            ComposerContext,
            build_composer_input,
            create_composer,
        )
        from repo_wiki.generator.composer_cache import (
            ComposerCache,
            compute_composer_input_hash,
            estimate_cost_from_tokens,
        )

        provider, llm_config, llm_summary = llm_bundle or self._resolve_qoder_like_llm()
        if preflight is not None:
            llm_summary["preflight_status"] = preflight.status
            llm_summary["preflight_reason_code"] = preflight.reason_code
        composer = create_composer(
            provider=provider,
            llm_config=llm_config,
            workspace_root=self.root,
        )
        cache_path = self._resolve_composer_cache_path(output_dir)
        cache = ComposerCache(cache_path)
        identity = getattr(plan, "repository_identity", None)
        product_description = getattr(identity, "description", None) if identity else None
        if not product_description:
            from repo_wiki.planner.identity import resolve_repository_identity

            product_description = resolve_repository_identity(self.root).description
        context = ComposerContext(
            repository_name=snapshot.repository.name,
            primary_language=snapshot.repository.language,
            framework=snapshot.repository.framework,
            repository_root=str(self.root),
            modules=[m.model_dump() for m in snapshot.modules],
            endpoints=[e.model_dump() for e in snapshot.endpoints],
            models=[m.model_dump() for m in snapshot.data_models],
            commands=snapshot.commands,
            product_description=product_description,
            services=services or [],
        )

        pages: list[tuple[str, str]] = []
        page_metadata_by_idx: dict[int, dict[str, Any]] = {}
        failed_pages: list[dict[str, str]] = []
        cache_hits = 0
        cache_misses = 0
        estimated_tokens = 0
        actual_tokens = 0
        provider_failure_count = 0
        fallback_page_count = 0
        attempted_page_ids: list[str] = []
        provider_disabled_after_failures = False
        page_timeout_seconds = self._resolve_llm_page_timeout(llm_config)
        max_provider_failures = self._resolve_llm_max_failures()
        max_real_provider_calls = self._resolve_llm_max_real_calls()
        composer.call_budget.limit = max_real_provider_calls
        page_limit = self._resolve_llm_page_limit()
        pages_to_compose = plan.pages[:page_limit] if page_limit else plan.pages
        from repo_wiki.orchestration.generation_invalidation import (
            dependency_fingerprint,
            page_dependency_files,
        )

        dependencies = page_dependency_files(
            plan.pages, evidence_bindings, snapshot, source_hashes or {}
        )
        quality_warnings: list[dict[str, str]] = []
        target_mermaid_pages = max(1, math.ceil(len(pages_to_compose) * 0.3))
        compose_concurrency = self._resolve_llm_concurrency()
        compose_jobs: list[dict[str, Any]] = []
        page_results: dict[int, tuple[str, str]] = {}
        priority_mode = self._resolve_llm_priority_mode()
        page_entries = self._order_pages_for_llm_attempts(
            list(enumerate(pages_to_compose)),
            priority_mode=priority_mode,
        )
        info(
            "compose configured "
            f"provider={llm_config.provider} model={llm_config.model} pages={len(pages_to_compose)} "
            f"max_real_calls={max_real_provider_calls} timeout={page_timeout_seconds:.1f}s "
            f"concurrency={compose_concurrency} priority={priority_mode} cache={cache_path}"
        )

        def _should_add_mermaid(page_idx: int, page: Any) -> bool:
            return page_idx < target_mermaid_pages or self._page_requires_hard_mermaid(page)

        def write_fallback(page: Any, binding: Any, page_idx: int, reason: str) -> None:
            nonlocal fallback_page_count
            fallback_page_count += 1
            failed_pages.append({"page_id": page.page_id, "title": page.title, "reason": reason})
            fallback = self._fallback_markdown_for_failed_page(page, binding)
            enriched = self._enforce_qoder_page_contract(
                page=page,
                markdown=fallback,
                binding=binding,
                add_mermaid=_should_add_mermaid(page_idx, page),
                composition_context=context,
            )
            page_results[page_idx] = (page.output_path, enriched)
            page_metadata_by_idx[page_idx] = {
                "page_id": page.page_id,
                "source_path": page.output_path,
                "generation_mode": "fallback",
                "rejection_reason": reason,
                "quality_state": "DEGRADED",
                "evidence_count": int(getattr(binding, "bound_count", 0) or 0),
                "reasons": [reason],
                "low_confidence": bool(getattr(binding, "insufficient_evidence", False)),
                "uncertainty_reasons": [],
            }

        def note_provider_failure() -> None:
            nonlocal provider_failure_count, provider_disabled_after_failures
            provider_failure_count += 1
            if provider_failure_count >= max_provider_failures:
                provider_disabled_after_failures = True
                info(
                    "compose provider disabled "
                    f"consecutive_failures={provider_failure_count} "
                    f"max_failures={max_provider_failures}"
                )

        async def compose_job(job: dict[str, Any]) -> dict[str, Any]:
            job = dict(job)
            job["attempt_total"] = max_real_provider_calls or "unlimited"
            return await self._compose_job_with_transient_retries(
                job,
                compose_once=composer.compose_page,
                page_timeout_seconds=page_timeout_seconds,
                max_transient_retries=2,
            )

        def record_compose_result(result: dict[str, Any]) -> None:
            nonlocal actual_tokens, provider_failure_count
            job = result["job"]
            page = job["page"]
            binding = job["binding"]
            page_idx = job["page_idx"]

            if result["status"] == "error":
                note_provider_failure()
                write_fallback(page, binding, page_idx, str(result["reason"]))
                return

            output = result["output"]
            actual_tokens += output.tokens_used

            if output.rejected:
                # Quality rejects after a successful HTTP 200 are page-local
                # fallbacks, not provider outages. R10: 3× Insufficient prose
                # must not consume the #49 circuit-break budget.
                if output.rejection_reason != "Insufficient prose content":
                    note_provider_failure()
                write_fallback(
                    page,
                    binding,
                    page_idx,
                    output.rejection_reason or "llm_output_rejected",
                )
                return

            provider_failure_count = 0
            if not (output.citations_preserved and output.headings_preserved):
                quality_warnings.append(
                    {
                        "page_id": page.page_id,
                        "title": page.title,
                        "citations_preserved": str(output.citations_preserved),
                        "headings_preserved": str(output.headings_preserved),
                    }
                )
            enriched = self._enforce_qoder_page_contract(
                page=page,
                markdown=output.markdown,
                binding=binding,
                add_mermaid=_should_add_mermaid(page_idx, page),
                composition_context=context,
            )
            self._store_composer_cache_page(
                cache,
                page_id=page.page_id,
                input_hash=job["input_hash"],
                output_markdown=output.markdown,
                tokens_used=output.tokens_used,
                model_name=llm_config.model,
                doc_type=page.category.value,
                cost_usd=estimate_cost_from_tokens(output.tokens_used, llm_config.model),
            )
            page_results[page_idx] = (page.output_path, enriched)
            if llm_summary.get("mode") == "real":
                effective_mode = "llm"
            elif llm_summary.get("mode") == "mock":
                effective_mode = "mock"
            else:
                effective_mode = "rule"
            reasons = []
            if llm_summary.get("mode") == "mock":
                reasons.append(f"mock_llm:{llm_summary.get('mock_reason') or 'forced'}")
            page_metadata_by_idx[page_idx] = {
                "page_id": page.page_id,
                "source_path": page.output_path,
                "generation_mode": effective_mode,
                "rejection_reason": None,
                "quality_state": "READY" if effective_mode == "llm" else "PASS",
                "evidence_count": int(getattr(binding, "bound_count", 0) or 0),
                "reasons": reasons,
                "low_confidence": bool(
                    output.low_confidence or getattr(binding, "insufficient_evidence", False)
                ),
                "uncertainty_reasons": list(output.uncertainty_reasons),
            }

        for page_idx, page in page_entries:
            binding = evidence_bindings.get(page.page_id)
            if (
                llm_summary.get("mode") == "real"
                and binding is not None
                and binding.insufficient_evidence
                and not binding.candidates
            ):
                write_fallback(page, binding, page_idx, "insufficient_evidence")
                continue
            input_data = build_composer_input(page, binding, context)
            input_data.rendered_prompt = composer.render_prompt(input_data)
            input_hash = compute_composer_input_hash(
                input_data,
                model_name=llm_config.model,
                temperature=llm_config.temperature,
                max_tokens=composer.request_max_tokens,
                provider=json.dumps(
                    [
                        llm_summary.get("mode"),
                        llm_config.provider,
                        llm_summary.get("effective_provider"),
                        llm_config.base_url,
                    ]
                ),
                prompt=json.dumps(
                    [composer.system_prompt, input_data.rendered_prompt, llm_config.max_tokens]
                ),
                dependency_hash=dependency_fingerprint(
                    dependencies[page.page_id], source_hashes or {}
                ),
            )
            estimated_tokens += page.estimated_tokens or 1000

            cached = self._observe_composer_cache_hit(cache, page.page_id, input_hash)
            if cached and cached.output_markdown:
                cache_hits += 1
                info(f"compose cache hit page_id={page.page_id} title={page.title}")
                cached_markdown = self._enforce_qoder_page_contract(
                    page=page,
                    markdown=cached.output_markdown,
                    binding=binding,
                    add_mermaid=(
                        page_idx < target_mermaid_pages or self._page_requires_hard_mermaid(page)
                    ),
                    composition_context=context,
                )
                page_results[page_idx] = (page.output_path, cached_markdown)
                page_metadata_by_idx[page_idx] = {
                    "page_id": page.page_id,
                    "source_path": page.output_path,
                    "generation_mode": "mock" if llm_summary.get("mode") == "mock" else "llm",
                    "rejection_reason": None,
                    "quality_state": "PASS",
                    "evidence_count": int(getattr(binding, "bound_count", 0) or 0),
                    "reasons": ["cache_hit"],
                    "low_confidence": bool(getattr(binding, "insufficient_evidence", False)),
                    "uncertainty_reasons": [],
                }
                continue

            cache_misses += 1
            compose_jobs.append(
                {
                    "attempt_no": len(compose_jobs) + 1,
                    "page_idx": page_idx,
                    "page": page,
                    "binding": binding,
                    "input_data": input_data,
                    "input_hash": input_hash,
                }
            )

        info(
            "compose llm batch prepared "
            f"llm_jobs={len(compose_jobs)} cache_hits={cache_hits} "
            f"cache_misses={cache_misses} immediate_fallbacks={fallback_page_count}"
        )

        job_cursor = 0
        in_flight = 0
        admit = asyncio.Condition()

        async def worker() -> None:
            nonlocal job_cursor, in_flight
            while True:
                async with admit:
                    while True:
                        if provider_disabled_after_failures or composer.call_budget.exhausted:
                            while job_cursor < len(compose_jobs):
                                skipped = compose_jobs[job_cursor]
                                job_cursor += 1
                                page = skipped["page"]
                                info(
                                    "compose skip llm "
                                    f"page_id={page.page_id} title={page.title} "
                                    "reason=provider_disabled"
                                )
                                write_fallback(
                                    page,
                                    skipped["binding"],
                                    skipped["page_idx"],
                                    self._provider_disabled_reason(
                                        max_provider_failures=max_provider_failures,
                                        max_real_provider_calls=max_real_provider_calls,
                                        provider_attempt_count=composer.call_budget.calls,
                                    ),
                                )
                            return
                        if job_cursor >= len(compose_jobs):
                            return
                        if provider_failure_count + in_flight >= max_provider_failures:
                            await admit.wait()
                            continue
                        job = compose_jobs[job_cursor]
                        job_cursor += 1
                        attempted_page_ids.append(job["page"].page_id)
                        in_flight += 1
                        break
                result: dict[str, Any] | None = None
                try:
                    result = await compose_job(job)
                finally:
                    async with admit:
                        in_flight -= 1
                        if result is not None:
                            record_compose_result(result)
                        admit.notify_all()

        if compose_jobs:
            worker_count = max(1, min(compose_concurrency, len(compose_jobs)))
            await asyncio.gather(*[worker() for _ in range(worker_count)])

        pages = [page_results[idx] for idx in sorted(page_results)]
        page_metadata = [page_metadata_by_idx[idx] for idx in sorted(page_metadata_by_idx)]
        provider_disabled_after_failures = (
            provider_disabled_after_failures or composer.call_budget.exhausted
        )

        if hasattr(provider, "close"):
            await provider.close()

        cache_stats = cache.stats()

        llm_success_page_count = sum(
            1 for meta in page_metadata if meta.get("generation_mode") == "llm"
        )
        llm_success_ratio = (
            round(llm_success_page_count / len(page_metadata), 4) if page_metadata else 0.0
        )

        llm_summary.update(
            {
                "estimated_tokens": estimated_tokens,
                "actual_tokens": actual_tokens,
                "estimated_cost_usd": estimate_cost_from_tokens(estimated_tokens, llm_config.model),
                "actual_cost_usd": estimate_cost_from_tokens(actual_tokens, llm_config.model),
                "llm_call_count": composer.call_budget.calls,
                "provider_attempt_count": composer.call_budget.calls,
                "attempted_page_ids": attempted_page_ids,
                "provider_failure_count": provider_failure_count,
                "fallback_page_count": fallback_page_count,
                "provider_disabled_after_failures": provider_disabled_after_failures,
                "page_timeout_seconds": page_timeout_seconds,
                "max_provider_failures": max_provider_failures,
                "max_real_provider_calls": max_real_provider_calls,
                "compose_concurrency": compose_concurrency,
                "priority_mode": priority_mode,
                "cache_hits": cache_hits,
                "cache_misses": cache_misses,
                "skipped_pages": cache_stats.skipped_pages,
                "regenerated_pages": cache_stats.regenerated_pages,
                "composer_cache_path": str(cache_path),
                "page_limit": page_limit,
                "composed_page_count": len(pages),
                "llm_success_page_count": llm_success_page_count,
                "llm_success_ratio": llm_success_ratio,
                "quality_warning_count": len(quality_warnings),
            }
        )

        return {
            "pages": pages,
            "failed_pages": failed_pages,
            "quality_warnings": quality_warnings,
            "page_metadata": page_metadata,
            "dependencies": dependencies,
            "cache_hits": cache_hits,
            "cache_misses": cache_misses,
            "skipped_pages": cache_stats.skipped_pages,
            "regenerated_pages": cache_stats.regenerated_pages,
            "llm": llm_summary,
        }

    def _observe_composer_cache_hit(self, cache: Any, page_id: str, input_hash: str) -> Any | None:
        cached = cache.get(page_id, input_hash)
        if cached and cached.output_markdown:
            cache.record_skipped_page()
        return cached

    def _store_composer_cache_page(
        self,
        cache: Any,
        *,
        page_id: str,
        input_hash: str,
        output_markdown: str,
        tokens_used: int,
        model_name: str,
        doc_type: str | None,
        cost_usd: float,
    ) -> None:
        cache.put(
            page_id=page_id,
            input_hash=input_hash,
            output_markdown=output_markdown,
            tokens_used=tokens_used,
            model_name=model_name,
            doc_type=doc_type,
            cost_usd=cost_usd,
        )
        cache.record_regenerated_page()

    def _fallback_markdown_for_failed_page(self, page: Any, binding: Any | None) -> str:
        from repo_wiki.planner.schema import WikiTaxonomyCategory

        evidence = self._summarize_evidence_for_fallback(binding)
        modules = ", ".join(evidence["modules"][:5]) if evidence["modules"] else "仓库根模块"
        symbols = "、".join(evidence["symbols"][:6]) if evidence["symbols"] else page.title
        file_count = len(evidence["files"])

        category_intro = {
            WikiTaxonomyCategory.PROJECT_OVERVIEW: "本页从项目定位、关键能力和入口文件解释仓库整体形态。",
            WikiTaxonomyCategory.ARCHITECTURE_DESIGN: "本页从模块边界、调用关系和数据流解释系统架构。",
            WikiTaxonomyCategory.CORE_SERVICES: "本页聚焦服务职责、核心组件和上下游协作。",
            WikiTaxonomyCategory.PYTHON_SERVICES: "本页聚焦 Python 服务的运行入口、依赖和处理流程。",
            WikiTaxonomyCategory.FRONTEND_APPLICATIONS: "本页聚焦前端应用结构、页面职责和后端接口依赖。",
            WikiTaxonomyCategory.DATA_MODELS: "本页聚焦实体族、服务模型和持久化结构。",
            WikiTaxonomyCategory.API_REFERENCE: "本页聚焦 API 服务族、调用约定和错误处理边界。",
            WikiTaxonomyCategory.DEPLOYMENT_OPERATIONS: "本页聚焦部署配置、运行环境和运维检查点。",
            WikiTaxonomyCategory.DEVELOPMENT_GUIDE: "本页聚焦开发入口、命令约定和本地调试路径。",
            WikiTaxonomyCategory.SECURITY_COMPLIANCE: "本页聚焦认证授权、审计记录和安全控制点。",
            WikiTaxonomyCategory.TROUBLESHOOTING: "本页聚焦常见故障、定位线索和恢复策略。",
        }.get(page.category, "本页基于仓库证据解释对应主题。")

        lines = [
            f"# {page.title}",
            "",
            "## 简介",
            "",
            f"{category_intro} 该页面对应 `{page.page_id}`，当前由 repo-agent 的证据驱动 fallback composer 生成。",
            f"生成器从 {file_count} 个相关源文件中抽取候选证据，重点覆盖 `{modules}` 等范围。",
            "与普通索引页不同，本页会把证据位置、组件职责、调用边界和维护风险组织成可阅读的专题说明。",
            "",
            "## 项目结构",
            "",
            f"围绕 **{page.title}**，当前仓库中最相关的代码集中在 `{modules}`。",
            f"证据排名显示，`{symbols}` 是阅读该主题时优先关注的符号或配置点。",
            "这些文件共同构成页面主题的事实来源：上层说明只描述能被源码片段或配置片段支撑的内容。",
            "",
            "## 核心组件",
            "",
        ]

        if evidence["files"]:
            for item in evidence["files"][:6]:
                lines.append(
                    f"- `{item['path']}`：关联符号 `{item['symbol']}`，覆盖第 {item['line_start']}-{item['line_end']} 行。<cite>{item['path']}:{item['line_start']}-{item['line_end']}</cite>"
                )
        else:
            lines.append("- 当前页面没有匹配到高置信源码片段，后续需要补充扫描规则或页面规划规则。")

        if evidence["files"]:
            lines.extend(["", "## 源码引用", ""])
            for item in evidence["files"][:6]:
                lines.append(f"<cite>{item['path']}:{item['line_start']}-{item['line_end']}</cite>")

        lines.extend(
            [
                "",
                "## 详细组件分析",
                "",
                "从证据片段看，本主题的实现通常不是单点文件完成，而是由入口、配置、模型和服务逻辑共同支撑。",
                "阅读时应先确认入口文件，再追踪模型和服务层的引用关系，最后查看部署或测试文件中的运行约束。",
                "如果某个符号同时出现在多个服务目录中，应优先把它理解为跨服务契约，而不是孤立类或函数。",
                "",
            ]
        )

        for item in evidence["snippets"][:4]:
            lines.extend(
                [
                    f"### {item['symbol']}",
                    "",
                    f"`{item['path']}` 的片段显示：{item['summary']}",
                    "该证据用于限定本文的描述范围，避免生成与仓库无关的通用说明。",
                    "",
                ]
            )

        if page.category == WikiTaxonomyCategory.API_REFERENCE:
            lines.extend(
                [
                    "## 依赖关系分析",
                    "",
                    "API 页面需要同时关注 controller/router、请求响应模型、认证拦截器和错误处理路径。",
                    "服务族的 GET、POST、PUT、PATCH、DELETE 方法应被放在同一个业务流程中理解，避免只输出端点清单。",
                    "当接口返回结构依赖 DTO 或 Entity 时，页面应跳转阅读对应的数据模型页，以确认字段生命周期和兼容性约束。",
                    "",
                    "## 性能考虑",
                    "",
                    "接口性能主要受鉴权、序列化、数据库访问和外部服务调用影响。若证据中出现批处理、分页或异步任务，"
                    "应优先检查限流、超时和幂等策略。缺少这些约束时，后续实现需要补充 API 治理说明。",
                    "",
                ]
            )
        elif page.category == WikiTaxonomyCategory.DATA_MODELS:
            lines.extend(
                [
                    "## 依赖关系分析",
                    "",
                    "数据模型页面需要区分核心实体、传输 DTO、配置 Schema 和迁移脚本。"
                    "同名模型如果跨服务出现，应按业务语义归并，而不是把每个类都作为独立核心实体。",
                    "字段解释应优先引用 Entity、migration 或 OpenAPI schema 中的来源。",
                    "",
                    "## 性能考虑",
                    "",
                    "模型性能关注索引、主键、外键、JSON 字段和序列化成本。"
                    "当页面证据只来自 DTO 而缺少数据库定义时，应把该模型标记为服务边界模型，而不是持久化实体。",
                    "",
                ]
            )
        else:
            lines.extend(
                [
                    "## 依赖关系分析",
                    "",
                    "该主题的依赖关系应从文件路径、符号引用和服务目录共同判断。"
                    "如果证据集中在单一服务，说明该页面偏向服务内部知识；如果证据分布在多个服务，说明它更接近平台级能力。",
                    "后续变更时，应优先检查这些证据文件是否发生修改，并据此决定页面是否需要增量重生成。",
                    "",
                    "## 性能考虑",
                    "",
                    "性能风险主要来自跨服务调用、批处理任务、扫描范围和运行时缓存。"
                    "当页面涉及生成、索引或验证流程时，应额外关注是否存在全量重跑、重复 IO 或无法恢复的长任务。",
                    "",
                ]
            )

        lines.extend(
            [
                "## 故障排查指南",
                "",
                "排查该主题时，建议按三步执行：先确认页面引用的文件是否仍存在，再检查相关符号是否改名或迁移，"
                "最后对照运行命令、测试用例和配置文件确认行为是否发生变化。",
                "如果生成结果与人工理解不一致，应优先扩展 evidence ranking，而不是只修改模板文案。",
                "",
                "## 结论",
                "",
                f"`{page.title}` 是当前仓库知识树中的一个可追溯专题页。"
                "本页已提供源码证据、结构解释和维护检查点，可用于 IDE 插件浏览、人工验收和后续增量生成。",
            ]
        )

        return "\n".join(lines)

    def _summarize_evidence_for_fallback(self, binding: Any | None) -> dict[str, Any]:
        summary: dict[str, Any] = {
            "modules": [],
            "symbols": [],
            "files": [],
            "snippets": [],
        }
        if not binding or not getattr(binding, "candidates", None):
            return summary

        seen_modules: set[str] = set()
        seen_symbols: set[str] = set()
        seen_files: set[str] = set()
        for candidate in binding.candidates[:10]:
            span = candidate.span
            path = str(getattr(span, "file_path", "") or "")
            symbol = str(getattr(span, "symbol", "") or Path(path).stem or "source")
            parts = Path(path).parts
            module = parts[0] if parts else "root"

            if module not in seen_modules:
                summary["modules"].append(module)
                seen_modules.add(module)
            if symbol not in seen_symbols:
                summary["symbols"].append(symbol)
                seen_symbols.add(symbol)
            if path and path not in seen_files:
                summary["files"].append(
                    {
                        "path": path,
                        "symbol": symbol,
                        "line_start": getattr(span, "line_start", 1),
                        "line_end": getattr(span, "line_end", 1),
                    }
                )
                seen_files.add(path)

            text = self._summarize_span_text(str(getattr(span, "span_text", "") or ""))
            if text:
                summary["snippets"].append(
                    {
                        "path": path,
                        "symbol": symbol,
                        "summary": text,
                    }
                )

        return summary

    def _summarize_span_text(self, text: str) -> str:
        cleaned = " ".join(line.strip() for line in text.splitlines() if line.strip())
        cleaned = re.sub(r"\s+", " ", cleaned)
        if not cleaned:
            return ""
        if len(cleaned) > 180:
            return cleaned[:177].rstrip() + "..."
        return cleaned

    def _page_requires_hard_mermaid(self, page: Any) -> bool:
        from repo_wiki.planner.schema import WikiTaxonomyCategory

        return getattr(page, "category", None) in {
            WikiTaxonomyCategory.API_REFERENCE,
            WikiTaxonomyCategory.DATA_MODELS,
        }

    def _content_has_mermaid_fence(self, content: str) -> bool:
        return "```mermaid" in content or ":::mermaid" in content

    def _content_has_er_mermaid(self, content: str) -> bool:
        blocks = re.findall(r"```mermaid\s*(.*?)```", content, flags=re.IGNORECASE | re.DOTALL)
        return any("erdiagram" in block.lower() for block in blocks)

    def _is_transient_compose_failure(self, reason: str) -> bool:
        text = str(reason or "").lower()
        needles = (
            "timeout",
            "timed out",
            "server disconnected",
            "disconnected without sending",
            "connection reset",
            "readtimeout",
            "connecterror",
            "remotely closed",
        )
        return any(n in text for n in needles)

    async def _compose_job_with_transient_retries(
        self,
        job: dict[str, Any],
        *,
        compose_once: Any,
        page_timeout_seconds: float,
        max_transient_retries: int = 2,
    ) -> dict[str, Any]:
        """Run one page compose with retries for timeout/disconnect before fallback."""
        page = job["page"]
        attempts = max(1, int(max_transient_retries) + 1)
        last_reason = "compose failed"
        for try_no in range(1, attempts + 1):
            info(
                "llm page started "
                f"attempt={job.get('attempt_no')}/{job.get('attempt_total', 'unlimited')} "
                f"page_id={page.page_id} title={page.title} transient_try={try_no}/{attempts}"
            )
            try:
                output = await asyncio.wait_for(
                    compose_once(job["input_data"]),
                    timeout=page_timeout_seconds,
                )
                info(
                    "llm page completed "
                    f"attempt={job.get('attempt_no')} page_id={page.page_id} "
                    f"tokens={output.tokens_used} rejected={output.rejected} "
                    f"transient_try={try_no}"
                )
                reason = (output.rejection_reason or "") if output.rejected else ""
                if not (
                    reason.startswith("Composition error:")
                    and self._is_transient_compose_failure(reason)
                ):
                    return {"status": "ok", "job": job, "output": output}
                last_reason = reason
            except TimeoutError:
                last_reason = f"LLM page timeout after {page_timeout_seconds:.1f}s"
                info(
                    "llm page timeout "
                    f"attempt={job.get('attempt_no')} page_id={page.page_id} "
                    f"timeout={page_timeout_seconds:.1f}s transient_try={try_no}/{attempts}"
                )
            except Exception as exc:  # pragma: no cover - provider-specific defensive path
                last_reason = f"{type(exc).__name__}: {str(exc)[:300]}"
                info(
                    "llm page failed "
                    f"attempt={job.get('attempt_no')} page_id={page.page_id} "
                    f"error={last_reason[:160]} transient_try={try_no}/{attempts}"
                )
                if not self._is_transient_compose_failure(last_reason):
                    return {"status": "error", "job": job, "reason": last_reason}
            if try_no < attempts:
                info(f"llm page retry scheduled page_id={page.page_id} reason={last_reason[:120]}")
        return {"status": "error", "job": job, "reason": last_reason}

    def _sanitize_invalid_repository_cites(self, content: str, binding: Any | None) -> str:
        """Drop prose <cite> tags that are not repository path:line citations.

        Does not substitute an unrelated binding candidate for prose cites: that
        would invent support for the surrounding sentence. Non-repository prose
        cites (including bodies that embed Flask ``<converter:name>`` paths) are
        removed rather than replaced with an unrelated candidate.
        """

        def _valid_repo_cite(body: str) -> bool:
            raw = body.strip()
            if not raw:
                return False
            if "file://" in raw.lower():
                return True
            if re.fullmatch(
                r"[A-Za-z0-9_./\-]+\.\w+:\d+(?:-\d+)?(?:\s*\([^)]+\))?",
                raw,
            ):
                return True
            if re.search(r"\[[^\]]+\]\(file://[^)]+\)", raw):
                return True
            return False

        def repl(match: re.Match[str]) -> str:
            body = match.group(1).strip()
            if _valid_repo_cite(body):
                return match.group(0)
            return ""

        # DOTALL + non-greedy so bodies containing "<" are fully captured.
        return re.sub(r"<cite>(.*?)</cite>", repl, content, flags=re.DOTALL)

    def _ensure_binding_citations(self, content: str, binding: Any | None) -> str:
        """If a page lost all repository cites, append evidence-backed path:line cites."""
        from repo_wiki.evidence.citation_renderer import CiteBlock

        if re.search(r"<cite>.*?(?:file://|\.\w+:\d+).*?</cite>", content, flags=re.DOTALL):
            return content
        candidates = list(getattr(binding, "candidates", []) or []) if binding else []
        if not candidates:
            return content
        lines = [content.rstrip(), "", "## 源码引用", ""]
        for candidate in candidates[:6]:
            span = candidate.span
            block = CiteBlock(
                span.file_path,
                int(span.line_start),
                int(span.line_end),
                getattr(span, "symbol", None),
            )
            lines.append(block.render())
        return "\n".join(lines) + "\n"

    def _replace_empty_composer_placeholder(
        self, page: Any, content: str, binding: Any | None
    ) -> str:
        """Replace empty LLM placeholder with evidence-backed fallback prose."""
        marker = "LLM composer did not return content."
        if marker not in content:
            return content
        return self._fallback_markdown_for_failed_page(page, binding)

    def _enforce_qoder_page_contract(
        self,
        page: Any,
        markdown: str,
        binding: Any | None,
        add_mermaid: bool,
        composition_context: Any | None = None,
    ) -> str:
        from repo_wiki.planner.schema import WikiTaxonomyCategory

        if (
            binding is not None
            and getattr(binding, "insufficient_evidence", False)
            and not binding.candidates
        ):
            return (
                f"# {page.title}\n\n## 证据状态\n\n"
                "<!-- repo-wiki:low-confidence -->\n"
                "待确认：本页尚未绑定可追溯的源码或文档。请先核对页面的证据范围。\n"
            )

        content = markdown.strip() or f"# {page.title}\n"
        if not content.startswith("#"):
            content = f"# {page.title}\n\n{content}"

        content = self._replace_empty_composer_placeholder(page, content, binding)
        content = self._sanitize_invalid_repository_cites(content, binding)
        content = self._ensure_binding_citations(content, binding)
        # Keep METHOD /path claims intact for the false-fact gate.

        if "## 目录" not in content and "## Table of Contents" not in content:
            h2_sections = self._extract_or_seed_h2_sections(page, content)
            toc_lines = ["## 目录", ""]
            for idx, heading in enumerate(h2_sections, 1):
                toc_lines.append(f"{idx}. {heading}")
            content = "\n".join([content, "", *toc_lines]).strip()

        is_api_like_page = (
            page.category == WikiTaxonomyCategory.API_REFERENCE
            or "api" in str(getattr(page, "output_path", "")).lower()
            or "api" in str(getattr(page, "title", "")).lower()
        )
        if is_api_like_page:
            api_endpoints = self._evidence_backed_api_endpoints(page, composition_context)
            content = self._strip_unsupported_generic_api_claims(content, api_endpoints)
            if not api_endpoints:
                content = self._ensure_unresolved_api_evidence_marker(content)
            if "## API 分组" not in content:
                content += "\n\n## API 分组\n\n" + self._build_truthful_api_group_section(
                    api_endpoints
                )
            if "## 调用约定" not in content:
                content += "\n\n## 调用约定\n\n" + self._build_truthful_calling_conventions(
                    api_endpoints
                )
            if "## Schema 摘要" not in content:
                content += "\n\n## Schema 摘要\n\n" + self._build_truthful_api_schema_summary(
                    api_endpoints
                )

        if page.category == WikiTaxonomyCategory.DATA_MODELS:
            if "## 核心实体族" not in content:
                content += (
                    "\n\n## 核心实体族\n\n"
                    "本节按业务实体族进行归并，强调主键、生命周期和跨服务共享模型。"
                )
            if "## 服务模型聚合" not in content:
                content += (
                    "\n\n## 服务模型聚合\n\n"
                    "按服务边界聚合 DTO、Entity、Schema 与映射关系，避免堆叠原始模型定义。"
                )
            if "## 数据库与迁移摘要" not in content:
                content += (
                    "\n\n## 数据库与迁移摘要\n\n"
                    "汇总表结构演进、索引策略与迁移脚本影响范围，支持后续增量变更评估。"
                )

        is_api_page = page.category == WikiTaxonomyCategory.API_REFERENCE
        is_data_model_page = page.category == WikiTaxonomyCategory.DATA_MODELS
        needs_er_mermaid = is_data_model_page and not self._content_has_er_mermaid(content)
        needs_mermaid = (
            add_mermaid or page.diagram_requirements["required"]
        ) and not self._content_has_mermaid_fence(content)
        if needs_er_mermaid or needs_mermaid:
            endpoints = self._evidence_backed_api_endpoints(page, composition_context)
            models = getattr(composition_context, "models", [])
            has_diagram_evidence = bool(binding and binding.candidates)
            if is_api_page:
                has_diagram_evidence = bool(endpoints)
            if is_data_model_page:
                has_diagram_evidence = bool(models)
            blocks = (
                self._build_mermaid_blocks_from_planner(page, binding, composition_context)
                if has_diagram_evidence
                else []
            )
            if needs_er_mermaid:
                blocks = [block for block in blocks if "erdiagram" in block.lower()]
            missing = (
                "UNRESOLVED_API_FLOW：待确认调用链。"
                if is_api_page
                else "待确认：缺少绘图所需的源码证据。"
            )
            content += "\n\n## 架构图\n\n" + ("\n\n".join(blocks) if blocks else missing)

        from repo_wiki.evidence.citation_renderer import (
            PAGE_CITE_HEADING,
            render_page_cite_block,
        )

        candidates = list(getattr(binding, "candidates", []) or []) if binding else []

        # D2/D3: page-level cite becomes a file-level file:// link list.
        if candidates and PAGE_CITE_HEADING not in content:
            page_cite = render_page_cite_block(
                [candidate.span.file_path for candidate in candidates[:6]]
            )
            if page_cite:
                content += "\n\n## 源码引用\n\n" + page_cite + "\n"

        content = self._enrich_list_heavy_prose(content, binding)
        content = self._ensure_service_owner_hints(content, composition_context, binding)

        # D3: per-H2 章节来源 and per-mermaid 图表来源 (conservative; 待确认 when unmatched).
        content = self._append_section_sources(content, candidates)
        content = self._append_diagram_sources(content, candidates)

        if binding is not None and getattr(binding, "insufficient_evidence", False):
            if "## 证据状态" not in content:
                content += (
                    "\n\n## 证据状态\n\n"
                    "<!-- repo-wiki:low-confidence -->\n"
                    "待确认：本页证据不足（insufficient_evidence），未能绑定足够的源码证据；"
                    "正文中的实现细节均不得视为已验证事实，需补充证据后复核。"
                )

        return content.strip() + "\n"

    def _enrich_list_heavy_prose(self, content: str, binding: Any | None) -> str:
        """Turn list-only dumps into evidence-backed narrative without lowering thresholds."""
        from repo_wiki.evidence.citation_metrics import _outside_fences
        from repo_wiki.evidence.citation_renderer import CiteBlock

        lines = content.splitlines()
        visible = [line.strip() for line in _outside_fences(lines) if line.strip()]
        if not visible or "## 叙述摘要" in visible:
            return content
        list_items = sum(line.startswith(("- ", "* ", "+ ")) for line in visible)
        if list_items / len(visible) <= 0.6:
            return content

        entries: list[str] = []
        for candidate in (getattr(binding, "candidates", []) or [])[:4]:
            span = candidate.span
            link = CiteBlock(span.file_path, span.line_start, span.line_end).render_qoder_link()
            location = f"`{span.file_path}:{span.line_start}-{span.line_end}`"
            if span.symbol:
                location += f" ({span.symbol})"
            detail = ""
            source = getattr(span, "span_text", "") or ""
            if span.file_path.endswith(".py") and source:
                import ast
                import textwrap

                try:
                    module = ast.parse(textwrap.dedent(source))
                except SyntaxError:
                    # A span may end in the middle of a definition.
                    continue
                if module.body and isinstance(
                    module.body[0], (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
                ):
                    description = ast.get_docstring(module.body[0])
                    if description:
                        detail = description.splitlines()[0].strip()
            if detail:
                entries.append(f"{detail} {link}")
            elif span.symbol:
                entries.append(f"{span.symbol} 的定义位置见 {location}。{link}")
        if not entries:
            return content
        insert_at = next((i for i, line in enumerate(lines) if line.startswith("## ")), 1)
        summary = ["", "## 叙述摘要", "", *entries, ""]
        return "\n".join(lines[:insert_at] + summary + lines[insert_at:])

    def _ensure_service_owner_hints(
        self, content: str, composition_context: Any | None, binding: Any | None = None
    ) -> str:
        """Map only named inventory services cited by this page, with a precise source."""
        from repo_wiki.evidence.citation_renderer import CiteBlock, repository_citation_range
        from repo_wiki.verifier.citation_fact_coverage import extract_citation_refs_with_lines

        services = getattr(composition_context, "services", None)
        if not services or "## 服务归属" in content:
            return content
        locations = [
            location
            for ref in extract_citation_refs_with_lines(content)
            if (location := repository_citation_range(ref.raw, self.root))
        ]
        owners: dict[str, str] = {}
        for item in services:
            if not isinstance(item, dict):
                continue
            name = item.get("name") or item.get("service_id") or item.get("id")
            evidence = item.get("evidence_path") or item.get("file_path")
            if not isinstance(name, str) or not name.strip() or not evidence:
                continue
            for path, first, last in locations:
                if path != evidence:
                    continue
                if binding is not None and not any(
                    span.file_path == path
                    and span.line_start <= first <= last <= span.line_end
                    and name.strip()
                    in "\n".join(
                        span.span_text.splitlines()[
                            first - span.line_start : last - span.line_start + 1
                        ]
                    )
                    for span in (candidate.span for candidate in binding.candidates)
                ):
                    continue
                link = CiteBlock(path, first, last).render_qoder_link()
                owners[name.strip()] = f"- `{name.strip()}` 归属文件为 `{path}`，见{link}。"
                break
        if not owners:
            return content
        return "\n".join([content.rstrip(), "", "## 服务归属", "", *owners.values(), ""])

    def _append_section_sources(self, content: str, candidates: list[Any]) -> str:
        """Append a **章节来源** block at the end of each claim-bearing H2 section."""
        from repo_wiki.evidence.citation_metrics import (
            _SECTION_LABEL_RE,
            SOURCE_EXEMPT_HEADINGS,
            _outside_fences,
        )
        from repo_wiki.evidence.citation_renderer import (
            CiteBlock,
            SectionSource,
            repository_citation_range,
        )
        from repo_wiki.verifier.citation_fact_coverage import (
            FILE_LINK_PATTERN,
            extract_citation_refs_with_lines,
        )

        lines = content.splitlines()
        prose = _outside_fences(lines)
        h2_indices = [i for i, line in enumerate(prose) if line.startswith("## ")]
        if not h2_indices:
            return content
        insertions: dict[int, list[str]] = {}
        for pos, start in enumerate(h2_indices):
            heading = lines[start][3:].strip()
            if heading.casefold() in SOURCE_EXEMPT_HEADINGS:
                continue
            end = h2_indices[pos + 1] if pos + 1 < len(h2_indices) else len(lines)
            body_lines = prose[start + 1 : end]
            if any(_SECTION_LABEL_RE.match(line) for line in body_lines):
                continue
            body = "\n".join(body_lines)
            ranges: dict[tuple[str, int, int], None] = {}
            for ref in extract_citation_refs_with_lines(body):
                line = body_lines[ref.line - 1].lstrip()
                if (
                    line.startswith(("- ", "* ", "+ "))
                    and not FILE_LINK_PATTERN.sub("", line[2:]).strip()
                ):
                    # Diagram and page source lists do not substantiate prose claims.
                    continue
                location = repository_citation_range(ref.raw, self.root)
                if location is not None:
                    ranges[location] = None
            citations = [
                CiteBlock(path, first, last)
                for path, first, last in ranges
                if any(
                    candidate.span.file_path == path
                    and candidate.span.line_start <= first <= last <= candidate.span.line_end
                    for candidate in candidates
                )
            ]
            if not ranges:
                for candidate in candidates:
                    span = candidate.span
                    symbol = span.symbol
                    if symbol and len(symbol) >= 4:
                        pattern = rf"(?<![A-Za-z0-9_]){re.escape(symbol)}(?![A-Za-z0-9_])"
                        if re.search(pattern, body) and re.search(pattern, span.span_text):
                            citations.append(
                                CiteBlock(span.file_path, span.line_start, span.line_end, symbol)
                            )
            section = SectionSource(
                section_id=heading,
                page_id="",
                doc_type="section",
                citations=citations[:3],
            )
            insertions[end] = ["", section.render_qoder(), ""]
        if not insertions:
            return content
        out: list[str] = []
        for i, line in enumerate(lines):
            if i in insertions:
                out.extend(insertions[i])
            out.append(line)
        if len(lines) in insertions:
            out.extend(insertions[len(lines)])
        return "\n".join(out)

    def _append_diagram_sources(self, content: str, candidates: list[Any]) -> str:
        """Append **图表来源** after each mermaid block lacking one.

        Planner-built blocks already carry their own sources; remaining blocks are
        matched against candidate symbols appearing in the diagram text, else 待确认.
        """
        from repo_wiki.evidence.citation_metrics import _DIAGRAM_LABEL_RE
        from repo_wiki.evidence.citation_renderer import CiteBlock, DiagramSource
        from repo_wiki.evidence.ranking import _normalize_for_matching

        lines = content.splitlines()
        out: list[str] = []
        i = 0
        while i < len(lines):
            line = lines[i]
            out.append(line)
            if not line.strip().lower().startswith("```mermaid"):
                i += 1
                continue
            diagram_lines: list[str] = []
            j = i + 1
            while j < len(lines) and not lines[j].strip().startswith("```"):
                diagram_lines.append(lines[j])
                out.append(lines[j])
                j += 1
            if j < len(lines):
                out.append(lines[j])  # closing fence
            k = j + 1
            while k < len(lines) and not lines[k].strip():
                k += 1
            already_sourced = k < len(lines) and _DIAGRAM_LABEL_RE.match(lines[k])
            if not already_sourced:
                diagram_text = _normalize_for_matching("\n".join(diagram_lines))
                matched = [
                    candidate
                    for candidate in candidates
                    if candidate.span.symbol
                    and len(_normalize_for_matching(candidate.span.symbol)) >= 4
                    and _normalize_for_matching(candidate.span.symbol) in diagram_text
                ][:3]
                diagram = DiagramSource(
                    diagram_id="mermaid",
                    diagram_type="mermaid",
                    evidence_spans=[
                        CiteBlock(
                            file_path=candidate.span.file_path,
                            line_start=candidate.span.line_start,
                            line_end=candidate.span.line_end,
                            symbol=candidate.span.symbol,
                        )
                        for candidate in matched
                    ],
                )
                out.extend(["", diagram.render_qoder(), ""])
            i = j + 1
        return "\n".join(out)

    def _evidence_backed_api_endpoints(
        self,
        page: Any,
        composition_context: Any | None,
    ) -> list[dict[str, Any]]:
        if composition_context is None:
            return []

        raw_endpoints = getattr(composition_context, "endpoints", []) or []
        if not isinstance(raw_endpoints, list):
            return []

        required_keys = {
            str(item).upper().strip()
            for item in getattr(getattr(page, "source_requirements", None), "endpoints", []) or []
        }
        normalized: list[dict[str, Any]] = []
        for endpoint in raw_endpoints:
            if not isinstance(endpoint, dict):
                continue
            method = str(endpoint.get("method") or "").upper().strip()
            path = str(endpoint.get("path") or "").strip() or "/"
            if not method:
                continue
            if required_keys:
                endpoint_keys = {
                    path.upper(),
                    f"{method} {path}".upper(),
                    f"{method} {str(endpoint.get('path') or '').strip()}".upper(),
                }
                if endpoint_keys.isdisjoint(required_keys):
                    continue
            normalized.append(endpoint)
        return normalized[:25]

    def _strip_unlisted_api_method_paths(
        self,
        content: str,
        endpoints: list[dict[str, Any]],
    ) -> str:
        """Leave METHOD /path claims unchanged.

        Earlier accept rounds rewrote unlisted paths to ``UNRESOLVED_API_PATH`` and
        taught the verifier to skip them, which masked real inventory conflicts
        (including claims inside mermaid). Callers should rely on evidence-backed
        composition and the false-fact gate instead.
        """
        return content

    def _strip_unsupported_generic_api_claims(
        self,
        content: str,
        endpoints: list[dict[str, Any]],
    ) -> str:
        evidence_pairs = {
            (str(ep.get("method") or "").upper().strip(), str(ep.get("path") or "").strip())
            for ep in endpoints
        }
        has_bearer_evidence = any(
            str(ep.get("auth_type") or "").lower().strip() in {"bearer", "jwt", "oauth"}
            or "bearer" in str(ep.get("auth") or "").lower()
            for ep in endpoints
        )

        cleaned_lines: list[str] = []
        generic_resource_line = re.compile(
            r"^\s*-\s*(GET|POST|PUT|PATCH|DELETE)\s+(/resources(?:/\{id\})?)\s*[：:].*$",
            re.IGNORECASE,
        )
        generic_auth_line = re.compile(r"^\s*-\s*认证\s*[：:].*Bearer Token\s*$", re.IGNORECASE)
        for line in content.splitlines():
            resource_match = generic_resource_line.match(line)
            if resource_match:
                method = resource_match.group(1).upper()
                path = resource_match.group(2)
                if (method, path) not in evidence_pairs:
                    continue
            if generic_auth_line.match(line) and not has_bearer_evidence:
                cleaned_lines.append(
                    "- 认证: <!-- repo-wiki:unresolved api-auth --> "
                    "UNRESOLVED_API_AUTH（缺少认证证据，不能视为 Bearer Token 事实）"
                )
                continue
            if not has_bearer_evidence:
                line = line.replace('"auth": "Bearer token"', '"auth": "UNRESOLVED_API_AUTH"')
            cleaned_lines.append(line)
        return "\n".join(cleaned_lines).strip()

    def _ensure_unresolved_api_evidence_marker(self, content: str) -> str:
        if "UNRESOLVED_API_ENDPOINTS" in content:
            return content
        return (
            content.rstrip()
            + "\n\n## API 证据状态\n\n"
            + "<!-- repo-wiki:unresolved api-endpoints -->\n"
            + "UNRESOLVED_API_ENDPOINTS：未解析到证据支持的 API 端点；"
            + "现有结构内容均不得视为已验证接口事实。"
        )

    def _build_truthful_api_group_section(self, endpoints: list[dict[str, Any]]) -> str:
        if not endpoints:
            return (
                "<!-- repo-wiki:unresolved api-endpoints -->\n"
                "UNRESOLVED_API_ENDPOINTS：未在证据上下文中解析到接口端点；本节仅为结构占位，"
                "不得视为已验证 API 清单。"
            )

        lines = ["以下端点来自仓库扫描证据上下文：", ""]
        for endpoint in endpoints:
            method = str(endpoint.get("method") or "").upper().strip()
            path = str(endpoint.get("path") or "").strip()
            handler = str(endpoint.get("handler") or "").strip()
            file_path = str(endpoint.get("file_path") or "").strip()
            details = []
            if handler:
                details.append(f"handler `{handler}`")
            if file_path:
                line_number = endpoint.get("line_number") or endpoint.get("line_start")
                location = f"`{file_path}`"
                if line_number:
                    location += f":{line_number}"
                details.append(location)
            suffix = f"（{'，'.join(details)}）" if details else ""
            lines.append(f"- {method} {path}{suffix}")
        return "\n".join(lines)

    def _build_truthful_calling_conventions(self, endpoints: list[dict[str, Any]]) -> str:
        if not endpoints:
            return (
                "<!-- repo-wiki:unresolved api-calling-conventions -->\n"
                "UNRESOLVED_API_CALLING_CONVENTIONS：缺少端点、认证、幂等和错误处理证据；"
                "本节不声明 Bearer、网关、重试或 CRUD 语义。"
            )

        methods = sorted(
            {str(ep.get("method") or "").upper().strip() for ep in endpoints if ep.get("method")}
        )
        auth_values = sorted(
            {
                str(ep.get("auth_type") or ep.get("auth") or "").strip()
                for ep in endpoints
                if str(ep.get("auth_type") or ep.get("auth") or "").strip()
                and str(ep.get("auth_type") or ep.get("auth") or "").strip().lower() != "unknown"
            }
        )
        lines = [f"- HTTP 方法: {', '.join(methods)}" if methods else "- HTTP 方法: 未解析"]
        if auth_values:
            lines.append(f"- 认证: {', '.join(auth_values)}")
        else:
            lines.append(
                "- 认证: <!-- repo-wiki:unresolved api-auth --> "
                "UNRESOLVED_API_AUTH（证据中未声明认证方式）"
            )
        return "\n".join(lines)

    def _build_truthful_api_schema_summary(self, endpoints: list[dict[str, Any]]) -> str:
        if not endpoints:
            return (
                "<!-- repo-wiki:unresolved api-schema -->\n"
                "UNRESOLVED_API_SCHEMA：缺少请求体、响应体或 OpenAPI/源码字段证据；"
                "本节不合成通用 request/response/error schema。"
            )

        body_endpoints = [
            ep
            for ep in endpoints
            if ep.get("request_body") or ep.get("response_type") or ep.get("error_codes")
        ]
        if not body_endpoints:
            return (
                "<!-- repo-wiki:unresolved api-schema -->\n"
                "UNRESOLVED_API_SCHEMA：端点证据未提供请求体、响应体或错误码字段；"
                "未生成通用 schema。"
            )

        lines = ["证据中可确认的 schema 相关元数据：", ""]
        for endpoint in body_endpoints[:10]:
            method = str(endpoint.get("method") or "").upper().strip()
            path = str(endpoint.get("path") or "").strip()
            attrs = []
            if endpoint.get("request_body"):
                attrs.append("request_body=true")
            if endpoint.get("response_type"):
                attrs.append(f"response_type={endpoint.get('response_type')}")
            if endpoint.get("error_codes"):
                attrs.append(f"error_codes={endpoint.get('error_codes')}")
            lines.append(f"- {method} {path}: {', '.join(attrs)}")
        return "\n".join(lines)

    def _build_mermaid_blocks_from_planner(
        self,
        page: Any,
        binding: Any | None,
        composition_context: Any | None,
    ) -> list[str]:
        from repo_wiki.evidence.citation_renderer import CiteBlock, DiagramSource
        from repo_wiki.generator.composer import _category_to_doc_type
        from repo_wiki.generator.mermaid_planner import create_planner, create_renderer

        if composition_context is None:
            return []

        planner = create_planner(str(self.root))
        renderer = create_renderer()
        page_type = _category_to_doc_type(page.category)

        context: dict[str, Any] = {
            "modules": getattr(composition_context, "modules", []),
            "endpoints": getattr(composition_context, "endpoints", []),
            "data_models": getattr(composition_context, "models", []),
            "commands": getattr(composition_context, "commands", {}),
        }
        plans = planner.plan_diagram_for_page(
            page_id=page.page_id,
            page_type=page_type,
            evidence_binding=binding,
            context=context,
        )
        rendered_blocks: list[str] = []
        for plan in plans:
            rendered, is_valid, _ = renderer.render_diagram_with_validation(plan)
            if is_valid and rendered:
                block = f"```mermaid\n{rendered}\n```"
                # D3: cite exactly the spans the planner used for this diagram.
                diagram_source = DiagramSource(
                    diagram_id=getattr(plan, "diagram_id", page.page_id),
                    diagram_type="mermaid",
                    evidence_spans=[
                        CiteBlock(
                            file_path=span.file_path,
                            line_start=span.line_start,
                            line_end=span.line_end,
                            symbol=span.symbol,
                        )
                        for span in list(getattr(plan, "evidence_spans", []) or [])[:3]
                    ],
                )
                block += "\n\n" + diagram_source.render_qoder()
                rendered_blocks.append(block)
        return rendered_blocks

    def _extract_or_seed_h2_sections(self, page: Any, content: str) -> list[str]:
        headings = [m.group(1).strip() for m in self._HEADING_L2_PATTERN.finditer(content)]
        headings = [h for h in headings if h and h not in {"目录", "Table of Contents", "Contents"}]
        if headings:
            return headings[:10]
        return ["简介", "项目结构", "核心组件", "详细分析", "结论"]

    def _resolve_llm_page_limit(self) -> int | None:
        """Optional smoke-test page limit for real-provider validation runs."""
        import os

        raw = os.environ.get("REPO_WIKI_LLM_PAGE_LIMIT")
        if not raw:
            return None
        try:
            value = int(raw)
        except ValueError:
            return None
        return value if value > 0 else None

    def _resolve_llm_priority_mode(self) -> str:
        """Resolve page priority mode for spending limited real LLM calls."""
        import os

        mode = os.environ.get("REPO_WIKI_LLM_PRIORITY", "qoder").strip().lower()
        if mode in {"off", "none", "plan"}:
            return "plan"
        if mode in {"api", "overview", "qoder"}:
            return mode
        return "qoder"

    def _order_pages_for_llm_attempts(
        self,
        page_entries: list[tuple[int, Any]],
        priority_mode: str,
    ) -> list[tuple[int, Any]]:
        if priority_mode == "plan":
            return page_entries

        import os

        explicit_ids = [
            item.strip()
            for item in os.environ.get("REPO_WIKI_LLM_PRIORITY_PAGE_IDS", "").split(",")
            if item.strip()
        ]
        explicit_rank = {page_id: idx for idx, page_id in enumerate(explicit_ids)}

        def score(entry: tuple[int, Any]) -> tuple[int, int, int, str]:
            original_idx, page = entry
            page_id = str(getattr(page, "page_id", ""))
            title = str(getattr(page, "title", ""))
            output_path = str(getattr(page, "output_path", ""))
            category = str(
                getattr(getattr(page, "category", ""), "value", getattr(page, "category", ""))
            )
            text = f"{page_id} {title} {output_path} {category}".lower()

            if page_id in explicit_rank:
                return (0, explicit_rank[page_id], original_idx, page_id)

            exact_rank = self._core_page_exact_rank(page_id)
            if exact_rank is not None and priority_mode in {"qoder", "overview"}:
                return (1, exact_rank, original_idx, page_id)

            if priority_mode == "api":
                category_rank = self._api_priority_rank(text)
            elif priority_mode == "overview":
                category_rank = self._overview_priority_rank(text)
            else:
                category_rank = self._qoder_priority_rank(text)

            detail_rank = 0
            if "overview" in text or "概览" in text or "概述" in text:
                detail_rank -= 20
            if "index" in text:
                detail_rank -= 10
            if "consider-adding" in text:
                detail_rank += 100
            if "deep-dive" in text:
                detail_rank += 80
            return (10 + category_rank, detail_rank, original_idx, page_id)

        return sorted(page_entries, key=score)

    def _core_page_exact_rank(self, page_id: str) -> int | None:
        core_pages = [
            "project-overview",
            "architecture-overview",
            "api-overview",
            "data-models-overview",
            "core-services-index",
            "python-services-index",
            "frontend-applications-index",
            "deployment-overview",
            "security-overview",
            "development-guide",
            "troubleshooting-overview",
        ]
        try:
            return core_pages.index(page_id)
        except ValueError:
            return None

    def _qoder_priority_rank(self, text: str) -> int:
        priority = [
            ("project-overview", "项目概述"),
            ("architecture", "架构设计", "架构"),
            ("api", "API参考", "接口"),
            ("data-model", "data-models", "数据模型", "数据库"),
            ("core-services", "services", "核心服务"),
            ("overview", "概览", "概述"),
            ("python-services", "Python服务"),
            ("frontend", "前端应用"),
            ("deployment", "operations", "部署运维"),
            ("security", "安全合规"),
            ("development", "开发指南"),
            ("troubleshooting", "故障排除"),
        ]
        for rank, tokens in enumerate(priority):
            if any(token.lower() in text for token in tokens):
                return rank
        return len(priority) + 10

    def _api_priority_rank(self, text: str) -> int:
        if "api-overview" in text or "api参考" in text:
            return 0
        if "api" in text or "接口" in text:
            return 1
        return self._qoder_priority_rank(text) + 10

    def _overview_priority_rank(self, text: str) -> int:
        if "project-overview" in text or "项目概述" in text:
            return 0
        if "architecture" in text or "架构" in text:
            return 1
        if "overview" in text or "概览" in text:
            return 2
        return self._qoder_priority_rank(text) + 10

    def _resolve_composer_cache_path(self, output_dir: Path) -> Path:
        """Use a profile-level cache so long LLM generation can be resumed across runs."""
        import os

        raw = os.environ.get("REPO_WIKI_COMPOSER_CACHE_PATH")
        if raw:
            return Path(raw).expanduser().resolve()
        runs_root = output_dir.parent
        # Explicit --output used this cache before runs moved into a subdirectory.
        # Reuse that database across the CLI layout change.
        eval_root = runs_root.parent if runs_root.name == "runs" else runs_root
        shared = eval_root / ".runtime" / "composer_cache.sqlite3"
        nested = runs_root / ".runtime" / "composer_cache.sqlite3"
        return nested if nested.is_file() and not shared.is_file() else shared

    def _resolve_llm_page_timeout(self, config: Any) -> float:
        """Bound a single real-provider page call so a bad endpoint cannot empty a run."""
        raw = os.environ.get("REPO_WIKI_LLM_PAGE_TIMEOUT_SECONDS")
        if raw:
            try:
                value = float(raw)
            except ValueError:
                value = 20.0
            return max(1.0, value)

        configured_timeout = float(getattr(config, "timeout", 60.0) or 60.0)
        # 20s was too low for reasoning models (e.g. MiniMax-M3); keep a 300s ceiling.
        return max(1.0, min(configured_timeout, 300.0))

    def _resolve_llm_max_failures(self) -> int:
        """Limit repeated provider failures before falling back for the rest of the run."""
        import os

        raw = os.environ.get("REPO_WIKI_LLM_MAX_FAILURES")
        if not raw:
            return 3
        try:
            value = int(raw)
        except ValueError:
            return 3
        return max(1, value)

    def _resolve_llm_max_real_calls(self) -> int | None:
        """Optional cap for expensive real-provider validation runs."""
        import os

        raw = os.environ.get("REPO_WIKI_LLM_REAL_MAX_CALLS")
        if not raw:
            return None
        try:
            value = int(raw)
        except ValueError:
            return None
        return value if value >= 0 else None

    def _resolve_llm_concurrency(self) -> int:
        """Bound concurrent real-provider page calls."""
        import os

        raw = os.environ.get("REPO_WIKI_LLM_CONCURRENCY")
        if raw:
            try:
                value = int(raw)
            except ValueError:
                return 1
            return max(1, min(value, 8))
        return max(1, min(int(getattr(self.config.llm, "max_concurrent", 1) or 1), 8))

    def _provider_disabled_reason(
        self,
        max_provider_failures: int,
        max_real_provider_calls: int | None,
        provider_attempt_count: int,
    ) -> str:
        if (
            max_real_provider_calls is not None
            and provider_attempt_count >= max_real_provider_calls
        ):
            return f"provider disabled after {max_real_provider_calls} real-provider attempts"
        return f"provider disabled after {max_provider_failures} consecutive failures"

    def search(self, *, query: str, module: str | None = None, top_k: int = 10) -> dict[str, Any]:
        bootstrap(self.config)
        retrieval = RetrievalService(self.root, self.config)
        return retrieval.search(query=query, module=module, top_k=top_k)

    def graph(self, module: str) -> dict[str, Any]:
        bootstrap(self.config)
        graph_payload = read_json(
            self.root / ".repo-wiki" / "graph" / "knowledge_graph.json",
            {"modules": {}, "edges": []},
        )
        modules = graph_payload.get("modules", {}) if isinstance(graph_payload, dict) else {}
        edges = graph_payload.get("edges", []) if isinstance(graph_payload, dict) else []
        node = modules.get(module)
        if node is None:
            return {
                "module": module,
                "found": False,
                "suggestions": sorted(list(modules.keys()))[:20]
                if isinstance(modules, dict)
                else [],
            }
        connected_edges = [
            edge
            for edge in edges
            if isinstance(edge, dict) and (edge.get("from") == module or edge.get("to") == module)
        ]
        return {
            "module": module,
            "found": True,
            "node": node,
            "edges": connected_edges,
        }

    def verify(self, ci: bool = False) -> dict[str, Any]:
        bootstrap(self.config)
        retrieval = RetrievalService(self.root, self.config)
        verifier = VerifierService(self.root, retrieval_service=retrieval)
        started = time.perf_counter()
        result = verifier.verify(ci=ci)
        duration_ms = int((time.perf_counter() - started) * 1000)

        runtime_evidence: dict[str, Any] = {
            "status": "not-recorded",
            "run_id": None,
            "db_path": str(self.root / ".repo-wiki" / "index" / "runtime.sqlite3"),
        }
        runtime_store = None
        try:
            runtime_store = create_runtime_store(self.root)
            run_id = f"verify-{int(time.time() * 1000)}-{uuid.uuid4().hex[:8]}"
            runtime_store.save_verify_run(
                run_id=run_id,
                target_path=str(self.root),
                verify_result=result,
                duration_ms=duration_ms,
            )
            runtime_evidence = {
                "status": "recorded",
                "run_id": run_id,
                "duration_ms": duration_ms,
                "db_path": str(self.root / ".repo-wiki" / "index" / "runtime.sqlite3"),
                "grade_recorded": result.get("grade"),
            }
        except FileNotFoundError as exc:
            # Directory missing - runtime not initialized
            runtime_evidence = {
                "status": "not_initialized",
                "error_type": "directory_not_found",
                "error": f"Runtime directory not found: {exc}",
                "duration_ms": duration_ms,
                "db_path": str(self.root / ".repo-wiki" / "index" / "runtime.sqlite3"),
                "remediation": "Run init or index command to initialize runtime store",
            }
        except sqlite3.DatabaseError as exc:
            # Corrupt DB
            runtime_evidence = {
                "status": "error",
                "error_type": "database_corrupt",
                "error": f"Runtime database is corrupt: {exc}",
                "duration_ms": duration_ms,
                "db_path": str(self.root / ".repo-wiki" / "index" / "runtime.sqlite3"),
                "remediation": "Delete runtime.sqlite3 and re-run init to rebuild",
            }
        except Exception as exc:  # pragma: no cover - defensive path
            runtime_evidence = {
                "status": "error",
                "error_type": type(exc).__name__,
                "error": str(exc),
                "duration_ms": duration_ms,
                "db_path": str(self.root / ".repo-wiki" / "index" / "runtime.sqlite3"),
                "remediation": "Check disk space and permissions",
            }
        finally:
            if runtime_store is not None:
                runtime_store.close()

        result["runtime_evidence"] = runtime_evidence
        return result

    def cost_estimate(self) -> dict[str, Any]:
        bootstrap(self.config)
        module_index = read_yamlish(
            self.root / "ai/source-of-truth/module-index.yaml", {"modules": []}
        )
        api_index = read_yamlish(self.root / "ai/source-of-truth/api-index.yaml", {"endpoints": []})
        data_models = read_yamlish(
            self.root / "ai/source-of-truth/data-models.yaml", {"models": []}
        )
        meta = read_json(
            self.root / ".repo-wiki" / "index" / "meta.json", {"counts": {"chunks": 0, "files": 0}}
        )
        modules = module_index.get("modules", []) if isinstance(module_index, dict) else []
        endpoints = api_index.get("endpoints", []) if isinstance(api_index, dict) else []
        models = data_models.get("models", []) if isinstance(data_models, dict) else []
        chunks = int((meta.get("counts", {}) or {}).get("chunks", 0))
        docs = 5 + len(modules)
        estimated_tokens = (
            1800 + len(modules) * 900 + len(endpoints) * 60 + len(models) * 80 + chunks * 35
        )
        return {
            "module_count": len(modules),
            "endpoint_count": len(endpoints),
            "data_model_count": len(models),
            "chunk_count": chunks,
            "estimated_docs": docs,
            "estimated_tokens": estimated_tokens,
            "estimated_cost_hint": {
                "small_model_units": round(estimated_tokens / 1_000_000, 4),
                "notes": "Use provider pricing to multiply by estimated token units.",
            },
        }

    def _generation_engine(self, root: Path | None = None) -> GenerationEngine:
        generation_root = root or self.root
        return GenerationEngine(
            root=generation_root,
            config=GenerationConfig(
                model_init=self.config.llm.model_init,
                model_update=self.config.llm.model_update,
                model_verify=self.config.llm.model_verify,
                token_budget=4000,
            ),
            template_root=self._template_root(),
        )

    def _template_root(self) -> Path:
        target_templates = self.root / "templates"
        if target_templates.exists():
            return target_templates
        return _packaged_template_root()

    def _sync_runtime_store(self) -> dict[str, Any]:
        """Sync document hierarchy, section registry, and nav graph to runtime sqlite.

        This method provides fallback behavior for missing or corrupt runtime DB.
        Errors are captured with diagnostic info but do not block command execution.
        """
        runtime_store = None
        runtime_db_path = self.root / ".repo-wiki" / "index" / "runtime.sqlite3"
        try:
            runtime_store = create_runtime_store(self.root)
            self._register_sections(runtime_store)
            docs = self._collect_documents_for_runtime()
            for doc in docs:
                runtime_store.upsert_doc_hierarchy(
                    DocHierarchyRecord(
                        doc_type=doc["doc_type"],
                        doc_slug=doc["doc_slug"],
                        doc_path=doc["doc_path"],
                        layer=doc["layer"],
                        parent_slug=doc.get("parent_slug"),
                        title=doc.get("title"),
                        sort_order=doc.get("sort_order", 0),
                        generated_at=str(time.time()),
                    )
                )
            nav_nodes = self._sync_nav_graph(runtime_store, docs)
            exports = runtime_store.export_runtime_artifacts(self.root / ".repo-wiki" / "graph")
            return {
                "status": "ok",
                "db_path": str(runtime_db_path),
                "schema_version": runtime_store.current_schema_version(),
                "docs_synced": len(docs),
                "nav_nodes_synced": nav_nodes,
                "exported": {k: str(v) for k, v in exports.items()},
            }
        except FileNotFoundError as exc:
            # Directory missing - create and retry is handled by create_runtime_store
            return {
                "status": "error",
                "error_type": "directory_not_found",
                "error": f"Runtime directory missing: {exc}",
                "db_path": str(runtime_db_path),
                "remediation": "Run init command to create required directory structure",
            }
        except sqlite3.DatabaseError as exc:
            # Corrupt DB - provide clear diagnostic
            return {
                "status": "error",
                "error_type": "database_corrupt",
                "error": f"Runtime database is corrupt: {exc}",
                "db_path": str(runtime_db_path),
                "remediation": f"Delete {runtime_db_path} and re-run init to rebuild",
            }
        except Exception as exc:  # pragma: no cover - defensive path
            return {
                "status": "error",
                "error_type": type(exc).__name__,
                "error": str(exc),
                "db_path": str(runtime_db_path),
                "remediation": "Check disk space and permissions; re-run init if issue persists",
            }
        finally:
            if runtime_store is not None:
                runtime_store.close()

    def _register_sections(self, runtime_store: Any) -> None:
        for idx, section in enumerate(SECTION_DEFINITIONS):
            runtime_store.register_section(
                SectionRegistryRecord(
                    canonical_slug=section.canonical_slug,
                    title=section.title,
                    description=f"Section for {section.title}",
                    required_for_phase="phase-09",
                    sort_order=idx,
                    is_active=True,
                )
            )
            for alias in section.aliases:
                runtime_store.register_section_alias(alias, section.canonical_slug)

    def _collect_documents_for_runtime(self) -> list[dict[str, Any]]:
        docs: list[dict[str, Any]] = []
        sort_order = 0
        seen_keys: set[tuple[str, str]] = set()

        # Overview layer (00-05 contracts)
        for contract in CORE_DOCUMENT_CONTRACTS:
            path = (self.root / contract.output_path).resolve()
            if not path.exists():
                continue
            slug = path.stem.lower()
            key = ("overview", slug)
            if key in seen_keys:
                continue
            seen_keys.add(key)
            docs.append(
                {
                    "doc_type": "overview",
                    "doc_slug": slug,
                    "doc_path": str(path),
                    "layer": "overview",
                    "parent_slug": None,
                    "title": slug,
                    "sort_order": sort_order,
                }
            )
            sort_order += 1

        # Section layer: canonical directories + alias directories + flat files
        sections_dir = self.root / "docs" / "sections"
        if sections_dir.exists():
            section_candidates: list[tuple[str, Path]] = []
            for section in SECTION_DEFINITIONS:
                section_candidates.append(
                    (section.canonical_slug, sections_dir / section.canonical_slug / "index.md")
                )
                section_candidates.append(
                    (section.canonical_slug, sections_dir / f"{section.canonical_slug}.md")
                )
                for alias in section.aliases:
                    section_candidates.append(
                        (section.canonical_slug, sections_dir / alias / "index.md")
                    )
                    section_candidates.append(
                        (section.canonical_slug, sections_dir / f"{alias}.md")
                    )

            for canonical_slug, path in section_candidates:
                resolved = path.resolve()
                if not resolved.exists():
                    continue
                key = ("section", canonical_slug)
                if key in seen_keys:
                    continue
                seen_keys.add(key)
                docs.append(
                    {
                        "doc_type": "section",
                        "doc_slug": canonical_slug,
                        "doc_path": str(resolved),
                        "layer": "section",
                        "parent_slug": "00-overview",
                        "title": canonical_slug,
                        "sort_order": sort_order,
                    }
                )
                sort_order += 1

            for flat in sorted(sections_dir.glob("*.md")):
                stem = flat.stem.strip().lower()
                canonical = get_canonical_slug(stem) or stem
                key = ("section", canonical)
                if key in seen_keys:
                    continue
                seen_keys.add(key)
                docs.append(
                    {
                        "doc_type": "section",
                        "doc_slug": canonical,
                        "doc_path": str(flat.resolve()),
                        "layer": "section",
                        "parent_slug": "00-overview",
                        "title": flat.stem,
                        "sort_order": sort_order,
                    }
                )
                sort_order += 1

        # Module layer
        modules_dir = self.root / "docs" / "modules"
        if modules_dir.exists():
            for module_doc in sorted(modules_dir.glob("*.md")):
                slug = module_doc.stem.lower()
                key = ("module", slug)
                if key in seen_keys:
                    continue
                seen_keys.add(key)
                docs.append(
                    {
                        "doc_type": "module",
                        "doc_slug": slug,
                        "doc_path": str(module_doc.resolve()),
                        "layer": "module",
                        "parent_slug": "03-module-map",
                        "title": module_doc.stem,
                        "sort_order": sort_order,
                    }
                )
                sort_order += 1

        return docs

    def _sync_nav_graph(self, runtime_store: Any, docs: list[dict[str, Any]]) -> int:
        if not docs:
            return 0

        slug_to_doc = {doc["doc_slug"]: doc for doc in docs}
        path_to_slug = {Path(doc["doc_path"]).resolve(): doc["doc_slug"] for doc in docs}

        outgoing_map: dict[str, list[str]] = {}
        incoming_map: dict[str, set[str]] = {slug: set() for slug in slug_to_doc}

        for doc in docs:
            doc_path = Path(doc["doc_path"])
            content = read_text(doc_path)
            outgoing: list[str] = []
            for match in self._LOCAL_LINK_PATTERN.finditer(content):
                target = match.group(1).strip()
                if target.startswith(("http://", "https://", "#", "mailto:")):
                    continue
                resolved = (doc_path.parent / target).resolve()
                target_slug = path_to_slug.get(resolved)
                if target_slug and target_slug != doc["doc_slug"] and target_slug not in outgoing:
                    outgoing.append(target_slug)
                    incoming_map.setdefault(target_slug, set()).add(doc["doc_slug"])
            outgoing_map[doc["doc_slug"]] = outgoing

        for slug, doc in slug_to_doc.items():
            outgoing = sorted(outgoing_map.get(slug, []))
            incoming = sorted(incoming_map.get(slug, set()))
            affected = sorted({slug, *incoming, *outgoing})
            runtime_store.upsert_nav_node(
                doc_slug=slug,
                doc_type=doc["doc_type"],
                incoming_links=incoming,
                outgoing_links=outgoing,
                depth=0 if doc["doc_type"] == "overview" else 1,
                affected_pages=affected,
            )
        return len(slug_to_doc)


class StageTimer:
    def __init__(self) -> None:
        self.timings: dict[str, float] = {}
        self._active: dict[str, float] = {}

    def start(self, name: str) -> None:
        self._active[name] = time.perf_counter()

    def stop(self, name: str) -> None:
        started = self._active.pop(name, None)
        if started is None:
            return
        self.timings[name] = round(time.perf_counter() - started, 6)
