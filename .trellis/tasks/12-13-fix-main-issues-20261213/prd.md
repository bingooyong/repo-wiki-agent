# PRD：修复 main@4620d1d 早间验收 9 项问题

## 背景

2026-12-13 在云电脑干净目录对远端 main `4620d1d` 做安装与 Flask 样例生成验收，手册 82 页全是模板，质量门禁 NOT_READY。用户要求用 Trellis 流程修全部已核对问题。

## 目标

在不降低质量门禁、不合并 `agent-loop-handbook`、不开 Cloud Agent 的前提下，让默认 MiniMax 配置能写出真实正文，扫描与链接正确，CI 决策脚本不依赖 `bc`，工具自运行不无故弄脏已跟踪文件。

## 范围（9 项）

1. MiniMax-M3 推理吃光输出配额导致 `content` 为空 → 提高推理模型输出预算，必要时识别空正文并诚实降级。
2. 默认单页超时 60s 过短；连续失败后整本变模板 → 默认超时对 MiniMax 可用；降级状态可观测。
3. 仅有 MiniMax 密钥时默认 `abab6-chat` + `base_url=null` → 默认改为 `MiniMax-M3` + `https://api.minimaxi.com/v1`（及合理 timeout/max_tokens）。
4. `docs/03-module-map.md` 模块链接与真实 `docs/modules/*.md` 文件名不一致。
5. Flask-RESTful `add_resource` 路由扫不到（样例 endpoints=0）。
6. `ci/scripts/decision.sh` 无 `bc` 时低分仍通过 → 用不依赖 `bc` 的比较拒绝低分。
7. verify 硬失败：多由 1–2 连带；修生成器缺陷，**不降低**门禁阈值；区分仍属真实内容问题的项。
8. 对工具自身 checkout 运行 / editable install 弄脏已跟踪文件（含 `repo_wiki.egg-info`）。
9. `repo_wiki.agent_loop` 不在 main → **不合并** `agent-loop-handbook`；本项标为不适用/未修并说明。

## 非目标

- 不合并任何分支到 main
- 不启动 Cursor Cloud Agent
- 不改其他仓库
- 不把密钥写入提交或回报
- 不降低 verify / release gate 阈值

## 验收标准

- pytest 全量结果可汇报；本轮新增/相关测试通过
- 同一 Flask 样例重跑：`llm_calls>0`，`fallback_pages` 显著下降，页面含模型正文（在 token 预算内）
- 模块图 8 个链接可解析；Flask endpoints ≥ 1（含 add_resource 路径）
- decision.sh 无 bc 时仍拒绝 overall_score=0.84
- 工具自身 checkout 上 init/adapter 与 editable install 不再把 egg-info 等生成物记为 tracked 脏文件；自仓库保护行为有测试
- 项 9 明确标注不适用/未修
