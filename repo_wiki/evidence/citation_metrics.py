"""Single source of truth for citation granularity metrics (design D1).

``citation_stats`` parses generated Markdown and reports citation *granularity*
(not mere presence): file:// link form, #L line anchors, per-section/per-diagram
source blocks, and target validity (scratch / missing / out-of-bounds).

The strict verifier, manifest page-registry attach, and parity metrics all
consume this module so their regexes cannot drift apart.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from repo_wiki.evidence.citation_renderer import normalize_citation_ref
from repo_wiki.scanner.docs_scanner import PROCESS_SCRATCH_DIRS

# Accepted source-label variants, normalized to the single Chinese production form.
SECTION_SOURCE_LABELS = ("章节来源", "本节来源", "分节来源", "section sources")
DIAGRAM_SOURCE_LABELS = ("图表来源", "图示来源", "diagram sources")

_MARKDOWN_LINK_RE = re.compile(r"\[([^\]\n]*)\]\(([^)\n]+)\)")
# Only complete, non-nested cite blocks are citation markup.  A permissive
# ``.*?`` matcher can absorb prose after an incomplete opening tag until the
# next closing tag, making ordinary page content look like source paths.
_CITE_BLOCK_RE = re.compile(r"<cite>\s*([^<]+?)\s*</cite>", re.DOTALL)
_BRACKET_CITE_RE = re.compile(r"\[cite:\s*([^\]]+?)\]")
_PLAIN_REF_RE = re.compile(r"^(.+?):(\d+)(?:-(\d+))?(?:\s*\([^)]*\))?$")
_FILE_URI_RE = re.compile(r"^file://([^#\s]+)(?:#L(\d+)(?:-L(\d+))?)?$", re.IGNORECASE)
_PENDING_MARKER = "待确认"
SOURCE_EXEMPT_HEADINGS = {
    "目录",
    "table of contents",
    "contents",
    "toc",
    "源码引用",
    "阅读说明",
    "证据状态",
    "api 证据状态",
    "架构图",
    "阅读路径",
}


def _outside_fences(lines: list[str]) -> list[str]:
    """Keep Markdown line boundaries while ignoring examples inside fenced code."""
    return _markdown_structure(lines)[0]


def _markdown_structure(lines: list[str]) -> tuple[list[str], list[int]]:
    """Mask non-Mermaid fences and return zero-based Mermaid fence end lines."""
    masked = []
    diagram_ends: list[int] = []
    fence = ""
    mermaid = False
    for index, line in enumerate(lines):
        stripped = line.lstrip()
        if fence:
            closing = stripped.rstrip()
            if closing.startswith(fence) and not closing.strip(fence[0]):
                fence = ""
                if mermaid:
                    diagram_ends.append(index)
            masked.append("")
            continue
        marker = re.match(r"^(`{3,}|~{3,})", stripped)
        if marker:
            fence = marker.group(1)
            mermaid = stripped[len(fence) :].strip().casefold() == "mermaid"
            masked.append(line if mermaid else "")
        else:
            masked.append(line)
    if fence and mermaid:
        diagram_ends.append(len(lines))
    return masked, diagram_ends


def _source_label_re(labels: tuple[str, ...]) -> re.Pattern[str]:
    alternatives = "|".join(re.escape(label) for label in labels)
    return re.compile(
        r"^\s*(?:\*\*\s*)?(?:" + alternatives + r")(?:\s*\*\*)?\s*[:：]?\s*$",
        re.IGNORECASE,
    )


_SECTION_LABEL_RE = _source_label_re(SECTION_SOURCE_LABELS)
_DIAGRAM_LABEL_RE = _source_label_re(DIAGRAM_SOURCE_LABELS)


def _parse_file_uri(target: str) -> tuple[str, int | None, int | None] | None:
    """Parse ``file://path[#Lx[-Ly]]`` into (path, start, end); None if not file://."""
    match = _FILE_URI_RE.match(target.strip())
    if not match:
        return None
    path, start, end = match.groups()
    path = unquote(path)
    if start is None:
        return path, None, None
    start_i = int(start)
    return path, start_i, int(end) if end else start_i


def _is_scratch_path(path: str) -> bool:
    parts = Path(path.replace("\\", "/")).parts
    return any(part in PROCESS_SCRATCH_DIRS for part in parts)


def _is_plain_citation_ref(value: str) -> bool:
    """Return whether a plain cite body has repository-reference syntax.

    Plain cite markup is allowed for legacy pages, but arbitrary prose inside
    malformed or nested ``<cite>`` markup is not a citation target.  A line
    range is always a citation; file-level references must still look like a
    relative path rather than a natural-language placeholder.
    """
    if _PLAIN_REF_RE.fullmatch(value):
        return True
    stripped = value.removeprefix("source:").strip()
    return bool(
        re.fullmatch(r"(?:[A-Za-z0-9_.-]+/)+[A-Za-z0-9_.-]+", stripped)
        or re.fullmatch(r"[A-Za-z0-9_-]+\.[A-Za-z0-9_.-]+", stripped)
    )


