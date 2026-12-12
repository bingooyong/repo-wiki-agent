# 本仓真实候选引用复核

候选 `real-20261204-r1` 由生成器 `289d3b8` 产出。抽查使用隔离目标提交 `0d6533fafdd8e0cb8b51b4dd00df4de4bb4803b2` 的文件，按断言、行号和页面主题逐项阅读。复核人是 Codex。独立人工签署仍待完成。

| 候选页与行号 | 目标源码 | 复核 |
|---|---|---|
| API参考/API参考.md，第 42 行 | `repo_wiki/cli.py:995-1000` | 源码确实分别处理绝对和相对路径。这是本地知识计划的路径处理函数，不能据此推导 HTTP 接口。 |
| API参考/认证授权API.md，第 40 行 | `repo_wiki/core/config.py:216-224` | 文件名和查找顺序正确。该函数没有认证授权行为，其归属不能支持页面主题。 |
| API参考/错误处理与状态码.md，第 55 行 | `repo_wiki/core/security.py:72-75` | `is_binary_path` 查小写扩展名集合的断言成立，该方法没有处理 HTTP 状态码。 |
| 前端应用.md，第 21 行 | `README.md:82-85` | 两条 CLI 命令和顺序均可定位，仓库初始化和索引用途可核实。该段没有给出前端调用关系。 |
| 开发指南/数据库迁移.md，第 41 行 | `repo_wiki/scanner/database_migrations.py:54-68` | `path`、`version`、`down_revision` 均存在。这个数据类还包含表与索引的变更清单。 |
| 故障排除/错误码参考.md，第 30 行 | `repo_wiki/llm/models.py:33-55` | 枚举基类与三项示例可复核。该行范围还包含其他可重试和不可重试错误。 |

六项均能定位到真实源码。三项 API 页面中的断言与引用在句子层面相符，仍没有回答对应的 API 主题。全量 strict 统计见 `.repo-agent-eval/matrix-20261204/repo-agent/verify.stdout`，候选与源版本见 `matrix-r1.json`。
