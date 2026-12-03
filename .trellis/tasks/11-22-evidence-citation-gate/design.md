# 设计：证据与引用门禁（粒度化 + 归属 + 反幻觉）

## 现状定位（file:line 已核实）

- 生产引用形态：`CiteBlock.render()` 产纯文本 `<cite>path:start-end</cite>`（`repo_wiki/evidence/citation_renderer.py:125-134`）。`render_link()`（:136-165）与 `FileLineLink.render()`（:231-245，锚点是 `#N` 而非 `#LN`）**存在但生产路径未调用**。
- 章节/图表来源：`SectionSource.render()`（:177-186）与 `DiagramSource.render()`（:200-218）产 `!!! cite` / `!!! diagram` admonition 形式，**与 Qoder 的 `**章节来源**`/`**图表来源**` + 链接列表不符，且生产路径未调用**。
- 生产回填只追加 `## 源码引用` + 纯文本 cite（`repo_wiki/orchestration/service.py:1927-1938`）。
- 证据黑名单（`service.py:914-934`）含 `.repo-agent-eval/.qoder/.repo-wiki` 等，**漏 `.omx/.apm/.trellis/.agents/.claude/.codex/.cursor/.tmp/tmp`**；`is_product_citation_source`（`scanner/docs_scanner.py:390-396`）只排除 eval/agent-instruction/init-stub，故 `.omx/tmp/…` 成为合法证据（实测 `API参考.md` cite 指向它）。
- 归属过滤已接入（`evidence/ranking.py:387-437`），但仅当能推断 service 名；`API_REFERENCE` 等无 modules 的页不过滤。
- 门禁：`qoder-citations`/`qoder-citation-relevance`/`QODER_CITATION_INVALID`（`verifier/qoder_strict_verifier.py:426,558-579,1461`）测 presence/相关性/路径有效，**不测链接形态、行号锚点、章节归属、scratch 目录**。
- manifest 预留字段空转：`service.py:1099-1101` `cited_files=[] / line_anchor_count=0 / section_source_count=0`。
- parity presence 盲区：`cli.py:1496-1509`、`qoder_parity_metrics.py:157-166`（compare 首跑 11/11 pass 0.97 而粒度全 0）。

## 决策

### D1 单一度量源：新增 `repo_wiki/evidence/citation_metrics.py`
`citation_stats(markdown, workspace_root) -> dict`：解析 `<cite>` 块、markdown 链接（含 `file://` + `#Lx-Ly`）、`**章节来源**`/`**图表来源**` 块（接受变体标签归一）、mermaid 块数；产出 `cited_files, link_form_count, line_anchor_count, section_source_count, diagram_source_count, mermaid_block_count, scratch_targets, out_of_bounds_targets, missing_targets`。verifier、manifest、parity 三处共用，禁止各自写正则漂移。

### D2 Qoder 兼容引用形态
- 页首 `<cite>`：`**本文引用的文件**` + `- [path](file://<relpath>)` 列表（文件级）。
- 章节/图表来源：`- [path:start-end (symbol)](file://<relpath>#L<start>-L<end>)`。
- `CiteBlock` 新增 `render_qoder_link()`；`SectionSource`/`DiagramSource` 新增 `render_qoder()`（中文标签 + 链接列表），保留旧 render 供兼容但生产改用新形式。
- `normalize_citation_ref` 扩展：解析 `file://` + `#L` 范围供有效性校验（现状 :79-80 原样保留）。

### D3 生产接线
`service._enforce_qoder_page_contract`：
- 页首 cite 用 D2 文件级链接列表（替换纯文本追加）。
- 每个 H2 章节后追加 `**章节来源**`：候选 span 与章节文本做符号/文件名/关键词匹配（复用 ranking 打分信号）；**无匹配证据时写 `- 待确认（本节无直接证据）`，不得挪用他节证据**。
- 每个 mermaid 块后追加 `**图表来源**`：用 mermaid planner 实际使用的 spans；无证据的最小图写 `待确认` 并被粒度门禁计为未覆盖。
- `binding.insufficient_evidence` 为真时整页追加 `## 证据状态` + `待确认` 段落 + `low_confidence` 标记（composer 已有 low_confidence 通道）。

### D4 scratch/过程目录排除
扩展 `service._extract_evidence_spans` denied_dirs 与 `is_product_citation_source`：`.omx .apm .trellis .agents .claude .codex .cursor .trae .opencode .tmp tmp .devkit`（以及既有集合）。verifier 对任何解析到这些目录的 cite 判 HARD FAIL（`QODER_CITATION_SCRATCH_SOURCE`）。

### D5 粒度 HARD 门禁（qoder profile）
新增检查 `qoder-citation-granularity`：`link_form_coverage ≥ 0.9`、`line_anchor_coverage ≥ 0.9`、`section_source_coverage ≥ 0.9`（变体归一）、`diagram_source_coverage ≥ 0.9`（页级）；`missing_targets/out_of_bounds_targets/scratch_targets` 必须为 0（`QODER_CITATION_INVALID` 扩展）。阈值进 profile 配置，不得硬编码散落。presence 旧检查保留但不再单独代表引用质量。

### D6 manifest 与 parity
- `_attach_page_generation_modes` 用 D1 填实 `cited_files/line_anchor_count/section_source_count`（读最终落盘 markdown）。
- `qoder_parity_metrics` 新增 `link_form_coverage/line_anchor_coverage/section_source_coverage` 三个 MAJOR 指标；compare 报告展示粒度列。

### D7 归属校验扩到非服务页
`API_REFERENCE/DATA_MODELS/ARCHITECTURE` 等页以 `source_requirements.modules` 或 page 主题目录为 evidence_roots；primary cite 必须落在 roots 内，跨域误绑判 `QODER_CITATION_RELEVANCE_MISMATCH`（复用 service_ownership resolver，roots 为空时退化为 scratch+existence 校验，不发明归属）。

### D8 验收与只读约束冲突修正
PRD 原"本仓与 ai-testing 各跑一次生成"不可行：generate 会以目标仓为 root 写 `.repo-wiki/` 运行时与 eval 输出，违反 ai-testing 只读约束。改为：**本仓一次真实 LLM run 验证门禁；ai-testing 仅做只读基线对比**（其长文/知识卡已登记 registry）。

## 边界

- 不改 ai-testing；不写真实 key 到任何文件；真实 run 用临时环境变量。
- 不放宽既有阈值；新增门禁只收紧。
- 不做知识卡导出（任务 4）、不做 IA/体量（任务 5）、不做插件 UI（任务 6）。
- 章节-证据匹配是启发式，必须保守：匹配不上就"待确认"，宁可低覆盖也不误绑。

## 回滚

新增模块 + 渲染形式切换 + 门禁新增均可单独 revert；渲染形式回滚会恢复纯文本 cite（粒度门禁随之 FAIL，属预期）。