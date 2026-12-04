# IDE 发布与浏览宿主测试记录（2026-12-04）

这份记录摘自 `ec8f5be` 的独立分支。当前集成提交 `fac4a6a` 记录了 Cursor 开发宿主加载扩展并触发侧栏、预览、引用和知识卡命令。独立分支的宿主测试使用临时用户目录与 READY 发布夹具，进一步等待编辑器状态变化并校验结果。

| 宿主 | `ec8f5be` 记录的结果 | 退出码 |
| --- | --- | --- |
| Cursor 3.32.25（API 1.147.0） | 长文和知识卡预览均打开，源码编辑器选中 `sample.py` 第 2–3 行 | 0 |
| Visual Studio Code 1.148.0 | 同一组预览与源码选区断言通过 | 0 |

两宿主的 Markdown 渲染器还断言预览 HTML 包含 `sample.py#L2` 的链接，并对不存在的 `missing.py` 显示「引用失效」。断言实现见 `git show ec8f5be:extensions/repo-wiki-browser/test/cursorHost.js`。

独立分支在 VS Code 实际侧栏留下了五种状态及主按钮的截图，依次为未生成、已生成未验证、已验证未发布、发布非 READY、READY 导航为空。

![VS Code 五种发布状态及主按钮](research/release-states-vscode.png)

上述结果归属于 `ec8f5be` 的宿主夹具。本仓 G11 的运行结果见 R3 卷宗，`release-publish` 退出 2，稳定发布目录缺少 READY manifest。
