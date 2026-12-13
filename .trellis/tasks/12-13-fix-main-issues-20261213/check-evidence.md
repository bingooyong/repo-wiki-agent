# Check evidence (2026-12-13, PR #138 accept round 2 — offline item2/item7)

## Offline对照（run-1797148738596，qoder-like --ci）
- 修复前：grade FAIL，硬失败 10
- 修复后（代码+离线修复清单/清洗引用/owner warnings）：grade FAIL，硬失败 6
- 已清除（相对早间 10 项）：qoder-citation-targets、qoder-citation-evidence-scope(136→0)、qoder-owner-inventory-coverage、qoder-critical-false-facts、（短暂出现的 relevance 已去掉错误注入）
- 仍硬失败（需真实 generate 才能清）：qoder-quality-artifacts（4 DEGRADED）、qoder-claim-citation-coverage(45.72%)、qoder-citation-presence(4)、qoder-citation-granularity、qoder-page-dumps(37)、qoder-prose-density(3)

## 逐项定性
1. quality-artifacts：生成缺陷（超时/断连→fallback DEGRADED），非误报；已加页级 transient 重试，需再跑真实 generate 验证
2. critical-false-facts：检查缺陷为主（Flask `<>` 路径被截断；空 api_surfaces 却用 validated_source 判全部 API 为假；model 大小写）；清单生成缺陷（Flask-RESTful 未写入 api_surfaces）。已修检查+扫描
3. citation-targets / evidence-scope：生成缺陷（`<cite>用户提供的…` 散文伪引用）。已加 sanitize；离线清洗后 targets/scope 过关
4. claim-citation-coverage / granularity / dumps / prose：生成质量缺陷，离线无法靠改阈值过关；需真实重生成+合同后处理加强
5. owner-inventory：生成缺陷（缺 UNIDENTIFIED_OWNER）。quality-report 现写入 warnings；离线补丁后过关
6. citation-presence：生成/清洗副作用；无正确证据时不强行注入错误 cite

## 第 2 项（超时/断连）
- changelog / core-services-index / error-handling-status-codes：180s 超时后直接 fallback
- audit-logging：Server disconnected → fallback
- 代码：`_compose_job_with_transient_retries` 对 timeout/disconnect 最多再试 2 次，用尽才 DEGRADED；不把中间失败标成通过

## 门禁
- ruff check / format --check：通过
- 相关 pytest（accept+self-checkout+preflight+morning）：65 passed
- 未调用真实 MiniMax；未打印密钥；未降阈值


## 2026-12-13 本地集成复验

- 以 PR #138 的 `61f8a2c` 为基点。扫描器和 V3 清单共用 Flask AST 路由解析，核对跨文件注册、多 URL、转换器、继承和重复路由。16 项新增扫描用例包含两项独立 CLI 进程复验。
- 证据回退复用脱敏快照，显式路径按仓库相对路径判定。服务清单先于质量报告生成，首次运行即可记录缺失归属。服务归属提示需要精确行引用。计数器按实际发出的请求计算，并发页及两层重试共享调用上限。
- 本仓 Qoder 于 2026-12-12 从 `69b3c89` 导出 40 个模块、176 张卡和 74 页长文。长文完成状态为 `completed`，卡片及模块文件缺失数均为零。通过 `scripts/verify_baseline_registry.py --update` 更新本仓两项登记。两份 ai-testing 指纹与历史登记相同。重新验证四项均为 PASS。
- `python -m pytest -o addopts= -q --tb=short tests` 在基线更新后通过 2655 项，跳过 1 项。补充截断定义回归和递增 composer 缓存版本后，摘要、质量、增量和缓存四个测试文件共 83 项通过。`ruff check .`、`ruff format --check .`、`mypy repo_wiki --ignore-missing-imports` 通过。裸 mypy 在本机缺少可选 xxhash、sentence_transformers 模块。
- 扩展 `npm test`、TypeScript 类型检查及 282 项相关 Python 测试通过。G11 仍需真实 READY 发布。第 9 项 `agent_loop` 按范围标为 N/A。
- MiniMax-M2.7 的匹配适配器预检返回 HTTP 401 / `LLM_AUTH_INVALID`。线上 MiniMax 样例复验和产品发布仍待执行。

### Flask 注册范围

