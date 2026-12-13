# Check evidence (2026-12-13)

## Offline
- Morning regression tests: 9 passed
- Full pytest: see pytest-final.log (no FAILED)
- Flask sample endpoints: 3 (GET/POST/PUT add_resource)
- Module doc_path mismatches: 0
- decision.sh without bc rejects score 0.84
- Self-repo adapter skips AGENTS.md; egg-info gitignored
- Protected dirs porcelain hashes unchanged

## Live MiniMax
- Defaults resolve to MiniMax-M3 + https://api.minimaxi.com/v1 + timeout 180 + max_tokens 16384
- Native path bug fixed: OpenAI-compatible base_url now posts /chat/completions (unit-tested)
- Live probe: first call via old native path returned empty; OpenAI-compatible probe got HTTP 429
- Per standing rule, stopped further MiniMax calls after 429
- Full generate/verify on Flask sample NOT re-run live (rate limit)

## Item 9
- repo_wiki.agent_loop still absent on main; did not merge agent-loop-handbook
