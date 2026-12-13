"""Database pages must bind to actual product schema and migration implementations."""

from pathlib import Path

from repo_wiki.core.config import RepoWikiConfig
from repo_wiki.evidence.ranking import (
    _evidence_roots_for_non_service_page,
    _within_evidence_roots,
    rank_evidence_for_page,
)
from repo_wiki.generator.composer import _source_excerpts
from repo_wiki.orchestration.service import RepoWikiService
from repo_wiki.scanner.repository_scanner import RepositoryScanner, ScannedFile

ARCHITECTURE = "database-architecture"
MIGRATION = "database-migration-strategy"

STORE = '''class Other:
    pass

class Storage:
    def apply_migrations(self, conn):
        conn.execute("""
            CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY)
        """)
        for version in sorted(MIGRATIONS):
            conn.executescript(MIGRATIONS[version])
            conn.execute("INSERT INTO schema_migrations VALUES (?)", (version,))
'''


def _database_plan(root: Path):
    service = RepoWikiService(RepoWikiConfig.model_validate({"project": {"root": str(root)}}))
    plan = service._build_qoder_like_page_plan(RepositoryScanner(service.config).scan())
    plan.pages = [page for page in plan.pages if page.page_id in {ARCHITECTURE, MIGRATION}]
    assert len(plan.pages) == 2
    return service, plan


def test_embedded_migrations_bind_only_executing_spans_and_record_exact_scope(tmp_path):
    service, plan = _database_plan(tmp_path)
    files = [
        ScannedFile(Path("src/persistence/store.py"), STORE),
        ScannedFile(Path("other/store.py"), "class Storage: pass"),
        ScannedFile(Path("tests/store.py"), STORE),
        ScannedFile(Path("app/fixtures/store.py"), STORE),
    ]
    spans = service._extract_evidence_spans(files)
    for _ in range(2):
        bindings = service._bind_evidence_to_plan(plan, spans, files)
        for page in plan.pages:
            binding = bindings[page.page_id]
            assert not binding.insufficient_evidence
            assert binding.bound_count == 1
            item = binding.candidates[0].span
            assert (item.file_path, item.symbol, item.line_start) == (
                "src/persistence/store.py",
                "apply_migrations",
                5,
            )
            assert item.span_text == "\n".join(
                STORE.splitlines()[item.line_start - 1 : item.line_end]
            )
            assert "conn.executescript" in _source_excerpts(binding)["S1"].block
            roots = _evidence_roots_for_non_service_page(page)
            assert roots.count(item.file_path) == 1
            assert not _within_evidence_roots("other/store.py", roots)


def test_schema_initialization_alone_does_not_prove_a_migration_strategy(tmp_path):
    service, plan = _database_plan(tmp_path)
    files = [
        ScannedFile(
            Path("src/cache.py"),
            'def initialize(conn):\n    conn.execute("CREATE TABLE cache (key TEXT)")',
        )
    ]
    bindings = service._bind_evidence_to_plan(plan, service._extract_evidence_spans(files), files)
    assert bindings[ARCHITECTURE].bound_count == 1
    assert bindings[MIGRATION].insufficient_evidence


def test_alter_table_is_migration_evidence_without_a_version_table(tmp_path):
    service, plan = _database_plan(tmp_path)
    files = [
        ScannedFile(
            Path("src/storage.py"),
            'def upgrade(conn):\n    conn.execute("alter table books add column genre text")',
        )
    ]
    bindings = service._bind_evidence_to_plan(plan, service._extract_evidence_spans(files), files)
    assert bindings[MIGRATION].candidates[0].span.symbol == "upgrade"


def test_parser_examples_and_test_sql_leave_database_pages_unbound(tmp_path):
    service, plan = _database_plan(tmp_path)
    files = [
        ScannedFile(Path("src/scanner.py"), f"def parse_migrations():\n    return {STORE!r}"),
        ScannedFile(Path("test/store.py"), STORE),
        ScannedFile(Path("src/truncated.py"), STORE + "\n    def incomplete("),
        ScannedFile(Path("scripts/report.py"), STORE),
        ScannedFile(Path("src/test_store.py"), STORE),
        ScannedFile(Path("tests/migrations/001.sql"), "CREATE TABLE demo (id INTEGER);"),
    ]
    bindings = service._bind_evidence_to_plan(plan, service._extract_evidence_spans(files), files)
    assert all(binding.insufficient_evidence for binding in bindings.values())


def test_declared_database_paths_and_module_ownership_still_apply(tmp_path):
    service, plan = _database_plan(tmp_path)
    files = [
        ScannedFile(Path("app/migrations/001.sql"), "CREATE TABLE users (id INTEGER);"),
        ScannedFile(Path("other/store.py"), STORE),
    ]
    spans = service._extract_evidence_spans(files)
    for page in plan.pages:
        ranked = rank_evidence_for_page(page, spans)
        assert [candidate.span.file_path for candidate in ranked] == ["app/migrations/001.sql"]
        page.source_requirements.modules = ["app"]
        assert not rank_evidence_for_page(
            page, [s for s in spans if s.file_path == "other/store.py"]
        )
        page.source_requirements.modules = []
        page.source_requirements.files = ["app/store.py"]
        assert not rank_evidence_for_page(page, spans)