def _count_source_blocks(
    lines: list[str], label_re: re.Pattern[str], valid_anchors: set[str]
) -> tuple[int, int]:
    """Return (blocks_with_links, pending_blocks) for a source-label variant set."""
    covered = 0
    pending = 0
    i = 0
    while i < len(lines):
        if not label_re.match(lines[i]):
            i += 1
            continue
        has_link = False
        has_pending = False
        j = i + 1
        while j < len(lines):
            stripped = lines[j].strip()
            if not stripped:
                j += 1
                continue
            if not stripped.startswith(("-", "*")):
                break
            if any(
                target.strip() in valid_anchors for _, target in _MARKDOWN_LINK_RE.findall(stripped)
            ):
                has_link = True
            if _PENDING_MARKER in stripped:
                has_pending = True
            j += 1
        if has_pending:
            pending += 1
        elif has_link:
            covered += 1
        i = j
    return covered, pending


def citation_stats(
    markdown: str,
    workspace_root: str | Path | None = None,
    *,
    evidence_spans: list[dict[str, object]] | None = None,
) -> dict[str, Any]:
    """Measure citation granularity of one Markdown page.

    Returns a dict with:
    - ``cited_files``: sorted unique repo-relative cited paths
    - ``link_form_count``: number of ``file://`` markdown links
    - ``line_anchor_count``: number of ``#L`` line-range anchors
    - ``section_source_count`` / ``diagram_source_count``: source blocks carrying links
    - ``section_source_pending_count`` / ``diagram_source_pending_count``: 待确认-only blocks
    - ``mermaid_block_count``: fenced mermaid blocks
    - ``scratch_targets`` / ``missing_targets`` / ``out_of_bounds_targets``: invalid targets
      (existence/bounds checks run only when ``workspace_root`` is given)
    """
    from repo_wiki.evidence.citation_renderer import citation_in_evidence

    root = Path(workspace_root) if workspace_root is not None else None
    raw_lines = markdown.splitlines()
    lines, diagram_ends = _markdown_structure(raw_lines)
    markdown = "\n".join(lines)

    link_form_count = 0
    line_anchor_count = 0
    # target -> (path, start, end); dedupe by raw target string
    targets: dict[str, tuple[str, int | None, int | None]] = {}

    def add_target(raw: str, path: str, start: int | None, end: int | None) -> None:
        path = path.replace("\\", "/")
        while path.startswith("./"):
            path = path[2:]
        if path:
            targets.setdefault(raw, (path, start, end))

    # Markdown links anywhere (page-level cite lists, section/diagram sources).
    for _, target in _MARKDOWN_LINK_RE.findall(markdown):
        target = target.strip()
        parsed = _parse_file_uri(target)
        if parsed is None:
            continue
        link_form_count += 1
        path, start, end = parsed
        if start is not None:
            line_anchor_count += 1
        add_target(target, path, start, end)

    # Plain-text cites inside <cite> blocks and [cite: ...] brackets.
    plain_refs: list[str] = []
    for body in _CITE_BLOCK_RE.findall(markdown):
        for line in body.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("**") or _MARKDOWN_LINK_RE.search(stripped):
                continue
            stripped = stripped.lstrip("-* ").strip()
            if not stripped or stripped.startswith("**"):
                continue
            plain_refs.append(stripped)
    plain_refs.extend(match.strip() for match in _BRACKET_CITE_RE.findall(markdown))

    for raw in plain_refs:
        normalized = normalize_citation_ref(raw, root)
        if normalized.lower().startswith(("http://", "https://")):
            continue
        if normalized.lower().startswith("source:"):
            normalized = normalized[len("source:") :].strip()
        if not _is_plain_citation_ref(normalized):
            continue
        match = _PLAIN_REF_RE.match(normalized)
        if match:
            path, start_text, end_text = match.groups()
            start = int(start_text)
            end = int(end_text) if end_text else start
            add_target(raw, path, start, end)
        elif normalized and not normalized.startswith("#"):
            add_target(raw, normalized, None, None)

    scratch_targets: list[str] = []
    missing_targets: list[str] = []
    out_of_bounds_targets: list[str] = []
    line_counts: dict[Path, int] = {}
    for raw, (path, start, end) in targets.items():
        if Path(path).is_absolute() or ".." in Path(path).parts:
            missing_targets.append(raw)
            continue
        if _is_scratch_path(path):
            scratch_targets.append(raw)
            continue
        if root is None:
            continue
        source_path = root / path
        try:
            if (
                not source_path.resolve().is_relative_to(root.resolve())
                or not source_path.is_file()
            ):
                missing_targets.append(raw)
                continue
        except (OSError, RuntimeError):
            missing_targets.append(raw)
            continue
        if start is None:
            continue
        if source_path not in line_counts:
            try:
                line_counts[source_path] = sum(
                    1 for _ in source_path.open("r", encoding="utf-8", errors="ignore")
                )
            except OSError:
                missing_targets.append(raw)
                continue
        line_count = line_counts[source_path]
        if start < 1 or end is None or end < start or end > line_count:
            out_of_bounds_targets.append(raw)

    invalid = set(scratch_targets + missing_targets + out_of_bounds_targets)
    valid_anchors = {
        raw
        for raw, (_, start, end) in targets.items()
        if raw.lower().startswith("file://")
        and start is not None
        and end is not None
        and 1 <= start <= end
        and (evidence_spans is None or citation_in_evidence(raw, evidence_spans, root))
    } - invalid
    section_covered, section_pending = _count_source_blocks(lines, _SECTION_LABEL_RE, valid_anchors)
    diagram_covered, diagram_pending = _count_source_blocks(lines, _DIAGRAM_LABEL_RE, valid_anchors)
    h2 = [idx for idx, line in enumerate(lines) if line.startswith("## ")]
    eligible_sections = 0
    sourced_sections = 0
    for start, end in zip(h2, h2[1:] + [len(lines)], strict=False):
        if lines[start][3:].strip().casefold() in SOURCE_EXEMPT_HEADINGS:
            continue
        eligible_sections += 1
        linked, _ = _count_source_blocks(lines[start + 1 : end], _SECTION_LABEL_RE, valid_anchors)
        sourced_sections += int(linked > 0)
    sourced_diagrams = 0
    diagrams_with_source_block = 0
    for end in diagram_ends:
        label = end + 1
        while label < len(lines) and not raw_lines[label].strip():
            label += 1
        if label < len(lines) and _DIAGRAM_LABEL_RE.match(lines[label]):
            diagrams_with_source_block += 1
            stop = label + 1
            while stop < len(lines) and (
                not raw_lines[stop].strip() or lines[stop].lstrip().startswith(("-", "*"))
            ):
                stop += 1
            linked, _ = _count_source_blocks(lines[label:stop], _DIAGRAM_LABEL_RE, valid_anchors)
            sourced_diagrams += int(linked > 0)

    return {
        "cited_files": sorted({path for path, _, _ in targets.values()}),
        "link_form_count": link_form_count,
        "line_anchor_count": line_anchor_count,
        "section_source_count": section_covered,
        "diagram_source_count": diagram_covered,
        "section_source_pending_count": section_pending,
        "eligible_section_count": eligible_sections,
        "sourced_section_count": sourced_sections,
        "diagram_source_pending_count": diagram_pending,
        "mermaid_block_count": len(diagram_ends),
        "sourced_diagram_count": sourced_diagrams,
        "diagram_source_missing_count": len(diagram_ends) - diagrams_with_source_block,
        "noncanonical_source_labels": [
            line.strip()
            for line in lines
            if (_SECTION_LABEL_RE.match(line) or _DIAGRAM_LABEL_RE.match(line))
            and line.strip() not in {"**章节来源**", "**图表来源**"}
        ],
        "scratch_targets": sorted(scratch_targets),
        "missing_targets": sorted(missing_targets),
        "out_of_bounds_targets": sorted(out_of_bounds_targets),
    }


