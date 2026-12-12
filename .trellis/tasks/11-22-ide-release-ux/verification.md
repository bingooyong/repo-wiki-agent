# IDE 发布与浏览验收（2026-12-04）

扩展基于 `39da1d8`。VS Code 与 Cursor 的 Extension Development Host 均在临时用户目录、扩展目录和夹具仓库中运行。以下 READY 浏览测试使用已发布目录结构的夹具。本仓候选的实际发布结果见最后一节。

## 五种侧栏状态

在 VS Code 1.148.0 的空工作区中逐步写入下表文件。每步刷新 Repo Wiki，读取真实 webview 的标题、下一步命令与主按钮，并截取该步侧栏。截图从左至右对应表中顺序。

| 操作 | 侧栏显示 | 主按钮 |
| --- | --- | --- |
| 打开空工作区 | 尚未生成 Wiki | 更新 Wiki |
| 写入 `runs/demo/manifest.json` | 已生成但尚未验证 | 验证 |
| 写入该 run 的 `reports/strict-verify-output.json`，grade 为 PASS | 已验证但尚未发布 READY | 发布 READY |
| 写入稳定目录的 manifest，release_status 为 NOT_READY | 发布目录存在但不是 READY | 验证 |
| 将上述 manifest 改为 READY 并设置空 navigation_tree | READY 导航为空或页面不可读 | 更新 Wiki |

![VS Code 五种发布状态及主按钮](research/release-states-vscode.png)

生成按钮显示并执行 `repoWikiBrowser.generateCommand`，默认值为 `uv run repo-wiki generate --profile qoder-like`。验证按钮执行 `repo-wiki verify --profile qoder-like --ci --output .repo-agent-eval`。发布按钮执行 `repo-wiki release-publish --output .repo-agent-eval`。侧栏行为测试另覆盖 strict 验证失败时的门禁代码，以及 READY manifest 被移除后旧页面请求的处理。

## READY 浏览与引用

| 宿主 | 观察结果 | 退出码 |
| --- | --- | --- |
| Cursor 3.32.25（API 1.147.0） | 侧栏激活，长文预览打开，编辑器选中 sample.py 第 2–3 行，知识卡选择后打开预览 | 0 |
| Visual Studio Code 1.148.0 | 同一夹具与断言通过 | 0 |

两个宿主都通过内置 Markdown 渲染器确认预览 HTML 包含指向 `sample.py#L2` 的链接，并对不存在的 `missing.py` 显示「引用失效」。Node 侧栏测试检查发布端页面登记信息、引用覆盖率、生成模式、时间、模型与元数据缺省时的「未知」。

从仓库根执行以下命令可复测。宿主示例使用 macOS 的 Cursor，替换 `editor` 为对应产品的可执行文件即可测试 VS Code。

```bash
npm --prefix extensions/repo-wiki-browser test
extensions/repo-wiki-browser/node_modules/.bin/tsc --noEmit -p extensions/repo-wiki-browser
python -m pytest -ra tests/test_extension_repo_wiki_browser_g006.py \
  tests/test_extension_repo_wiki_browser_packaging.py \
  tests/test_source_of_truth_contract.py tests/test_viewer_extension_nav_parity.py

fixture=$(mktemp -d /tmp/repo-wiki-XXXXXX)
mkdir -p "$fixture/workspace"
printf isolated > "$fixture/workspace/.repo-wiki-host-fixture"
extension="$PWD/extensions/repo-wiki-browser"
editor=/Applications/Cursor.app/Contents/MacOS/Cursor
"$editor" --disable-extensions --disable-workspace-trust --skip-welcome --skip-release-notes \
  --user-data-dir="$fixture/profile" --extensions-dir="$fixture/extensions" \
  --extensionDevelopmentPath="$extension" --extensionTestsPath="$extension/test/cursorHost.js" \
  "$fixture/workspace"
cat "$fixture/workspace/host-result.txt"
```

TypeScript 类型检查、扩展编译与 Node 行为测试通过。四个 pytest 文件合计 29 项通过，包括 VSIX 打包。

## 本仓发布链路（G11 待验收）

在 `39da1d8` 的干净临时 clone 上调用 Python CLI，运行使用的环境没有配置 LLM Key。

| 命令 | 退出码 | 实际结果 |
| --- | --- | --- |
| `repo-wiki generate --profile qoder-like --output .repo-agent-eval --run-id ide-self-check` | 0 | 生成候选。manifest 为 NOT_READY，原因是 MOCK_LLM_RUN、FALLBACK_ONLY_RUN |
| `repo-wiki verify --profile qoder-like --ci --output .repo-agent-eval` | 1 | strict 报告为 FAIL |
| `repo-wiki release-publish --output .repo-agent-eval` | 2 | publisher 拒绝 NOT_READY 候选，未生成稳定 manifest |

本次 strict 报告的硬门禁代码为 `QODER_MANIFEST_PATH_INVALID`、`QODER_PAGE_QUALITY_STATE_MISSING`、`QODER_UNRESOLVED_FACT_CONFLICT`、`QODER_REQUIRED_INVENTORY_MISSING`、`QODER_CITATION_INVALID`、`QODER_CITATION_FACT_COVERAGE_LOW` 和 `QODER_CITATION_RELEVANCE_MISMATCH`。此次运行未出现历史代码 `QODER_META_ROOT_MISSING`。关闭 G11 仍需在集成版本上取得通过门禁的本仓候选，实际发布并检查稳定 manifest 的 READY 状态。
