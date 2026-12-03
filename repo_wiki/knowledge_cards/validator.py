"""Validate an on-disk Qoder index, module tree, relations and card payloads."""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any, Literal, TypeVar
from uuid import UUID

import yaml
from pydantic import BaseModel, Field, StringConstraints, ValidationError

from repo_wiki.verifier.external_baseline_registry import CARD_FILENAMES, MODULE_CARD_TYPES

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Model = TypeVar("Model", bound=BaseModel)


class Relation(BaseModel):
    path: Text
    reason: Text


class ModuleFacts(BaseModel):
    title: Text
    scope: list[Text] = Field(min_length=1)
    source_files: list[Text]
    depends_on: list[Relation]
    related_to: list[Relation]
    version_of: list[Relation] = Field(default_factory=list)


class IndexEntry(ModuleFacts):
    dir_name: Text
    children: list[Text]


class Index(BaseModel):
    schema_version: Literal[1]
    locale: Literal["zh-CN"]
    commit: Text
    branch: Text
    exported_at: datetime
    modules: dict[Text, IndexEntry]


class Card(BaseModel):
    id: UUID
    title: Text


class ModuleDocument(ModuleFacts):
    schema_version: Literal[1]
    module_path: Text
    kk_module_id: UUID
    kk_cards: dict[Text, Card]
    kk_repo_cards: list[Text] = Field(default_factory=list)


def _read(path: Path, model: type[Model]) -> Model:
    return model.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


def validate_knowledge_cards(root: Path) -> dict[str, Any]:
    errors: list[str] = []
    unknown: set[str] = set()
    visited: set[str] = set()
    expected: set[Path] = {root / "_index.yaml"}
    uuids: set[UUID] = set()
    try:
        if root.is_symlink() or any(p.is_symlink() for p in root.rglob("*")):
            raise ValueError("knowledge tree contains a symbolic link")
        index = _read(root / "_index.yaml", Index)
        pending = [("root", root)]
        while pending:
            key, parent = pending.pop()
            if key in visited or key not in index.modules:
                errors.append(f"duplicate or unknown child: {key}")
                continue
            visited.add(key)
            entry = index.modules[key]
            name = entry.dir_name
            if name in {".", ".."} or "/" in name or "\\" in name:
                raise ValueError(f"unsafe module directory: {name}")
            directory = parent / name
            file = directory / "_module.yaml"
            if file in expected:
                raise ValueError(f"duplicate module directory: {directory}")
            expected.add(file)
            module = _read(file, ModuleDocument)
            if module.module_path != key or any(
                getattr(module, field) != getattr(entry, field)
                for field in ModuleFacts.model_fields
            ):
                errors.append(f"{key}: index and module metadata differ")
            if any(
                Path(p).is_absolute() or ".." in Path(p).parts
                for p in entry.scope + entry.source_files
            ):
                errors.append(f"{key}: unsafe source path")
            if any(
                r.path == key or r.path not in index.modules
                for r in entry.depends_on + entry.related_to + entry.version_of
            ):
                errors.append(f"{key}: self-referential or unknown relation target")
            cards = module.kk_cards
            if {"overview", "architecture_design"} - cards.keys():
                errors.append(f"{key}: missing required module cards")
            cross = set(cards) - set(MODULE_CARD_TYPES)
            if cross != set(module.kk_repo_cards) or (key != "root" and cross):
                errors.append(f"{key}: invalid repository card declarations")
            unknown.update(cross - CARD_FILENAMES.keys())
            identifiers = [module.kk_module_id, *(card.id for card in cards.values())]
            if len(set(identifiers)) != len(identifiers) or uuids.intersection(identifiers):
                errors.append(f"{key}: duplicate UUID")
            uuids.update(identifiers)
            for kind in cards:
                if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", kind):
                    raise ValueError(f"unsafe card type: {kind}")
                card_path = directory / CARD_FILENAMES.get(kind, f"{kind}.md")
                expected.add(card_path)
                if not card_path.read_text(encoding="utf-8").strip():
                    errors.append(f"{key}: empty {kind} card")
            pending.extend((child, directory) for child in entry.children)
        if visited != index.modules.keys():
            errors.append("index contains unreachable modules")
        actual = {p for p in root.rglob("*") if p.is_file()}
        if actual - expected:
            errors.append(
                f"undeclared files: {sorted(str(p.relative_to(root)) for p in actual - expected)[:5]}"
            )
    except (OSError, ValueError, yaml.YAMLError, ValidationError, RecursionError) as exc:
        errors.append(str(exc))
    return {
        "valid": not errors,
        "errors": errors,
        "module_count": len(visited),
        "unknown_card_types": sorted(unknown),
    }
