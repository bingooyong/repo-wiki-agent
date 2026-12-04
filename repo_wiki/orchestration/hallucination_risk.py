"""Hallucination-risk summary for run manifests and the release publish gate.

PRD (evidence-citation-gate): 幻觉风险摘要进入 manifest ``quality_summary``，
发布器对高风险候选拒绝发布。

The deterministic rule lives in :func:`classify_hallucination_risk` only, so the
manifest writer, the publisher and tests cannot drift apart:

* ``high``   -- any scratch / out-of-bounds / missing citation target, any HARD
  ``QODER_CITATION_*`` reason code, or ``low_confidence_share > 0.2``
* ``medium`` -- any low-confidence page (share > 0), any page carrying
  ``uncertainty_reasons``, or any composer-rejected page
* ``low``    -- none of the above

``low_confidence_share = low_confidence_page_count / page_count`` (0.0 when the
run has no pages). The ``> 0.2`` comparison uses integer cross-multiplication so
the boundary (exactly 1/5) is never flipped by float rounding.

Legacy manifests without ``quality_summary`` are *unknown*, not clean: they
classify as ``high`` only when HARD citation codes are present, otherwise
``medium``. They stay publishable, but never bypass the existing readiness,
strict-verify and G005 gates.

Citation target counts come from
:func:`repo_wiki.evidence.citation_metrics.citation_stats` (single metrics
source); this module never re-parses citations with its own regex.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

QUALITY_SUMMARY_SCHEMA_VERSION = "repo_agent.quality_summary/1.0"
RELEASE_HALLUCINATION_RISK_HIGH = "RELEASE_HALLUCINATION_RISK_HIGH"
LOW_CONFIDENCE_HIGH_SHARE = 0.2
RISK_LEVELS = ("low", "medium", "high")
RISK_RULE_TEXT = (
    "high: scratch/out-of-bounds/missing citation target | HARD QODER_CITATION_* code"
    " | low_confidence_share>0.2; medium: low_confidence | uncertainty_reasons"
    " | composer-rejected page; else low"
)

_INVALID_TARGET_KEYS = (
    "scratch_target_count",
    "out_of_bounds_target_count",
    "missing_target_count",
)
_STAT_TARGET_KEYS = {
    "scratch_target_count": "scratch_targets",
    "out_of_bounds_target_count": "out_of_bounds_targets",
    "missing_target_count": "missing_targets",
}


def citation_hard_codes() -> frozenset[str]:
    """HARD ``QODER_CITATION_*`` codes, taken from the strict verifier itself."""
    from repo_wiki.verifier.qoder_strict_verifier import QoderLikeSeverityThreshold

    return frozenset(
        code
        for code in QoderLikeSeverityThreshold.STRICT_HARD_CODES
        if code.startswith("QODER_CITATION")
    )


def filter_citation_hard_codes(codes: Iterable[str] | None) -> list[str]:
    """Keep only known HARD citation codes, normalized and deduplicated."""
    allowed = citation_hard_codes()
    normalized = {str(code).strip().upper() for code in (codes or ()) if str(code).strip()}
    return sorted(code for code in normalized if code in allowed)


def _count(value: Any) -> int:
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


def classify_hallucination_risk(
    *,
    page_count: int = 0,
    low_confidence_page_count: int = 0,
    uncertainty_page_count: int = 0,
    rejected_page_count: int = 0,
    scratch_target_count: int = 0,
    out_of_bounds_target_count: int = 0,
    missing_target_count: int = 0,
    hard_citation_codes: Iterable[str] | None = None,
    summary_present: bool = True,
) -> str:
    """Return ``high`` / ``medium`` / ``low`` for one run (the single risk rule).

    ``summary_present=False`` models a legacy manifest with no ``quality_summary``:
    unknown evidence => ``high`` only with HARD citation codes, else ``medium``.
    """
    codes = filter_citation_hard_codes(hard_citation_codes)
    if not summary_present:
        return "high" if codes else "medium"

    pages = _count(page_count)
    low_confidence = _count(low_confidence_page_count)
    # low_confidence / pages > 0.2, compared as integers so the exact 1/5 boundary
    # is never flipped by float rounding.
    share_above_threshold = low_confidence * 5 > pages
    if (
        _count(scratch_target_count) > 0
        or _count(out_of_bounds_target_count) > 0
        or _count(missing_target_count) > 0
        or codes
        or share_above_threshold
    ):
        return "high"
    if (
        low_confidence > 0
        or _count(uncertainty_page_count) > 0
        or _count(rejected_page_count) > 0
    ):
        return "medium"
    return "low"


def low_confidence_share(page_count: int, low_confidence_page_count: int) -> float:
    """Reported share (rounded); the rule itself compares integers, not this value."""
    pages = _count(page_count)
    if pages == 0:
        return 0.0
    return round(_count(low_confidence_page_count) / pages, 4)


def _invalid_target_counts(
    entry: Mapping[str, Any], workspace_root: str | Path | None
) -> dict[str, int]:
    """Invalid-target counts for one page: stored registry counts, else measure once."""
    if all(key in entry for key in _INVALID_TARGET_KEYS):
        return {key: _count(entry.get(key)) for key in _INVALID_TARGET_KEYS}
    absolute_path = entry.get("absolutePath")
    if not isinstance(absolute_path, str) or not absolute_path:
        return dict.fromkeys(_INVALID_TARGET_KEYS, 0)
    from repo_wiki.evidence.citation_metrics import citation_stats

    try:
        markdown = Path(absolute_path).read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return dict.fromkeys(_INVALID_TARGET_KEYS, 0)
    stats = citation_stats(markdown, workspace_root)
    return {key: len(stats.get(stat_key, [])) for key, stat_key in _STAT_TARGET_KEYS.items()}


def build_quality_summary(
    *,
    page_registry: list[dict[str, Any]] | None = None,
    page_metadata: list[dict[str, Any]] | None = None,
    failed_pages: list[dict[str, Any]] | None = None,
    workspace_root: str | Path | None = None,
    hard_citation_codes: Iterable[str] | None = None,
) -> dict[str, Any]:
    """Aggregate per-run hallucination-risk evidence into manifest ``quality_summary``.

    ``page_registry`` entries are the final written pages (they carry the citation
    counts attached by ``RepoWikiService._attach_page_generation_modes``);
    ``page_metadata`` is the composer's per-page output (``low_confidence``,
    ``uncertainty_reasons``, ``rejection_reason``). When the registry is empty the
    composer metadata alone defines the page population.
    """
    entries = [item for item in (page_registry or []) if isinstance(item, dict)]
    metadata = [item for item in (page_metadata or []) if isinstance(item, dict)]
    meta_by_page_id = {
        str(item.get("page_id")): item for item in metadata if item.get("page_id")
    }
    records: list[dict[str, Any]] = entries or metadata

    rejected_page_ids = {
        str(item.get("page_id"))
        for item in (failed_pages or [])
        if isinstance(item, dict) and item.get("page_id")
    }
    rejected_page_ids.update(
        str(item.get("page_id"))
        for item in metadata
        if item.get("page_id") and item.get("rejection_reason")
    )

    low_confidence_pages = 0
    uncertainty_pages = 0
    anonymous_rejected = 0
    totals = dict.fromkeys(_INVALID_TARGET_KEYS, 0)
    for record in records:
        page_id = str(record.get("page_id") or record.get("path") or "")
        meta = meta_by_page_id.get(page_id, {})
        if record.get("low_confidence") or meta.get("low_confidence"):
            low_confidence_pages += 1
        reasons = record.get("uncertainty_reasons") or meta.get("uncertainty_reasons") or []
        if isinstance(reasons, (list, tuple)) and reasons:
            uncertainty_pages += 1
        if record.get("rejection_reason") or meta.get("rejection_reason"):
            if page_id:
                rejected_page_ids.add(page_id)
            else:
                anonymous_rejected += 1
        for key, value in _invalid_target_counts(record, workspace_root).items():
            totals[key] += value

    page_count = len(records)
    rejected_page_count = len(rejected_page_ids) + anonymous_rejected
    codes = filter_citation_hard_codes(hard_citation_codes)
    summary: dict[str, Any] = {
        "schema_version": QUALITY_SUMMARY_SCHEMA_VERSION,
        "page_count": page_count,
        "low_confidence_page_count": low_confidence_pages,
        "low_confidence_share": low_confidence_share(page_count, low_confidence_pages),
        "uncertainty_page_count": uncertainty_pages,
        "rejected_page_count": rejected_page_count,
        **totals,
        "hard_citation_codes": codes,
        "risk_rule": RISK_RULE_TEXT,
    }
    summary["hallucination_risk"] = classify_hallucination_risk(
        page_count=page_count,
        low_confidence_page_count=low_confidence_pages,
        uncertainty_page_count=uncertainty_pages,
        rejected_page_count=rejected_page_count,
        scratch_target_count=totals["scratch_target_count"],
        out_of_bounds_target_count=totals["out_of_bounds_target_count"],
        missing_target_count=totals["missing_target_count"],
        hard_citation_codes=codes,
    )
    return summary


def risk_inputs_from_summary(summary: Mapping[str, Any]) -> dict[str, Any]:
    """Normalize a stored ``quality_summary`` into :func:`classify_hallucination_risk` inputs."""
    return {
        "page_count": _count(summary.get("page_count")),
        "low_confidence_page_count": _count(summary.get("low_confidence_page_count")),
        "uncertainty_page_count": _count(summary.get("uncertainty_page_count")),
        "rejected_page_count": _count(summary.get("rejected_page_count")),
        "scratch_target_count": _count(summary.get("scratch_target_count")),
        "out_of_bounds_target_count": _count(summary.get("out_of_bounds_target_count")),
        "missing_target_count": _count(summary.get("missing_target_count")),
    }


def release_risk_decision(
    payload: Mapping[str, Any],
    hard_citation_codes: Iterable[str] | None = None,
) -> tuple[str, bool]:
    """Return ``(effective_level, must_refuse)`` for a run manifest payload.

    A stored ``high`` always refuses. Otherwise the level is re-derived from the
    recorded counts (plus any citation hard codes observed by verification), so a
    forged ``low`` cannot mask invalid citation targets. Absent/empty summaries use
    the documented legacy rule: ``high`` only with HARD citation codes, else ``medium``.
    """
    summary_value = payload.get("quality_summary")
    summary: Mapping[str, Any] = summary_value if isinstance(summary_value, dict) else {}
    present = bool(summary)
    recorded_codes = list(summary.get("hard_citation_codes") or []) if present else []
    codes = filter_citation_hard_codes([*recorded_codes, *(hard_citation_codes or [])])
    if not present:
        level = classify_hallucination_risk(summary_present=False, hard_citation_codes=codes)
        return level, level == "high"
    derived = classify_hallucination_risk(
        **risk_inputs_from_summary(summary), hard_citation_codes=codes
    )
    stored = str(summary.get("hallucination_risk") or "").strip().lower()
    level = "high" if stored == "high" else derived
    return level, level == "high"
