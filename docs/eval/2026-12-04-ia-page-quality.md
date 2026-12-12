# Qoder 长文 IA 与页面合同复测

2026-12-04 在 `39da1d8` 的 IA 工作树运行生成器，扫描本机的 repo-agent 和 ai-testing。两个目标仓库均使用 `force_mock_llm=True`，候选输出写入临时目录的 `.repo-agent-eval/runs/`。历史样本只读。两份新候选均为 `NOT_READY`。

| 样本 | 页数 | 顶层项 | 页面行数 min / median / max | 围栏外正文占比 median | IA 路径问题 | 坏相对链接 |
| --- | ---: | ---: | --- | ---: | ---: | ---: |
| repo-agent Qoder 快照 | 71 | 18 | 399 / 615 / 1068 | 14.68% | 0 | 0 |
| ai-testing Qoder | 70 | 13 | 334 / 502.5 / 1030 | 13.23% | 0 | 0 |
| repo-agent 历史真实 LLM | 80 | 15 | 44 / 70 / 124 | 61.59% | 5 | 0 |
| repo-agent 历史 fallback | 80 | 15 | 78 / 82 / 131 | 66.55% | 5 | 12 |
| repo-agent 本次 mock | 82 | 12 | 17 / 17 / 65 | 30.75% | 0 | 0 |
| ai-testing 本次 mock | 77 | 11 | 17 / 17 / 50 | 30.51% | 0 | 0 |

## 口径与证据

- 页面行数统计 `content/**/*.md` 的完整物理行数，包含图与代码。strict 输出的 `page_volume` 独立报告样本数、最小值、中位数和最大值。
- 正文占比逐页计算，分母为围栏外字符数，分子为剔除标题、列表、引用标记和表格等行后的正文字符数。代码与 Mermaid 围栏均从分子和分母排除。strict 保持逐页 30% 阈值。2026-11-23 报告使用行数代理，不能与本表的字符比直接相减。
- 链接列检查渲染后的 Markdown 相对文件目标，可携带 URL 查询参数或片段。外部 URL、页内标题锚点和源码行范围不计入该列。历史 fallback 检出 12 个失效引用，两个旧 repo-agent 长文树都检出同名目录与文件或编号消歧路径。六个样本中，检查器均未发现正文残留模板变量。
- repo-agent Qoder 样本取自主检出的 `.repo-agent-eval/baselines/repo-agent-qoder-zh/content`。历史 LLM 与 fallback 分别取自该检出的 `.repo-agent-eval/self-real2-20261123/repowiki/zh/content` 和 `.repo-agent-eval/self-compare-20261123/repowiki/zh/content`。ai-testing 来自该仓库的 `.qoder/repowiki/zh/content`。
- 五个阅读入口位于 `项目概述/项目概述.md` 和 `meta/navigation.json`。快速开始归入项目概述。前端类别沿用已有的产品模块检测，ai-testing 此次扫描未生成前端入口。
- 本次两个 mock 候选的 IA 路径、相对文件链接和占位符检查均为 PASS。strict 综合结果均为 FAIL，包含引用、页面质量及正文密度问题。真实 LLM 的生成、人工抽查及 READY 发布验收不由本节替代。

## R2 真实 ComposerCache 的离线后处理重放

2026-12-04 对两个隔离 R2 候选的原始 ComposerCache 执行了无需凭据的逐页重放。重放只读取
`runs/.runtime/composer_cache.sqlite3` 的原始 LLM Markdown，按 manifest `page_id` 对齐，调用当前
页面合同后处理和 layout writer；没有构造 provider、调用网络、生成新页面或执行发布。缓存中不存在
原始 Markdown 的 fallback 页直接保留候选正文；当前 planner 不再包含的污染页也按原 page ID 保留，
不将其计为当前实现新生成的页面。

| 样本 | 原候选页数 → 重放页数 | 目录碰撞 | 坏相对链接 | 行数 min / median / max | 章节来源（已来源 / 应来源） | 已覆盖页数 |
| --- | ---: | ---: | ---: | --- | --- | ---: |
| repo-agent R2 | 83 → 83 | 5 → 0 | 7 → 24 | 78 / 226 / 371 → 79 / 213 / 353 | 520 / 665（78.20%）→ 527 / 666（79.13%） | 81 → 78 |
| ai-testing R2 | 77 → 77 | 5 → 0 | 5 → 16 | 50 / 236 / 338 → 44 / 236 / 350 | 413 / 605（68.26%）→ 530 / 606（87.46%） | 71 → 75 |

