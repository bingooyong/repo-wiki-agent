# Design：早间 9 项修复

## 边界

- 工作目录：`/workspace/repo-wiki-trellis-fix-20261213`
- 分支：`trellis/fix-main-issues-20261213` @ `4620d1d`
- 不触碰受保护目录

## 方案摘要

### A. LLM 默认与推理预算（项 1–3）

在 `resolve_llm_config`：当通过 `APP_LLM_MINIMAX(_I)_API_KEY` 解析为 minimax，且未显式给 model/base_url 时：

- `model=MiniMax-M3`
- `base_url=https://api.minimaxi.com/v1`
- `timeout` 默认至少 180（配置上限 300）
- `max_tokens` 默认至少 16384（给推理模型留正文配额）

在 `PageComposer._resolve_request_max_tokens`：对推理型模型名（如含 `minimax-m` / `MiniMax-M3`）使用更高 floor（16384），mock 仍保持紧凑。

空正文仍走现有 `chat_with_retry` / EMPTY_CONTENT；连续失败后 provider disable 保持，但统计字段已存在——确保日志与 compose 结果里 `provider_disabled_after_failures` / `fallback_page_count` 可读。不降低门禁。

### B. 模块链接（项 4）

`Module.doc_path` 与 `module_document_contract` 使用同一 slug：`module.name`（`/` → `-`），不再用完整 `module_path.replace`。模板/索引一律读 `doc_path`。

### C. Flask-RESTful（项 5）

在 `RepositoryScanner._extract_endpoints` 增加通用 `add_resource(Resource, "/path", ...)` 解析；按同仓库内 Resource 类上的 `get/post/put/patch/delete` 方法展开 HTTP method；找不到类定义时至少登记路径并默认常见动词或 GET。

### D. decision.sh（项 6）

用 `python3 -c` 做浮点比较，去掉对 `bc` 的依赖；失败时不得回落成 `0`（通过）。

### E. 自改写（项 8）

- `repo_wiki.egg-info/`：加入 `.gitignore` 并从 git 索引移除（生成元数据不应跟踪）
- 检测目标根目录即本工具源码树时：adapter 不覆盖已存在的 `AGENTS.md` 等 IDE 入口文件；生成器对已跟踪产品文档的写入策略以测试锁定（优先保护自仓库不被误当作客户目标改写）

### F. agent_loop（项 9）

不合并。回报 N/A。

## 风险

- 提高 max_tokens 会增加单页费用；用样例小仓控制总预算 <~1M
- 改默认 model 可能影响仍依赖 abab6-chat 的旧配置：仅在「未显式指定 model」时生效
