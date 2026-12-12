# Test layout

How the tests are organized and how to find the tests for a source file.

Primary tests mirror `ost_visualizer/`: for example,
`presentation/handlers/condition_action_handler.py` maps to
`tests/presentation/handlers/test_condition_action_handler.py`.
The same rule applies to repository tools and `sql_server/python/ostv_sql_admin`.
Classes within larger primary modules group tests by the production method;
same-file fixture bases contain shared setup, not duplicate tests.

Run discovery with the repository as the top-level directory:

```powershell
.\venv\Scripts\python.exe -m unittest discover -s tests -t . -v
.\venv\Scripts\python.exe -m unittest discover -s tests/presentation -t . -v
.\venv\Scripts\python.exe -m unittest tests.presentation.handlers.test_condition_action_handler
```

Which tests to run and when (focused and affected tests after a change, the
full suite only when a commit, release or full verification is ordered) is set
out under "Test runs and checks" in `AGENTS.md`.

`-t .` is important: it keeps `tests.tools` and `tests.sql_server` distinct
from the repository's production `tools` and `sql_server` namespaces and gives fixtures one canonical import identity.

## Broader subjects

`integration/` retains workflows whose assertions cross real component
boundaries: persistence/reconstruction, MDB/SQL parity, history, multiple Qt
surfaces, native rendering, and import/export roundtrips. A Qt widget test is
not automatically an integration test; tests focused on one widget or mixin
stay with that source module. `architecture/` contains source/build contract
checks. `helpers/sql/test_*.py` tests the safety contracts of the SQL test
harness itself. `helpers/sql/strict_sql_fakes.py` is the strict pyodbc/T-SQL
stand-in for the SQL infrastructure tests (marker/parameter counts, the
2100-parameter limit, closed cursors, session `SET NOCOUNT` rowcounts, result
sets and the busy connection, autocommit-only DDL, transaction-owned
application locks, snapshot isolation rules and the canonical v1 catalog);
prefer it, or `strict_manager`/`strict_cursor` around an existing canned fake,
over a permissive per-test cursor. Its contract is pinned in
`tests/infrastructure/sql/test_connection_manager.py`. It is a model, not SQL
Server: it proves protocol rules, never T-SQL correctness. Opt-in extras:
`model_result_counts` (a batch that leaves `SET NOCOUNT` OFF fronts its rows
with count-only result sets) and `helpers/sql/sqlite_lock_validation.py`, which
runs the SQL the SQL writer really sent (lock validation and operation prepare)
on sqlite against described lock/session/version rows with an injected server
clock; sqlite is not T-SQL, so those tests prove predicate logic only.

Fixtures live beside the contract they implement. Shared workspace and SQL
fixtures remain in `helpers/`; rendering, permissions, window lifetime, and
dialog fixtures have narrower subsystem owners. Prefer importing a fixture
directly instead of importing another test class. Some established test-class
factories remain available to preserve existing workflow behavior.

## Coverage map

`tools/inventory_test_layout.py` inventories production classes, methods,
private helpers, explicit failure/lifecycle paths, primary-test locations, and
test imports/calls. The map is generated on demand and is not committed;
write it to any path, for example:

```powershell
.\venv\Scripts\python.exe tools/inventory_test_layout.py --output $env:TEMP\layout_inventory.json --prefix no_such_test
```

By default the map is static analysis only. The tool also reads an optional
`tests/execution_inventory.json`, a snapshot of Python function calls recorded
during a full-suite run that records the test count and outcome (its calls are
used only when `successful` is true). That snapshot
was never committed and nothing in the repository generates it, so supply your
own recording if you want observed calls in the map. Discovery/import-time
execution is excluded from such a snapshot, and child processes and native Qt
worker threads are not comprehensively observed. Neither file is
statement or branch coverage: an import does not prove execution, and a call
does not prove every branch. Class declarations naturally have no matching
function-call entry. A snapshot describes its recorded run, not future edits.

Entries without primary tests distinguish interface/data contracts, constants,
thin delegation, integration/neighbor references, observed indirect calls, and
reviewed operational entry points. Every production source has its proposed
primary path and symbol inventory even when there is no isolated test. The
remaining direct-coverage exceptions are intentional, not empty test shells:

- Main-window Hotlink and icon-provider adapters delegate to separately tested
  behavior without their own stateful test subject.
- The test-inventory tools (`check_test_migration.py`, `inventory_test_layout.py`,
  `inventory_test_quality.py`) are developer reporting tools without primary tests.
- The architecture checker is run directly in full and changed-only modes.
- Cover Sheet profiling is an environment-dependent manual timing harness.

The file-association CLI has dedicated argument/default-path and failure tests
with the registrar replaced at its boundary; no registry changes are made.

Per-source reasons and the complete list of modules without primary tests live
in `source_to_tests` in the generated map. An integration reference is not a
claim of complete coverage. Unobserved methods remain visible for future
targeted work.
New direct unit coverage belongs at the listed primary path; cross-system
coverage belongs in the appropriate integration category.

Architecture tests enforce mirrored primary paths, importable discovery, and
the absence of legacy flat-test imports. The migration inventory checker
(`tools/check_test_migration.py --baseline <ref>`) can compare original method/assertion counts with a chosen Git baseline; additions
are reported separately and never substitute for removed assertions.