- repo-agent 的 77 个当前计划页中有 76 个从原始缓存重放；`python-services-index` 为 fallback 原样保留，另有 `.trellis`、`tests-data-models`、`core-service-apis`、`python-service-apis`、`repo-wiki-api-reference`、`troubleshooting-maintenance-overview` 六个已不在当前计划中的旧页原样保留。
- ai-testing 的 75 个当前计划页中有 74 个从原始缓存重放；`deployment-issues` 为 fallback 原样保留，`test-os-data-models` 与 `troubleshooting-maintenance-overview` 两个旧页原样保留。
- 两仓的来源目标异常未改善：repo-agent 缺失目标维持 1、越界 0；ai-testing 缺失 4、越界 1。目录碰撞虽被当前 layout 消除，但链接回归使坏相对链接增加；该重放不能作为 R2 修复、严格验证通过或 READY 发布的证据。

重放脚本及输出均在隔离目录，不在候选 run、`.qoder` 基线或工作树产物目录写入：

```sh
python /tmp/repowiki-matrix.En8OoE/r2-acceptance/scripts/replay_current_postprocess.py \
  --matrix-root /tmp/repowiki-matrix.En8OoE \
  --output /tmp/repowiki-matrix.En8OoE/r2-acceptance/current-postprocess-replay-20261204
```

结果位于 `.../current-postprocess-replay-20261204/summary.json`；脚本 SHA-256 为
`1fa0ee9a59e1a2949eb51ea098e9156e6e0c64d60774a50de7c22ebc9ba9bb3f`，汇总 SHA-256 为
`d6b764515c419cc2f9be42fe07820a408b4a6748f81c775085d198e64b9ab433`。

随后定位到第一版重放的新增坏链：layout 只知道 Wiki 页面映射，会把已存在的目标仓源码链接当作
内容树相对链接；此外 `/tmp` 到 macOS 解析后的 `/private/tmp` 会导致首次测量把有效 Wiki 链接误报。
writer 现接收可选的 `source_root`（常规 service 已在 qoder-like writer 初始化处传入 `self.root`）：
已规划 Wiki 目标仍重定位为相对页链接；只有验证为 `source_root` 内真实文件的目标转为 `file://`；不存在、
越界、fenced code 或手工区内的链接保持原样，继续由 verifier 可见。

同一缓存的第二次隔离重放将 repo-agent 坏相对链接降为 6（原候选 7），ai-testing 降为 0（原候选
5）；目录碰撞继续为 0。repo-agent 保留的 6 项是原始 Markdown 中指向不存在的
`../configuration.md` / `../getting-started.md`，没有被静默删除。该对照输出位于
`/tmp/repowiki-matrix.En8OoE/r2-acceptance/current-postprocess-replay-linkfix/summary.json`
（SHA-256：`d9ff7c60181319fd865f5cc6a18a4995de13d9e58d0ba31e5500b36fb39b4f29`）；更新后脚本
SHA-256：`8389dd8680534e45092cf06fa0dc87a6652fe2daa65d4b273a33199d18c60c94`。这仍是离线诊断，
不是新的生成、strict PASS 或 READY 发布。

## 复核

在 IA 工作树用已安装项目依赖的 Python 执行。下面的测试覆盖完整 strict 入口的负例、规划及双向链接落盘、代码围栏、旧计划读取和有证据的 API / 数据模型图。

```sh
python -m pytest -o addopts= -q tests/test_ia_page_quality.py tests/test_product_page_mermaid.py tests/test_qoder_page_contract_truthfulness.py
```

可用下面的只读命令对任一候选或冻结样本复测，参数为该样本的 `content` 目录。

```sh
python - /path/to/content <<'PY'
from pathlib import Path
from statistics import median
import sys
from repo_wiki.verifier.markdown_quality import page_volume, prose_counts
from repo_wiki.verifier.qoder_strict_verifier import QoderLikeVerifierService

root = Path(sys.argv[1])
counts = (prose_counts(p.read_text(encoding="utf-8")) for p in root.rglob("*.md"))
print(page_volume(root), median(n / max(d, 1) for n, d in counts))
report = QoderLikeVerifierService(root).verify(ci=True)
for check in report["checks"]:
    if check["name"] in {"qoder-ia-paths", "qoder-file-refs", "qoder-unresolved-placeholders"}:
        print(check["name"], check["status"], check["message"])
PY
```

定向测试 12/12 通过。全量 `python -m pytest -o addopts= -q tests` 得到 2423 通过、7 跳过、3 失败。单独检出 `39da1d8` 后复跑这三个用例，均复现相同失败：插件 doctor 配置、既有文档的 clone URL、四个外部快照登记项。修改范围通过 Ruff 与 `git diff --check`。
