"""Export Qoder knowledge cards from the same sanitized files as the wiki scan."""

from __future__ import annotations

import ast
import json
import re
import tempfile
import tomllib
import uuid
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from repo_wiki.core.contracts import RepositorySnapshot
from repo_wiki.orchestration.eval_layout import get_git_branch
from repo_wiki.scanner.artifacts import is_product_source_path, should_emit_source_fact
from repo_wiki.scanner.docs_scanner import is_product_citation_source
from repo_wiki.scanner.repository_scanner import ScannedFile
from repo_wiki.verifier.external_baseline_registry import (
    CARD_FILENAMES,
    MODULE_CARD_TYPES,
)

SCHEMA_VERSION = 1
INDEX_PATH = "repowiki/knowledge/zh/_index.yaml"
LANGUAGES = {
    ".py": "Python",
    ".ts": "TypeScript",
    ".tsx": "TypeScript",
    ".js": "JavaScript",
    ".jsx": "JavaScript",
    ".go": "Go",
    ".java": "Java",
    ".kt": "Kotlin",
    ".rs": "Rust",
    ".sh": "Shell",
    ".css": "CSS",
    ".scss": "Sass",
}
MANIFESTS = {"pyproject.toml", "package.json", "go.mod", "pom.xml", "Cargo.toml"}
SKIP_REASONS = {
    "tech_stack": "没有模块本地的语言或运行时证据",
    "coding_conventions": "没有模块本地的格式或静态检查配置",
    "unique_setup_and_commands": "没有模块本地声明的命令入口",
    "build_system": "没有构建目标或构建系统声明",
    "configuration_system": "没有项目配置声明",
    "dependency_management": "没有依赖清单",
    "error_handling": "没有可定位的异常处理语句",
    "logging_system": "没有可定位的日志调用",
}


def knowledge_output_root(output_dir: Path) -> Path:
    return (output_dir / INDEX_PATH).parent


def _source_files(root: Path, files: list[ScannedFile]) -> dict[Path, str]:
    return {
        f.path: f.text
        for f in files
        if (f.text.strip() or f.path.name == "__init__.py")
        and not any(p.startswith(".") for p in f.path.parts[:-1])
        and not (root / f.path).is_symlink()
        and (root / f.path).resolve().is_relative_to(root)
        and is_product_source_path(f.path.as_posix())
        and is_product_citation_source(f.path.as_posix(), f.text)
        and (
            f.path.suffix in LANGUAGES
            or f.path.name in MANIFESTS
            or f.path.name
            in {
                "README.md",
                "Makefile",
                "Dockerfile",
                ".editorconfig",
                "ruff.toml",
                "tsconfig.json",
            }
        )
    }


def _module_scopes(snapshot: RepositorySnapshot, files: dict[Path, str]) -> set[Path]:
    parents = {parent for path in files for parent in path.parents}
    scopes = {Path(module.path) for module in snapshot.modules if Path(module.path) in parents}
    scopes.update(path.parent for path in files if path.name in MANIFESTS | {"__init__.py"})
    return scopes | {Path(".")}


def _imports(path: Path, tree: ast.Module, paths: set[Path]):
    """Resolve Python imports only when a concrete scanned target exists."""
    for node in sorted(ast.walk(tree), key=lambda n: getattr(n, "lineno", 0)):
        if not isinstance(node, (ast.Import, ast.ImportFrom)):
            continue
        for alias in node.names:
            bases = [Path("."), Path("src")]
            if isinstance(node, ast.ImportFrom):
                prefix = (node.module or "").replace(".", "/")
                if node.level:
                    if node.level > len(path.parents):
                        continue
                    bases = [path.parents[node.level - 1]]
                names = [Path(prefix) / alias.name, Path(prefix)]
                label = f"from {'.' * node.level}{node.module or ''} import {alias.name}"
            else:
                names = [Path(alias.name.replace(".", "/"))]
                label = f"import {alias.name}"
            targets = []
            for base in bases:
                for name in names:
                    candidate = base / name
                    options = [Path(f"{candidate}.py"), candidate / "__init__.py"]
                    match = next((item for item in options if item in paths), None)
                    if match is not None:
                        targets.append(match)
                        break
            if len(set(targets)) == 1:
                yield targets[0], f"{path}:{node.lineno} 的 {label} 引用 {targets[0]}。"


