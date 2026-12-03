# 增量与缓存设计

失效链使用 git diff、模块依赖、证据绑定和页面父子关系计算页面依赖指纹。缓存位于运行目录 `.runtime/composer_cache.sqlite3`，知识卡记录使用相同 SQLite 表但独立的 `knowledge/` page id。人工区块由成对 marker 定位并在写入时恢复。
