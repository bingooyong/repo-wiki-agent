# repo-wiki 通用产品 Go / No-Go 卷宗

**裁定日期** 2026-12-14

**证据批次** `ollama-dogfood-r2` 本仓完整生成及修复后抽样，历史 MiniMax 批次 R1、R2、R3 见下文

**裁定：** **NO-GO / NOT_READY**

本卷宗取代早期以单一 Atlas strict 复验为基础的 Go 叙事。当前结论只针对通用产品替代
Qoder Repo Wiki 的发布资格；它不否定历史单仓验证，也不把实现提交或计划当作运行验收。

## 决策摘要

2026-12-14 本仓完整候选共 77 页，4 页回退，71 页低置信，strict 有 10 项 HARD 失败，同仓对比为 NOT_READY，发布器因高幻觉风险拒绝发布。修复后在三页抽样中识别了模型输出截断，strict 仍有 6 项 HARD 失败。两次运行均未产生稳定发布。G005 运行首先缺少真实盲评。纯 CLI 仓库的 HTTP 评测和指定业务页适用性仍待产品决策。详见[实测指标、产物指纹及评审要求](eval/2026-12-14-local-acceptance.md)。

R3 在 repo-agent 和 ai-testing 两个隔离仓生成了 77 和 75 页，fallback 均为 0。两仓各有 8 项 strict 硬门禁失败，同仓长文对比均为 NOT_READY，发布命令均拒绝候选。

## R1 七仓结果

七个隔离仓库均以真实 MiniMax-M2.7 生成完成，且均没有 fallback 页面；但七个 run 的 strict
verify 都返回非零，发布均未执行成功。因此 `real-20261204-r1` 不能发布 READY release，不能
支持通用替代 Go 结论。

| 项目 | 结论 | 证据 |
| --- | --- | --- |
| 真实 LLM 生成能力 | 已观察到 | 七仓 `generate` 均 exit 0；成功页数等于调用页数，fallback 0。 |
| strict 发布资格 | **失败** | 七仓 `verify` 均 exit 1，存在 8–11 个 HARD gate failures。 |
| READY 发布资格 | **失败** | 七仓 `release` 均 exit 2，且 `published: false`。 |
| 同仓 Qoder 长文 compare | **NOT_READY** | repo-agent、ai-testing 均为 `STRICT_VERIFY_NOT_PASS` + `MANUAL_REVIEW_REQUIRED`。 |
| 外仓同仓 Qoder compare | 不可判定，不是通过 | 五仓没有各自 `.qoder/repowiki/zh` canonical baseline；CLI 按安全约束拒绝比较。 |

## R1 矩阵事实

所有下表行来自 `.trellis/tasks/11-22-multi-repo-acceptance/matrix-r1.json` 与相应
`.repo-agent-eval/matrix-20261204/<repo>/execution.json`。`generator_commit` 均为
`289d3b8302ef47d9616fb92c4782938eb78f73d8`；后续修复不会倒灌为 R1 已通过的证据。

| 仓库 | 生成页 / LLM 调用 / fallback | generate / verify / release | strict HARD failures | 成本估算 (USD) | 同仓 compare |
| --- | --- | --- | --- | --- | --- |
| ai-testing | 74 / 74 / 0 | 0 / 1 / 2 | 10 | 0.188796 | NOT_READY |
| changesets | 74 / 74 / 0 | 0 / 1 / 2 | 9 | 0.176829 | 无 canonical baseline |
| commonmark-spec | 69 / 69 / 0 | 0 / 1 / 2 | 9 | 0.161908 | 无 canonical baseline |
| fastapi-realworld-example-app | 81 / 81 / 0 | 0 / 1 / 2 | 8 | 0.206866 | 无 canonical baseline |
| react-redux-realworld-example-app | 76 / 76 / 0 | 0 / 1 / 2 | 11 | 0.188167 | 无 canonical baseline |
| repo-agent | 80 / 80 / 0 | 0 / 1 / 2 | 8 | 0.195604 | NOT_READY |
| whoami | 71 / 71 / 0 | 0 / 1 / 2 | 9 | 0.173961 | 无 canonical baseline |

成本是实际 token 使用量乘 CLI 默认 USD 0.001 / 1K token 的估算，不是提供商账单；不包含
config/probe 用量。原始数据位于每仓 `cost.stdout`。

## 共同硬门禁