def _card_evidence(
    files: dict[Path, str], trees: dict[Path, ast.Module]
) -> dict[Path, dict[str, str]]:
    evidence: dict[Path, dict[str, str]] = defaultdict(dict)
    for path, content in files.items():
        cards = evidence[path]
        name = path.name
        if path.suffix in LANGUAGES and content.strip():
            cards["tech_stack"] = f"{path} 使用 {LANGUAGES[path.suffix]} 实现。"
        if name in MANIFESTS:
            cards["configuration_system"] = f"{path} 保存项目配置。"
        if name in {"go.mod", "pom.xml", "Cargo.toml"} or (
            name in {"pyproject.toml", "package.json"}
            and re.search(r'(?im)^\s*"?([\w.-]*dependencies)"?\s*[:=\]]', content)
        ):
            cards["dependency_management"] = f"仓库在 {path} 中声明依赖。"
        if name in {"ruff.toml", ".editorconfig"} or (
            name == "pyproject.toml" and "[tool.ruff" in content
        ):
            tool = "EditorConfig" if name == ".editorconfig" else "Ruff"
            cards["coding_conventions"] = f"{path} 为本目录配置了 {tool} 的代码风格规则。"
        if name == "pyproject.toml" and "[build-system]" in content:
            cards["build_system"] = f"{path} 的 build-system 表声明了 Python 包的构建方式。"
        if name == "Makefile":
            target = re.search(r"^([A-Za-z][\w.-]*):(?:\s|$)", content, re.M)
            if target:
                cards["build_system"] = f"{path} 使用 Make 组织目标，其中包括 {target[1]}。"
                cards["unique_setup_and_commands"] = (
                    f"在 {path.parent} 目录运行 make {target[1]} 可执行 {path} 中的同名目标。"
                )
        if name == "package.json":
            try:
                package = json.loads(content)
            except ValueError:
                package = {}
            scripts = package.get("scripts") if isinstance(package, dict) else None
            if isinstance(scripts, dict):
                script = next((s for s in sorted(scripts) if re.fullmatch(r"[\w:-]+", s)), None)
                if script:
                    cards["unique_setup_and_commands"] = (
                        f"{path} 在 scripts 中声明了 {script} 命令。"
                    )
                if "build" in scripts:
                    cards["build_system"] = f"{path} 的 scripts.build 定义了构建入口。"
        if path.suffix in {".css", ".scss"} and "{" in content:
            cards["frontend_style"] = f"{path} 使用 {LANGUAGES[path.suffix]} 定义界面样式。"
        tree = trees.get(path)
        if tree is not None:
            for node in ast.walk(tree):
                if isinstance(node, ast.ExceptHandler):
                    cards.setdefault(
                        "error_handling", f"{path}:{node.lineno} 使用 except 分支处理异常。"
                    )
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and isinstance(node.func.value, ast.Name)
                    and node.func.value.id in {"logging", "logger"}
                    and node.func.attr
                    in {"getLogger", "debug", "info", "warning", "error", "exception"}
                ):
                    cards.setdefault(
                        "logging_system",
                        f"{path}:{node.lineno} 调用 {node.func.value.id}.{node.func.attr}。",
                    )
    return evidence


def _label(name: str) -> str:
    cleaned = re.sub(r'[\\/:\x00-\x1f*?"<>|]', "_", name).strip(". ")[:90]
    return cleaned or "模块"


