# 2026-12-14 本仓生成、证据与发布复核

**发布结论为 NOT_READY。** 本仓完整候选有 10 项 HARD 失败，G005 缺少真实盲评，稳定目录没有已发布的 READY manifest。修复版完成了本仓三页抽样和两页 Flask 回归。两次抽样的覆盖范围都小于完整候选。

## 运行记录

在隔离工作树中通过 CLI 的 OpenAI 兼容适配器请求本地 Ollama `qwen2.5:3b`，温度 0.1，单页超时 240 秒。每个源工作树在生成时均为 clean，记录的版本均为 fresh。以下调用数和 token 取自各自 manifest 的 `stats.llm`，耗时为 `generate` 的墙钟时间。成本按 CLI 默认费率估算，本地运行没有云端计费凭证。

| run ID | 生成器 / 源版本 | 页数 | 调用 / 回退 | token / 估算美元 | 耗时（秒） | strict 硬失败 |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| `ollama-dogfood-r2` | `af77693` / `af77693` | 77 | 77 / 4 | 206947 / 0.206947 | 3314.80 | 10 |
| `ollama-dogfood-v6-20261214` | `f23f437` / `f23f437` | 3 | 3 / 1 | 9927 / 0.009927 | 136.87 | 6 |
| `ollama-fixes-20261214` | `f23f437` / `27a023d` | 2 | 1 / 1 | 1527 / 0.001527 | 16.18 | 8 |
| `ollama-fixes-warm-20261214` | `f23f437` / `27a023d` | 2 | 0 / 1 | 0 / 0 | 0.73 | 8 |

两次本仓的 probe、generate、strict verify、同仓 compare、cost-estimate、release-publish 退出码依次为 `0 / 0 / 1 / 1 / 0 / 2`。Flask 样例缺同仓 Qoder 导出，跳过 compare。热缓存回放设置真实调用上限为 0，执行离线配置检查。四个 run 的发布均退出 2。

### 完整候选

生成器采用 PR #140 的代码。75 页尝试生成，73 页收到可用响应，两页因正文不足降级。数据库架构和数据迁移策略两页因证据为空直接回退。71 页标记低置信，幻觉风险为 high。候选 manifest 的 `readiness_state` 为 `READY`，严格报告为 FAIL，同仓比较为 NOT_READY，发布器返回 `RELEASE_HALLUCINATION_RISK_HIGH`。稳定发布目录仍为空。

| 检查 | 完整候选实测 |
| --- | --- |
| 页面质量、事实冲突 | 4 页降级，7 条 flagged 记录。旧 strict 将汇总与明细相加报为 14 |
| 断言、引用粒度 | 0/1772 条断言通过邻近且有字面证据的引用检查，低于 95%。带行锚页 53/77，有效来源章节 114/264，图表 18/19，三项门槛均为 90% |
| 文件引用 | 调试指南有 6 个断链。manifest 中源码引用的缺失、越界、scratch 计数均为 0 |
| 图与 API | Mermaid 页面覆盖 28.57%，3 个核心 API 页缺图，API 聚合 0/5。扫描结果有 535 个文件、45 个数据模型、0 个 HTTP 接口 |
| 页面内容 | 29 页堆砌，26 页正文密度偏低。行数中位数 141，任务目标 300。按 `prose_counts` 汇总全部字符的比例为 43.83%，单页检查仍失败 |

`quality-gate` 在同一个完整候选上退出 2，首先报告缺少 `reports/blind-review-v3.json`。`release-publish --inspect-only` 同样退出 2，确认高幻觉风险。完整候选的三个原始文件可按以下 SHA-256 核验。

| 文件 | SHA-256 |
| --- | --- |
| `manifest.json` | `cf701b851c19f42dd65f031ce03f65927b6f21b95b0c46d1aa341f1fc9324424` |
| `reports/strict-verify-output.json` | `530dd5f8c2058457b0982f356f1b4c48134342295248e9c601fc2fdb574faa39` |
| `reports/qoder-comparison-report.json` | `cf9f5942a2e7ad7f5f92391c7798157153f14348337c88b039143d31b093e8f6` |

本机归档位于原检出的 `.repo-agent-eval/acceptance-20261214/<项目>/<run ID>/`，项目目录依次为 `repo-agent-r2`、`repo-agent-v6`、`flask-sample`。四份快照共 364 个文件，逐字节比对后在各自父目录保存同名 `.sha256` 清单和退出记录。绝对路径保留生成时的值。搬迁后要从对应版本的工作树重新核对文件与版本。以上目录受 Git 忽略规则保护，远程仓库只保留复核报告。

## 修复复验