七仓共同失败的类别是：`QODER_MANIFEST_PATH_INVALID`、
`QODER_PAGE_QUALITY_STATE_MISSING`、`QODER_UNRESOLVED_FACT_CONFLICT`、
`QODER_REQUIRED_INVENTORY_MISSING`、`QODER_CITATION_FACT_COVERAGE_LOW`、
`QODER_CITATION_RELEVANCE_MISMATCH` 与 `QODER_PAGE_DUMP`。部分仓另有
`QODER_CITATION_INVALID`、`QODER_CITATION_GRANULARITY_LOW`、
`QODER_API_AGGREGATION_LOW`、`QODER_FILE_REF_BROKEN` 或
`QODER_PROSE_TOO_LOW`。

每仓精确 reason code 与计数在
`.repo-agent-eval/matrix-20261204/<repo>/verify.stdout`；这比汇总表优先。

## 同仓 compare：修复后重放

R1 的初始 compare 在旧路径解析下失败；之后发现 run 根的递归 Markdown 统计将
`repowiki/knowledge/zh` 知识卡混入长文。提交 `9bb48bb` 后，compare 仅统计
`repowiki/zh/content`，但 strict 仍接受完整候选 run。以下是**同一 R1 run 的报告重放**，不是
新的生成或发布证据：

| 仓库 | 长文 target / baseline | LLM coverage | baseline 指纹 | compare 状态 / 原因 |
| --- | --- | --- | --- | --- |
| repo-agent | 80 / 71 | 1.0 | 已验证只读 | NOT_READY：`STRICT_VERIFY_NOT_PASS`、`MANUAL_REVIEW_REQUIRED` |
| ai-testing | 74 / 70 | 1.0 | 已验证只读 | NOT_READY：`STRICT_VERIFY_NOT_PASS`、`MANUAL_REVIEW_REQUIRED` |

报告位于：

- `.repo-agent-eval/matrix-20261204/repo-agent/comparison/qoder-comparison-report.json`
- `.repo-agent-eval/matrix-20261204/ai-testing/comparison/qoder-comparison-report.json`

两份报告都记录 canonical `.qoder/repowiki/zh` 的 fingerprint 与
`baseline_read_only_verified: true`。R1 原始 `compare-replay.stdout` 保持不变。其他五仓的
compare exit 2 是预期的安全拒绝：各自没有
`/private/tmp/repowiki-matrix.En8OoE/<repo>/.qoder/repowiki/zh`，因此不能用另一仓的 Qoder
导出替代或伪造同仓 baseline。

## 精确重放命令

以下命令只重放 compare，不会调用 LLM、不会改写候选 run。它们会覆盖指定 `comparison/` 下的
报告；执行前如需保留旧报告，应复制输出目录。

```bash
uv run repo-wiki compare \
  --target /private/tmp/repowiki-matrix.En8OoE/repo-agent/.repo-agent-eval/runs/real-20261204-r1 \
  --baseline /private/tmp/repowiki-matrix.En8OoE/repo-agent/.qoder/repowiki/zh \
  --output .repo-agent-eval/matrix-20261204/repo-agent/comparison \
  --format both

uv run repo-wiki compare \
  --target /private/tmp/repowiki-matrix.En8OoE/ai-testing/.repo-agent-eval/runs/real-20261204-r1 \
  --baseline /private/tmp/repowiki-matrix.En8OoE/ai-testing/.qoder/repowiki/zh \
  --output .repo-agent-eval/matrix-20261204/ai-testing/comparison \
  --format both
```

为重放 R1 的原始生成链路，必须在新的隔离 clone、显式真实 LLM 配置与无密钥日志环境中按顺序
运行：

```bash
repo-wiki config --ci
repo-wiki init
repo-wiki index
repo-wiki generate --profile qoder-like --output .repo-agent-eval --run-id <new-run-id>
repo-wiki verify --profile qoder-like --ci --output .repo-agent-eval/runs/<new-run-id>
repo-wiki release-publish --output .repo-agent-eval --run <new-run-id>
```

新 run 必须单列报告并重新裁定；不得用旧 R1 manifest、strict 或 compare 结果为新 run 背书。

## R2 两仓正式重放（仍为 NO-GO）

R2 使用两个隔离副本的精确候选
`/tmp/repowiki-matrix.En8OoE/{repo-agent,ai-testing}/.repo-agent-eval/runs/real-20261204-r2`
与各自只读的 canonical `.qoder/repowiki/zh` 基线。执行前已保存候选原 strict 报告 SHA-256；
重放只运行 `verify`、`compare`、`cost-estimate` 和 `release-publish`，没有生成或改写页面。

