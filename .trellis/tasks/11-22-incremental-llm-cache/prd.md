# 页面级增量更新与 LLM 缓存降本

## Goal

变更只重建受影响页面，未变化页面零 LLM 调用，人工编辑不被覆盖。

## Requirements

- git diff -> 变更文件 -> module/evidence/page index -> 受影响页面和聚合页，只重建受影响页面，manifest 记录增量范围。
- 支持 `<!-- repo-wiki:manual:start -->` / `<!-- repo-wiki:manual:end -->`，重生成保留区域，marker 不配对时 verifier 失败。
- LLM 缓存 key 包含 prompt、evidence、model、provider、temperature、max_tokens、composer version，命中不计 LLM 调用。
- 知识卡参与相同失效与缓存机制。
- `cost-estimate` 和 `improve-status` 展示增量前后调用量与估算成本。

## Out of Scope

不引入外部缓存服务，沿用本地 SQLite/diskcache。

## Acceptance Criteria

- 单模块变更只重建受影响页面和聚合页，其他页面哈希不变。
- 相同输入二次运行 LLM 调用数为 0 并输出命中统计。
- 人工编辑区重生成后不变，marker 不配对时验证失败。
- 输出增量范围和成本对比报告。