- `ce43428` 在 `af77693` 隔离副本重建计划与绑定，77 页均找到证据。两个数据库页从 0 条增至 5 和 2 条，仅采纳能在扫描文本中定位的建表、改表或迁移登记。用临时目录重排完整候选的失效链接，6 处降为 0 处，调试指南 11 条引用与行号逐条一致。重新扫描文档后，发布路径、规划产物和示例引起的 7 条误报降为 0 条。原始完整候选保留首次 strict 结果。
- `f23f437` 将缓存版本更新到 6。对上轮 SQLite 中 73 页生成正文离线复核，10 页触发重复段落或标题判定，4 页代码围栏未闭合。新三页实跑中，README 返回 `finish_reason=length` 并明确降级，概览及快速开始标为低置信。实际来源冲突为 0，strict 仍因降级、断言覆盖、引用粒度、API 聚合、数据模型聚合及堆砌失败。该抽样没有覆盖全部页面。
- Flask 使用两文件的 `add_resource` 回归样例，库存含 3 个接口。冷、热运行均有 1 条质量警告，概览均保留 `LOW_EVIDENCE_BINDING`，README 均因缺证据回退。热运行命中 1 页，消耗 0 token。
- `f23f437` 的隔离副本执行 init 和 index 后，已跟踪文件差异为空。6 份顶层源事实 YAML 均未出现 `node_modules/`，模块索引将测试目录标为 `test-suite`。`docs/01-architecture.md` 未发现 `Handles API routes /path`。npm test 和 TypeScript `--noEmit` 通过。IDE 的 G11 仍需在真实发布后验证。

## 两仓只读基线

`python3 scripts/verify_baseline_registry.py` 的四项指纹均通过。对 `.qoder/repowiki/zh` 的每个 Markdown 文件运行 `citation_stats(text, workspace_root)`，按 `granularity_coverages` 汇总。行锚按页计，章节与图表按合格对象逐个计。repo-agent 导出记录源版本为 `69b3c89`，当前路径核对使用 `af77693`。ai-testing 导出和路径核对均使用 `e7f9e98`。

| 同仓长文 | 行数中位数 | 带行锚页 | 有至少一个来源块的页面 | 有效来源章节 | 有效来源图表 |
| --- | ---: | ---: | ---: | ---: | ---: |
| repo-agent Qoder | 643.5 | 74/74 | 67/74 | 567/853 | 439/522 |
| ai-testing Qoder | 502.5 | 69/70 | 69/70 | 574/810 | 538/556 |
| repo-agent 本地完整候选 | 141 | 53/77 | 50/77 | 114/264 | 18/19 |

行锚覆盖率 1.0000 和 0.9857 与 registry 一致。ai-testing 历史 R3 的知识卡为 8 个模块、29 张卡，基线为 15 个模块、70 张卡。关系理由均非空，分别为 9/9 和 6/6。覆盖差距详见[知识卡对比](../../.trellis/tasks/11-22-multi-repo-acceptance/r3-ai-testing-knowledge-comparison.json)和[双仓长文矩阵](../../.trellis/tasks/11-22-multi-repo-acceptance/matrix-r3.json)。

## 归档前的决策与证据

1. 产品负责人须确定纯 CLI 仓库的 API 聚合、调用图和 v2 强制项“API台账服务 API”如何适用。当前扫描没有该服务，聚合检查要求同页至少三处 HTTP 方法及 schema 或 JSON 样例。若采用 CLI 等价验收，须先评审并记录可执行标准，再变更合同和测试。现行门禁继续生效。
2. 12-13 修复任务需要原云端 `holdout5-flask-api` 样例及版本，以及在临时环境中可用的项目专用 MiniMax 凭据。当前缺少该样例与轮换后的环境凭据。用同一输入复跑才能比较模型正文、回退页数、token 和 verify 结果。
3. 证据、IA 与多仓任务需要完整的新候选，补齐五个外仓各自的 canonical Qoder 导出，并保存各仓 manifest、strict、同仓对比和成本。旧 R1/R2/R3 完整候选已缺失。当前两仓导出和七仓历史矩阵无法覆盖 G005 要求的五类独立 fixture。
4. 评审负责人须指定真实独立评审人和 run 外可信签名名单。在同一候选上保留至少 30 页 v2 评审，接受至少 24 页，覆盖八类并通过全部必审 P0。v3 需来源盲化配对，五个维度的全局及各类中位数均不低于 Qoder，重大假事实为 0。保存真实签名、身份与溯源哈希、九份证据引用以及包含本地基线文件的 fixture registry。五类为 `multi_runtime_monorepo`、`java_kotlin_service`、`typescript_frontend_node`、`python_service` 和 `go_rust_service`。
5. 同一干净且版本一致的候选须通过持久化和重跑 strict、文件重算的同仓对比、G005 及发布检查。实际发布后，在 VS Code 和 Cursor 从稳定 manifest 验证长文、知识卡和源码定位，补齐 G11。按各自验收结果归档子任务，父任务等九项子任务全部归档后再结案。
