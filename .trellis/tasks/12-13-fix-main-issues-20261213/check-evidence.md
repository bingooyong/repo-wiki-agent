# Check evidence (2026-12-13, PR #138 accept round)

## Offline
- ruff check .: All checks passed
- ruff format --check .: 302 files already formatted
- Full pytest: 2584 passed, 9 skipped, 0 failed (Asia/Taipei 2026-12-13)
- Morning / item-8 / preflight probe regressions: green
- Probe budget contract: non-reasoning (MiniMax-M2.7) max_tokens == 8 fixed; MiniMax-M3 >= 256
- Preflight for api.minimaxi.com/v1 uses /chat/completions (not chatcompletion_v2)
- Protected dirs not modified this round: repo-wiki-agent, repo-wiki-agentloop, repo-wiki-trellis, repo-wiki-go94, repo-wiki-main-20261213

## Item 8 (cross-checkout)
- Protection is target-based via find_tool_checkout_root (not tool_source_root monkeypatch)
- Unit tests no longer monkeypatch tool_source_root
- Strict repro (fixed package from SRC, target=selfcopy): BEFORE/AFTER init|index|generate tracked porcelain empty → CROSS_OK
- CLI-like cwd=selfcopy with python -P + PYTHONPATH=SRC: CLI_CROSS_OK
- Note: without -P, cwd shadows install and loads target's package; fix still required for editable install from another checkout

## Live MiniMax (APP_LLM_MINIMAX_API_KEY only; key not logged; len=125)
- holdout5-flask-api copy at /workspace/repo-wiki-pr138-accept-20261213-run/flask
- preflight status=OK http_status=200 effective_provider=minimax
- compose: pages=84 llm_calls=81 fallback_pages=4 provider_disabled_after_failures=false
- Item 1 (empty body): content pages have real LLM prose (e.g. 项目概述 len=11180, API参考 len=18763); readiness_state=READY; llm_success_ratio=0.9524
- Item 2 (timeout→template): 3 page timeouts (core-services-index, changelog, error-handling-status-codes) + 1 disconnect → 4 fallback pages (still template fallback on those)
- Item 7 verify: grade=WARN status exit_code=0; hard_gate_failures=0; soft_gate_failures=1 (overview-prose-quality CONTENT_LIST_ONLY list_ratio=0.75>0.7); acceptance_blocked=false
- No 429 / 401 / 2056 during this live run

## Item 9
- Did not merge agent-loop-handbook
