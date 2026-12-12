# 执行记录：knowledge-card-contract

## 实现

1. [x] 新增 `repo_wiki/knowledge_cards/` 导出器与 schema 校验器，复用扫描器的脱敏文件、产品源码过滤和源码事实门禁。
2. [x] 在 qoder-like isolated generation 后写入 `repowiki/knowledge/zh/`，并把清单路径、统计和校验结果写入 manifest。
3. [x] 为模块卡、仓库横切卡、条件卡跳过原因、确定性 UUID、模块关系 reason 与 `version_of` 变体关系增加回归覆盖。
4. [x] strict verifier 增加知识卡结构硬门禁，release publisher 随 READY 事务发布与回滚知识卡目录。
5. [x] 生成本仓与 ai-testing 的双基线比较报告，记录模块/卡片类型差距与关系 reason 抽样证据。

## 验证命令

```bash
.venv/bin/python -m pytest -o addopts='' -q tests/test_knowledge_cards.py tests/test_eval_manifest.py tests/test_qoder_like_profile.py tests/test_cli_qoder_like.py tests/test_qoder_like_verifier.py tests/test_release_publish_quality_gates.py tests/test_repository_scanner_streaming.py tests/test_llm_preflight_gate.py tests/test_eval_layout.py
ruff check repo_wiki/knowledge_cards repo_wiki/orchestration/service.py repo_wiki/orchestration/release_publisher.py repo_wiki/scanner/repository_scanner.py repo_wiki/verifier/qoder_strict_verifier.py tests/test_knowledge_cards.py tests/test_cli_qoder_like.py .trellis/tasks/11-22-knowledge-card-contract/check_exports.py
mypy repo_wiki/knowledge_cards repo_wiki/scanner/repository_scanner.py repo_wiki/orchestration/service.py repo_wiki/verifier/qoder_strict_verifier.py --ignore-missing-imports
PYTHONPATH=. .venv/bin/python .trellis/tasks/11-22-knowledge-card-contract/check_exports.py /path/to/repo-agent /path/to/ai-testing
```

针对性测试共 217 项通过。双基线报告已落盘至 `comparison.json`。两仓导出均通过 schema 校验，报告记录了本地扫描事实与基线模块差距。
