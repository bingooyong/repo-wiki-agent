# 执行计划：evidence-citation-gate

## 顺序

1. [x] 新增 `repo_wiki/evidence/citation_metrics.py`：`citation_stats()` 单一度量源（cite 块/链接/章节/图表来源/mermaid/scratch/越界/缺失目标）。
2. [x] `citation_renderer.py`：`CiteBlock.render_qoder_link()`、`SectionSource.render_qoder()`、`DiagramSource.render_qoder()`（`**章节来源**`/`**图表来源**` + `file://relpath#Lx-Ly`）；`normalize_citation_ref` 解析 file:// + #L 范围。
3. [x] scratch 排除：`service._extract_evidence_spans` denied_dirs 与 `docs_scanner.is_product_citation_source` 扩展 `.omx .apm .trellis .agents .claude .codex .cursor .trae .opencode .tmp tmp .devkit`。
4. [x] 生产接线 `service._enforce_qoder_page_contract`：页首文件级链接 cite；每 H2 后章节来源（无匹配证据写"待确认"）；每 mermaid 后图表来源（无证据写"待确认"）；insufficient_evidence 整页"待确认"+low_confidence。
5. [x] 归属扩到非服务页（D7）：evidence_roots 来自 source_requirements.modules/主题目录；primary cite 跨域判负。
6. [x] verifier 新增 `qoder-citation-granularity` HARD 检查（阈值进 profile 配置）+ scratch/越界/缺失目标判负；复用 D1。
7. [x] manifest 填实 `cited_files/line_anchor_count/section_source_count`（`service._attach_page_generation_modes`）。
8. [x] parity 新增三个粒度 MAJOR 指标；compare 报告展示粒度列。
9. [x] 测试 `tests/test_citation_granularity_gate.py`：渲染形式、章节/图表来源、待确认保守性、scratch 判负、越界锚点判负、粒度阈值、manifest 字段、parity 粒度指标；负例 run NOT_READY。
10. [ ] 本仓真实 LLM run（临时环境变量凭据；若 key 已轮换失效则 preflight 快速失败并报告阻塞）验证：line_anchor_coverage ≥0.9、章节/图表来源覆盖、cite 目标 100% 有效、无 scratch 引用。
11. [x] ai-testing 只读基线复核。2026-12-14 对 70 页实算带行锚页 69/70，与 registry 的 0.9857 一致。按章节计算为 574/810，图表为 538/556。见[两仓对比](../../../docs/eval/2026-12-14-local-acceptance.md)。
12. [x] 幻觉风险摘要 + 发布门禁（PRD 验收第 4 条）：新增 `repo_wiki/orchestration/hallucination_risk.py`
    （`classify_hallucination_risk()` 唯一规则源、`build_quality_summary()` 聚合、`release_risk_decision()` 发布判定）；
    composer `low_confidence`/`uncertainty_reasons` 落入 `page_metadata` 与 `page_registry`；
    `_attach_page_generation_modes` 复用 `citation_stats` 附带 scratch/越界/缺失目标计数（不二次解析）；
    `EvalManifest.quality_summary` + `generate_manifest(quality_summary=...)` 在 isolated-eval manifest 路径接线；
    `release_publisher` 对 high 风险抛 `ReleasePublishError(reason_code=RELEASE_HALLUCINATION_RISK_HIGH)`，
    既有 readiness/strict/G005 门禁零放宽。测试 `tests/test_hallucination_publish_gate.py`（48 项）。
    规则（确定性，整数比较避免浮点边界漂移）：
    - **high**：任一 scratch/越界/缺失引用目标，或任一 HARD `QODER_CITATION_*` code，或 `low_confidence_share > 0.2`；
    - **medium**：`low_confidence_share > 0`，或有 `uncertainty_reasons` 页，或有 composer 拒绝页；
    - **low**：以上皆无。
    - 缺 `quality_summary` 的旧 manifest 视为 unknown：仅当存在 citation HARD code 时判 high，否则 medium（仍可发布，但绝不绕过既有门禁）；
      manifest 内存储的 high 一律拒绝，非 high 标签按计数重新推导，防止伪造 low 掩盖坏引用。

13. [x] 来源标记在论点旁生成引用，重复标记保留引用但只展开一次源码片段；提示词要求标记跟在论点末尾，composer cache 版本升级以隔离旧格式结果。

## 验证命令

```bash
.venv/bin/python -m pytest tests/test_citation_granularity_gate.py tests/test_hallucination_publish_gate.py -q
.venv/bin/python -m pytest tests -q -k "citation or evidence or verifier or parity or composer or release or publish"
.venv/bin/python -m pytest tests -q     # 全量；与 base 对照，仅允许 4 项已知环境性失败
.venv/bin/python -m repo_wiki.main verify --profile qoder-like --ci --output .repo-agent-eval   # 对真实 run
```

## 评审门

- 负例（无证据/错证据/scratch/越界锚点）run 必须 NOT_READY 且 reason code 明确。
- 幻觉风险 high 的候选 run 执行 `release-publish` 必须被拒（`RELEASE_HALLUCINATION_RISK_HIGH`）；medium/low 与无 `quality_summary` 的旧 run 发布行为不变。
- 真实 run 粒度指标达标；"待确认"段落只出现在真无证据处，抽样人工复核记录归档。
- 既有 strict 阈值零改动；ai-testing 零写入；真实 key 零落盘。
- 章节-证据匹配保守性：构造匹配不上的章节，必须输出"待确认"而非挪用证据。

## 回滚点

步骤 1-9、12 代码可单独 revert（12 的新模块/manifest 字段/发布门禁互不依赖既有阈值）；步骤 10 的真实 run 产物在 gitignored eval 目录，可直接删除重跑。

## 2026-12-04 真实验收

R1 的七仓矩阵与 R2 双仓复验均已执行。本仓 R2 原始候选的关键断言引用覆盖率为 88.57%，低于 95% 门槛，发布器返回 `RELEASE_HALLUCINATION_RISK_HIGH`。对照只读取 ai-testing 的 Qoder 导出，所有生成均在隔离副本进行。

- 本仓 R1 的六处逐行复核见 [抽查记录](research/2026-12-04-real-run-review.md)。复核由 Codex 执行，独立人工签署仍待完成。
- 两仓真实 R2 的页数、引用覆盖率、严格验证、成本与发布结果见 [复验矩阵](../11-22-multi-repo-acceptance/matrix-r2.json)。
- 稳定 READY 发布和该任务的最终验收仍开放。旧候选保留原始输出，生成器的新改动须通过新候选验证。
