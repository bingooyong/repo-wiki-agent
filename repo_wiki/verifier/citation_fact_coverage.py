"""Deterministic citation/fact coverage helpers for strict qoder-like verification."""

from __future__ import annotations

import re
from dataclasses import dataclass

from repo_wiki.evidence.citation_renderer import is_placeholder_citation_ref

CITATION_PATTERN = re.compile(r"<cite>\s*([^<]+?)\s*</cite>|\[cite:\s*([^\]]+?)\]")
FILE_LINK_PATTERN = re.compile(r"\[[^\]\n]*\]\((file://[^)\n]+)\)")
CODE_FENCE_PATTERN = re.compile(r"^ {0,3}(\x60{3,}|~{3,})(.*)$")
CLAIM_LITERAL = re.compile(
    r"\x60([^\x60]+)\x60|(?<![\w./-])(\d+(?:\.\d+)*(?:%)?)(?![\w./-])", re.ASCII
)
SOURCE_LOOKING_URL_PATTERN = re.compile(
    r"(?:#L\d+|[?&]L\d+=|/blob/|/tree/|raw\.githubusercontent\.com|"
    r"\.(?:py|ts|tsx|js|jsx|java|go|rs|rb|php|cs|cpp|c|h|hpp|yaml|yml|json|toml|md)(?:[#?:/]|$))",
    re.IGNORECASE,
)
FACT_SIGNAL_PATTERN = re.compile(
    r"\b(?:is|are|uses|provides|implements|contains|handles|supports|depends|calls|writes|"
    r"reads|stores|loads|validates|authenticates|authorizes|maps|routes|generates|publishes|"
    r"exposes|returns|creates|updates|deletes|requires|owns|backs|connects|orchestrates)\b|"
    r"\b(?:GET|POST|PUT|PATCH|DELETE|OPTIONS|HEAD)\s+/|`[^`]+`|\b[A-Z][A-Za-z0-9_]*(?:Service|Model|API|Handler|Manager|Controller)\b",
    re.IGNORECASE,
)
UNRESOLVED_HEADING_PATTERN = re.compile(
    r"^#{1,6}\s+(?:(?:unresolved|unknown|todo|open question)\b|(?:待确认|未确认|未识别|不明确)(?:[:：\s]|$))",
    re.IGNORECASE,
)
TOC_HEADING_PATTERN = re.compile(
    r"^#{1,6}\s+(?:table of contents|contents|toc|目录)\s*$", re.IGNORECASE
)


@dataclass(frozen=True)
class ClaimUnit:
    """A deterministic evidence-required factual unit extracted from markdown."""

    page: str
    line: int
    text: str
    end_line: int = 0


@dataclass(frozen=True)
class CitationRef:
    """A citation reference extracted from markdown."""

    raw: str
    line: int


def _prose_lines(markdown: str) -> list[str]:
    """Keep offsets while masking code examples."""
    lines: list[str] = []
    fence = ""
    for line in markdown.splitlines():
        match = CODE_FENCE_PATTERN.match(line)
        if fence:
            if match and match[1].startswith(fence) and not match[2].strip():
                fence = ""
            lines.append("")
        elif match:
            fence = match[1]
            lines.append("")
        else:
            lines.append(line)
    return lines


def extract_citation_refs_with_lines(markdown: str) -> list[CitationRef]:
    """Return citation refs with 1-based line numbers."""

    refs: list[CitationRef] = []
    for line_no, line in enumerate(_prose_lines(markdown), start=1):
        seen: set[str] = set()
        for match in CITATION_PATTERN.finditer(line):
            raw = match.group(1) or match.group(2) or ""
            raw = raw.strip()
            if raw and raw not in seen and not is_placeholder_citation_ref(raw):
                seen.add(raw)
                refs.append(CitationRef(raw=raw, line=line_no))
        # Qoder-form section/diagram source links count as repository citations.
        for match in FILE_LINK_PATTERN.finditer(line):
            raw = match.group(1).strip()
            if raw and raw not in seen:
                seen.add(raw)
                refs.append(CitationRef(raw=raw, line=line_no))
    return refs


def extract_claim_units(
    markdown: str, *, page: str = "", check_chinese: bool = False
) -> list[ClaimUnit]:
    """Extract deterministic evidence-required claim units from markdown.

    Units are prose/list sentences or blocks outside headings, code fences, tables, citation-only
    lines, TOC sections, and explicit unresolved/unknown sections. A unit requires evidence when
    it contains stable factual signals such as service/API/model identifiers, endpoint forms, or
    factual implementation verbs. No LLM or probabilistic NLP is used.
    """

    units: list[ClaimUnit] = []
    in_unresolved = False
    in_toc = False
    paragraph: list[str] = []
    paragraph_start = 0

    def flush() -> None:
        nonlocal paragraph, paragraph_start
        if not paragraph:
            return
        text = " ".join(part.strip() for part in paragraph if part.strip()).strip()
        text = _strip_citations(text)
        for sentence in _split_sentences(text):
            if _is_evidence_required(sentence, check_chinese):
                units.append(
                    ClaimUnit(page, paragraph_start, sentence, paragraph_start + len(paragraph) - 1)
                )
        paragraph = []
        paragraph_start = 0

    for line_no, line in enumerate(_prose_lines(markdown), start=1):
        stripped = line.strip()
        if stripped.startswith("#"):
            flush()
            in_unresolved = bool(UNRESOLVED_HEADING_PATTERN.match(stripped))
            in_toc = bool(TOC_HEADING_PATTERN.match(stripped))
            continue
        if in_unresolved:
            continue
        if in_toc:
            continue
        if not stripped:
            flush()
            continue
        if stripped.startswith("|"):
            flush()
            continue
        if _is_citation_only(stripped):
            flush()
            continue
        if stripped.startswith(("- ", "* ", "+ ")):
            flush()
            item = stripped[2:].strip()
            item = _strip_citations(item)
            if _is_evidence_required(item, check_chinese):
                units.append(ClaimUnit(page=page, line=line_no, text=item))
            continue
        if re.match(r"^\d+[.)]\s+", stripped):
            flush()
            item = re.sub(r"^\d+[.)]\s+", "", stripped)
            item = _strip_citations(item)
            if _is_evidence_required(item, check_chinese):
                units.append(ClaimUnit(page=page, line=line_no, text=item))
            continue
        if not paragraph:
            paragraph_start = line_no
        paragraph.append(stripped)
    flush()
    return units