def _versions(files: dict[Path, str]) -> dict[Path, tuple[Path, str]]:
    """Link explicitly versioned variants of the same package in parallel directories."""
    packages: dict[tuple[Path, str, str], list[tuple[tuple[int, ...], Path, str]]] = defaultdict(
        list
    )
    for path, text in files.items():
        try:
            if path.name == "pyproject.toml":
                project = tomllib.loads(text).get("project", {})
            elif path.name == "package.json":
                project = json.loads(text)
            else:
                continue
        except ValueError:
            continue
        if not isinstance(project, dict):
            continue
        name, version = project.get("name"), project.get("version")
        if (
            not isinstance(name, str)
            or not isinstance(version, str)
            or not re.fullmatch(r"\d{1,8}(?:\.\d{1,8}){1,3}", version)
        ):
            continue
        packages[path.parent.parent, path.name, name].append(
            (tuple(map(int, version.split("."))), path, version)
        )
    variants = {}
    for (_, _, name), versions in packages.items():
        ordered = sorted(versions)
        for old, new in zip(ordered, ordered[1:], strict=False):
            if new[0] > old[0]:
                reason = (
                    f"{new[1]} 和 {old[1]} 分别声明同一软件包 {name} 的版本 {new[2]} 和 {old[2]}。"
                )
                variants[new[1].parent] = (old[1].parent, reason)
    return variants