def page_is_covered(stats: dict[str, Any]) -> dict[str, bool]:
    """Per-page coverage flags consumed by the granularity gate and parity metrics."""
    mermaid_count = int(stats.get("mermaid_block_count", 0))
    return {
        "link_form": int(stats.get("link_form_count", 0)) > 0,
        "line_anchor": int(stats.get("line_anchor_count", 0)) > 0,
        "section_source": int(stats.get("section_source_count", 0)) > 0,
        "diagram_source": mermaid_count == 0
        or int(stats.get("diagram_source_count", 0)) >= mermaid_count,
    }


def granularity_coverages(per_page_stats: list[dict[str, Any]]) -> dict[str, float]:
    """Measure link/anchor presence by page, and provenance by section and diagram."""
    keys = ("link_form", "line_anchor", "section_source", "diagram_source")
    total = len(per_page_stats)
    if total == 0:
        return {f"{key}_coverage": 0.0 for key in keys}
    covered = {key: 0 for key in keys}
    for stats in per_page_stats:
        flags = page_is_covered(stats)
        for key in keys:
            if flags[key]:
                covered[key] += 1
    ratios = {f"{key}_coverage": covered[key] / total for key in keys}
    sections = sum(stats["eligible_section_count"] for stats in per_page_stats)
    diagrams = sum(stats["mermaid_block_count"] for stats in per_page_stats)
    if sections:
        ratios["section_source_coverage"] = (
            sum(stats["sourced_section_count"] for stats in per_page_stats) / sections
        )
    ratios["diagram_source_coverage"] = (
        sum(stats["sourced_diagram_count"] for stats in per_page_stats) / diagrams
        if diagrams
        else 1.0
    )
    return ratios
