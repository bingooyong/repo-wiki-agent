# Citation Granularity & Hallucination Publish Gate — Code Spec

> Executable contract for Qoder-compatible citation form, section/diagram provenance, scratch-source exclusion, granularity HARD gates, and the hallucination-risk publish refusal.
> Implemented in `repo_wiki/evidence/citation_metrics.py`, `repo_wiki/evidence/citation_renderer.py`, `repo_wiki/evidence/ranking.py`, `repo_wiki/orchestration/{service,eval_layout,release_publisher,hallucination_risk}.py`, `repo_wiki/scanner/docs_scanner.py`, `repo_wiki/verifier/{qoder_strict_verifier,qoder_parity_metrics}.py`.
> Tests: `tests/test_citation_granularity_gate.py`, `tests/test_hallucination_publish_gate.py`.

---

## Scenario: Publish only wiki pages whose claims are traceable to real product source lines

### 1. Scope / Trigger

Cross-layer contract: evidence binding → renderer → page markdown → manifest metrics → verifier HARD gates → publisher refusal. Measured motivation (docs/eval/2026-11-23-repo-agent-self-baseline-gap-report.md §7): real-LLM pages had plain `<cite>path:line</cite>` only — 0 `file://` links, 0 `#L` anchors, 0 section/diagram sources — while presence-only parity scored 11/11 pass 0.97; one API page cited `.omx/tmp/…` scratch.

### 2. Signatures

```python
# repo_wiki/evidence/citation_metrics.py  (SINGLE metrics source; no second regex elsewhere)
def citation_stats(markdown: str, workspace_root: Path | None = None) -> dict
# keys: cited_files, link_form_count, line_anchor_count, section_source_count,
#       diagram_source_count, mermaid_block_count, scratch_targets,
#       out_of_bounds_targets, missing_targets
def granularity_coverages(stats, page_count: int) -> dict   # link_form/line_anchor/section_source/diagram_source

# repo_wiki/evidence/citation_renderer.py
CiteBlock.render_qoder_link() -> str        # [path:start-end (symbol)](file://<relpath>#L<start>-L<end>)
SectionSource.render_qoder() -> str         # **章节来源** + link list
DiagramSource.render_qoder() -> str         # **图表来源** + link list
CitationRenderer.render_page_cite_block(binding) -> str   # <cite> + **本文引用的文件** + file links
normalize_citation_ref(raw, workspace_root) -> str        # parses file:// + #L ranges

# repo_wiki/orchestration/hallucination_risk.py  (SINGLE risk rule)
classify_hallucination_risk(counts, hard_citation_codes) -> str   # low|medium|high
build_quality_summary(...) -> dict          # schema repo_agent.quality_summary/1.0
release_risk_decision(payload, hard_codes) -> (level, must_refuse)

# repo_wiki/scanner/docs_scanner.py
PROCESS_SCRATCH_DIRS: frozenset[str]        # .omx .apm .trellis .agents .claude .codex .cursor .trae .opencode .tmp tmp .devkit …
is_product_citation_source(rel, text="") -> bool
```

### 3. Contracts

Citation form (Qoder-compatible): page-level `<cite>` lists files as `[path](file://<relpath>)`; every H2 section ends with `**章节来源**` and every mermaid block with `**图表来源**`, each entry `[path:start-end (symbol)](file://<relpath>#L<start>-L<end>)`. Source-label variants (本节来源/分节来源/Section sources/图示来源/Diagram sources) are normalized on read but new output uses the canonical Chinese labels only.

Conservative attribution: a section gets only evidence matched by symbol/filename/keyword overlap; no match ⇒ `- 待确认（本节无直接证据）`. Never borrow another section's evidence. Evidence-free minimal diagrams get 待确认 and count as uncovered.

Granularity HARD gate `qoder-citation-granularity` (qoder profile): link_form/line_anchor/section_source/diagram_source coverage ≥ 0.9 (page-level), thresholds in `CitationGranularityConfig`, not scattered literals. scratch/out-of-bounds/missing targets must be 0 (`QODER_CITATION_INVALID` / scratch code).

Manifest: `page_registry[*].cited_files / line_anchor_count / section_source_count / evidence_roots` measured from final markdown via citation_stats; run-level `quality_summary` with `hallucination_risk`.

Risk rule (integer cross-multiplication at the 0.2 boundary): high = any invalid target OR any HARD `QODER_CITATION_*` code OR low_confidence_share > 0.2; medium = share > 0 OR any uncertainty_reasons page OR any composer-rejected page; else low. Absent summary = unknown: high only with citation hard codes, else medium. Stored labels are re-derived from counts — a forged `low` cannot mask bad targets.

Publisher: `release_risk_decision` must_refuse ⇒ `ReleasePublishError(reason_code=RELEASE_HALLUCINATION_RISK_HIGH)` before tree work and after authoritative rerun; readiness/strict/G005 gates keep their own authority.

