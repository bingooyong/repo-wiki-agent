# 增量缓存验收记录

执行日期：2026-12-04。

## 隔离重放

`pytest -o addopts='' --basetemp /tmp/repo-agent-cache-acceptance-pytest -q tests/test_incremental_llm_update.py tests/test_knowledge_cards.py tests/test_eval_manifest.py tests/test_cli_qoder_like.py tests/test_qoder_like_verifier.py tests/test_release_publish_quality_gates.py`

结果：132 passed。`test_module_commit_invalidates_its_aggregate_and_preserves_other_page` 使用临时 Git 仓库与测试 fake-real provider：首跑 3 页；未变更第二次为 0 页 LLM 调用；改动 `src/orders/service.py` 后仅 `all` 与 `orders` 两页重生成，`billing` 保持原哈希；人工区块保留，额外 end marker 被 strict verifier 拒绝。知识卡缓存测试确认未变更卡命中、已变更卡失效，且该路径明确为零 LLM 调用。

## 成本报告

来自同一隔离测试的 `run-3/reports/incremental-update.json`：完整重建 3 页、估算 `$0.003000`；单模块变更后重建 2 页、估算 `$0.000848`；1 页缓存命中。未变更 `run-2`：3 页缓存命中、0 页调用、增量估算 `$0.000000`。

上述 token/价格与 provider 用量均来自测试 fake-real provider 的**模拟用量**，仅证明计数、缓存和成本计算链路，不代表真实 API 账单。
