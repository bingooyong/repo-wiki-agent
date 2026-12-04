# repo-wiki 通用产品 Go / No-Go 卷宗

**裁定日期：** 2026-12-04

**证据批次：** `real-20261204-r1`

**裁定：** **NO-GO / NOT_READY**

本卷宗取代早期以单一 Atlas strict 复验为基础的 Go 叙事。当前结论只针对通用产品替代
Qoder Repo Wiki 的发布资格；它不否定历史单仓验证，也不把实现提交或计划当作运行验收。

## 决策摘要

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
  --target /private/tmp/repowiki-matrix.En8OoE/repo-agent/.repo-agent-eval/real-20261204-r1 \
  --baseline /private/tmp/repowiki-matrix.En8OoE/repo-agent/.qoder/repowiki/zh \
  --output .repo-agent-eval/matrix-20261204/repo-agent/comparison \
  --format both

uv run repo-wiki compare \
  --target /private/tmp/repowiki-matrix.En8OoE/ai-testing/.repo-agent-eval/real-20261204-r1 \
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
repo-wiki verify --profile qoder-like --ci --output .repo-agent-eval --run <new-run-id>
repo-wiki release-publish --output .repo-agent-eval --run <new-run-id>
```

新 run 必须单列报告并重新裁定；不得用旧 R1 manifest、strict 或 compare 结果为新 run 背书。

## Stop condition

在至少一个新的、可追溯真实 LLM 多仓矩阵中，所有候选满足 strict PASS、同仓 canonical compare
达到 READY（适用仓）、人工审核完成，且 READY release 发布成功之前，结论保持 **NO-GO**。
