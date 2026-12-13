# Implement checklist

1. [x] 写失败测试：minimax 仅密钥时默认 MiniMax-M3 + minimaxi base_url + timeout/max_tokens
2. [x] 写失败测试：composer 对 MiniMax-M3 请求 max_tokens ≥ 16384
3. [x] 写失败测试：module doc_path 与 modules 文件名一致（src/config → config.py.md 风格）
4. [x] 写失败测试：flask-restful add_resource 扫到 GET/POST/PUT 路径
5. [x] 写失败测试：decision.sh 无 bc 拒绝 0.84（可 PATH 去 bc 或直接断言 python 比较路径）
6. [x] 写失败测试：egg-info 被 gitignore；自仓库 adapter 不覆盖已有 AGENTS.md
7. [x] 实现上述最小改动
8. [x] 全量 pytest
9. [ ] Flask 样例 live 重跑（控 token）+ verify
10. [x] 提交、推送；开 PR（可选）；写 check 证据

11. [x] 修复段末 `<!-- source:S<n> -->` 标记未被展开的问题，并按 composer 版本隔离旧输出缓存。
12. [x] 让 MiniMax 401 诊断按 OpenAI-compatible 与 Anthropic-compatible 路径输出准确提示。
