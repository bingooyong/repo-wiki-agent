# Directory structure

The installed `repo-wiki` command enters through `repo_wiki/cli.py`. Commands obtain project configuration and call the appropriate service. `repo_wiki/orchestration/service.py` coordinates scanning, planning, generation and verification. Its artifacts cross package boundaries through the models in `repo_wiki/core/contracts.py` and `repo_wiki/planner/schema.py`.

Follow a page from input to disk using these entry points.

| Responsibility | Example |
| --- | --- |
| Identify modules and source files | `repo_wiki/scanner/repository_scanner.py` |
| Assign stable page identities, parents and evidence requirements | `repo_wiki/planner/rule_first.py` |
| Rank source spans and render references | `repo_wiki/evidence/ranking.py`, `repo_wiki/evidence/citation_renderer.py` |
| Compose a page and write its candidate output | `repo_wiki/generator/composer.py`, `repo_wiki/orchestration/content_layout_writer.py` |
| Validate and publish the stable release | `repo_wiki/verifier/qoder_strict_verifier.py`, `repo_wiki/orchestration/release_publisher.py` |

For a planner change, exercise the same entry point used by the service, e.g. `RuleFirstPlanner(identity, snapshot).generate()`. The resulting `WikiPlanManifest` owns the page list and navigation tree. Keep LLM calls in Python. The IDE consumer lives in `extensions/repo-wiki-browser/` and reads the published manifest.
