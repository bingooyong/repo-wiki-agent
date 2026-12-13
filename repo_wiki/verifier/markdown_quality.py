"""Measurements on the published Markdown, shared by strict verify and parity reports."""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path
from statistics import median
from urllib.parse import unquote, urlsplit

from markdown_it import MarkdownIt

_MARKDOWN = MarkdownIt("commonmark")
_NON_PROSE = re.compile(r"^(?:[#|!<>]|[-*+]\s|\d+[.)]\s|\[[^\]]+\]:)")
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")


def outside_fences(content: str, *, require_closed: bool = False) -> Iterator[tuple[int, str]]:
    """Keep original line numbers, including after longer or unclosed fences."""
    fence = ""
    for number, line in enumerate(content.splitlines(keepends=True), 1):
        marker = _FENCE.match(line)
        if fence:
            if marker and marker[1].startswith(fence) and not marker[2].strip():
                fence = ""
        elif marker and not (marker[1][0] == "`" and "`" in marker[2]):
            fence = marker[1]
        else:
            yield number, line
    if fence and require_closed:
        raise ValueError("Unclosed Markdown code fence")


def prose_counts(content: str) -> tuple[int, int]:
    prose = total = 0
    for _, line in outside_fences(content):
        total += len(line)
        stripped = line.strip()
        if stripped and not _NON_PROSE.match(stripped):
            prose += len(stripped)
    return prose, total


def page_volume(root: Path | None) -> dict:
    sizes = (
        [len(p.read_text(encoding="utf-8").splitlines()) for p in root.rglob("*.md")]
        if root
        else []
    )
    return {
        "pages": len(sizes),
        "min_lines": min(sizes, default=0),
        "median_lines": median(sizes) if sizes else None,
        "max_lines": max(sizes, default=0),
    }


def broken_links(page: Path, root: Path) -> Iterator[str]:
    """Resolve rendered relative links and images inside the portable content tree.

    Fragments and queries are browser navigation within the destination resource.
    Code examples, escaped links, external URLs and source citations are separate.
    """
    for token in _MARKDOWN.parse(page.read_text(encoding="utf-8")):
        for node in token.children or ():
            target = node.attrGet("href") if node.type == "link_open" else node.attrGet("src")
            if not isinstance(target, str):
                continue
            try:
                url = urlsplit(target)
                if url.scheme or url.netloc or not url.path:
                    continue
                path = (page.parent / unquote(url.path)).resolve()
                if path.is_relative_to(root) and path.is_file():
                    continue
            except (OSError, ValueError, RuntimeError):
                pass
            yield target