def build_claim_coverage(
    markdown: str,
    *,
    page: str,
    valid_repo_citation_lines: set[int],
    cited_source_lines: dict[int, list[str]] | None = None,
) -> dict[str, object]:
    """Compute deterministic claim coverage for a page.

    Accept inline citations and a citation-only line immediately after the claim.
    Where source excerpts are supplied, concrete literals must occur in those excerpts.
    """

    claims = extract_claim_units(markdown, page=page, check_chinese=cited_source_lines is not None)
    lines = markdown.splitlines()
    covered = 0
    uncovered: list[dict[str, object]] = []
    for claim in claims:
        end = claim.end_line or claim.line
        citation_window = set(range(claim.line, end + 1))
        if (
            end < len(lines)
            and lines[end].lstrip().startswith(("<cite>", "[cite:"))
            and _is_citation_only(lines[end])
        ):
            citation_window.add(end + 1)
        matches = citation_window & valid_repo_citation_lines
        if matches and (
            cited_source_lines is None
            or _literals_supported(claim.text, matches, cited_source_lines)
        ):
            covered += 1
        else:
            uncovered.append({"page": claim.page, "line": claim.line, "text": claim.text[:180]})
    total = len(claims)
    ratio = 1.0 if total == 0 else covered / total
    return {"total": total, "covered": covered, "ratio": ratio, "uncovered": uncovered}


def is_source_looking_url(value: str) -> bool:
    """Return True for URL citations that look like source/line citations."""

    raw = value.strip()
    if raw.startswith("source:"):
        raw = raw[len("source:") :].strip()
    return raw.startswith(("http://", "https://")) and bool(SOURCE_LOOKING_URL_PATTERN.search(raw))


def is_external_url(value: str) -> bool:
    raw = value.strip()
    if raw.startswith("source:"):
        raw = raw[len("source:") :].strip()
    return raw.startswith(("http://", "https://"))


def _strip_citations(text: str) -> str:
    return FILE_LINK_PATTERN.sub("", CITATION_PATTERN.sub("", text)).strip()


def _is_citation_only(text: str) -> bool:
    return not _strip_citations(text).strip("-+* ")


def _is_evidence_required(text: str, check_chinese: bool = False) -> bool:
    stripped = text.strip()
    if stripped.startswith(("[", "![]")):
        return False
    if len(stripped) < 20:
        return check_chinese and bool(CLAIM_LITERAL.search(stripped))
    return bool(FACT_SIGNAL_PATTERN.search(stripped)) or (
        check_chinese
        and bool(
            re.search(
                r"实现|调用|读写|存储|返回|校验|依赖|监听|默认|部署|生成|注册|加载|支持", stripped
            )
        )
    )


def _literals_supported(claim: str, matches: set[int], cited_sources: dict[int, list[str]]) -> bool:
    source = "\n".join(
        excerpt for line in sorted(matches) for excerpt in cited_sources.get(line, [])
    )
    literals = {code or number for code, number in CLAIM_LITERAL.findall(claim)}
    for method, route in re.findall(
        r"\b(GET|POST|PUT|PATCH|DELETE|OPTIONS|HEAD)\s+(/[^\s,，。;；\x60]+)", claim
    ):
        literals.update((method, route))
    if literals:
        return all(
            re.search(r"(?<![\w./-])" + re.escape(literal) + r"(?![\w./-])", source, re.ASCII)
            for literal in literals
        )
    identifiers = re.findall(r"\b(?:[a-zA-Z]\w*_\w+|[A-Z][a-z]+[A-Z]\w*)\b", claim, re.ASCII)
    if any(
        re.search(r"\b" + re.escape(symbol) + r"\b", source, re.ASCII) for symbol in identifiers
    ):
        return True
    # Unquoted Chinese claims can share a verbatim term with the cited excerpt.
    return any(
        phrase[offset : offset + 6] in source
        for phrase in re.findall(r"[\u4e00-\u9fff]{6,}", claim)
        for offset in range(len(phrase) - 5)
    )


def _split_sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[。！？])\s*|(?<=[.!?])\s+", text)
    return [part.strip() for part in parts if part.strip()]