#### Composer source selection marks

The LLM composer asks for `<!-- source:S<n> -->` at the end of the supported paragraph on the same line. A paragraph-ending marker becomes an adjacent `<cite>` using that bound source path and line range, followed by the selected source excerpt. A standalone marker remains supported and becomes a citation-only line immediately after the paragraph, with the excerpt after it. Repeated markers preserve each citation while inserting the source excerpt only once. Unknown source ids and sources without text reject the output. Marker syntax inside fenced or inline code remains literal. Changes to this deterministic output format increment `COMPOSER_VERSION` so old cache entries are not reused under the new contract.

### 4. Validation & Error Matrix

| Condition | Behavior |
|-----------|----------|
| cite target under PROCESS_SCRATCH_DIRS | evidence binding excludes it; verifier HARD FAIL if present in markdown |
| cited line range beyond file length | out_of_bounds → HARD FAIL + risk high |
| cited file absent | missing → HARD FAIL + risk high |
| section without matching evidence | 待确认 line; section_source coverage drops; gate FAIL below 0.9 |
| mermaid without evidence spans | 待确认; diagram_source coverage drops |
| binding.insufficient_evidence | `## 证据状态` 待确认 + low_confidence marker |
| primary cite outside page evidence_roots | QODER_CITATION_RELEVANCE_MISMATCH |
| risk high at publish | ReleasePublishError RELEASE_HALLUCINATION_RISK_HIGH |
| legacy manifest without quality_summary | unknown → medium (or high with hard codes); existing gates still apply |

### 5. Good / Base / Bad Cases

- Good: real-LLM run with file:// #L links, per-section sources, zero invalid targets → granularity pass, risk low/medium, publishable subject to other gates.
- Base: mock run → NOT_READY via MOCK_LLM_RUN regardless of citations.
- Bad: the historical plain-cite run (presence 1.0, granularity 0) and the `.omx/tmp` cite — both now HARD FAIL.

### 6. Tests Required

`tests/test_citation_granularity_gate.py` (33): render forms; section/diagram emission; conservative 待确认; scratch/out-of-bounds/missing FAIL; threshold configurability; manifest fields; parity granularity metrics; negative run NOT_READY.
`tests/test_hallucination_publish_gate.py` (48): rule boundaries (exactly 1/5 not high); forged low re-derived; publisher refuses high; accepts low READY; legacy absent-summary rule; existing gates unchanged.

### 7. Wrong vs Correct

#### Wrong — presence metrics representing citation quality
`citation_coverage=1.0` from any `<cite>` marker while links/anchors/section sources are absent.

#### Correct — granularity metrics from one parser
`granularity_coverages(citation_stats(md))` feeds verifier, manifest and parity; presence stays as a separate, weaker signal.

#### Wrong — borrowing evidence to fill a section
Appending page-level candidates to every section inflates coverage with misattributed provenance.

#### Correct — 待确认 when unmatched
Coverage may drop; honesty may not. The gate then forces real evidence binding improvements instead of fake provenance.

---

## Common Mistakes

### Mistake: adding a second citation regex in verifier or publisher
Drift between renderer and gates reintroduces the presence blindness. Always import citation_metrics.

### Mistake: treating absent quality_summary as clean
Legacy manifests are unknown, not low. Re-derive from counts and hard codes.

### Mistake: generating against a read-only reference repo
`generate` writes runtime/eval dirs under the target root. For ai-testing use registry baselines only.

## First generation and evidence recovery

Use `RepositoryScanner.scan_with_files()` for both source spans and the module fallback. Pass the sanitized snapshot through `_bind_evidence_to_plan(plan, evidence_spans, scanned_files)`. An empty snapshot grants no fallback files. A second filesystem search would expose ignored or unredacted files. Bound the fallback line range to the actual excerpt (up to 80 lines).

A bare `manage.py` can match `src/manage.py`. A qualified `app/config.py` must match that repository path. Apply ownership filtering before taking the five best fallback candidates. Both scanners use `extract_flask_endpoints(files)` to match cross-file registrations and method definitions. Keyword options such as `endpoint` are metadata.

Generate the source inventory once before composing pages. Use it for composer services and pass it to `write_generation_conflict_artifacts` before `write_generation_quality_artifacts`. A cited service declaration identifies its source file. Missing mappings produce `UNIDENTIFIED_OWNER` in the first run's quality report. A similar filename alone is insufficient.

Run `pytest tests/test_flask_route_inventory.py tests/test_accept_citation_timeout_flask_20261213.py tests/test_generation_quality_artifacts.py` to check scanner parity, bounded citations and first-run warnings.

For real runs, an explicitly insufficient binding with zero candidates must reach `write_fallback` before cache lookup or provider admission. Return the low-confidence marker and a pending section. Verify that `llm_success_ratio` excludes this page, `provider_failure_count` stays zero and cached ungrounded claims never appear in the rendered page.
