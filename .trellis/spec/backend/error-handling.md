# Error handling

Configuration and bootstrap errors use `RepoWikiError` and `ErrorCategory` in `repo_wiki/core/errors.py`. This exception carries a human-readable message, a category and a details dictionary. `to_dict()` emits the category's string value for CLI consumers.

```python
return {
    "message": self.message,
    "category": self.category.value,
    "details": self.details,
}
```

See `repo_wiki/core/config.py` for errors raised while loading configuration and `repo_wiki/core/runtime.py` for bootstrap checks. Command adapters translate a failure to the command's documented exit status.

A failed quality check carries a reason code, gate type and details in `repo_wiki/verifier/qoder_strict_verifier.py`. Publishing has a separate exception, `ReleasePublishError`, in `repo_wiki/orchestration/release_publisher.py`. Preserve its reason code when reporting a rejected candidate. Exercise these paths with a negative fixture and assert both the code and the outcome visible through the public entry point.
