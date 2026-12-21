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

## Optional switches

Every skip goes through `helpers/skips.py`: a named decorator such as
`requires_sql_integration`, or `skips.unless(condition, skips.REASON)`, decided
before the test body runs. Each reason starts with "Requires", names the
variable or capability and says how to enable it. `skips.skip_now` is only for
the few runtime reasons the helper lists (Access DAO or ODBC busy, the admin
share, a stale native build). `architecture/test_skip_rules.py` rejects any
other skip and any `expectedFailure`. A setup failure (Access could not create
a database, an opted-in SQL run that is misconfigured) fails; it never skips.

Group the skips of a verbose run by reason (`--names` lists the tests too):

```powershell
.\venv\Scripts\python.exe -B -m unittest discover -s tests -t . -v *> <scratch>\suite.log
.\venv\Scripts\python.exe -B tools\summarize_skips.py <scratch>\suite.log
```

The switches below are off by default. None of them is needed for a normal
run, and none may point a test at a real database, real settings or a shared
SQL Server.

| Switch | Runs | Safety | Command |
| --- | --- | --- | --- |
| `OSTV_SLOW_TESTS=1` | The six full-size 20,000-segment scenarios (`FullSizeSeededSegmentCapTests`), about 20 s each. | Generated data only. | `$env:OSTV_SLOW_TESTS="1"; .\venv\Scripts\python.exe -B -m unittest tests.application.services.test_ai_takeoff_proposal_service.FullSizeSeededSegmentCapTests` |
| `OSTV_SQL_INTEGRATION=1` with `OSTV_SQL_DESTRUCTIVE_TESTS=1`, `OSTV_SQL_TEST_SERVER`, `OSTV_SQL_TEST_SERVER_MARKER`, `OSTV_SQL_TEST_AUTH` (`windows` or `sql`; `sql` also needs `OSTV_SQL_TEST_USER` and `OSTV_SQL_TEST_CREDENTIAL_TARGET`) | The live SQL tests: collaboration, two sessions, bid lock enforcement, overlay placement collaboration and the development environment checks. | Localhost only (`tcp:localhost` or `127.0.0.1`, optional port); the server must carry the marker. Each test creates its own database named `OSTV_IT_<time>_<pid>_<random>` with a per-run database marker, never touches another database, and drops it on exit or setup failure; the drop is verified by a query. Once opted in, a missing or invalid variable fails instead of skipping. | `.\venv\Scripts\python.exe -B -m unittest discover -s tests/integration/sql -t .` |
| `OSTV_SQL_CLIENT_INTEGRATION=1` with `OSTV_SQL_DESTRUCTIVE_TESTS=1` and `.secrets/sql-development.json` | The client development environment tests. | Same disposable-database rules; a missing secrets file fails once opted in. | `.\venv\Scripts\python.exe -B -m unittest tests.integration.sql.test_client_development_acceptance` |
| `OSTV_SQL_LIFECYCLE_TESTS=1` with `OSTV_SQL_DESTRUCTIVE_TESTS=1` and `OSTV_SQL_DISPOSABLE_MACHINE=1` | The whole-instance install and removal lifecycle. | Disposable Windows machine only, elevated shell; it changes the SQL Server instance. | `.\venv\Scripts\python.exe -B -m unittest tests.integration.sql.test_development_lifecycle_acceptance` |
| `QT_QPA_PLATFORM=windows` | The native OpenGL renderer, native window style and native cursor tests (about 30 s). | Opens real windows and moves the mouse; leave the desktop alone while it runs. The cursor test can fail when the desktop is in use. | `$env:QT_QPA_PLATFORM="windows"; .\venv\Scripts\python.exe -B -m unittest tests.integration.native.test_renderer_section_cuts tests.integration.native.test_renderer_tower_crane tests.presentation.utils.test_windows tests.integration.cursor.test_dialog_cursor_ownership tests.integration.cursor.test_hotlink_lifecycle` |
| `OSTV_REFERENCE_MDB` | The real-schema checks on a reference OST database. | Name a copy, never a database in use; the tests copy it again to a temp folder before reading or writing. | `$env:OSTV_REFERENCE_MDB="<copy>.mdb"; .\venv\Scripts\python.exe -B -m unittest tests.integration.mdb.test_schema_acceptance` |
| `OSTV_S100_PDF`, `OSTV_S100_SCALE`, `OSTV_S100_PAGE`, `OSTV_S100_SEEDS`, `OSTV_S100_HAND_SF`, `OSTV_S100_LEAK_SEED` | The licensed S-100 sheet checks (synthetic counterparts always run). | Read-only; the PDF stays outside the repository. | `.\venv\Scripts\python.exe -B -m unittest tests.integration.ai_takeoff.test_m2_2_dashed_outline` |
| `OSTV_S101_PDF`, `OSTV_S101_SCALE`, `OSTV_S101_PAGE`, `OSTV_S101_SEED`, `OSTV_S101_HAND_SF` | The licensed S101 golden check (the S101-like synthetic sheet always runs). | Read-only; the PDF stays outside the repository. | `.\venv\Scripts\python.exe -B -m unittest tests.integration.ai_takeoff.test_m2_s101_golden` |
| `OSTV_PRESENTATION_CORPUS_DIR` (or `tests/presentation_corpus`) | Basic integrity of a local corpus (a generated corpus always runs). | Read-only. | `.\venv\Scripts\python.exe -B -m unittest tests.integration.corpus.test_file_integrity` |

POSIX file modes with a root account (the Linux SQL admin tooling) have no
Windows equivalent; their faked twins in `sql_server/python/ostv_sql_admin`
always run. Machine capabilities (the Access driver, Node.js, ruff, PowerShell,
Windows, WiX Toolset 6 with its UI extension and Python's `msilib` for the
package build test, the tower crane source models) are detected, not switched.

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
