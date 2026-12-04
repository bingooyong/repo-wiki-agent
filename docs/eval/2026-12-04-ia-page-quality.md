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
- 本次两个 mock 候选的 IA 路径、相对文件链接和占位符检查均为 PASS。strict 综合结果均为 FAIL，包含引用、页面质量及正文密度问题。真实 LLM 两仓本轮生成、真实候选的 300 行中位数、人工抽查及 READY 发布验收仍待执行。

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