生成与验证必须分开归属：repo-agent 候选由生成提交
`0d6533fafdd8e0cb8b51b4dd00df4de4bb4803b2` 产生，ai-testing 候选由
`096d5771959b5346e00394f3a4a1614bb2ccb692` 产生；严格验证和 compare 使用验证器提交
`c51febe`（包含 `b08989b` 的引用解析修复）。这不是把后续验证器结果倒灌为生成已通过的证据。

| 仓库 | 页数 / 实际 token / 行数中位数 | claim 覆盖率 | verify / compare / cost / release | HARD 原因数 | 发布结果 |
| --- | --- | --- | --- | --- | --- |
| repo-agent | 83 / 418,954 / 226 | 1,952 / 2,204（88.57%） | 1 / 1 / 0 / 2 | 9 | 未发布：`RELEASE_HALLUCINATION_RISK_HIGH` |
| ai-testing | 77 / 403,736 / 236 | 2,004 / 2,235（89.66%） | 1 / 1 / 0 / 2 | 10 | 未发布：`RELEASE_HALLUCINATION_RISK_HIGH` |

两份 compare 都验证 canonical baseline 未被修改，但状态仍为 `NOT_READY`，理由为 strict 未通过、
compare 未就绪及缺少人工评审。repo-agent 的 9 个 HARD 代码为
`QODER_PAGE_QUALITY_STATE_DEGRADED`、`QODER_UNRESOLVED_FACT_CONFLICT`、
`QODER_CITATION_INVALID`、`QODER_CITATION_FACT_COVERAGE_LOW`、`QODER_CITATION_MISSING`、
`QODER_FILE_REF_BROKEN`、`QODER_IA_PATH_COLLISION`、`QODER_PAGE_DUMP`、
`QODER_PROSE_TOO_LOW`；ai-testing 另以 `QODER_CITATION_RELEVANCE_MISMATCH` 和
`QODER_API_AGGREGATION_LOW` 替代前者的 citation-missing 项。两仓均有一个 fallback/degraded 页面，
且未解决事实冲突分别为 300 与 344 条。

可移植的字段级汇总位于
`.trellis/tasks/11-22-multi-repo-acceptance/matrix-r2.json`；隔离副本内保留的命令 stdout/stderr、
compare JSON/Markdown 与重放前哈希位于
`/tmp/repowiki-matrix.En8OoE/r2-acceptance/`。R1 的整体 **NO-GO** 裁定保持不变，R2 也没有为
repo-agent dogfood 或 ai-testing 建立 READY release。


## R3 两仓真实生成（NO-GO）

两仓共用生成器及验证器 `e8e9b82fc371ed383d99c50c4aee6540c6ac0761`，通过 OpenAI-compatible 适配器调用真实 `MiniMax-M2.7`。各仓 `execution.json` 的 `source_commit` 与其候选 manifest 中的 `target_git_commit`、`wiki_git_commit` 一致。生成前记录了 `indexed_commit`，本批证据没有独立的 `init`、`index` 命令记录。

| 仓库 | 源码提交 | 页数 / LLM 调用 / fallback | 生成秒数 / 实际 token / 估算 USD | 行数中位数 | claim 覆盖率 |
| --- | --- | --- | --- | --- | --- |
| repo-agent | `0d6533fafdd8e0cb8b51b4dd00df4de4bb4803b2` | 77 / 77 / 0 | 609.06 / 330,909 / 0.330909 | 244 | 1,327 / 1,482（89.54%） |
| ai-testing | `096d5771959b5346e00394f3a4a1614bb2ccb692` | 75 / 75 / 0 | 649.23 / 326,647 / 0.326647 | 263 | 1,366 / 1,521（89.81%） |

两仓 `config --ci --probe`、`generate`、strict `verify`、`compare --ci`、`cost-estimate`、`release-publish` 的退出码依次为 `0 / 0 / 1 / 1 / 0 / 2`。成本按生成 token 与 CLI 默认费率估算，预检和探测用量未计入。两份候选 manifest 的 `readiness_state` 为 `READY`，strict 总评为 `FAIL`。发布命令均返回 `Strict verify grade is not PASS; cannot publish`，两处稳定目录均无 `repowiki/zh/manifest.json`。