隔离检出复现了 `index` 将跨文件 Resource 的注册位置覆盖为 0–10 的问题。修复后，`test_morning_acceptance_regressions_20261213.py` 的路由样例中，GET、POST、PUT 均指向 `src/routes/user.py` 第 6–8 行。`test_split_resource_citations_preserve_the_multiline_registration` 先失败后通过，相关 45 项测试通过。

### 本地真实模型与无证据正文

在隔离副本中使用 Ollama `qwen2.5:3b` 的兼容端点，对 PR 附带的两文件 Flask 路由样例限定生成前两页。`ollama-smoke` 的 probe 和 generate 均返回 0，实发两次请求，初始回退为零。strict 有 8 项 HARD 失败，发布退出 2。第二页没有 README 证据，模型却写出了不存在的 `app.py`。

在进入真实模型调度和缓存命中之前对空绑定作降级，正文保留低置信标志和“待确认”。`ollama-checked` 复验时，项目概述命中原始真实缓存，另一页标记为 fallback，新增请求 0，LLM 成功率 0.5。复验保持 NOT_READY，验证及发布分别退出 1 和 2。引用、预检、熔断、profile、质量及 CLI 共 135 项回归通过。原云端样例和 MiniMax 专项仍需独立验收。


## 2026-12-13 source 标记回归

在隔离的本仓 Ollama 诊断运行中，候选尚未完成时缓存了 32 页，其中 2 页的段末 `<!-- source:S<n> -->` 标记仍作为注释留在正文，未转换为近邻引用或来源片段。候选 manifest 尚未落盘，因此该运行只作为缺陷发现证据，不作为验收通过证据。

回归用例先于实现运行，2 项新测试均按预期失败，分别复现段末标记未转换和未知内联来源未被拒绝。修复后，提示词要求来源标记跟在论点末尾，解析器把段末标记转换为相邻路径与行号引用并展开绑定源码。独立标记行也会保留紧邻论点的引用，重复标记保留每处引用但只展开一次源码片段。未知来源会被拒绝，围栏代码与行内代码中的字面示例保持原样。composer cache 版本从 3 提升到 5，使旧输出不会被当作新格式结果复用。

验证结果：`tests/test_llm_page_composer.py`、`tests/test_page_composer_cache.py`、增量/重试缓存、引用粒度与发布门禁共 199 项通过；修改文件的 Ruff、格式和 mypy 复验记录于本次提交。MiniMax 第三轮生成、基于当前修复提交的完整真实生成验收、人工复核和 READY 发布仍待完成。


## 2026-12-13 MiniMax credential and protocol diagnosis

The ignored project `.env` configures `provider=openai`, an Anthropic-compatible MiniMax base path, and an API key environment reference. It does not define `REPO_WIKI_PILOT_KEY`. I loaded its existing credential only into one-shot child processes and redacted the value before displaying probe output. With `provider=minimax` and MiniMax M2.7, preflight returned HTTP 401 / `LLM_AUTH_INVALID` on the official OpenAI-compatible and Anthropic-compatible paths for both `api.minimaxi.com` and `api.minimax.io`. No generation was started after those failures and `.env` was not modified.

The Anthropic-compatible probe had a diagnostic defect: `_auth_hint` described the selected `/anthropic` route as an OpenAI-compatible endpoint. A mocked 401 regression test failed before the fix. The hint now reports the actual Anthropic-compatible path and tells the operator to check key activity, host, region, and protocol without exposing the key. The focused preflight auth tests pass 3 cases. After the hint and source-marker/cache changes, the full Python suite passed 2662 tests with 1 skipped.

The MiniMax third generation remains blocked by the credential rejection. The OpenAI and Anthropic protocol tests establish that changing only the adapter/base URL did not make the available credential acceptable.


## 2026-12-13 local full-repository real-model diagnostic

A clean isolated repository checkout at `ed17b34a25d388aeb3da8950fd9f55ab7079a1fa` generated the full 77-page `ollama-dogfood` candidate with the local Ollama `qwen2.5:3b` model. The provider was OpenAI-compatible at the local Ollama endpoint. Generation succeeded in 3930.14 seconds with 77 cache misses and no fallback substitution. The run manifest reported `readiness_state=READY`, `git_fresh=true`, and `target_dirty=false`. Strict verification still failed, so this run state did not become a stable READY release.

