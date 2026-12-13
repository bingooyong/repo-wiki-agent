"""Preserve explicitly marked user edits when regenerating Markdown."""

from __future__ import annotations

import re
from pathlib import Path

_MARKER = re.compile(r"<!-- repo-wiki:manual:(start|end) -->")


def manual_regions(markdown: str) -> list[tuple[int, int]]:
    regions: list[tuple[int, int]] = []
    start = None
    for match in _MARKER.finditer(markdown):
        if match[1] == "start" and start is None:
            start = match.start()
        elif match[1] == "end" and start is not None:
            regions.append((start, match.end()))
            start = None
        else:
            raise ValueError("Nested or unmatched repo-wiki manual marker")
    if start is not None:
        raise ValueError("Unclosed repo-wiki manual marker")
    return regions


def preserve_manual_regions(old: str, markdown: str) -> str:
    new_regions = manual_regions(markdown)
    old_blocks = [old[a:b] for a, b in manual_regions(old)]
    for (a, b), block in reversed(list(zip(new_regions, old_blocks, strict=False))):
        markdown = markdown[:a] + block + markdown[b:]
    for block in old_blocks[len(new_regions) :]:
        markdown = markdown.rstrip("\r\n") + "\n\n" + block + "\n"
    return markdown


def write_generated_markdown(path: Path, markdown: str, previous: Path | None = None) -> None:
    from repo_wiki.generator.io import is_protected_self_checkout_file

    if is_protected_self_checkout_file(path):
        return
    existing = path.read_bytes() if path.is_file() else None
    original = existing
    if original is None and previous is not None and previous.is_file():
        original = previous.read_bytes()
    markdown = preserve_manual_regions((original or b"").decode("utf-8"), markdown)
    encoded = markdown.encode("utf-8")
    if encoded != existing:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(encoded)
