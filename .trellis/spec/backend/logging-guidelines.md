# Logging and diagnostics

The CLI's human-readable messages use Rich through `repo_wiki/core/logging.py`. The shared console renders `info`, `warn` and `error` with the corresponding severity label. `task_progress` constructs a transient spinner for interactive operations.

```python
from repo_wiki.core.logging import info
```

For examples of progress reporting around generation, see `repo_wiki/orchestration/service.py`. For machine-consumed diagnostics, follow `config_command` in `repo_wiki/cli.py` and `repo_wiki/llm/diagnostics.py`. Return structured fields and a reason code. The `config --ci` consumer expects parseable JSON, including on configuration failures.

Log identifying information such as the page ID or run ID and the outcome. Provider diagnostics report whether credentials are configured. Omit key values, authorization headers and raw environment dumps. See `repo_wiki/core/security.py` for existing sensitive-content handling and `docs/operations/secret-sentinel-regression.md` for the corresponding check.