def export_knowledge_cards(
    repo_root: Path,
    snapshot: RepositorySnapshot,
    scanned_files: list[ScannedFile],
    output_dir: Path,
    *,
    commit: str,
) -> dict[str, Any]:
    from repo_wiki.knowledge_cards.validator import validate_knowledge_cards

    root = repo_root.resolve()
    files = _source_files(root, scanned_files)
    scopes = _module_scopes(snapshot, files)
    root_scope = Path(".")
    owners = {path: next(p for p in path.parents if p in scopes) for path in files}
    grouped: dict[Path, list[Path]] = defaultdict(list)
    for path, owner in sorted(owners.items()):
        grouped[owner].append(path)
    trees = {}
    for path, content in files.items():
        if path.suffix == ".py":
            try:
                trees[path] = ast.parse(content, filename=str(path))
            except (SyntaxError, ValueError):
                continue
    edges: dict[Path, dict[Path, str]] = defaultdict(dict)
    related: dict[Path, dict[Path, str]] = defaultdict(dict)
    paths = set(files)
    for path, tree in sorted(trees.items()):
        for target, reason in _imports(path, tree, paths):
            owner, dependency = owners[path], owners[target]
            if owner != dependency:
                edges[owner].setdefault(dependency, reason)
                related[dependency].setdefault(owner, reason)
    evidence = _card_evidence(files, trees)
    versions = _versions(files)
    children: dict[Path, list[Path]] = defaultdict(list)
    directories: dict[Path, Path] = {}
    ids = {scope: ("root" if scope == root_scope else f"root/{scope}") for scope in scopes}
    used_names: dict[Path, set[str]] = defaultdict(set)
    for scope in sorted(scopes, key=lambda p: (len(p.parts), p)):
        if scope == root_scope:
            directories[scope] = Path(_label(snapshot.repository.name))
            continue
        parent = next(p for p in scope.parents if p in scopes)
        children[parent].append(scope)
        title = _label(scope.name)
        name = title
        ordinal = 1
        while name.casefold() in used_names[parent] or Path(name).suffix.lower() in {
            ".md",
            ".yaml",
        }:
            ordinal += 1
            name = f"{title} ({ordinal})"
        used_names[parent].add(name.casefold())
        directories[scope] = directories[parent] / name

    entities: dict[Path, str] = {}
    for ep in snapshot.endpoints:
        path = Path(ep.file_path)
        if path in files and should_emit_source_fact(ep):
            entities.setdefault(
                owners[path], f"{path} 中的 {ep.handler} 处理 {ep.method} {ep.path}"
            )
    for path, tree in sorted(trees.items()):
        symbol = next(
            (
                n
                for n in tree.body
                if isinstance(n, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
                and not n.name.startswith("_")
            ),
            None,
        )
        if symbol:
            entities.setdefault(owners[path], f"{path}:{symbol.lineno} 定义了 {symbol.name}")

    repository_id = uuid.uuid5(uuid.NAMESPACE_URL, f"{snapshot.repository.name}/{commit}")
    nodes: dict[str, Any] = {}
    skipped: dict[str, dict[str, str]] = {}
    card_count = 0
    destination = knowledge_output_root(output_dir)
    if destination.resolve() != output_dir.resolve() / INDEX_PATH.rsplit("/", 1)[0]:
        raise ValueError("knowledge output must be inside the selected run")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as temp:
        staging = Path(temp) / "zh"
        staging.mkdir()
        for scope, directory in directories.items():
            local = grouped[scope]
            title = directory.name
            key = ids[scope]
            nested = children[scope]
            data = {
                "scope": [f"{scope}/"]
                if scope != root_scope
                else [str(p) for p in local] or [f"{p}/" for p in nested],
                "source_files": [str(p) for p in local],
                "depends_on": [
                    {"path": ids[p], "reason": reason} for p, reason in edges[scope].items()
                ],
                "related_to": [
                    {"path": ids[p], "reason": reason} for p, reason in related[scope].items()
                ],
                "version_of": [{"path": ids[versions[scope][0]], "reason": versions[scope][1]}]
                if scope in versions
                else [],
            }
            nodes[key] = {
                "dir_name": title,
                "title": title,
                "children": [ids[p] for p in nested],
                **data,
            }
            cards = {}
            fact = entities.get(scope)
            if not fact and local:
                representative = next((path for path in local if files[path].strip()), local[0])
                fact = f"本模块收录了 {representative} 等 {len(local)} 个仓库文件"
            if not fact and nested:
                fact = f"子模块包括 {'、'.join(str(p) for p in nested[:3])}"
            if fact:
                cards["overview"] = f"{title} 中，{fact}。"
                boundary = next(iter(edges[scope].values()), "")
                if not boundary and nested:
                    boundary = (
                        f"{title} 将 {'、'.join(str(p) for p in nested[:3])} 组织为独立的子模块。"
                    )
                if not boundary and local:
                    boundary = f"在 {scope} 下，{local[0]} 是该模块的实现文件。"
                cards["architecture_design"] = f"{fact}。{boundary}"
            for path in local:
                for kind, prose in evidence[path].items():
                    if kind in MODULE_CARD_TYPES:
                        cards.setdefault(kind, prose)
            repo_cards = []
            if scope == root_scope:
                for path in sorted(files, key=lambda p: (len(p.parts), p)):
                    for kind, prose in evidence[path].items():
                        if kind not in MODULE_CARD_TYPES and kind not in cards:
                            cards[kind] = prose
                            repo_cards.append(kind)
            skipped[key] = {
                k: v
                for k, v in SKIP_REASONS.items()
                if k not in cards and (scope == root_scope or k in MODULE_CARD_TYPES)
            }
            module_id = uuid.uuid5(repository_id, key)
            module = {
                "schema_version": 1,
                "module_path": key,
                "title": title,
                **data,
                "kk_module_id": str(module_id),
                "kk_cards": {
                    k: {
                        "id": str(uuid.uuid5(module_id, k)),
                        "title": title if k in MODULE_CARD_TYPES else k,
                    }
                    for k in cards
                },
                "kk_repo_cards": repo_cards,
            }
            module_dir = staging / directory
            module_dir.mkdir(parents=True, exist_ok=True)
            (module_dir / "_module.yaml").write_text(
                yaml.safe_dump(module, allow_unicode=True, sort_keys=False), encoding="utf-8"
            )
            for kind, prose in cards.items():
                (module_dir / CARD_FILENAMES.get(kind, f"{kind}.md")).write_text(
                    prose + "\n", encoding="utf-8"
                )
            card_count += len(cards)
        index = {
            "schema_version": 1,
            "locale": "zh-CN",
            "commit": commit,
            "branch": get_git_branch(root) or "detached",
            "exported_at": datetime.now(UTC).isoformat(),
            "modules": nodes,
            "skipped_cards": skipped,
        }
        (staging / "_index.yaml").write_text(
            yaml.safe_dump(index, allow_unicode=True, sort_keys=False), encoding="utf-8"
        )
        previous = Path(temp) / "previous"
        if destination.exists():
            destination.rename(previous)
        try:
            staging.rename(destination)
        except OSError:
            if previous.exists():
                previous.rename(destination)
            raise
    return {
        "index": INDEX_PATH,
        "module_count": len(nodes),
        "card_count": card_count,
        "skipped_cards": skipped,
        "validation": validate_knowledge_cards(destination),
    }
