# Check evidence (2026-12-13, PR #138 accept round 2 — offline item2/item7)

## Offline对照（run-1797148738596，qoder-like --ci）
- 修复前：grade FAIL，硬失败 10
- 修复后（代码+离线修复清单/清洗引用/owner warnings）：grade FAIL，硬失败 6
- 已清除（相对早间 10 项）：qoder-citation-targets、qoder-citation-evidence-scope(136→0)、qoder-owner-inventory-coverage、qoder-critical-false-facts、（短暂出现的 relevance 已去掉错误注入）
- 仍硬失败（需真实 generate 才能清）：qoder-quality-artifacts（4 DEGRADED）、qoder-claim-citation-coverage(45.72%)、qoder-citation-presence(4)、qoder-citation-granularity、qoder-page-dumps(37)、qoder-prose-density(3)

## 逐项定性
1. quality-artifacts：生成缺陷（超时/断连→fallback DEGRADED），非误报；已加页级 transient 重试，需再跑真实 generate 验证
2. critical-false-facts：检查缺陷为主（Flask `<>` 路径被截断；空 api_surfaces 却用 validated_source 判全部 API 为假；model 大小写）；清单生成缺陷（Flask-RESTful 未写入 api_surfaces）。已修检查+扫描
3. citation-targets / evidence-scope：生成缺陷（`<cite>用户提供的…` 散文伪引用）。已加 sanitize；离线清洗后 targets/scope 过关
4. claim-citation-coverage / granularity / dumps / prose：生成质量缺陷，离线无法靠改阈值过关；需真实重生成+合同后处理加强
5. owner-inventory：生成缺陷（缺 UNIDENTIFIED_OWNER）。quality-report 现写入 warnings；离线补丁后过关
6. citation-presence：生成/清洗副作用；无正确证据时不强行注入错误 cite

## 第 2 项（超时/断连）
- changelog / core-services-index / error-handling-status-codes：180s 超时后直接 fallback
- audit-logging：Server disconnected → fallback
- 代码：`_compose_job_with_transient_retries` 对 timeout/disconnect 最多再试 2 次，用尽才 DEGRADED；不把中间失败标成通过

## 门禁
- ruff check / format --check：通过
- 相关 pytest（accept+self-checkout+preflight+morning）：65 passed
- 未调用真实 MiniMax；未打印密钥；未降阈值
