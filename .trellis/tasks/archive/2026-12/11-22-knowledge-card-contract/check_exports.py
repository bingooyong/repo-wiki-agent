"""Replay both frozen revisions in disposable checkouts and compare their knowledge cards."""

import argparse
import ast
import json
import random
import re
import subprocess
import tempfile
from pathlib import Path

import yaml

from repo_wiki.core.config import RepoWikiConfig
from repo_wiki.knowledge_cards import export_knowledge_cards, knowledge_output_root
from repo_wiki.scanner import RepositoryScanner
from repo_wiki.verifier.external_baseline_registry import collect_knowledge_stats
from repo_wiki.verifier.qoder_baseline_registry import compute_baseline_fingerprint


def compare(repo, work):
    baseline = repo / ".qoder/repowiki/knowledge/zh"
    before = compute_baseline_fingerprint(baseline)
    reference = yaml.safe_load((baseline / "_index.yaml").read_text())
    source = work / repo.name
    subprocess.run(
        ["git", "clone", "-q", "--shared", "--no-checkout", str(repo), str(source)], check=True
    )
    rev = reference["commit"]
    subprocess.run(["git", "-C", str(source), "checkout", "-q", "--detach", rev], check=True)
    config = RepoWikiConfig.model_validate({"project": {"name": repo.name, "root": str(source)}})
    snapshot, files = RepositoryScanner(config).scan_with_files()
    output = work / f"{repo.name}-run"
    exported = export_knowledge_cards(source, snapshot, files, output, commit=rev)
    assert exported["validation"]["valid"], exported["validation"]
    generated = knowledge_output_root(output)
    index = yaml.safe_load((generated / "_index.yaml").read_text())
    assert index["commit"] == rev
    old, new = collect_knowledge_stats(baseline), collect_knowledge_stats(generated)
    scopes = {p.rstrip("/") for m in index["modules"].values() for p in m["scope"]}
    missing = [
        key
        for key, node in reference["modules"].items()
        if not any(p.rstrip("/") in scopes for p in node["scope"])
    ]
    relations = [
        r
        for node in index["modules"].values()
        for field in ("depends_on", "related_to", "version_of")
        for r in node[field]
    ]
    reasons = sorted({r["reason"] for r in relations if " 引用 " in r["reason"]})
    sample = []
    for reason in random.Random(1122).sample(reasons, min(10, len(reasons))):
        match = re.fullmatch(r"(.+):(\d+) 的 (.+) 引用 (.+)。", reason)
        assert match
        path, line, statement, target = match.groups()
        tree = ast.parse((source / path).read_text(encoding="utf-8-sig"))
        imports = [
            n
            for n in ast.walk(tree)
            if isinstance(n, (ast.Import, ast.ImportFrom)) and n.lineno == int(line)
        ]
        parsed = ast.parse(statement).body[0]
        assert isinstance(parsed, (ast.Import, ast.ImportFrom))
        assert any(
            type(n) is type(parsed)
            and getattr(n, "module", "") == getattr(parsed, "module", "")
            and getattr(n, "level", 0) == getattr(parsed, "level", 0)
            and parsed.names[0].name in {a.name for a in n.names}
            for n in imports
        )
        assert (source / target).is_file()
        sample.append({"source": path, "line": int(line), "statement": statement, "target": target})
    assert compute_baseline_fingerprint(baseline) == before
    return {
        "source_commit": rev,
        "baseline_sha256": before[0],
        "schema": exported["validation"],
        "module_count": {"baseline": old["module_count"], "generated": new["module_count"]},
        "baseline_modules_with_exact_scope_member": len(reference["modules"]) - len(missing),
        "baseline_modules_without_exact_scope_member": missing,
        "coverage_gap_explanation": (
            "The exporter follows sanitized scanner scopes and does not synthesize documentation-only, "
            "fixture, or empty taxonomy modules. Missing baseline scopes are retained for review."
            if missing
            else "All baseline scopes are represented."
        ),
        "card_type_counts": {
            "baseline": old["card_type_counts"],
            "generated": new["card_type_counts"],
        },
        "card_type_coverage": len(new["card_type_counts"].keys() & old["card_type_counts"].keys())
        / len(old["card_type_counts"]),
        "relation_count": len(relations),
        "relation_reason_coverage": sum(bool(r["reason"].strip()) for r in relations)
        / len(relations),
        "unique_import_sample": sample,
        "skipped_card_count": sum(map(len, exported["skipped_cards"].values())),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repos", type=Path, nargs="+")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as temp:
        report = {repo.name: compare(repo.resolve(), Path(temp)) for repo in args.repos}
    assert sum(len(entry["unique_import_sample"]) for entry in report.values()) >= 10
    Path(__file__).with_name("comparison.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    )
