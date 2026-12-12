# Quality checks

Run tests with the project's Python environment. Pytest, Ruff and mypy entry points are defined in `Makefile`. Ruff's line length and rule selection are in `pyproject.toml`.

```sh
python -m pytest tests/test_rule_first_planner.py
ruff check .
mypy repo_wiki
python -m pytest tests
```

Use a temporary repository for generated fixtures. `tests/test_rule_first_planner.py` checks stable planner outputs. `tests/test_qoder_like_profile.py` exercises the isolated run layout and its page registry. `tests/test_local_agent_contracts.py` distinguishes release discovery, freshness and malformed metadata through the consumer's interface.

Keep candidate generation, strict verification and publication observable independently. A test using a mock LLM demonstrates behavior under that fixture. For a real-provider acceptance claim record the run, provider outcome, strict report and publish result. When verifying a regression in a gate, include the failing input and assert its reason code. Published navigation and files must resolve inside the stable release.