两仓共同的硬门禁为 `QODER_UNRESOLVED_FACT_CONFLICT`（分别 24、92 条）、`QODER_CITATION_INVALID`（分别 2、6 项）、`QODER_CITATION_FACT_COVERAGE_LOW`（门槛 95%）、`QODER_API_MERMAID_MISSING`、`QODER_API_AGGREGATION_LOW`、`QODER_PAGE_DUMP` 和 `QODER_PROSE_TOO_LOW`。repo-agent 另有 `QODER_FILE_REF_BROKEN`，ai-testing 另有 `QODER_CITATION_RELEVANCE_MISMATCH`。

| 仓库 | 长文候选 / 同仓 Qoder 基线 | compare 断链数 | 知识卡 / 模块 | compare |
| --- | --- | --- | --- | --- |
| repo-agent | 77 / 71 | 37 | 79 / 24 | NOT_READY |
| ai-testing | 75 / 70 | 25 | 29 / 8 | NOT_READY |

两份对比均确认各自 canonical baseline 保持只读，均报告 `STRICT_VERIFY_NOT_PASS`、`QODER_COMPARISON_NOT_READY`、`MANUAL_REVIEW_REQUIRED`。两仓知识卡通过 schema 检查。人工评审仍待完成。repo-agent 的 G11 仍需取得实际发布的 READY manifest。本批覆盖两仓，其余五仓沿用上文 R1 的运行证据。

逐阶段退出码、耗时、基线指纹、门禁代码及产物哈希见 [matrix-r3.json](../.trellis/tasks/11-22-multi-repo-acceptance/matrix-r3.json)。原始运行日志与对比报告在本地 `.repo-agent-eval/matrix-20261204-r3/<repo>/`，候选路径见各仓 `execution.json` 的 `run_dir`。

### ai-testing 知识卡对比

R3 知识卡以 `096d5771959b5346e00394f3a4a1614bb2ccb692` 为源码版本。Qoder 基线来自同仓的 `e7f9e98ca3b6265901495e8fe63632f1705be58f`，其知识卡目录指纹与 `ai-testing-knowledge-zh` 注册值一致。两侧知识卡结构校验通过，对比前后目录指纹一致。

| 指标 | Qoder 基线 | R3 候选 |
| --- | --- | --- |
| 模块 / 卡片 | 15 / 70 | 8 / 29 |
| 卡片类型 | 10 | 9，缺 `logging_system` |
| `related_to` / `version_of` 非空 reason | 6 / 6 | 9 / 9 |
| 卡片 Markdown 字符数 / 文件路径引用 | 48,647 / 168 | 2,220 / 37 |

按导出对比既有口径，候选与 7/15 个基线模块至少共享一条完全相同的 `scope` 路径。未匹配项包括文档、产品包、技能、测试，以及编排、执行、知识导入和支持模块四个子模块。候选导出记录显示，日志系统卡因未定位到日志调用而跳过。全部 9 条不同的候选关系 reason 都已按 R3 源码提交核对 import 行与目标文件，少于原抽样目标 10 条。卡片数量和正文体量仍有明显差距，主题深度及等效性待人工评审。[知识卡对比数据](../.trellis/tasks/11-22-multi-repo-acceptance/r3-ai-testing-knowledge-comparison.json)

### R3 候选的严格校验复验

验证器 `c19be88` 在 R3 已有候选上重新核验。引文门禁按章节、图表与页面声明的证据范围检查。原始生成、compare 和发布记录单独保留。

| 仓库 | HARD 门禁失败 | 断言引用覆盖 | 带有效来源的章节 | 带有效来源的图表 |
| --- | ---: | ---: | ---: | ---: |
| repo-agent | 10 | 1610/1780（90.45%） | 310/350 | 22/22 |
| ai-testing | 11 | 1671/1806（92.52%） | 314/354 | 23/23 |

两仓的断言覆盖低于 95%，章节来源覆盖低于 90%。仍有源文档冲突、无效引用、API 页面和正文质量问题。ai-testing 另有引文超出声明范围，复验状态均为 `NOT_READY`。[R3 矩阵的复验记录](../.trellis/tasks/11-22-multi-repo-acceptance/matrix-r3.json)

## 下一次裁定

本仓 dogfood 需在同一候选上完成 strict 验证、人工复核与 READY 发布。每个矩阵仓库需保留各阶段的运行证据、成本及失败原因。ai-testing 的两种产物需与同仓基线比较，逐项说明差距。卷宗依据这些记录更新通用产品成熟度结论。