Strict verification returned 10 HARD failures and 21 passes. The failure codes and measurements were:

- `QODER_PAGE_QUALITY_STATE_DEGRADED` — three pages were DEGRADED.
- `QODER_UNRESOLVED_FACT_CONFLICT` — 14 source-document conflicts remained unresolved.
- `QODER_CITATION_FACT_COVERAGE_LOW` — 0 of 1376 factual claims had qualifying citations.
- `QODER_CITATION_MISSING` — `数据迁移策略.md` and `数据库架构.md` had no citations.
- `QODER_CITATION_GRANULARITY_LOW` — line-anchor coverage was 79.22% and section-source coverage was 32.28%, below 90%.
- `QODER_FILE_REF_BROKEN` — four internal file links were broken in the developer-guide pages.
- `QODER_API_MERMAID_MISSING` — three core API pages had no Mermaid diagram.
- `QODER_API_AGGREGATION_LOW` — zero of five API pages met aggregation requirements.
- `QODER_PAGE_DUMP` — 28 pages were classified as dumps.
- `QODER_PROSE_TOO_LOW` — 22 pages were below the prose-density threshold.

The Qoder comparison returned `NOT_READY`. Publish exited 2 with `RELEASE_HALLUCINATION_RISK_HIGH`. The generation used the pre-fix commit `ed17b34`, so it does not validate the later composer source-marker or preflight-hint changes. Before the standalone marker follow-up, the full Python suite passed 2662 tests with one skipped. The final result after that follow-up is recorded below.

The retained run manifest SHA-256 is `593650ab6716f3d79c8c683877ff0ecc57f554de9840319b74435a60a747e635`. The strict report SHA-256 is `6c865c5f4cfb82577f32f49ffa0eeb98053ad180f7f73f7dde6bd4af258d91ea`, and the Qoder comparison JSON SHA-256 is `a5133067ce4ead567fcd2da723209f7b40960d36c38b86b91739273f4cc795e4`. The source artifacts remain under the isolated acceptance directory while it exists.


## 2026-12-14 source-marker association follow-up

The first implementation review found a mismatch in the prompt contract. The prompt asked the model to put each source marker on a separate line, while strict claim coverage only associates citations on the claim line or the immediately following line. The resolver placed the standalone citation after the inserted source excerpt, and discarded repeated standalone markers after the first excerpt.

Two regression tests reproduced the prompt mismatch and the citation association defect. The prompt now asks for the marker at the end of the supported paragraph. The resolver places standalone citations immediately after the claim and retains every repeated citation while inserting the source excerpt once. The cache format version is now 5 so prior output is not reused.

The new regression tests and focused composer, cache, and preflight tests pass. The full Python suite after this follow-up passed 2664 tests with one skipped in 201.00 seconds. Ruff check, Ruff format check, path-specific mypy, and `git diff --check` also passed.

## 2026-12-14 主线合并与候选复核

PR #138 合并为 `0b36b99`，PR #140 合并为 `7f533ba`。PR #140 的 14 项检查和合并后 5 个工作流通过。`trellis/acceptance-20261214` 从该主线继续修复证据、来源、链接和缓存。`ce43428` 和 `f23f437` 为本轮实现，`8896197` 让打包回归直接使用 TOML 解析器读取 `pyproject.toml`。

在隔离检出中运行 `uv sync --frozen --extra dev --offline --python 3.13`，使用该检出自己的 editable 安装。`python -m pytest -q -o addopts= -rs --tb=short` 为 2687 passed、1 skipped、576 条 pathspec 弃用警告，用时 206.99 秒。跳过项缺少 `.apm/Memory/Memory_Root.md`。Ruff 检查和格式、mypy 的 134 个生产文件、扩展 npm test 与 TypeScript noEmit、四份基线校验和 `git diff --check` 均通过。

本仓模块图前八个模块链接均可解析，两文件 Flask 样例的库存含 3 个接口，冷启动模型调用 1 次，回放 0 次。两次均有 1 页缺证据回退。同一云端 Flask 样例的 MiniMax 复测仍缺输入，执行项 9 保持开放。原 PRD 范围第 9 项 `agent-loop-handbook` 不适用。完整候选、修复后抽样及发布拒绝见[验收报告](../../../docs/eval/2026-12-14-local-acceptance.md)。
