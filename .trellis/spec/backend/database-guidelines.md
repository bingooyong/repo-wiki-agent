# SQLite storage

`SQLiteStateStore` in `repo_wiki/indexer/state_store.py` owns indexed files, chunks, symbols and FTS state. `SQLiteRuntimeStore` in `repo_wiki/orchestration/runtime_store.py` owns operational records such as page invalidations and verification runs. Both configure WAL, foreign keys and a row factory when opening a database.

## Queries and updates

Bind values using SQLite parameters. The single-value parameter is a one-element tuple, as in `SQLiteStateStore.list_chunk_ids_for_file`.

```python
rows = self.conn.execute(
    "SELECT chunk_id FROM chunks WHERE file_path=? ORDER BY chunk_id", (file_path,)
).fetchall()
```

Group related changes with `with self.conn:`. For example, `delete_file` removes the indexed file, its chunks, hashes and symbols, then rebuilds FTS. For replayable writes, follow the unique-key upsert used in `upsert_file_hash`.

## Existing databases

Each store applies numbered migrations in order and tracks applied versions in its migration table. Add a new version to the owning store when changing persisted schema. Test opening both a new temporary database and one created by the preceding version. Keep index fixtures in the test's temporary directory so repeated test runs cannot modify a developer's local index.
