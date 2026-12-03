import json
import shutil

import pytest
import yaml

from repo_wiki.core.config import RepoWikiConfig
from repo_wiki.knowledge_cards import (
    export_knowledge_cards,
    knowledge_output_root,
    validate_knowledge_cards,
)
from repo_wiki.knowledge_cards.exporter import INDEX_PATH
from repo_wiki.scanner import RepositoryScanner
from repo_wiki.verifier.qoder_strict_verifier import verify_qoder_like


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _export(repo, run):
    config = RepoWikiConfig.model_validate(
        {"project": {"root": str(repo), "exclude": ["ignored/**"]}}
    )
    snapshot, files = RepositoryScanner(config).scan_with_files()
    return export_knowledge_cards(repo, snapshot, files, run, commit="a" * 40)


@pytest.fixture()
def exported(tmp_path):
    repo, run = tmp_path / "sample", tmp_path / "run"
    for path, text in {
        "README.md": "# Example\n",
        "app/__init__.py": "",
        "app/schema/__init__.py": "",
        "app/schema/model.py": "class Item:\n    pass\n",
        "app/start.py": "from .schema.model import Item\n\ndef run():\n    return Item()\n",
        "app/Makefile": "check:\n\tpython -m pytest\n",
        "app/style.css": "a { display: block; }\n",
        ".trellis/private.py": "class Private: pass",
        "ignored/internal.py": "class Ignored: pass",
        "variants/v1/package.json": '{"name":"example", "version":"1.0.0"}',
        "variants/v2/package.json": '{"name":"example", "version":"2.0.0"}',
    }.items():
        _write(repo / path, text)
    result = _export(repo, run)
    assert result["validation"]["valid"], result
    return repo, run, result


def test_nested_contract_evidence_and_repeatable_ids(exported):
    repo, run, result = exported
    root = knowledge_output_root(run)
    index = yaml.safe_load((root / "_index.yaml").read_text())
    parent = root / "sample" / "app"
    before = (parent / "_module.yaml").read_bytes()
    schema = yaml.safe_load((parent / "schema/_module.yaml").read_text())
    assert "root/app/schema" in index["modules"]["root/app"]["children"]
    assert (
        schema["related_to"][0]["reason"]
        == "app/start.py:1 的 from .schema.model import Item 引用 app/schema/model.py。"
    )
    assert schema["related_to"][0]["path"] == "root/app"
    assert schema["kk_repo_cards"] == []
    assert "coding_conventions" in result["skipped_cards"]["root/app/schema"]
    assert "unique_setup_and_commands" not in schema["kk_cards"]
    assert (parent / "特殊配置与命令.md").is_file()
    assert not (root / "sample/特殊配置与命令.md").exists()
    assert result["validation"]["unknown_card_types"] == ["frontend_style"]
    assert index["modules"]["root/variants/v2"]["version_of"][0]["path"] == "root/variants/v1"
    assert ".trellis" not in str(index) and "ignored/" not in str(index)
    _export(repo, run)
    assert before == (parent / "_module.yaml").read_bytes()
    (repo / "app/Makefile").unlink()
    _export(repo, run)
    assert not (parent / "特殊配置与命令.md").exists()


@pytest.mark.parametrize(
    "damage",
    ["missing_card", "missing_index", "bad_child", "bad_reason", "duplicate_id", "unsafe_kind"],
)
def test_strict_verification_handles_damaged_trees(exported, damage):
    _, run, _ = exported
    root = knowledge_output_root(run)
    index_file = root / "_index.yaml"
    index = yaml.safe_load(index_file.read_text())
    module_file = root / "sample/app/_module.yaml"
    module = yaml.safe_load(module_file.read_text())
    if damage == "missing_card":
        (module_file.parent / "概述.md").unlink()
    elif damage == "missing_index":
        shutil.rmtree(root)
    elif damage == "bad_child":
        index["modules"]["root"]["children"] = ["root"]
        index_file.write_text(yaml.safe_dump(index))
    elif damage == "bad_reason":
        module["depends_on"][0]["reason"] = " "
        module_file.write_text(yaml.safe_dump(module))
    elif damage == "duplicate_id":
        module["kk_cards"]["overview"]["id"] = module["kk_module_id"]
        module_file.write_text(yaml.safe_dump(module))
    else:
        module["kk_cards"]["../secret"] = module["kk_cards"].pop("overview")
        module_file.write_text(yaml.safe_dump(module))
    _write(
        run / "manifest.json",
        json.dumps({"version": "1.2", "metadata": {"knowledge_index": INDEX_PATH}}),
    )
    assert not validate_knowledge_cards(root)["valid"]
    report = verify_qoder_like(run)
    assert "QODER_KNOWLEDGE_CARD_SCHEMA" in report["hard_gate_codes"]
    assert report["grade"] == "FAIL"
