# Citation provenance replay

The verifier measures section and Mermaid coverage using individual sections and diagrams. A source must use a repository-relative anchored link, resolve to a file and valid line range, and fall within the page's declared evidence spans when present. Mermaid provenance must immediately follow the closing fence. Canonical labels are `章节来源` and `图表来源`. The coverage floors remain 90% for citation granularity and 95% for critical claims.

Generated manifests carry a versioned per-page span list from the ranked evidence supplied during composition. Strict verification checks all references against that list and the declared ownership scope. Critical claim checks use inline or immediately following citation ranges and check concrete literals against the cited source text. For existing runs without span declarations, the replay checks declared ownership roots and local citation placement. Those artifacts predate excerpt validation.

## Read-only comparison

| Artifact | Pages | Pages with line anchor | Sections with valid source | Mermaid diagrams with valid source | Diagrams missing adjacent source block |
|---|---:|---:|---:|---:|---:|
| Repo Wiki real `self-cite-20261123` | 80 | 78/80 | 368/745 (49.40%) | 38/38 | 0 |
| MiniMax real `real-20261204-r1` | 80 | 78/80 | 364/738 (49.32%) | 38/38 | 0 |
| Local Qoder repo-agent longform export | 71 | 71/71 | 548/824 (66.50%) | 419/499 | 78 |
| Local Qoder ai-testing longform export | 70 | 69/70 | 574/810 (70.86%) | 538/556 | 9 |

The old page metric reported section coverage of 96.25% and 92.50% for the two real Repo Wiki runs respectively. The files contained 376 and 374 explicit pending section blocks respectively. On the same artifacts, strict replay found 333 and 321 out-of-scope reference occurrences. With the updated proximity rules, the historical claims measured 644/1,211 and 613/1,221. Both artifacts fail strict citation granularity, scope, and claim coverage.

The table measures the local copies with current on-disk source target checks. Each of the four content trees retained its fingerprint across the read-only replay. Qoder uses source labels and links that may be noncanonical or unresolved in these checkouts, which affects the comparison.

## Samples

| Artifact and location | Source and conclusion |
|---|---|
| self-cite `部署运维.md`, 环境配置 | `docs/operations/policy-profiles.yaml:23-36` supports the strict profile, version, thresholds and verify command. Carrying these local inline ranges into the section source preserves the precise evidence. |
| self-cite `部署运维.md`, 性能考虑 | The release-policy YAML supplies thresholds. Timing and capacity remain pending. |
| self-cite `API参考/Python服务API/Python服务API.md:29` | The cited `extensions/repo-wiki-browser/src/extension.ts:1032-1033` exists but belongs to the IDE extension and falls outside the declared Python API page scope. |
| Qoder repo-agent, 配置系统与 LLM 集成, project structure diagram | The adjacent diagram source block references `repo_wiki/core/config.py:1-197` and `repo_wiki/llm/config.py:1-252`. These ranges back the configuration component labels. |

## Fresh generation

The earlier MiniMax preflight returned HTTP 401 for the original credential, as recorded in the November 23 baseline report. The later matrix recorded HTTP 200 for its own MiniMax preflight and produced the 80-page r1 artifact above. Fresh real-provider generation with this patch remains pending. Offline fixtures exercise correct spans, range overflow, cross-owner secondary references, unsupported claim literals, and duplicate or missing source blocks.
