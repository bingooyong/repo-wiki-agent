# repo-wiki 总览

`repo-wiki` 是 local-first 的仓库 Wiki 生成器（Python CLI）。本 GitHub 仓库是 `bingooyong/repo-wiki-agent`，内含 CLI、VS Code/Cursor 浏览插件 `extensions/repo-wiki-browser`、策管文档与 `ai/source-of-truth/`。

## 名称对照

| 名称 | 指什么 | 不要当成 |
|------|--------|----------|
| `bingooyong/repo-wiki-agent` | GitHub 源代码仓库 | CLI 命令名 |
| `repo-wiki` | PyPI 包名 / 终端命令 | GitHub 仓名 |
| `.repo-agent-eval/` | 隔离评估与 READY 发布根目录（历史契约名） | 仓库 git clone 路径 |

`.repo-agent-eval` **不会**在本变更中改名。插件默认只读：

`.repo-agent-eval/repowiki/zh/manifest.json`

## 三层落盘

1. **运行时** `.repo-wiki/` — SQLite/FTS、图谱、向量或 JSON fallback
2. **事实层** `ai/source-of-truth/` — 策管 YAML（module/api/data-model/repo-map/task-catalog）
3. **文档层** `docs/` — 给人与 Agent 读；本页为策管入口，不是 generate 产物

## 主路径

```bash
git clone https://github.com/bingooyong/repo-wiki-agent.git
cd repo-wiki-agent
uv pip install -e .

repo-wiki config --ci
repo-wiki init
repo-wiki index
repo-wiki generate --profile qoder-like --output .repo-agent-eval
repo-wiki verify --profile qoder-like --ci --output .repo-agent-eval
repo-wiki release-publish --output .repo-agent-eval
```

每次生成创建一个 **run**，保存过程产物。**strict verify** 检查这个候选的质量。通过发布门禁后，`release-publish` 发布稳定的 **READY release**。VS Code / Cursor 插件从 `.repo-agent-eval/repowiki/zh/manifest.json` 的 `navigation_tree` 打开长文，从发布元数据读取引用、页面状态和可选的知识卡索引。

尚无可浏览内容时，侧栏会说明原因，并提供生成、验证或发布按钮。候选 run 的 manifest 与 strict 报告用于判断当前进度。

术语边界固定为以下四层：`run` 是生成过程产物，`strict verify` 用于判定候选是否通过质量门禁，`release` 是 READY 稳定发布面，`plugin` 只读取 `.repo-agent-eval/repowiki/zh/manifest.json` 及其已发布内容和元数据。插件不会回退扫描 run 目录或 `docs/`。

## 下一步

- 现行规划：`docs/plans/current-roadmap.md`
- 中期 Phase 09–12：`docs/repo-wiki-phase-09-12-roadmap.md`
- 架构：`docs/01-architecture.md`
- 配置：`docs/configuration.md`；插件可配 LLM（Key 进 SecretStorage），见扩展 README 与 `docs/operations/vscode-extension-manual-llm-configuration.md`
- 安装与插件：`docs/operations/installation-and-vscode-extension.md`
- Agent 入口：仓库根 `AGENTS.md`
