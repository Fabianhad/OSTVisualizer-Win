# AGENTS.md

Guidance for coding agents working in this repository.

Contents:

- [Project Snapshot](#project-snapshot)
- [Common Commands](#common-commands)
- [Architecture Guardrails](#architecture-guardrails)
  - [Threading and events](#threading-and-events)
  - [Persistence](#persistence)
  - [Database backends](#database-backends)
  - [State and identity](#state-and-identity)
  - [C++ extensions](#c-extensions)
- [MCP Guardrails](#mcp-guardrails)
- [AI Takeoff Bridge](#ai-takeoff-bridge)
- [Permission Model](#permission-model)
- [Documentation Maintenance](#documentation-maintenance)
- [Static Analysis Notes](#static-analysis-notes)
- [C++ Extension Destinations](#c-extension-destinations)
- [Text Annotation Lifecycle](#text-annotation-lifecycle)

## Project Snapshot

OST Visualizer is a Windows desktop app for reading On-Screen Takeoff `.mdb` files. The free edition is a read-only 2D viewer; licensed builds unlock 3D, editing, import, and export.

- Repository root is the desktop client root.
- App entry point: `Visualizer.py` -> `ost_visualizer/main.py`.
- MCP helper entry point: `McpServer.py` -> `ost_visualizer/mcp_server/main.py`.
- AI takeoff MCP entry point: `McpTakeoffServer.py` -> `ost_visualizer/mcp_takeoff/main.py`.
- App package: `ost_visualizer`.
- Server-side license code lives outside this client checkout.

## Common Commands

Run PowerShell scripts from the repository root.

```powershell
.\scripts\setup.ps1
.\scripts\setup-cpp.ps1
.\scripts\run.ps1
.\scripts\build.ps1
.\scripts\build-visualizer.ps1
.\scripts\build-mcp.ps1
.\scripts\build-takeoff-mcp.ps1
.\build-msi.ps1
```

Useful validation:

```powershell
.\venv\Scripts\python.exe -m unittest discover -s tests/mcp_server -t . -v
.\venv\Scripts\python.exe -m unittest discover -s tests -t . -v
python tools\check_architecture.py
python tools\check_architecture.py --changed-only
python tools\check_ui_texts.py
python tools\check_text_wording.py
python tools\check_dependencies.py
ruff check .
ruff format --check .
python -m unittest tests.presentation.components.plan_view.components.test_placement_mode
vulture ost_visualizer
```

Test runs and checks are on demand, except the cheap guards, which run after every change:

- After a change, run only the focused tests for the code touched and the affected suites. The affected tests of a changed production module are its primary test plus the modules listed under `import_reference_tests` and `integration_reference_tests` in `source_to_tests` of the coverage map (`python tools\inventory_test_layout.py --output <scratch>\layout.json --prefix no_such_test`), together with every test added or changed. When the affected tests cannot be determined confidently, say so and run the closest broader package (for example `.\venv\Scripts\python.exe -m unittest discover -s tests/presentation/dialogs -t .`), not the full suite. Never run the full suite after ordinary changes, fixes or features.
- Run the full suite only when the user explicitly orders a commit, a release or a full verification ("prepare the commit", "I want to commit", "run the full suite"). "I committed" or a request for a prompt runs no suite. The full run uses `QT_QPA_PLATFORM=offscreen`, `TEMP`/`TMP` in the session scratch folder and `.\venv\Scripts\python.exe -B -X faulthandler -m unittest discover -s tests -t .` with its output in a log file; the report lists the totals, skips (grouped with `python tools\summarize_skips.py <log>`) and duration.
- The cheap guards run after every change: `python tools\check_architecture.py`, `python tools\check_ui_texts.py` (which includes the error-dialog guard), `python tools\check_text_wording.py`, `python tools\check_dependencies.py`, `ruff check .` and `ruff format --check .` (when ruff is installed), `compileall` with `PYTHONPYCACHEPREFIX` in the scratch folder (never bytecode in the repository), `git diff --check` (`AGENTS.md` keeps CRLF blocks in the repository, so an edited CRLF line is reported as trailing whitespace; `git -c core.whitespace=cr-at-eol diff --check` checks it without that false finding) and the stray-folder check below, plus `.\venv\Scripts\python.exe -m unittest discover -s tests/architecture -t .` (about a minute; it pins the test layout and the source contracts). A new guard joins this list only if it takes under about a minute; slower checks stay out.
- Whenever tests are added, changed, renamed or removed, update `tests/quality_review.json` (the module notes, `changes_<date>`, `removed_tests`, `production_fixes` and a `latest_validation` round naming the suites that ran) and regenerate `tests/quality_inventory.json` with `python tools\inventory_test_quality.py --output <scratch>\inventory.json --discover`; both files keep CRLF. When the full suite did not run, the round records `"full_suite": "not run, by rule"` instead of totals. Update `AGENTS.md` and `CHANGELOG.md` as the documentation rules below require.
- Hash the real database files (`C:\OCS Documents\OST\*.mdb`) and the real settings (`%USERPROFILE%\.ost_visualizer\*.json` and `app.log`) before and after a run that includes the full suite or any test touching persistence, Access, SQL or settings, and report whether they changed; other runs may skip the hashes. Tests and scripts never open a real database or the real settings, whatever ran.
- A test that starts a child process passes `env=isolated_child_environment(self, ...)` from `tests/helpers/child_environment.py` to every `subprocess` call, directly or through a variable assigned from it in the same function; `os.system`, `os.popen`, `os.exec*`, `os.spawn*`, asyncio subprocesses and `QProcess` are not used in tests. The child gets its own temporary `USERPROFILE`, `HOME`, `APPDATA`, `LOCALAPPDATA`, `TEMP` and `TMP`, and every variable part that points into the real profile (found through Windows, not `USERPROFILE`) is dropped, except the repository, the Python installation and the temp folder. Drop a variable with `remove=`, set one with a keyword, give a home the test prepared with `profile=`, and pass the test class from `setUpClass` or a classmethod. Worker pools (`multiprocessing`, `ProcessPoolExecutor`) appear only in the files `WORKER_POOL_FILES` lists with the reason they cannot reach the profile. `tests/architecture/test_child_process_isolation.py` enforces this, also for aliases of these calls, `subprocess.getoutput`, `os.startfile` and `QtCore.QProcess`. A test that calls startup, config, license-cache or log code in its own process patches `Path.home` (or passes explicit paths) first.
- Reports name exactly which suites ran (focused, affected or full) and say "full suite not run, by rule" when it was skipped.
- Mutation checks stay in memory and are scoped to the changed code and its new tests; run them as "Mutation sweeps and probes" below describes.

Test gating and golden files: tests that need a live server, licensed files, a native desktop or minutes of runtime are skipped unless opted in. Every skip uses `tests/helpers/skips.py`: a named decorator (`requires_slow_tests`, `requires_sql_integration`, `requires_access`, `requires_native_windows_qt`, ...) or `skips.unless(condition, skips.REASON)`, decided before the test body runs; `skips.skip_now(REASON)` only for the runtime reasons in `RUNTIME_REASONS`. Every reason is a constant that starts with "Requires", names the variable or capability and says how to enable it, and `tests/architecture/test_skip_rules.py` rejects `unittest.skip*`, `skipTest`, `SkipTest`, `expectedFailure` and unknown reasons. A setup failure (Access could not create a database, a misconfigured opted-in SQL run) fails, never skips. The switches (`OSTV_SLOW_TESTS=1` for the full-size 20,000-segment scenarios, about 20 s each; `OSTV_SQL_INTEGRATION`, `OSTV_SQL_CLIENT_INTEGRATION` and `OSTV_SQL_LIFECYCLE_TESTS` with their `OSTV_SQL_*` variables for the live SQL Server tests, which create, drop and verify the removal of their own `OSTV_IT_*` database on localhost only; `QT_QPA_PLATFORM=windows`; `OSTV_REFERENCE_MDB`, a copy only; the licensed S-100/S101 sheets; the presentation corpus), their safety rules and commands are listed under "Optional switches" in `tests/README.md`; `python tools\summarize_skips.py <log>` groups the skips of a verbose run by reason. Golden files are change detectors generated from production, not independent specifications. `tests/mcp_server/server_surface_golden.json` and `tests/mcp_takeoff/tool_catalog_golden.json` are rewritten only with an explicit flag after the production change (`python -m tests.mcp_server.test_server --regenerate-surface-golden`, `python -m tests.mcp_takeoff.test_tool_catalog --regenerate-tool-catalog-golden`), reviewed together with the diff of the golden, and never regenerated just to make a failing run pass. `tests/infrastructure/mdb/access_reference_ddl_golden.json` and `tests/helpers/mdb/ost_attribute_order_golden.py` are edited by hand, deliberately, when the Access or OST format knowledge changes.

C++ extensions require Visual Studio 2022 or 2026 (CMake picks the newest installed), CMake, and the Qt SDK (MSVC 2022 64-bit) in exactly the PySide6 version pinned in `requirements.txt`, now Qt 6.10.2, at `C:\Qt\6.10.2\msvc2022_64` or where the `QT6_DIR` environment variable points. CMake, `setup-cpp.ps1` and the release builds stop with a message that names the folder, the version found and the version needed when the SDK is missing or different (`Assert-QtInstallation` in `scripts/native-dependency-install.psm1`); upgrade PySide6 and the SDK together. `.\scripts\setup-cpp.ps1` configures `cpp_extensions/build` and builds every native module; when calling CMake by hand in Windows PowerShell, quote a `-D` option whose value has a dot (`'-DCMAKE_POLICY_VERSION_MINIMUM=3.5'`), or PowerShell splits it at the dot. After a native source change, rebuild that module's target, or every target (the 14 modules the app imports, listed under C++ modules below): `cmake --build cpp_extensions/build --config Release --target ost_geometry ost_renderer ost_pdf ost_pdf_writer ost_earcut ost_dxf ost_image ost_cab ost_winevent ost_geom_utils ost_snap ost_coord_transform ost_linear_geom ost_dock`; the post-build step copies each `.pyd` to its destination. `.pyd` files are not tracked, so a source change without a rebuild, or a binary copied in from another build, leaves an old binary in place: `tests/architecture/test_native_binding_contract.py` compares every module with the names its nanobind source binds and fails naming the module, the missing members and the rebuild command (never make it skip), and `scripts/build.ps1` and `scripts/build-visualizer.ps1` call `Invoke-NativeModuleBuild` (`scripts/native-module-build.psm1`: an incremental build of every target, then that test) before Nuitka (the native PDF tests also fail, through `tests/helpers/native_build.py`, when a source of `ost_pdf` or `ost_pdf_writer` is newer than its binary, naming the source and the rebuild command).
PySide6 6.10.2 and the downloaded PDFium/QPDF archives are exact-version inputs;
the other Python requirements intentionally remain unpinned. Native archive URLs
and SHA-256 digests must be updated together from the authoritative upstream
release when intentionally upgrading a dependency. Native dependency extraction
uses a sibling staging directory and commits the final directory only after its
installed version validates; an existing directory must pass the same exact
version check before reuse.

Stray-folder check: take one snapshot as the very first step of a round, before any test run or mutation sweep (`python tools\check_stray_folders.py snapshot --state <file>`), and compare against that same baseline as the very last step, after every test run (focused, affected or full) and every mutation sweep of the round (`python tools\check_stray_folders.py compare --state <same file>`, same TEMP for both). `snapshot` refuses to overwrite an existing state file, so a later snapshot cannot silently shorten the window the compare covers; `--replace` starts a new baseline on purpose, and the report then says so. The state records when it was taken (`taken_at`), and `compare` names that time in its result line (`no stray folders since the snapshot taken at <time>`, or `<n> stray finding(s) since ...`); the report quotes that line. A state without `taken_at` still compares, with the plain result line. The state file must be outside the repository and outside every drive root (`--allow-repo` lifts only the repository rule; a state directly in a drive root is always refused). `compare` exits 1 and prints a finding for any new or changed top-level entry of the system drive (system-managed names such as `Windows`, `Users` and `$Recycle.Bin` are ignored, and `--ignore NAME` adds more but never hides a stray folder; `Config.Msi` is a known Windows Installer folder and is never a finding on Windows, new or changed, but a file of that name is), for the stray folders `T`, `outside` and `OSTVTemp` when they are new or changed (an old untouched one is not a finding), and for any increase of `ostv_osp_*` folders in the real temp folder. Exit 2 means the tool could not run (unreadable or invalid state, a state written by another tool version, a refused path). Symbolic links and directory junctions inside a stray folder are recorded as links, never followed. Past 20,000 entries inside a stray folder the fingerprint is truncated and `compare` prints one warning line to stderr (the exit code is unchanged). The tool only reads the drive root and the temp folder; its unit test uses sandbox folders only.

Packaging trim: the desktop build drops what the app never loads, listed once per script in `$DesktopTrimArgs` (`scripts/build.ps1`, `scripts/build-visualizer.ps1`): the Qt `tls` plugins (QtNetwork is used only for `QLocalServer`/`QLocalSocket`; license and update HTTPS goes through `urllib` and Python's `_ssl`), the `qdirect2d`, `qminimal` and `qoffscreen` platform plugins (the app runs on `windows`; nothing sets `QT_QPA_PLATFORM` or passes `-platform`, and every shortcut and file association starts `Visualizer.exe "%1"`), and `pywin`/`win32ui` with `mfc140u.dll` (reached only through pywin32's type-library browser tools; `win32com.client.Dispatch("DAO.DBEngine.120")` and `win32com.shell` do not import them). Keep `qwindows`, `qmodernwindowsstyle` (the Windows 11 style), `qsvgicon`, every `imageformats` plugin (the Cover Sheet's "All Files" choice reads the size of any raster file, and `qpdf` reads a PDF with another extension), `qt6pdf.dll`, `pdfium.dll`, `qpdf30.dll`, the C++ extensions, the MCP helpers and `unicodedata`, `_bz2` and `_lzma` (`shiboken6` imports `zipfile` at startup). `python tools\check_dependencies.py` (pinned by `tests/tools/test_check_dependencies.py`) fails when production code imports a package that `requirements.txt` does not declare, when a requirement is never imported and has no `BUILD_ONLY_REQUIREMENTS` reason, when the PySide6 modules imported differ from `QT_MODULES`, when the desktop build's `--nofollow-import-to` arguments exclude a module production imports, or when production code uses a Qt TLS class or selects a Qt platform while `$DesktopTrimArgs` drops those plugins.

Adding a dependency: add it to `requirements.txt` (pin only exact-version inputs, see above), map each import name to it in `IMPORT_DISTRIBUTIONS` in `tools/check_dependencies.py`, add a new PySide6 module to `QT_MODULES` and check that `$DesktopTrimArgs` keeps the Qt plugins it needs, give a build-only tool a reason in `BUILD_ONLY_REQUIREMENTS`, then run the check. Size comparison: build once before the change and copy `dist_visualizer\Visualizer.dist` to a folder outside the repository, build again after it, and run `python tools\compare_dist.py <copy> dist_visualizer\Visualizer.dist` (removed, added and resized files, totals and the biggest 30 files). Nuitka keeps its cache in `%LOCALAPPDATA%\Nuitka` unless `NUITKA_CACHE_DIR` points elsewhere, and a warm cache shortens the build, so compare build times with the same cache state. Smoke-test a built `Visualizer.exe` only with `USERPROFILE`, `APPDATA`, `LOCALAPPDATA` and `TEMP` in a scratch folder and with `HTTPS_PROXY`/`HTTP_PROXY` pointing at a local stub; the app adds every `*.mdb` in `C:\OCS Documents\OST` to its file list as checked and loads it, so the scratch `file_state.json` must list each of those files unchecked before the first start, and no Visualizer may be running (a second instance hands its arguments to the first).

Installer: `build-msi.ps1` runs `tools\build_msi.py`, which generates the WiX 6 source from `installer\ostvisualizer.json` and `installer\License.rtf` and builds the MSI as `<ProductName>-v<Version>-windows-<Architecture>.msi` (`package_name`: `product_name` from the JSON without spaces and other characters unfit for a file name, the version of the build, and `TARGET_ARCHITECTURE`, which WiX gets too; `build-msi.ps1` takes the name from the generator's last output line; `name_base` names only the `.wxs`, `.wxl` and the cabinet) (the external msicreator is no longer used; `installscope` and `parts` are gone from the JSON). The package has one feature (`Complete`, AllowAbsent and AllowAdvertise off, hidden; no feature tree, no `CustomizeDlg`) and the dialog flow Welcome, License, Installation Scope (`OstvInstallScopeDlg`, a copy of the stock `InstallScopeDlg` without its `Privileged` conditions, which hide the all-users choice from standard users; its choices and descriptions are worded in the JSON `texts` through the generated `.wxl`), Destination Folder, Ready; an install found in either scope skips the scope and folder pages and keeps its scope and folder. `Scope="perMachine"` keeps all users as the silent default (`ALLUSERS=1`); the scope page sets `ALLUSERS=1` or clears it (which also hides the UAC shield), and `OstvInstallOnlyForMe` and `OstvInstallPerUser` turn a cleared `ALLUSERS` into `MSIINSTALLPERUSER=1` and `ALLUSERS=2` after the last page, right before `ExecuteAction`. Only that pair installs per user without a UAC prompt: a cleared `ALLUSERS` alone still asks, because the package's Word Count bit 3 (no elevation needed) is off. Keep that bit off: with it on, Windows Installer ignores `MSIINSTALLPERUSER` and never elevates for all users. A silent per-user install passes the same pair, and `OstvPerUser` (`NOT ALLUSERS OR (ALLUSERS = 2 AND MSIINSTALLPERUSER = 1)`, set right after AppSearch) is the one per-user test every condition uses. Everything the package writes follows the scope: registry values use `HKMU` (the generator refuses another root in the JSON), shortcuts go to `ProgramMenuFolder`/`DesktopFolder`, the PATH entry is system-wide only for all users, the per-user default folder is `[LocalAppDataFolder]Programs\OST Visualizer\`, and `HKMU\Software\OST Visualizer\InstallDir` records the folder for upgrades. A new install beside an install in the other scope (a pre-scope-choice install is found by its HKLM classes) is refused by the type-19 actions after AppSearch in the execute sequence, never by a launch condition (launch conditions also run before the UI adopts the existing scope); both scopes found is refused in the UI sequence too. `FindRelatedProducts` is suppressed in the UI sequence, because it skips products of the other scope and runs only once, so before the scope is known it would miss a per-user install and leave its entry behind; a downgrade is therefore refused after the Install button. The all-users folder of the scope page uses `[%ProgramW6432]`, because Windows Installer points `ProgramFiles64Folder` at the user's folder in a per-user session; repair and uninstall are never refused. Never run the installer, `msiexec` or the built package on a development machine: verify with `python tools\build_msi.py --staging <dist> --output-dir <scratch> [--source-only]`, read the built tables read-only (`tests/helpers/msi_authoring.py`) and run `wix msi validate`, which reports ICE57 for the two shortcut components (HKMU key path, by design) and ICE61 (`AllowSameVersionUpgrades`). `tests/tools/test_build_msi.py` walks the dialogs and the execute-sequence actions through each scope, upgrade and silent case; `tests/integration/build/test_msi_package.py` builds a small package with WiX into a temp folder and reads it (skipped without WiX 6 and `msilib`).

Version information: `APPLICATION_VERSION` in `ost_visualizer/application/dtos/application_info.py` is the one version source. `build-msi.ps1` reads it for the MSI, and every Nuitka build script (`build.ps1`, `build-visualizer.ps1`, `build-mcp.ps1`, `build-takeoff-mcp.ps1`) gets its exe's Windows version information from `Get-NuitkaVersionInfoArguments` in `scripts/nuitka-version-info.psm1`, which runs `tools/nuitka_version_info.py --target visualizer|mcp|takeoff-mcp`. The scripts call it before the native module build and append the result to that build's Nuitka arguments, leaving every other option as it was. The options are `--company-name` and `--product-name` (the installer JSON's `manufacturer` and `product_name`), `--file-version` and `--product-version` (the version padded to four numbers: 1.4 is 1.4.0.0), `--copyright` (`(C) <build year> <company> - Elastic License 2.0`, the license name from `ABOUT_DIALOG_LABEL_ELASTIC_LICENSE`) and `--file-description` (the user-facing name of that exe; no `--trademarks`). A version that is not 2 to 4 numbers from 0 to 65535 fails the build: never strip a suffix or truncate. Change the version only in `application_info.py` and keep the installer JSON's fallback `version` equal to it; `tests/tools/test_nuitka_version_info.py` fails when the exe, the MSI and the JSON diverge. A new Nuitka build script takes its version information the same way.

Agents at work (standing rule of the owner, 2026-12-29): exactly 12 active agents, every day, until the owner changes the number; it replaces the earlier limit of 16. One agent for each test file and one for each production file at a time; a builder and a checker never work on the same file together; one agent writes the ledgers. Before an agent starts, check that its files are free; if they are not, it takes the next free item. When an agent finishes, start the next free item at once, so the number stays full and is never exceeded, also after a usage pause or a restart. Running agents are not stopped to reach the number.

Mutation sweeps and probes: never run them with the repository as working folder or with the real TEMP. A path mutant then writes into the repository or under `C:\` (the stray folders found under `C:\` came from in-memory mutants of `osp_importer` exercised with the real cwd/TEMP and literal `C:\` fixtures, which is why an earlier version of this rule kept sweeps on another drive; an empty `state.json` in the repository root came from a mutant of the stray tool's own repository refusal). Run them inside the one working folder of the review, `OSTV-quality-review` in the session's scratch folder, used by its real path: create no drive mapping (`subst`, `net use`, a mounted image) and no other folder outside the repository. It is on `C:` because `E:` shows disk errors. Each run gets its own sandbox in that folder as working folder and as `TEMP`/`TMP`, with `SystemDrive` pointing to a folder inside the sandbox, `PYTHONDONTWRITEBYTECODE=1` (`python -B`, children too) and `QT_QPA_PLATFORM=offscreen`, and is deleted when the run ends. The runner must refuse every write outside the sandbox (an audit hook): the block is what protects `C:\`, because `osp_importer` takes the drive of an absolute temp path and uses `SystemDrive` only when that path has no drive. Limit: the hook sees Python code only; native code and child programs are not covered. Test fakes of the CAB extractor (`tests/helpers/import_workflow.FakeOspCab`) raise `AssertionError` instead of writing any destination outside their output folder; tests derive hostile member names from their own temp folder with `hostile_cab_member_names(outside_dir, extract_root)` and never use literal `C:\` names.

## Architecture Guardrails

The app follows a clean/hexagonal shape:

```text
presentation -> application -> domain
                         ^
infrastructure ----------|
```

- `domain/` is pure business logic. It must not import application, infrastructure, or presentation.
- `application/` orchestrates use cases, DTOs, services, events, and interfaces. It must not import infrastructure or presentation.
- `infrastructure/` implements ports and may import approved application interfaces/DTOs/events. It must not import presentation except for architecture-checker exceptions in factory/extension integration files.
- `presentation/` is PySide6 UI. Prefer application DTOs for new data flowing to UI.
- `shared/` holds plain constants every layer may import (`shared/texts.py` for user-facing text raised below presentation). It imports no project code (`tools/check_architecture.py` "Shared module", pinned by `tests/architecture/test_shared_texts_rules.py`); domain may import it and still cannot import application, infrastructure or presentation.
- `config/di_config.py` is the composition root and may wire all layers.
- `presentation/main_window.py` is the presentation composition root. Other presentation files should receive dependencies by constructor injection.
- `ServiceContainer.get_by_interface()` is expected only for runtime discovery such as `IShutdownAware`.
- Packages under `ost_visualizer/` are namespace packages: never add an
  `__init__.py` there (`tools/check_architecture.py` "Package layout"). The
  Nuitka builds follow imports from the entry scripts and compile namespace
  packages, including `ost_visualizer.mcp_takeoff`.
- Declaration-only `Protocol` and `@abstractmethod` methods use `...`. Production
  exception and marker classes use a concise, meaningful docstring as their sole
  body. Intentional concrete no-op hooks use `pass`; an explicit `return None`
  is reserved for contracts where absence is the result. Test doubles follow the
  same no-op-versus-absence distinction, while empty test shell classes use
  `pass`.

### Threading and events

- UI work must stay on the main Qt thread.
- Dialog window-button helpers use an existing `QWindow` handle for native style
  updates and Qt window hints before show. Never force `QWidget.winId()` on a
  parented dialog: it promotes unrelated parent/sibling widgets to native windows
  and can strand their platform cursor on a hovered text editor's I-beam. Before
  show the helpers set `CustomizeWindowHint`, title, system-menu and close hints
  plus explicit min/max values, because Qt's default dialog style keeps the native
  minimize/maximize boxes even when `windowFlags()` reports them off; a show-time
  event filter clears the Win32 style bits for resizable dialogs. Verify with
  `GetWindowLongW` on the Windows platform, not `windowFlags()`.
- A mouse release can be lost: a modal dialog, a popup or another window that
  appears during a drag takes it. A widget that sets a drag cursor on press
  must end the drag and put back its mode cursor on focus out and on hide, not
  only on release (`OpenGLViewer.focusOutEvent` and `hideEvent`, Plan View
  `focusOutEvent`, the Pan sidebar on hide and on a move without buttons);
  focus out must not arm the 3D view's context-menu suppression, because the
  lost release never opens the menu it would swallow. The application pushes
  no override cursor; one added later is restored in `try`/`finally`.
- Native cursor tests read `GetCursor()`, the cursor of this thread. A new GUI
  thread starts with the wait cursor, and Windows changes it only while a
  window of this process is under the mouse, so a covered test window reads
  as a stuck wait cursor. Use `NativeCursor` in
  `tests/integration/cursor/cursor_trace_support.py` (bounded wait for a
  stable expected cursor, a separate check that no other process's window is
  under the mouse) and keep the test window on top
  (`WindowStaysOnTopHint` under the `windows` platform).
- Startup replaces the Windows platform's light-only Vista widget style with
  Fusion before creating any windows; keep the Windows 11 default style intact.
  Qt owns system theme detection, palettes, runtime palette propagation, and
  native DWM frame opt-in. Do not freeze a custom application palette or add a
  second per-window dark-frame controller; the only application palette is the
  one a named palette theme sets through `presentation/utils/theme.py` (see
  Theme below), and System, Dark and Light reset it to Qt's own. Native file
  dialogs remain OS-owned.
  Layers visibility checkboxes stabilize only Fusion's inactive indicator Base
  brush from the current active brush in their paint options. Preserve disabled
  palettes and interaction state; do not modify global checkbox palettes or
  cache colors across theme changes.
- Qt messages reach the `ost_visualizer.qt` logger through
  `presentation/utils/qt_log_handler.py` (installed by
  `main._install_runtime_logging`): warnings log at WARNING, critical at ERROR,
  fatal at CRITICAL, and debug/info are dropped. The only exception is the
  `qt.qpa.screen` WARNING `"Unable to open monitor interface to <display>:"
  "Unknown error 0xe0000225."` (SetupAPI "no such device instance": Qt could
  not read that monitor's EDID, typically for a virtual, disconnected or docked
  display or an RDP session). It is dropped and logged once per display name at
  DEBUG, which `app.log` shows only when its INFO level is lowered. Qt then keeps
  its non-EDID screen values; geometry, available geometry, logical DPI and
  device pixel ratio do not come from the EDID, and the app reads no physical
  size, physical DPI, model or manufacturer. Other `qt.qpa.screen` warnings,
  other error codes, other categories and higher levels still log unchanged.
  Revisit the filter before any code reads `QScreen.physicalSize()` or
  `physicalDotsPerInch()`.
  The second exception is a paint on an empty image: Qt logs `QPainter::begin:
  Paint device returned engine == 0` and then `Painter not active` lines for
  every call of that paint, once per repaint. The handler logs the failed begin
  once per minute (`QT_LOG_HANDLER_LOG_QT_COULD_NOT_PAINT_ON_AN_EMPTY_IMAGE`,
  with the innermost `ost_visualizer` frame on the stack, or a note that the
  paint came from Qt code, and the number held back since the last report) and
  drops the `Painter not active` lines that follow it; those lines on their own
  still log. On 2026-12-02 the source could not be reproduced with generated
  data (offscreen and the Windows platform, default, Windows 11 and Vista
  styles, 125 and 150 % scaling, native renderer on); the pattern matches Qt
  drawing a selected item's icon whose pixmap is empty.
- Icon bindings retain the source SVG and either current-palette or explicit tool
  color policy. A later assignment replaces the previous binding for that target
  and tree column. Keep targets weakly owned, refresh existing tree icons without
  emitting edit signals, and preserve annotation tool colors during palette changes.
- Worker threads must marshal back through existing Qt bridges before UI updates or EventBus publication.
- Do not publish EventBus events from worker threads.
- Subscribe in constructors/init paths and unsubscribe in `cleanup()`.
- SQL session teardown rejects every queued edit and releases its draft even
  if one completion cannot be dispatched. Report dispatch failure after draining
  the batch; a failed UI notification must not retain other edits' ownership.
  Queued mutation cancellation likewise attempts every completion before
  reporting dispatch failure. Retain undelivered operations' recovery metadata;
  resolving their durable outcome must never blindly replay the write.
- Tentative application shutdown pauses shutdown-owned startup/UI continuations
  and prepares deferred persistence without destroying it. An aborted close
  resumes persistence and replays each valid continuation once in causal order;
  only terminal close discards callbacks and releases persistence dependencies.
  Cleanup owners retain failed EventBus unsubscriptions so a later cleanup can
  retry them instead of reporting a stale subscription as released. AppController
  retains failed event bindings after releasing its application graph; retrying
  those bindings does not repeat orchestrator or cleanup-hook teardown. An
  in-flight EventBus publication skips subscriptions removed before their turn,
  including remove-and-readd cycles. Modal cleanup must tolerate Qt destroying
  a child with its closing parent before the nested event loop returns. Dialog-
  owned asynchronous completions and unparented `QTimer.singleShot` callbacks
  must validate the underlying Qt owner before touching widgets or projecting
  returned state.
- Native file dialogs run nested event loops. Capture the complete database/bid/
  page target before opening them, then reject the continuation if that context
  changed, the authoritative hierarchy entity was replaced even with the same
  UID, or the owning window was cleaned up or destroyed while the dialog was
  open.
- Adjust Images and Set Scale advance their captured exact Page reference after
  their own successful MDB save reloads the authoritative Page, provided the selected
  context and edit access still match. Unrelated replacements remain invalid; never resolve by UID
  afresh on submission to bypass the dialog's ownership check.
- Context menus and internal Qt drags also run nested event loops. Bind delayed
  actions to the exact model or surface revision, selection, and authoritative
  object identities; cancel active tree drags and inline editors before deleting
  their items during a model reset. Menus opened by an embedded native render
  surface use its real top-level widget as their transient owner; a child
  `QWidgetWindow` is not a valid top-level owner. Clipboard payloads remain
  detached data, and database ownership comparisons use canonical path
  normalization: Access paths in events, local-write `database_id` values and
  Plan surface contexts (SQL descriptor ids published by the collaboration
  coordinator are opaque and compare exactly). Delayed insert, paste,
  geometry/property-save, and delete
  selection belongs to the originating Plan surface's selection revision.
  Result-owned annotation tool reactivation validates both selection and the
  Plan-local tool revision. Cursor mode, annotation type, and placement Condition
  changes advance tool ownership independently of selection. New selection
  intent, another insertion/paste, or navigation
  supersedes it; same-page projection preserves it without coupling selection to
  rendering generations. Persisted results and undo history still complete.
  PDF text context-menu Copy captures the Page owner and exact text selection;
  replacement, clearing, or reselection invalidates the captured command.
  Project Tree multi-selection does not replace the active bid:
  toolbar and shortcut duplication target that one active bid, while context-menu
  duplication captures and revalidates the exact right-clicked bid. Other
  Project Tree context mutations likewise retain their captured database and
  resource identities; active-bid-only exports and condition renumbering are not
  offered for a different right-clicked bid. Selection-wide project commands
  carry the owning database alongside project UIDs.
  Plan scene clearing invalidates every scene-owned graphics-item reference and
  completes its internal empty-state transition before emitting selection,
  cursor, or Page-clear signals. `QGraphicsScene.clear()` destroys the C++
  graphics items synchronously, so signal-driven toolbar projection must never
  observe the prior Python wrappers during that teardown.
  Inline text edits release item/document ownership before named-view persistence
  callbacks can rebuild the scene, and scene/item replacement clears rejected or
  reentrant edits before removal. Native item/document destruction also releases
  edit ownership. A destroyed signal source is dropped without disconnecting it:
  Qt owns that disconnection, and `isValid()` may still be true during delivery.
- Progress-worker exceptions carry `None` plus the explicit exception object;
  they must not substitute a Boolean for a task's structured result. Duplicate
  Bid uses `WriteReloadResult` from service through presentation completion, so
  write failure, refresh failure, and success remain distinct and only the
  presentation owner emits the user-visible error. Access Bid paste and Access
  OST/OSP import decide their outcome from that worker result only: a dialog
  rejected after the result arrived cannot turn a committed paste or import into
  a failure or skip the cut commit or the import refresh.
- Interrupt policy for `LifecycleOrchestrator`, `LicenseOrchestrator` and `LicenseThreadManager`: on KeyboardInterrupt or SystemExit every remaining cleanup stage still runs (each guarded), every owner reference or in-flight flag is released or reset, a secondary error (ordinary or a later interrupt) is logged naming the original interrupt type, and the ORIGINAL interrupt is re-raised, never swallowed, converted or replaced. `_shutdown_performed` / `_closed` stay True after an interrupt (the work ran), so a retry is a no-op. Known windows: an interrupt landing in a non-blocking call outside the guarded ones (`is_alive`, a logger call) can still abort the remaining stages. `ProgressDialog.cleanup()` tolerates a destroyed dialog: both signal disconnects ignore only `(TypeError, RuntimeError, SystemError)`; other errors and interrupts propagate.
- Plan Undo/Redo entries use database/Bid/Page-scoped Takeoff identity and typed
  annotation identity; a raw UID or scene key is never durable history identity.
  Mixed geometry and property replay is one application mutation on both MDB and
  SQL, and mixed deletion removes explicitly selected annotations before Takeoff
  companion cascades. An accepted asynchronous forward mutation blocks older
  Undo/Redo until its terminal result, while completed entries are ordered by
  submission rather than callback delivery. Failed or rejected persistence adds
  no history, and a still-current optimistic preview is restored without
  overwriting newer selection or tool intent. Bid-scoped local history may replay
  its persisted mutation after Page navigation, but it projects restored or
  cleared selection only while the originating exact Page object still owns that
  Plan surface; another Page or a same-UID Page replacement retains its own
  selection.
  Takeoff property, placement, and paste/delete history retains Page-scoped lifetime targets.
  Geometry and rotation history uses the same lifetime targets, including mixed
  transforms. MDB and queued SQL replay adapts stored positions to the current
  Page scale. Child-paste history retains external parent targets; redo reuses
  Conditions created by the original cross-Bid paste. Paste completions validate
  exact Page ownership before projecting selection or registering history.
  Committed deletion suspends exactly those live targets; only its accepted
  restore map can reactivate them with new UIDs. A later entity reusing a deleted
  UID is a different history lifetime. Separately deleted Backouts retain their
  parent's history target as a dependency, not an implicit mutation target.
  A deleted, pasted or placed Hotlink likewise retains its external Named View as
  a dependency and follows that view's new UID only when an accepted restore map
  reactivated it; otherwise the restore is refused with a warning, never guessed.
  Committed Bid Area deletion invalidates
  that Bid's Main and detached Plan history before the Area UID can be reused.
  Forward completions check their original history generation before recording
  an entry; completing persistence must not repopulate invalidated history.
  Clearing history also invalidates retained Takeoff lifetime targets, so late
  replay completions cannot suspend a new lifetime that reused their UIDs.
  Queued placement, paste, mixed geometry and deletion history captures Page
  scales with the submitted geometry on Main and detached Plans. Completion
  may bind accepted identities, but must not recapture a later calibration as
  the geometry's original scale. Placement and cancellation-recovery selection
  retain the originating Page, selection revision and tool revision.
  Pending Plan/3D mutation state is keyed by BidRef. Its event carries both
  database and Bid identity; an old-Bid completion cannot clear or project
  another Bid's same-UID pending item. Mixed Backout/annotation paste uses the
  atomic Plan-items mutation; interactive child-only placement cannot split it.
  Queued Area saves copy their changeset at submission, so persistence, request
  identity, and committed deletion notifications describe the same draft.
  Composite Backout restoration remaps parents restored in the same batch and
  retains independently validated external parents on both MDB and SQL.
  Restore payloads explicitly identify Takeoff sources with external parents;
  a retained parent's current UID may overlap a historical source UID without
  becoming an internal batch relationship.
- Annotation geometry serialization preserves model-coordinate and angle precision
  for every canonical annotation table. Annotation placement compares snapped
  minimum lengths with floating-point roundoff awareness, not viewport thresholds.
  Body previews project the current validated candidate, including Ink's leading
  angle offset; resizing a turned Text, Oval, Rectangle or Highlight box works in
  its own turned frame: the pointer movement is measured along its sides, the stored
  rotation and the opposite corner stay (`annotation_box_turn`,
  `turn_annotation_box`). Named Views are still straightened when a handle is
  pressed. Box handles are ordered by the geometry of the box, never by the stored
  corner order. A rotate drag and Rotate Takeoff Left and Right follow the screen;
  on a mirrored page the stored angle has the opposite sign (not for the slope rotate
  drag). Page transforms remain separate.
  Main and detached annotation deletion restore through the existing atomic
  Plan-items paste mutation, then project the complete typed identity map once.
  Do not split Named Views and dependent annotations into independently committed
  presentation batches. Null Hotlink targets are valid; dangling targets remain
  invalid. Paste preparation copies mutable specs before capturing dependencies
  and request identity so queued execution cannot adopt later caller changes.
- Reassign Condition explicitly expands its selected Takeoffs to their descendant
  Backouts before building updates, resource dependencies, and undo/redo history.
  Use the shared domain descendant traversal also used by property preflight;
  preserve each child's original Condition for undo. Other property commands and
  Duplicate and Reassign keep their own explicit mutation targets.
- Plan property requests capture Takeoff Page/Condition/Area/parent ownership for
  selected items and their descendant graph before entering the write scope or
  collaboration queue. Validate that complete snapshot once before any property
  writes, retaining the graph-closure guard. Descendants are validation dependencies,
  not implicit property targets; deletion and geometry retain their own selection
  contracts. MDB and SQL reject externally changed ownership under their existing
  transaction boundary. Duplicate-and-reassign Condition uses the same captured
  descendant ownership, including children retained on another Condition. Queued
  Takeoff property writes retain submission-time versions of their own items and
  value dependencies (dependency check rule) through the existing concurrency
  validator; later hydration cannot advance that baseline.
  SQL Takeoff and annotation preflight conflicts remain optimistic conflicts
  scoped to that Bid's `takeoffs_collection` or `annotations_collection`
  resource, not database-session failures. An unmapped annotation type remains
  a session-level failure on the database resource.
  A takeoff placement (`takeoffs_collection`) and a plan paste
  (`takeoffs_collection`, `annotations_collection`) only add to those lists, so
  `appends_to_collection` in `collaboration_dtos.py` keeps the list in the
  write's resources (its lock, holder, missing-Bid and locked-Bid checks stay)
  but `BaseWriteService` sends no expected version for it, even a captured one:
  another user's placement in the same Bid no longer makes it stale. A queued
  placement or paste whose list lock is held by another session (a plain
  denial) retries every `APPEND_LOCK_RETRY_SECONDS` for up to
  `APPEND_LOCK_WAIT_SECONDS` before the refusal stands; a stop ends the wait
  with that refusal, and a refusal that stands logs one INFO line (operation,
  resource type/id, attempts, elapsed seconds). The wait runs on the database's
  worker thread, which takes one queued write per pass before its heartbeat and
  lock renewal, so it delays them by at most that wait plus the write. Queued
  placements share one wait (`_DatabaseRuntime.append_wait_deadline`): once it
  has run out, the next ones try once until a list lock is taken or the queue
  empties, so writes queued behind them never wait longer than one wait with
  no write getting through. The lock is kept so a Bid delete or duplicate (child-lock
  checks) still cannot run during a placement. `conditions_collection` in a
  cross-Bid paste, deletes and every other write keep their version check and
  are not retried.
  An edit lease is granted only after the locked items are known current:
  once the locks are taken, `_catch_up_before_grant` reads the server's
  version of the requested resources and their `IsDeleted` flag
  (`IEntityVersionReader.read_resource_states`, by key, 500 keys per
  statement; dependencies are not read). An item whose row is marked deleted
  (another user deleted it before this session's feed brought the delete in)
  is refused (2026-12-21): the locks just taken are released, nothing opens,
  the lock event is `refused` with reason `deleted`, and the refusal is the one
  status message `SQL_COLLABORATION_COORDINATOR_MESSAGE_THIS_ITEM_WAS_DELETED_BY_ANOTHER`
  that every surface shows like any lock refusal; the delete then arrives as an
  ordinary remote change. A selection with one deleted item is refused whole,
  so nothing stays selected. The lock is taken before the read, so a delete
  committed after it is refused by the writer's lock validation. Before, the
  grant locked the deleted item and the delete arriving next conflicted the
  lease (Reload / Discard Draft and a reload). When every one matches the cached
  token the lease is granted at
  once with no feed read. When one is newer, the worker reads the change feed
  (it never polls while a delivery is pending, so the read starts after the
  version check) and waits in `_CATCH_UP_STEP_SECONDS` steps for the delivery
  to be acknowledged through the observed high water, at most
  `LEASE_CATCH_UP_SECONDS`; the draft is still PENDING, so the delivered
  change never conflicts with it. Caught up, the cache adopts the server
  tokens and the draft's base tokens are set from them. Not caught up (a
  deferred projection, a pending reload), the lease is granted with the
  cached tokens as before and one INFO line names the operation and the
  stale resources. This also corrects tokens a coalesced (bulk refresh) feed
  record left stale. The wait runs on the worker thread like the append wait
  above; a refused lock reads nothing.
  `EditLeaseResult.values_may_be_stale` is true when that wait ran out;
  `presentation/utils/lock_refusal.notify_values_may_be_stale` then shows
  one status-bar notice that some values may be out of date, and the editor
  still opens.
- Editors lock first (2026-12-18): every editor that edits shared data
  requests its lease, waits for the grant (which brings newer changes in
  first) and only then reads the values and builds the dialog or fills the
  controls. `UIEventCoordinator._exec_with_collaboration_lease` takes a
  `build_dialog` callable that runs after the grant (Bid Areas, Employees,
  Job Statuses, Condition Types, Payroll Classes, Default Layers, Adjust
  Images, Set Scale, Rename Page); Edit Condition
  (`ConditionActionHandler._build_condition_edit_dialog`) re-resolves its
  Conditions by id after the grant, never by object identity, because the
  catch-up replaces the bid's Condition objects; the Cover Sheet re-reads its
  form in the grant callback; the text toolbar (main plan and detached
  window) fills its controls when the lease arrives. A refusal shows only
  the status-bar notice naming the holder and builds nothing; a lost lease
  rejects the bound dialog without saving. The Layers sub-dialog of Edit
  Condition reads the layers when it opens (`_reload_layers`), after the
  grant, so it takes no layer lock. The SQL New Project window holds a lease on
  the target's `project_bids` and the master data
  (`CoverSheetHandler.create_new_bid_lease_session`).
- Editors save only the fields the user changed: Adjust Images keeps the
  values shown after the grant and, for each field the user left as shown,
  saves the page's current value
  (`UIEventCoordinator._image_adjustments_to_save`), so a concurrent change to
  another field survives; a successful Apply updates the shown values, a failed
  one does not; Set Scale saves only a changed scale and Rename Page
  only a changed name. The Cover Sheet saves only the fields that differ from
  the values it loaded (`CoverSheetDialog.get_changes`) under its cover-sheet
  and bid locks, refused when stale; without a change OK saves nothing. Add Page
  sends only the new page.
  Local snapshot rejection returns the normal failed mutation result. Top-level-
  owned Plan menus validate their originating Plan's native lifetime and cleanup
  state before querying action state or dispatching commands.
- Accepted native 3D scene and texture completions may update a hidden surface's
  retained scene, but only `showEvent` may resume its renderer. Hide and cleanup
  own the suspended state even while regeneration is pending; the canonical
  renderer-resume operation must enforce that invariant for both success and
  failure completions.
  Plan surface reuse and raster/composite cache lookups share the source-file
  modification-time/size signature and explicit source revision; a stable Page
  UID and image path do not establish that previously rendered pixels are current.
  Authoritative page/database refreshes advance only the affected image-source
  revisions before projecting surfaces, including detached views.
  Scale, Page-name, and overlay-placement refreshes preserve image-source revisions;
  SQL projection may make that claim only for completely classified scale/name/
  overlay-rectangle/inversion/bitonal updates. Placement still recomposes, while
  inversion and bitonal conversion reuse the base composite. Geometry,
  overlay-coordinate calibration, controls, and 3D world dimensions still refresh.
  Normal cache lookups do not hash source files, and source revision eviction never reuses a
  previously issued revision identity.
  Ordinary Layer rename impact compares copied effective Layer snapshots before
  and after authoritative projection. Preserve raster revisions and mesh scenes
  only when UIDs, visibility, ordering, and flags match and changed names neither
  enter nor leave reserved image/annotation/comments roles. Plan/sidebar projection
  still updates labels and authoritative references. Unknown changes stay conservative.
  Complete PDF viewport compositions with PDF or TIFF Overlays share PageCache
  ownership, keyed by
  clipped viewport plus source/revision, resolution, rotation, and composition
  inputs. Incomplete Overlay and missing-metadata raster fallbacks remain
  uncached; source changes reject obsolete in-flight output. Raster completion
  is cacheable only after its source crop, tint, and draw succeed.
  Classified SQL Page updates containing only show_mode, invert, and bitonal
  carry `page_texture_only` through immediate and deferred projection. Refresh
  both native page textures without replacing accepted geometry. Source,
  calibration, placement, mixed, and unknown changes retain conservative impact.
  Page-name-only refreshes carry `mesh_scene_unchanged` through local reload and
  immediate/deferred SQL projection. Preserve accepted native scenes while normal
  label/Plan projection runs; do not infer this flag from unchanged image sources,
  since calibration, visibility, or geometry can still require scene work.
  Successful local Page name/scale saves use `PAGE_METADATA_CHANGED` after
  authoritative in-memory projection, retaining Page/Bid identity and synchronizing
  hierarchy and Cover Sheet metadata. Name-only projection updates navigation
  labels/status without rebuilding Plan or mesh; scale projection updates affected
  overlays, displayed quantities, visible Summary, and selected 3D dimensions.
  Local scale projection captures exact Page objects before persistence and
  validates the entire saved set before updating any member. Detached scale
  projection must honor a rejected overlay refresh by using the existing Page
  load boundary; never leave stale accepted rendering behind updated scale controls.
  Detached metadata consumers verify the event Bid, window Bid, and active model
  Bid before reading Page UIDs; a delayed old-Bid event cannot borrow another
  Bid's same-UID Page.
  Missing or replaced targets retain the
  conservative reload fallback. SQL feed hydration and token provenance remain
  independently authoritative. Refreshing another database updates the global
  Project Tree without reconciling the active database's workspace or mesh.
  Overlay-only canvases use the shared composite cache with source revision,
  canvas dimensions, effective page dimensions, calibration, placement/rotation,
  and tint identity. Final image effects remain downstream.
  Full base composites belong to PageCache, shared by matching Plan and native
  texture consumers. Keys include source signatures/revisions, resolution,
  raster rotation, display state, overlay transform/calibration, and effective
  page dimensions. Inversion/bitonal and final flips are applied afterward.
  Matching requests may share in-flight work; cancellation remains request-local.
  Source changes reject obsolete composition completion. Cache clearing prevents
  old work from repopulating the cache without cancelling still-valid consumers.
  Main and detached camera controls project the viewer's accepted renderable
  content, including visible page-image planes. Empty content clears zoom text
  and disables camera controls; a retained scene after regeneration failure stays
  usable. Repeated availability projection must not overwrite a typed zoom draft
  or a Main 2D control while the 3D surface is inactive.
  Deferred remote Page projection must run the existing missing-target fallback
  even when an empty Bid left the detached target UID blank, so its first new
  Page restores content and controls without manual navigation.
  Detached Plan managers consume database unload events for their own database,
  clear local history, and reproject current Page availability immediately. A
  permission-only refresh must not leave the removed database visible.
  Main's detached-Plan action uses the canonical Page-opening predicate when
  closed, but remains available to close an existing window after Page loss.
  Main Plan navigation controls require a current Page. Explicit Page clearing
  disables them and clears zoom text; visual reloads of the same Page do not
  announce a false empty state. Late zoom notifications from a cleared Plan
  must not repopulate the shared field. Page readiness restores navigation.
  Remote Page projection selects the first available Page when an empty active
  Bid gains one and synchronizes navigation when the active Page changes or
  disappears. Page-dependent toolbar actions require the Main Plan's displayed
  Page to match the authoritative active Page; deferred projection disables
  them until that context is coherent again. A successful current deferred
  completion refreshes action state before completing its projection barrier;
  stale and failed completions cannot recover controls for an older Page.
  If database refresh removes the selected Bid, clear Main Plan through the
  canonical viewer coordinator before entering the no-Bid state so pending Page
  work is invalidated along with the displayed Page. The same transition clears
  Page/3D state, restores the database-root selection, and refreshes both menu
  and toolbar state; it must not silently activate an unrelated sibling Bid.
  When refresh retains the Bid but removes its active Page, resolve the complete
  Page fallback before projecting any tab: preserve valid selected Pages, then
  choose their first Page or the first authoritative Page by sequence. Clear the
  obsolete Main Plan immediately, update Page Settings/navigation/status, and
  use the same fallback resolver for ordinary remote Page projection.
  Metadata projection remains independent of raster and mesh work: remote Bid
  hierarchy changes refresh the window title and Condition/Summary metadata
  without redrawing Plan, while Page changes refresh status, active Summary,
  Project Tree counts, and unaffected detached-Plan navigation even when their
  rendering is intentionally skipped. Condition changes update the matching
  Project Tree count without rebuilding its hierarchy. Avoid repeating Summary
  or detached navigation projection when another active-family path already owns it.
  Detached 3D context-menu zoom and reset commands reuse that window's toolbar
  actions for both enablement and execution; camera state remains surface-local.
  Main's shared zoom field retains separate unsubmitted Plan and 3D drafts across
  view switches while page/Bid context and actual zoom stay unchanged. Submission,
  camera commands, navigation, and loss of accepted 3D content discard the
  corresponding draft; inactive-view notifications must not replace active text.
  Native 3D page-image planes project the Page's shared Original/Overlay/Both
  display mode, placement, rotation, and image effects. Reuse the existing
  compositor and effect functions; do not read Original directly while showing
  Overlay/Both as selected. Local display-mode/effect projection and rollback
  refresh both native textures. A source-free page supplies no image plane.
  Remote Page projection also synchronizes shared image-mode controls; rebuilding
  native scene content alone does not update the context-menu checked state.
  Failed same-scene regeneration retains accepted geometry but reprojects current
  authoritative image state. A detached window opened during regeneration must
  receive the matching accepted scene through the validated replay path before
  failure is delivered; a destroyed window's scene snapshot is not its owner.
- Native 3D rendering uses physical pixels for viewports, framebuffers, and
  picking. Qt layouts and input remain in logical coordinates and cross the
  device-pixel-ratio boundary exactly once in `RenderSurfaceMetrics`.
- Options > Edges (`Config.show_edges`, default off) draws feature edges in the
  native 3D view and is the default of the HTML export's Edges toggle.
  `AppConfigPresentationManager.apply_native_3d_config` pushes it to the
  embedded viewer and the detached 3D window (startup, every Options apply, and
  each time `MainWindow.set_mesh_window_visible(True)` opens the window);
  `OpenGLViewer` keeps the flag and re-applies it to a lazily created renderer.
  The 3D view's own "Edges" checkbox (`components/edges_toggle.py`, in the
  section-cut row right before "Tower crane") is the same setting: a click
  redraws that view at once (renderer flag only, never a scene rebuild) and
  `OpenGLViewer.edges_visibility_requested` reaches
  `UIEventCoordinator` -> `MainWindow.update_app_option`, which saves it
  through `ConfigService.update_app_options`; `APP_CONFIG_UPDATED` then
  re-projects every view. `view_options_changed` moves each view's checkbox.
  `ost_renderer` builds edge lines from quantized vertex positions (boundary
  edges plus creases over 15 degrees, never triangulation diagonals), draws them
  in the opaque pass at mesh color x 0.45 with depth test on and depth writes
  off. The selection outline uses the same lines. Depth and edge rule (both
  viewers): fills never get a polygon offset (a slope-scaled offset grows with
  distance and let the edges of elements under a slab show through it);
  instead every edge line is moved toward the eye by one pixel's width at its
  depth, at most `EDGE_DEPTH_PULL_LIMIT` (0.5 in), the `edgeDepthPullScale`
  GLSL, kept identical in `renderer.cpp` and `viewer.html`. Each frame fits
  the near plane to the nearest drawn object box (meshes, crane parts, plan
  page; native `fit_frame_clip_planes`, export `updateCameraClipping`):
  near = distance x min(0.5, 0.9 cos(half-diagonal field of view)), never
  below the camera's own near, so 24-bit depth keeps hidden faces hidden when
  zoomed out. Covers thinner than about half a pixel's footprint can still
  blend one or two MSAA samples of a hidden line (a line has one depth across
  its width); `tests/integration/native/test_renderer_edge_depth.py` (real GL,
  `QT_QPA_PLATFORM=windows`) holds both bounds.
- Plan tile pyramid (both viewers). The plan page on the ground plane is a
  mipmapped base texture (`LINEAR_MIPMAP_LINEAR`, the GPU's maximum
  anisotropy up to 16, clamp to edge) plus tiles of more detail near the
  camera. The tile math lives once in `domain/services/plan_tile_pyramid.py`
  (512 px tiles with a 2 px overlap in 516 px textures, levels of 2x, edge
  quads clipped to the page, refine while texels per screen pixel are below
  2^(bias - 0.5), distance to the tile's closest point, clip-space frustum
  culling, a cap on selected tiles) and `viewer.html`'s `createPlanTileMath`
  mirrors it line for line: `tests/integration/rendering/test_export_plan_tiles.py`
  runs the script under Node against the Python reference, so change both
  together. Tiles draw after the base in coarse-to-fine order with depth test
  and depth writes off, so the base alone writes the plan's depth (the depth
  and edge rule above holds) and a missing tile shows its nearest loaded
  ancestor or the base, never a hole. Only tiles finer than the base are
  requested, and an LRU cache never evicts a tile being drawn.
- Native plan tiles: `NativePlanTileController`
  (`presentation/visualization/native_plan_tiles.py`) selects in
  `MeshView.paintEvent`, uploads at most 4 tiles a frame and keeps
  `PlanTileCache` under the GPU budget of the Options "3D plan quality" preset
  (`application/render_quality.py` `PLAN_TEXTURE_QUALITIES`, Low, Balanced
  (default) or High, which also set the base pixel limit and the finest tile
  scale). Tiles render on one worker thread (`PlanTileWorker`, its own
  `PageRenderer`, so one pdfium job at a time and one tile per `pdfium_lock`
  hold); a `RenderCancelToken` stops a job the camera no longer wants and
  results reach the GUI thread through a queued signal. Tiles exist only in
  original-only display mode for PDF or raster pages turned by multiples of 90
  degrees; overlay and composite modes keep the single texture, so overlay
  alignment does not change. A new page, source file or finest scale starts a
  new generation that drops older results; a failed tile logs once per
  generation and keeps its parent; closing the view stops the worker and
  releases every tile. `tests/integration/rendering/test_plan_tile_hunt.py`
  is the seeded hunt (`OSTV_SLOW_TESTS=1` runs 3000 seeds) and
  `tests/integration/native/test_renderer_plan_tiles.py` the real-GL seam,
  hole, order and depth checks.
- Export plan tiles: nothing is baked and the PDF stays embedded once (the 2D
  plan view draws it). The 3D base is a high-quality downscale of the 216 dpi
  page canvas to about 144 dpi (`planBaseCanvasScale`, capped by the GPU
  texture size and 32 Mpx). Tiles render on demand with the loaded pdf.js
  (`getViewport` offsets, one render at a time, started and continued in idle
  callbacks, cancelled when the camera moves on, a 128 MiB LRU), and the first
  pdf.js failure warns once in the console and leaves only the base. Texture
  canvases are freed after upload. The size check in that test file keeps the
  export from embedding images or a second copy of the PDF.
- The HTML export (`threejs/templates/viewer.html`) copies the native shading:
  the Lambert lights of `renderer.cpp` mapped from Z-up to Y-up as (x, z, -y),
  no tone mapping or color conversion, the `alpha < 0.99` transparency split
  and the native weighted blended pass (same weight, 8-bit revealage and
  composite formula, with the weight depth taken from the native clip planes
  of `Camera::configure_clip_planes`). Change both renderers together. The
  header shows `Bid.name` (`Bids.JobName`, which already holds the location)
  and `Bid.notes` (`Bids.Notes`) on one line; the Visibility panel shows one
  group at a time (Show by Layer / Condition / Area) over the three unchanged
  visibility registries. The 3D view's bottom-left `#tip` shows the element
  under the pointer: line 1 the condition name in bold (`geometries[].hover` /
  `tower_cranes.placements[].hover`, `threejs/hover_text.py`, without its
  elevation suffix; cranes show only this), line 2 in mono `BOTTOM EL`, `TOP EL`
  (a range for a sloped top), plan SF and CY three spaces apart. The
  elevations are formatted by the app's own `format_structural_elevation` (to
  the nearest 1/8", as the elevation callouts) from the element's z range on the
  native datum (`hover_elevations`: bottom = lowest point, top = its upward
  faces; `geometries[].hover_bottom` / `hover_top`); plan area and volume are
  computed once per element in the page (`elementHoverStats`, closed meshes
  only). Each row of the Visibility panel shows the CY of its group:
  `sumGroupVolumes` adds the cubic feet of the same per-element stats
  (`elementStats`, cached) and `formatCubicYards` converts and rounds once, for the
  rows and the tip alike, so never add rounded values or compute a volume a second
  way. The total ignores filters, pages and playback; cranes and open meshes add
  nothing, and an element counts once, in its one layer, condition and area.
  A missing value leaves its field out. Otherwise it shows the navigation hint. `pointermove` only
  stores the position; `animate()` raycasts at most once per frame, skipping
  hidden objects and the cut-away side, and naming caps and cranes.
- Selection and animation in the HTML export: all their state is in one
  `createViewerStore` (selected element, hover info, play status, position,
  speed, played group). `createSelectionController`, `createPressTracker`,
  `viewerKeyAction`, `buildPlaybackGroups`, `createPlaybackTimeline` and
  `createPlaybackController` are logic without DOM or three.js;
  `renderViewerState` and the `render...` functions only draw the state. Keep
  that split: `tests/integration/rendering/test_export_viewer_controls.py` runs
  the logic under Node. An element (`sceneElements`, id in
  `userData.elementId`) is one takeoff mesh or one crane; its edges, caps and
  parts share its id. `isObjectShown` = the filters (`isObjectVisible`) and the
  animation (`playback.isRevealed`); a selected element that is no longer shown
  is deselected. While something is selected the tip keeps its quantities and
  the pointer is not picked. A press is a click within 4 px (touch: 8 px and
  500 ms) with one pointer and the main button. The highlight swaps in tinted
  materials (never edits the shared ones) and draws the element's edges on
  `SELECTION_LAYER`, in the theme's `--accent` or `--focus`, whichever is farther
  from the element's color. The player plays the group chosen with Select in the
  Visibility panel, or every group in list order. A step is one whole group and
  lasts `PLAY_STEP_SECONDS` at 1x; groups without a visible element have no step,
  and elements without a group form a last "Unassigned" step. `playBuildUp` in
  `INITIAL_VIEWER_STATE` keeps the earlier groups visible (the default); set it to
  false for one group at a time. Later groups and those outside the played scope
  are hidden. The end pauses with every played group shown, and Play then starts
  over. Choosing a group or another Show by starts from the beginning in the same
  play status; a filter, page or crane change keeps the place in the current
  group, or in the nearest earlier one still there; Stop shows the whole model;
  Plan pauses. The player text starts with the CY of the steps up to the current one
  (`playVolume`, in both modes) and of the whole played scope (`playTotalVolume`).
  `buildPlaybackGroups` adds them with `sumGroupVolumes` from the visible elements
  only, so with every filter on they agree with the rows, and with filters they may
  be lower. A scope without volume shows no CY. `playbackStatusParts` keeps the
  group name apart, because it is the only part the layout may cut. The text has
  its own line under the buttons; the `@container` rule moves it to the right of
  the button row when the player is wide enough, and `width: 4ch` on
  `#player-group` is the least room a name needs to stay there.
  `animate()` is the only clock and passes the frame time to
  `playback.advance`, which counts a gap over 250 ms as 250 ms, so add no timer.
  The export still loads its fonts, three.js and pdf.js from the network; the
  export test pins those addresses, so a new one is a deliberate change.
- Section cuts: "Cut north-south" and "Cut east-west" sliders
  (`components/section_cut_controls.py`, above the embedded 3D view and below the
  detached 3D window's toolbar, not persisted) set a fraction of the model extent
  on `OpenGLViewer`, where 1.0 is off. The viewer re-applies it to each new scene's
  bounds on `scene_content_changed` and passes native coordinates to
  `Renderer.set_section_cut(axis, enabled, position)`: axis 1 (y, north-south) and
  axis 0 (x, east-west) each remove the side greater than the cut. The export
  maps them through the Y-up conversion (x, y, z) -> (x, z, -y), so north-south
  removes z < -cut there. Both viewers discard removed fragments in every mesh,
  edge, pick and selection pass, and fill cut faces with caps built by slicing
  each closed mesh at the cut (loops chained by quantized points, holes by
  nesting depth, earcut triangulation). Caps sit 0.01 units inside the kept side,
  use the element color x 0.86 and its alpha (transparent caps go through the
  weighted pass), are outlined with the edge lines, and are pickable. The page
  image is never cut. Model units are inches, so slider labels show feet from the
  model's minimum edge.
- Default 3D camera: `Camera::show_object` (fit and reset) frames the model like
  the HTML export's `ThreejsMeshAdapter` camera, from center + (0, +size, +1.5 size)
  in native Z-up (export Y-up position (cx, cz + 1.5 size, -cy - size)), so both
  viewers show the plan the same way round. `Camera::reset` without bounds looks
  from the same side. Change both together;
  `tests/integration/native/test_renderer_boundaries.py` pins the match.
- Notes tags: `domain/services/notes_tags.py` is a generic parser for
  `[name key=value ...]` tags in condition notes (case-insensitive; arguments
  split on spaces, commas or line breaks; decimal point only). An object is one
  `TagSchema` of `KeySpec`s whose value kinds are `Length`, `Choice` (one of fixed ids, any case), `PercentOrLength`
  (`79%` is a fraction; a plain number is always a distance in feet, never a
  fraction) and `SectionsOrLength` (a plain whole number is a count; a length
  needs `ft` or `m`; with a `reach_base_ft` it is the real reach (mast top
  above the footing, jib tip from the mast axis), picks the count whose drawn
  reach is closest and produces a note such as
  `[crane]: jib=40m → 19 sections (128.5 ft reach).`; without one (the
  counterjib) it is rounded to whole pitches, `... 5 sections (31.1 ft).`). Notes
  (`ParsedTag.notes`) are information, not warnings: `UIEventCoordinator` logs
  them at INFO once per condition and notes text, and the Edit Condition
  dialog does not prompt for them. Lengths are in feet: a plain number is
  feet, and only the `ft` and `m` suffixes are accepted (`parse_length_ft`;
  meters are converted). Parsed values, defaults, ranges and warning texts are
  all in feet. An unknown key, a bad value or
  an out-of-range value is a `TagWarning` and that key keeps its default; the
  first valid copy of a repeated key wins (an earlier bad copy is reported as
  ignored) and the first of a repeated tag wins; matching quotes around a
  value are removed; an unfinished `[name ...` is reported when no complete
  tag of that name comes before it; a bracket whose first word is not a
  registered object is ordinary text unless it carries `key=value` arguments.
  Parsing never raises. Warnings are shown by the Edit Condition dialog when
  the notes or the type change (Save anyway / Go back,
  `confirm_save_with_warnings`); switching a count condition with a `[crane]`
  tag to another type, with the tag still in the edited notes, warns that its
  crane will no longer show (`TYPE_CHANGE_HIDES_CRANE_WARNING`). A type change
  keeps the notes, name, color, pattern and spacing, the shape between count
  and attachment, and the rounding (linear/area) and display-name (count/area)
  options when both types have them (`_shared_options`); dimensions,
  quantities and options the old type lacked get the new type's defaults
  (`_populate_defaults_for_type`). Warnings are also
  logged once per condition and notes text by `UIEventCoordinator`.
- Negative takeoff meshes: every 3D path (the 3D view's
  `process_takeoffs_to_meshes`, the HTML export's `process_meshes_for_threejs`
  and OBJ/DXF/FBX through `BaseExporter`) applies one rule through
  `core/boolean_operations.apply_boolean_operations` and the native
  `ost_geometry` call behind it: a negative subtracts only from positives of
  the same `condition_type`, a positive it consumes completely is dropped, and
  negatives are never output. Every mesh must carry `condition_type` in its
  metadata; `apply_boolean_operations` raises `ValueError` naming the takeoff
  instead of letting the native code default it to type 0. `BaseExporter`
  writers take meshes only from the boolean results
  (`_exported_mesh_for_takeoff`) and never rebuild one; when nothing survives
  (for example a negative-only export) `export` returns False without writing,
  like the HTML renderer, which returns None. `MeshFactory` keeps the plain wall
  mesh when the wall/drop-stub `boolean_union` fails, raises or returns an
  empty mesh, and logs one warning naming the takeoff UID.
- Condition elevation text: `domain/services/elevation_text.elevation_text_inches`
  is the one parser for the text after " @T "/" @B " in a condition name. The
  loader (`position_parser.extract_z_value_from_name`) and the Edit Condition
  dialog both call it, so the dialog accepts exactly what a reload reads, with
  the same value: feet and inches with unit marks (`10' 6"`, `6"`, `5'x`) or
  meters/centimeters (`3.2 m`, `320 cm`, `3m 20cm`), never a bare number,
  millimeters or mixed units. The dialog refuses anything else with a message
  naming the accepted forms. On a type change the dialog saves the thickness
  and spacing it shows (metric bids get the metric type defaults).
  `normalize_inch_marks` makes U+2033 and U+201D inch marks for both, and a
  value beyond the float range (or any non-finite result) raises `ValueError`:
  the dialog refuses it with the normal hint and the loader treats the stored
  name as an unreadable elevation (z 0, not top, one warning), so the bid
  still loads.
- Hide All / Show All in memory follow the loader's layer rule
  (`is_layer_visible`): a condition without a layer, or whose layer is not one
  of the bid's layers, stays visible; the others take the new state. Shared
  locked template rows (`is_shared_template_layer`: IsTemplate and IsLocked,
  BidUID empty or another bid's) are never changed from a bid: Hide All and
  Show All skip them in the captured list, the sidebar, memory and
  `update_all_layers_show`, which writes only `[BidUID] = bid` rows (a
  captured shared UID is skipped; another bid's own UID still fails the whole
  call). Pages keep their state when the Image layer is such a shared row.
  Memory after Hide All / Show All equals a reload: a condition that is not
  on one of the bid's own listed layers (the Comments layer, an own layer the
  merge dropped) keeps its loaded visibility, with no Image layer at all the
  pages stay visible, and the Layers dialog leaves shared rows ticked. With
  no own layers `update_all_layers_visibility_deferred` returns a refusal
  whose message ("This bid has no layers of its own to show or hide.") the
  sidebar and the Layers dialog both show.
- The negative-takeoff marker is an empty anchor item that takes the page
  transform like the shape; the red box and minus are its
  `ItemIgnoresTransformations` children at the shape's centroid, so they stay
  on the shape on rotated or flipped pages at a fixed screen size.
- Export text: material and layer names replace U+0000-U+001F and U+007F with
  `_` (`BaseExporter._sanitize_material_name`), and OBJ/MTL comment lines write
  CR and LF as spaces, so a condition name cannot add lines to OBJ, MTL or DXF.
- Bid snap increment: `hierarchy_reader` reads a NULL `Bids.TakeoffIncrements`
  as 1.0 and keeps a stored 0, which `set_snap_settings` treats as snapping
  off (the settings reader, cover sheet and plan view already kept 0).
- Mesh winding: every generator returns an outward-facing mesh (positive
  signed volume). `MeshGenerator` passes each face table through
  `outward_faces` (`visualization/utils/mesh.py`), so box, curved, area,
  radial, triangle and rhombus prisms wind the same way after any rotation,
  slope or page flip. The native boolean returns outward meshes and
  `apply_boolean_operations` and `boolean_union` keep that winding; a positive
  whose bounds do not overlap any same-type negative (touching counts as
  apart) is returned as the original mesh object, matched by metadata
  identity. The OBJ and FBX writers write faces in mesh order (their vertex
  transforms are rotations), so the 3D view, HTML, OBJ and FBX all hold outward
  meshes. When `ost_earcut` returns fewer than n + 2h - 2 triangles (it drops
  collinear and repeated points), `area.py` takes the caps from
  `ost_geometry.triangulate_polygon`, which uses every vertex; a slab must stay
  a closed mesh or the native boolean returns it uncut. The native cut marks
  `cut_refused` when Manifold refuses a mesh, and `boolean_operations.py` logs a
  warning with the takeoff UID. DXF and FBX numbers are inches in imperial and
  metric bids; the headers say so (`$INSUNITS` 1 with `$MEASUREMENT` 0, FBX
  `UnitScaleFactor` 2.54) and
  `tests/presentation/visualization/exporters/test_export_units.py` checks
  header against numbers. `ost_dxf` takes UTF-8 paths and `DXFWriter.save`
  returns False on any write error. Lighting normals still force +z on horizontal faces
  (`_normalize_vector`); vertical faces are lit with their outward normal.
  `tests/integration/geometry/test_outward_winding_per_shape.py` pins a
  positive signed volume per shape type with and without negatives.
- Condition numbers: `MAX_CONDITION_NUMBER` (2147483647, the Access Long limit)
  lives in `update_condition_dto`. Edit Condition refuses a larger number with
  "Condition number must be between 1 and 2147483647.". When a renumber would
  shift another condition past the limit, `update_condition` raises
  `ConditionNumberOverflowError` before writing anything and
  `UpdateConditionUseCase` returns its text as the error.
- Edit Condition elevation text: besides the shared parser, the dialog refuses
  text where any non-blank character (any script, digits, `_`) follows the foot
  mark (' or U+2032), unless the text starts with a complete feet-and-inches
  value (`IMPERIAL_FEET_INCHES` after inch-mark normalization; a stray `"`
  elsewhere does not count), except a lone `x` or `X` followed only by white
  space or zero-width format characters (U+180E, U+200B-U+200D, U+2060,
  U+FEFF). So `5'6`, `10'6`, `5'6x`, `5'x"` and `10'6.3"` are refused with the
  usual hint, while `5'6"`, `5'6″`, `5' 6"` and `5'x` are accepted. The
  loader still reads a stored `5'6` as 60 inches, and such a stored name
  refuses every dirty save until the elevation is fixed (deliberate for now).
- Edit Condition with a stored condition type outside 0-3 shows a disabled
  "Unknown (N)" style item, selected, and keeps that type unless the user picks
  a real one (the item is removed when another condition is loaded or after a
  successful save of a real style, not at the pick). The Linear-only and
  rounding save branches skip widgets that were not built. A quantity row the
  user did not change since the load or the last save is never written, so a
  stored calculation or unit the type's list does not offer survives, and a
  notes-only edit never rewrites rise or run (the field is compared with the
  magnitude of the stored value). A stored calculation the type's list does
  not offer shows as a disabled "Unknown (N)" entry, selected, so picking
  "(none)" is a change and clears it; the entry is removed after a save that
  leaves another choice selected and when another condition is loaded.
- Condition number allocation: `_allocate_condition_identities` raises
  `ConditionNumberOverflowError` before writing when the last new number would
  pass 2147483647 (Duplicate, Copy to another bid through a cross-bid paste, New
  Condition). The write service puts its text in `user_message`
  (`WriteReloadResult`, `CreateConditionResult`, `MutationExecutionResult`; left
  out of `repr`) and the handlers show it ("Duplicate Conditions", "Paste
  Conditions", "Duplicate and Reassign Takeoff", "Paste", and the New
  Condition save error); other failures keep their existing behavior.
  `renumber_conditions` keeps its temporary numbers above the highest number
  when they fit, otherwise uses numbers below both the lowest number and 1, and
  fails without writing if those would pass -2147483648: it re-raises
  `ConditionNumberOverflowError`, and `renumber_conditions_result`
  (`WriteReloadResult`) puts its text in `user_message` for the handler. A
  renumber that committed but whose reload failed gets the "Refresh Error"
  warning, and a failed plain Duplicate shows `show_error` ("Failed to
  duplicate the condition(s). <locked hint>"; silent for a locked bid or a
  skipped flush).
- New Condition: the form shows the next condition number read-only
  (`new_condition=True`; the database still allocates MAX+1), starts from the
  metric type defaults in a metric bid (`build_spec` too), uses the bid's own
  "Default" layer (never a shared template row) or none, and Cancel of an
  untouched form closes without asking (OK still saves). `build_spec` starts
  from the form's own width (300 mm in a metric bid, 12 in otherwise), because
  the dialog writes only the values that differ from that start.
  `InsertConditionUseCase`
  refuses a blank name and non-finite numbers before the write
  (`InvalidConditionSpecError`, `shared/texts.py`); the Access writer itself
  does not check them.
- Condition summary: a condition without a type reads "(unassigned)" in its
  summary row, its type group and the CSV; "Unknown" stays only for a type uid
  that names no CdnTypes row.
- Condition folders: the Access writer refuses deleting a folder when it or any
  descendant holds a condition (`ParentUID` closure inside the transaction), and
  `validate_condition_folder_delete` checks the loaded bid and the stored rows
  (`condition_family_reader`; an unreadable file falls back to the loaded bid
  with a warning). New Folder takes the first free sibling name ("New Folder",
  "New Folder (2)", ..., compared with `strip().lower()` like rename). On Access
  a failed create, rename or delete shows `show_error` ("Failed to create /
  rename / delete the condition folder. <locked hint>"; silent for a locked
  bid), and a rename or delete that committed but whose reload failed shows the
  "Refresh Error" warning (`rename_condition_folder_result`).
- Layer writes: `SettingsReader.get_layer_uids_in_use` and
  `ProjectReadService.get_layer_uids_in_use` raise when the usage cannot be
  read, so no delete treats every layer as unused: the Layers dialog shows
  "Failed to validate layer usage." and the sidebar "The layer usage could not
  be checked, so the layer was not deleted." (the plain sidebar load still
  lists the layers, with a warning). On Access the sidebar delete checks the
  same stored usage (`LAYER_REFERENCE_TABLES`) as the dialog; the SQL path uses
  the in-memory rule in both (pinned contract). "Comments" (any case) is
  always a duplicate name for a new or renamed layer. A rename, move or single
  delete that committed but whose reload failed says "The layer was renamed /
  moved / deleted, but the layer list could not be refreshed. ..."
  (`update_layer_name_result`, `swap_layer_sequence_result`,
  `delete_layer_result`), and a move next to a shared row shows "Failed to move
  layer." with the error logged. A single toggle of another bid's shared
  template row is refused, and a batch delete is all-or-nothing (see "Bulk
  delete" under Permission Model).
- Page scale and page writes: a Set Scale or Cover Sheet change whose rescaled
  content would hold a non-finite value, or store a non-zero position as 0 at
  the 3 stored decimals, is refused as a whole (`PageScaleRangeError` in
  `application/dtos/page_write_errors.py`; annotation tables and the overlay
  rectangle are checked for finiteness only); the Set Scale dialog shows "The
  scale was not changed because the takeoffs and annotations on the page cannot
  be stored at that scale.", the Cover Sheet and the SQL queue keep their
  generic save failure. The dialog refuses non-finite custom values and fills
  the custom fields with the shortest round-trip text. The legend is written
  back with `xmlcharrefreplace`. Page names are at most `PAGE_NAME_MAX_LENGTH`
  (255) characters (dialog and `save_page_name`), `save_page_name` returns True
  once the rename is committed, `delete_pages_result` (`WriteReloadResult`)
  lets Delete Page say "The page was deleted, but the page list could not be
  refreshed. ..." and refuses a request that would delete every loaded page
  (`PAGE_DELETE_WOULD_LEAVE_NO_PAGE`); the pseudo page "Items Without Page"
  (`NO_PAGE_UID` in `domain/entities/page.py`) does not count as a page.
- Tower crane: count takeoffs whose condition notes contain a `[crane ...]` tag
  (`Condition.has_tower_crane`; count type only, never negative takeoffs; the
  old "(CRANE)" tag means nothing) carry a crane on top of their footing,
  visual only. Keys: `model` (a model id, default the first shipped model,
  `classic`; `[crane model=liebherr]` picks the Liebherr kit, any case),
  `mast`, `jib`, `counterjib` (sections or a length; one section is one
  lattice bay of the chosen model), `trolley` (a percentage of the trolley
  travel or a distance in feet from the mast; both clamp to the travel with a
  warning), `hook` (rope length) and `hookheight` (hook height above the
  footing top, wins over `hook`). Every pitch, default and limit comes from the
  chosen model's kit metadata: `TowerCraneModel.from_kit_metadata` reads it
  and `TowerCraneCatalog` lists the models (the domain reads no files;
  `assets/tower_crane_models.tower_crane_catalog()` builds the catalog from
  the shipped kits). `resolve_tower_crane(notes, catalog)` parses with the
  default model, then again with the model `model=` names (an unknown id warns
  and keeps the default); `Condition.tower_crane_spec(catalog)`,
  `tower_crane_notes(catalog)` and `tower_crane_warnings(catalog)` wrap it.
  The spec holds resolved values and the model id (defaults applied,
  `trolley_ft` and `hook_rope_ft` in feet rounded to a thousandth), so
  equivalent tags compare equal; the model's dimensions stay in meters, as in
  the GLB, and are converted at use. A rope longer than the crane and a
  trolley distance beyond the jib are clamped with a warning. The takeoff
  stays an ordinary count solid; quantities never read meshes.
  `meshing/tower_crane.py` places the crane at the footing center and top
  (`point_takeoff_vertical_extent`, the same as `MeshFactory`) with the
  footing's `-rotation`, through the native page transform; the placement
  carries the spec. Placements ride on the footing's mesh color entry (native)
  or metadata (export), outside the boolean step and the bounds.
- Tower crane kits and layout: each model is one kit,
  `resources/models/tower_crane_<id>.glb`, listed in
  `TOWER_CRANE_KIT_FILES` (`assets/tower_crane_models.py`; the order is the
  order of the catalog and the first is the default; a kit that fails to load
  is left out with a warning). A kit is the crane cut into parts, one flat
  glTF node per part, each in its own frame (meters, Y-up, jib along +X) with
  its edge lines baked in as LINES primitives, and `asset.extras.kit` (format
  version 2: model id and label, credit, pitches, bay cycles, defaults and
  limits, lugs, anchors, part bounds; `tower_crane_kit_metadata` refuses
  another version or a missing part, `tower_crane_kit_parts` lists the parts a
  kit needs). `tools/prepare_tower_crane_asset.py [--model classic|liebherr|all]`
  builds them from the originals in `assets/models`, which `.gitignore` keeps
  out of git (`assets/models/*.source.glb`; the Liebherr source is downloaded
  as `assets/models/README.md` says, the tool stops with that link when a
  source is missing, and tests that read a source skip); the shared steps are in
  `tools/tower_crane_kit.py` and each model has a profile
  (`tools/tower_crane_classic.py`, `tools/tower_crane_liebherr.py`) with its
  node tables, cutting rules, expected measurements, declared defaults and
  credit. A build fails when a source node is unassigned, when a bay does not
  repeat (short pieces are compared point by point, long members must keep
  one cross-section over the repeat), when a measurement leaves the profile's
  expected value by 5 mm, or when the kit is over 1 MB; it gives the same
  bytes every time. `write_kit` drops every triangle lying wholly on coplanar
  triangles of the same part and material that face the same way
  (`drop_covered_triangles`: duplicate surfaces that only z-fight); back faces
  and partial overlaps stay. The assembly lives in one pure Python function,
  `assets/tower_crane_layout.py` (`build_tower_crane_layout(spec, kit)`; the cached
  `tower_crane_layout(spec)` in `tower_crane_models.py` picks the kit by `spec.model`): it returns `(part, 3 x 4 row-major matrix)` items in
  the kit frame plus exact bounds. Mast and jib bays follow the kit's `cycle`
  (classic alternates `*_a`/`*_b`; liebherr repeats one bay); the jib tip is
  the kit's `tip_cycle` entry matching the last bay's place in that cycle
  (classic `jib_tip` after `jib_a`, `jib_tip_b`, braces climbing the other way,
  after `jib_b`, so the bracing zigzags for odd and even jibs; without
  `tip_cycle` it is `jib_tip`); everything above moves with the mast top;
  `counterjib=N` is N-1 sections plus the end piece, counting the sections the
  kit's root already holds (`counterjib.root_sections`, classic 1; the layout
  places N-1-root_sections, `counterjib_sections`, so the spec, validation,
  native view and export keep the user's count).
  Every rope is the one-metre `rope` part stretched between two attach points:
  pendants from the head to each jib lug of the kit's `lugs` and to the
  counterjib end (one per `lateral` offset), an optional winch lead rope, the
  trolley rope along the jib and the kit's hoist falls to the hook block. A
  mirrored or flattened matrix is rejected. Neither C++ nor JavaScript holds
  assembly or rope logic: both get the same list and only apply their fixed
  frame conversion, so change a crane's shape in `tower_crane_layout.py` or
  its kit metadata and nowhere else. Tests pin the match: the classic layout
  reproduces the original model's bounds, the renderer's bounds equal the
  layout's for both models (`test_renderer_tower_crane.py`), and the export's
  merge run in Node equals them too (`test_tower_crane_scene.py`).
- Tower crane, native: `Renderer.set_instanced_model` parses a GLB with cgltf
  (`renderer/instanced_model.cpp`, glTF (x, y, z) -> (-x, z, y) x inches per
  meter) into one component per node name (an unnamed node is the `""`
  component; parts are per material inside a component, each component has its
  own bounds; `Renderer.instanced_model_components()` and the `components` list
  of `parse_instanced_model_summary` report them), replacing any loaded model.
  `Renderer.add_instanced_model(glb, units, components_without_edges, prefix)`
  loads another model beside the loaded ones with its components named
  `prefix + node name`; a name already loaded or another units value raises
  `ValueError`. A part with baked LINES draws those as edges and a part
  without gets computed edges; components named in `components_without_edges`
  (node names without the prefix) draw none. Each kit marks the rope
  `"edges": false` (`tower_crane_parts_without_edges`), and both viewers honor
  it (the export reads each kit's `parts_without_edges`), so ropes never get
  edge lines. The export computes edges for any other part without baked
  lines by the same rule (`towerCraneFeatureEdges`: vertices keyed by
  position, boundary edges plus creases over 15 degrees). Layout matrices need
  a positive determinant in C++ as in Python. An instance is
  `Scene.add_model_instance(position, rotation, tint, layout=-1)`: layout -1
  draws every component once at the instance (the whole model); otherwise it
  is the index from `Scene.add_model_layout(components, matrices)`, a list of
  component names with one 3 x 4 row-major matrix each in the model's own glTF
  frame (meters, Y-up), so a component can repeat, move, turn and stretch
  (ropes). Names the renderer lacks are skipped; `Scene.clear()` drops layouts.
  `OpenGLViewer._add_tower_cranes` loads each model's kit on first use per
  renderer (`_ensure_tower_crane_kit`, prefix `<model id>/`, checking that every
  kit part loaded; a model without a kit logs once and its cranes are left
  out), registers one layout per distinct spec with prefixed part names and
  one instance per crane. The renderer converts each matrix to the scene
  frame (`N = P R P`, `t = units P t`, in `Renderer::Impl::place_components`),
  composes it with the instance's position and yaw on the CPU, and uploads
  three matrix rows plus the tint per part instance (attribute locations 3-6)
  into one instance buffer per component. `mesh_vertex_shader` places vertices
  with the rows and normals with their cofactors; `reset_instance_attributes`
  restores identity rows for the non-instanced takeoff and cap draws. The
  renderer draws every instance with instanced draws in the opaque,
  weighted-transparent, edge and pick passes (pick id 0: visual only);
  instances get no caps or selection, stay out of `Scene.get_bounds()` (fit,
  reset and cut extents) and only widen the far plane. A scene holding only
  instances (no takeoff meshes) still draws them; the frame is cleared and
  skipped only when there is neither a mesh, a drawable instance nor a plan
  texture. Creating a renderer leaves no GL error (no core-profile-removed
  calls such as `GL_PERSPECTIVE_CORRECTION_HINT`).
- Tower crane, export and settings: `sceneData.tower_cranes` (`kits` with the
  base64 GLB, credit and `parts_without_edges` of only the models the cranes
  use, `layouts` with one `{kit, parts, matrices}` per distinct spec,
  placements with a `layout` index, clip bounds from the layout bounds) exists
  only when a bid has cranes; `GLTFLoader` is imported on demand.
  `viewer.html` parses every kit (`towerCraneKitParts` per kit), places and
  merges each layout per color from its own kit with `towerCraneLayoutParts`
  (plain arithmetic, no three.js, so tests run it in Node), shares the merged
  geometry between cranes of one layout, and writes one credit line per kit;
  it does not use `InstancedMesh`. The parts use the native materials and the
  footing's visibility keys. Options > Tower crane (`Config.show_tower_crane`,
  default on, saved) hides them in both viewers and is the default of the
  export toggle (`view_options.tower_crane`); the model is chosen per
  condition, never in Options. The 3D view's "Tower crane" checkbox
  (`components/tower_crane_toggle.py`, in the section-cut row) is the same
  setting and syncs like Edges (`tower_crane_visibility_requested`). A notes
  edit rebuilds the 3D scene only when an edited condition's resolved spec
  (model included) changes (`tower_crane_specs(conditions, catalog)`, compared
  with the state recorded per bid at the last notes check or scene
  publication), so text outside the tag, reordered keys and warning-only
  changes never rebuild. Each kit's origin is its mast axis on the footing top
  (classic: center of the four mast legs with anchors 0.37 m into the footing;
  liebherr: the first mast section's axis at the bottom of its base block), so
  a crane stands on the footing center for any footing or page rotation
  (`TowerCraneBaseCentringTests`). Both build scripts package the whole
  `resources/models` folder, which holds exactly the registered kits, and each
  model's CC BY 4.0 credit (read from its kit) is in Help > About and in
  exports that show it.
- Authoritative Takeoff events refresh derived sidebar quantities even when Plan
  projection is deferred or skipped for an unaffected active Page. In 3D these
  quantities cover the selected Page set, not only the active 2D Page.
  Remote Takeoff projection carries affected Page IDs into usage-indicator and
  Area-usage refresh. Deferred Plan completion must not repeat the Takeoff
  quantity calculation already performed by authoritative projection.
  Multi-Page Takeoff control projection scans Bid-wide Area usage once, then
  updates every affected Page indicator and the active Page usage together.
  Area picker reload reuses that event's usage result; do not retain it across events.
  Mixed authoritative batches assign Summary and Page-usage work through explicit
  event facts: Area projection owns Area usage, Takeoff projection owns affected
  Page indicators, and an existing Condition/Layer rebuild owns aggregates.
  Separate later batches recompute normally; do not retain deduplication state.
  Mixed SQL batches declare when the Condition family has already projected;
  its rebuild owns quantities and Summary once from the final hydrated data.
  Takeoff projection still refreshes Page/Area usage using old and new Page
  ownership, including deletion; renderer completion does not recalculate totals.
  A mixed Page/Takeoff batch assigns Plan, mesh, quantities, Summary, and Page
  badge projection to the Page-family owner after it resolves final selection;
  do not project Takeoff-derived state first against a Page that may disappear.
  Remote Page hydration also replaces the loaded Bid and cached navigation Page
  hierarchy from the authoritative Page objects. Page folder ownership travels
  with `BidPageInfo` into `Page` through the shared MDB/SQL reader and constructor;
  do not overwrite freshly read folder assignments from cached hierarchy metadata.
  Page hydration uses the hierarchy reader's schema-aware Sequence/Name/UID order
  so equal-sequence Pages retain their navigation order after remote replacement.
  Hierarchy replacement refreshes the active Bid folder structure through the domain
  factory, then rebinds the retained authoritative Pages. Cached active Bids are
  returned only while they still exist in the current database hierarchy. Detached Page badges update for
  unaffected Page takeoff changes without requesting a canvas refresh.
- Layer deletion confirmation refreshes its in-use set from current authoritative
  content on demand. Annotation/Takeoff changes on other Pages must not leave a
  stale warning or require a Layer-tree rebuild before the next confirmation.
  Nested Condition Layer editors pass the existing backend-aware usage query to
  deletion validation instead of freezing its opening result. Query failure
  leaves the dialog intact and must not authorize deletion from stale usage.
  Bid Area editors and pickers likewise query their existing usage provider at
  deletion time. Keep the separate child-Area restriction, preserve current
  selection on query failure, and avoid scanning merely to open the editor.
- Condition **Duplicate and Reassign Takeoff** composes the existing duplicate
  use case and Plan property payload inside one database mutation. The captured
  Page/Condition/Takeoff foreign keys are verified in that transaction; queued SQL
  writes retain submission-time resource versions through the existing concurrency
  validator. Condition menu revision and Main Plan ownership guards precede
  submission, while the Plan property completion owns pending markers and history.
  Completion never submits a second reassignment, and terminal Condition callbacks
  are consumed once. Undo changes Takeoff assignments; it retains the duplicated
  Condition, as normal Condition duplication has no inverse history command.
- Condition persistence publishes one backend-neutral condition-change event
  after authoritative projection. Changed fields and mutation operation determine
  whether Plan or native-mesh regeneration is required; same-bid regeneration
  keeps the matching accepted scene visible until its generation-guarded
  replacement succeeds. Database-wide refresh remains the fallback only when
  the affected resource is not known.
  MDB Condition creation retains its structural reload boundary. Its typed result
  captures the previous Bid and exact projected Bid/Condition/folder owners before
  publishing events. The one-shot editor may advance to that own reconstruction,
  but must reject later same-UID replacements for selection projection. A committed
  creation closes its draft even if its UI owner changed; never present that as a
  failed insert that can be retried and duplicated.
  Classified local Condition updates/reorders and folder-only edits read the
  Condition/folder family through the shared reader, preserving Pages, Takeoffs,
  and Bid identity. Validate the captured Bid owner and retained Takeoff Condition
  references before replacing that family. Changed ownership and structural
  creation/deletion/copy operations retain the full reload boundary. Failed
  family reads retain the previous model and report refresh failure without
  publishing success or retrying through legacy optional-table readers.
  Rejected Condition-family ownership/graph reconciliation announces its full
  authoritative fallback as an external database refresh, not the original
  narrow field edit; consumers must invalidate the replaced graph and history.
  Condition editors advance their captured family owners at their own successful
  authoritative save completion. SQL lease reacquisition is a separate boundary:
  it must validate those exact owners, not adopt replacements that arrived while
  waiting for the lease. Initial lease callbacks also require a live Qt dialog
  before entering its modal loop.
  Scoped Area and Condition-folder reads require complete query results on both
  MDB and SQL; an error is not an empty family. Area-picker projection failure
  preserves the write-versus-refresh result and cannot assign a Page from stale
  picker output. Successful local Area projection emits the shared Area event;
  `page_controls_projected` prevents repeating controls already updated by the
  originating picker while Summary, mesh and detached consumers still run.
  Closing the Area picker does not reapply an already-projected saved family over
  later scoped updates. Cancellation preserves current selection; a selected UID
  missing from the latest picker projection is rejected without assigning it.
  Picker completion retains its Area projection revision, advanced only by its
  own save. A newer projection invalidates stale selection/cancellation even if
  an Area UID was reused; reentrant updates are not adopted as the save's revision.
  Targeted detached Page Area updates require an open window and the matching
  authoritative Bid/Page context, not just a matching Page UID.
  Classified Condition updates/reorders and folder-only hierarchy projection may transfer
  active placement to reconstructed authoritative Condition objects only after
  the complete ordered placement set still matches type and visibility. Insert,
  delete, unclassified replacement, and same-UID replacement remain strict.
  Layer visibility suspension owns the complete multi-Condition object set and
  Plan tool revision; restoration cannot override newer tool intent or access
  loss. Passive sidebar reconstruction preserves the surviving focused row, and
  toolbar placement availability follows that exact active Condition.
- Conditions sidebar reveal (`ConditionsSidebar._reveal_item_if_needed`) first
  flushes the tree's posted `LayoutRequest`, so a rebuild cannot leave a stale
  viewport (the horizontal scroll bar hides while the tree is empty), then
  compares only the row's top and bottom with the viewport. It scrolls only a
  row that is not fully visible, to the top when it lies above and to the
  bottom otherwise. The full row width (`visualItemRect` spans every column)
  never decides, so a sidebar narrower than its columns does not scroll.
- Render-quality contracts live in `application/render_quality.py`. The
  interactive PDF baseline, raster native-pixel scale, and constrained-render
  safety floor are distinct concepts; Plan View, overlay previews, prefetch,
  composites, export rasterization, caches, and 3D page textures reuse those
  values without treating the safety floor as ordinary low quality. Zoom-based
  high-resolution rendering remains a separate dynamic policy. Raster prefetch
  admission uses native source pixel dimensions, not plan point geometry.
  The 3D plan presets (`PlanTextureQuality`) are separate again: a base pixel
  limit, a tile GPU budget and a finest tile scale per Options choice.
- PDF export requests snapshot their authoritative page, takeoff, condition,
  annotation, page-area, and display-mode state on the Qt thread after the
  destination is chosen. Export workers must not read live project entities.
- Non-rasterized PDF export uses a canonical unrotated output page. The native
  writer resolves inherited MediaBox, CropBox, UserUnit, and Rotate geometry,
  places the source page as vector content, and applies user rotation and flips
  exactly once to that content, source-PDF annotation appearances and subtype
  geometry, and exported OST annotations. Do not add annotation-specific
  offsets or separate page-transform paths. Native source placement and
  annotation conversion share `common/page_transform.hpp`;
  `PageExportData` requires explicit canonical dimensions, and non-blank pages
  also require a source path and explicit pre-rotation source dimensions.
- PDF export of a page with a visible Overlay is vector, not a picture. When
  the Overlay shows with the drawing (Both), or alone outside its full-page
  rect, `PDFExporter._configure_layered_background` passes the overlay PDF
  page, its displayed size and `overlay_placement_matrix`
  (`exporters/overlay_composite.py`, the on-screen translate, rotate+deskew,
  scale order) to `ost_pdf_writer`, which draws each drawing as an isolated
  transparency-group form in an optional-content layer named after the
  Original/Overlay display modes. In Both mode each layer is tinted with the
  Overlay Pages recipe: white backdrop, `/Saturation` white fill (gray), then
  `/Screen` with the layer color, so black ink takes the layer color, gray ink a
  lighter shade and white stays white. `COMPARE_BASE_LAYER_RGB` is red
  (255, 0, 0), `COMPARE_OVERLAY_LAYER_RGB` blue (0, 0, 255), and the overlay
  layer is drawn over the base with `COMPARE_OVERLAY_BLEND_MODE` (`Darken`), so
  ink in both drawings prints black. Overlay alone stays untinted. Text stays
  searchable, embedded images keep their encoding and are tinted by the same
  blend, and source-page markups are flattened into their layer. TIFF drawings
  enter as one image PDF at native size (capped at `_RASTER_LAYER_MAX_POINTS`).
  A missing, damaged or password-protected overlay stops the export with the
  plain overlay message. If the native merge refuses the layered pages, the
  exporter logs one WARNING, rebuilds only those pages with the old picture
  chain (`_configure_raster_page_background`, composite at the interactive PDF
  scale) and adds one notice per page to the success message through
  `ExportResultDto.warnings`; never fall back silently. No new dependency: the
  recipe uses the QPDF already in `ost_pdf_writer`, so changing it needs that
  module rebuilt.

### Persistence

- JSON state lives under `~/.ost_visualizer/`.
- Durable preferences belong in `config.json`.
- Default export file names take the bid part from
  `domain/services/file_names.bid_name_for_filename` (blank gives "Bid", a
  Windows device name gets an underscore: `CON_.ost`) and the page part from
  `page_name_for_filename` (blank gives "Page"); other page names go through
  `sanitize_filename`.
- Options > Export > Condition Names (`Config.ost_osp_export_drop_condition_elevation`
  and `Config.csv_export_drop_condition_elevation`, both default off) drop the
  elevation suffix (the last explicit `@T`/`@B` marker plus a valid elevation, raw or
  XML-escaped; legacy ` @ 12"` text and earlier markers are kept)
  from condition names only in OST/OSP and Summary CSV exports, through
  `domain/services/elevation.strip_elevation_suffix`. Stripping applies to copies at
  export time (`strip_raw_condition_elevations`, the CSV name cell), never to stored
  Conditions or the database; 3D, HTML, PDF and MCP output are unchanged. Names that
  become identical stay separate entries and are listed (three plus a count) in the
  success message. Enabling an option confirms in the Options dialog; loading,
  Reset and disabling never prompt.
- Elevation text signs: `infrastructure/parsers/position_parser.py` reads a leading minus,
  attached or separated by spaces, as the sign of the whole value. Imperial `-5' 6"` and
  `- 5' 6"` are -66 in; metric `-1m 20cm` and `- 1m 20cm` are -120 cm (a minus before the
  meters negates meters plus centimeters; `1m -20cm` stays 80 cm and `-1m -20cm` stays
  -120 cm). `convert_elevation_in_name` rounds centimeters to two decimals before the
  whole-number check, so `1cm` converts to `1 cm`, not `1.00 cm`. Feet-only text such as
  a trailing `5'` is whole feet for every reader; `2cm 4m` keeps its previous handling.
- Every item of every toolbar is always visible: there is no per-item visibility
  setting. The user hides whole toolbars only, through View > Toolbars and the
  grip menu, which the dock layout stores. Do not hide the action of a single
  toolbar item to express permission or state; disable the shared QAction.
  Overflow widgets come from `add_overflow_widget` and use the canonical shared
  QAction or source widget.
- `config.json` has no version marker. `Config.from_dict` reads only the keys it
  knows, and a save writes only the current fields, so removing a setting needs
  no migration: the old key is ignored and disappears with the next save
  (`tests/integration/preferences/test_old_config_files.py`).
- Failed Options saves restore the previous Config snapshot without publishing
  success, so the existing draft and reset flows can retry persistence.
- Docking: each main tab page (Projects, Takeoff, Summary) holds one `DockHost`
  (`presentation/components/dock_host.py`), a thin adapter over the C++ module
  `ost_dock` (`cpp_extensions/src/dock/`). Do not use QDockWidget or
  `QMainWindow.addToolBar` for anything inside a tab; only the Main toolbar
  stays in the main window (`ContentToolBar`, which keeps a toolbar of a
  `QMainWindow` as wide as its buttons and paints it like the dock
  toolbars). `layout_model` is the single source of the layout
  and has no Qt; the widgets only project it, synchronously, without timers.
  Every item keeps one home slot; floating and hidden at the edge are modes on
  top of it, so docking again is exact. A drag changes nothing before the
  release, and Escape, a lost button, a dialog or a hidden tab ends it.
  Floats, slide-outs and drop indicators are top-level windows, because the
  native 3D view would cover child widgets. Colors come from the palette only.
- Add a dock item: put its key and text in `presentation/utils/dock_items.py`
  (the View menu, the grip menu and the state getters follow `DOCK_TOOLBARS`),
  call `DockHost.add_toolbar` or `add_panel` in `ComponentBuilder` before
  `remember_default_layout`, and give a wide widget a vertical form through
  `QToolBar.orientationChanged` (combos: `fit_combo_to_orientation`). Never
  reuse a key: saved layouts use it. Renaming one needs a higher
  `WorkspaceState.CURRENT_SCHEMA_VERSION` and a step in `workspace_state.py`
  like `_RENAMED_TOOLBARS`, which renames the ids in older files silently.
  Toolbar names follow the reference application: Main, Navigation, View,
  Tools, Annotation, Zoom, Settings, Overlay, Takeoff Tools. Add a toolbar to
  `tests/integration/docking/test_takeoff_toolbars.py` and a panel to
  `tests/integration/docking/test_sidebar_panels.py`. After a change to the
  docking code, also run a few thousand seeds of `test_dock_hunt` and
  `test_sidebar_panel_hunt` (`python -B -m <module> <first> <last>`).
- Dock layouts are saved per tab under `dock_layouts` in `workspace_state.json`
  as the versioned text of the model (`LAYOUT_VERSION` in `layout_model.hpp`;
  raise it when the format changes). The host is the only source of a dock
  toolbar's visibility. A layout that cannot be read, or a main-window state Qt
  refuses, copies the whole file byte for byte to
  `workspace_state.unreadable-<hash>.json`, logs one WARNING that names the
  copy, and that part starts with its default. View > Toolbars > Reset Layout
  (`MainWindow.reset_dock_layout`) returns every tab to its default and must
  always work.
- Qt's offscreen plugin crashes when a main window is destroyed after a second
  top-level window of it was painted (the Windows plugin does not), so a test
  that floats an item calls `reset_layout()` before its window goes away. With
  the native 3D view in the window also set `AA_DontCreateNativeWidgetSiblings`
  for the test (see `SidebarPanelCase`).
- Restorable workspace shell state belongs in `workspace_state.json`.
  Detached-window capture preserves the previous geometry/state while the window
  is hidden, including initial Page loading. Capture visible geometry/state
  changes in memory immediately, including Close before layout teardown and
  manager removal, independently of the disk-save debounce. Main hides detached
  windows before shutdown flush, so hiding must retain the latest user changes.
  Annotation and View share the Page-ready/timeout show boundary and
  Qt's `restoreGeometry()` screen, normal-geometry, and window-state restoration;
  do not apply a second frame-to-client geometry clamp after Qt restores state.
  Consume the initial show request before applying native state, so late Page
  readiness cannot re-show a window hidden for shutdown or reapply old geometry.
- Resizable application-dialog dimensions and maximized state belong in the semantic
  `WorkspaceState.dialog_sizes` and `WorkspaceState.dialog_maximized` maps under
  stable presentation-owned keys. Restored normal sizes are bounded to the
  available screen, and dialogs reopen in their saved maximized or windowed
  state. Cover Sheet derives its first size from the current layout; Condition
  Types, Employees, Layers, Open Files, Bid Areas, Job Statuses, and Payroll
  Classes use their configured initial sizes. Do not store these values in
  QSettings or as opaque Qt geometry. Standard Qt dialogs retain their native
  sizing behavior and are not brought into this application-dialog policy.
- The Pan sidebar is a mini-map of only the Main plan view, hidden by default, that
  pans with `centerOn`
  only once the view state is stable (showing the view's read-only predicted camera
  while the view is hidden and loading), never changes zoom or writes a Page's
  `zoom_fac`/`current_x`/`current_y`, and sets its open/closed hand cursors on its
  own widget only.
- The Pan, Conditions and Layers sidebars are dock panels (`SIDEBAR_PANELS` in
  `dock_items.py`) of the Takeoff tab, stacked in that order on the left by
  default. The dock layout alone stores their place, sizes and visibility;
  `MainWindow` reads and sets it through the host, and
  `item_visibility_changed` keeps the shared toggle actions (View menu, View
  toolbar, grip menu) in step. A panel keeps its length in pixels; of the shown
  panels in an area, the one with the highest `stretch` (Conditions, then
  Layers, then Pan) takes the rest, and dragging a splitter never overwrites
  the stored length of a panel that only fills the rest. `least_width` keeps a
  column at 320 or wider; a column never takes the room the opposite column or
  the central view needs. Never call `show()`, `hide()` or `setVisible()` on
  the content of a panel. The strip above a panel (`TitleBar`) draws no name,
  docked, floating or slid out. The panel label is its accessible name, the title
  of the frameless floating window (never drawn), the tab of panels that share a
  space, the edge button of a hidden panel and the menu entry.
- Only a floating panel can be resized (`FloatWindow`, 5 px border). `resize_edges`
  and `float_cursor` in `dock_widgets.cpp` alone decide where a press resizes and
  which cursor shows there; `FloatWindow::updateCursor` applies them when the
  pointer enters or moves and when a resize ends. A child widget without a cursor
  shows that of its parent, and Qt sends no leave event when the pointer moves
  onto a child, so a floating `StackWidget` sets the arrow for the strip and the
  content. `tests/integration/docking/test_float_cursor.py` covers it; run its
  native tests one per process with `QT_QPA_PLATFORM=windows` and leave the mouse
  alone meanwhile.
- A floating or slid-out panel is a tool window of the dock host. Code that asks
  which window owns the focus must treat it as the main window
  (`DockHost.owns_window`, see `resolve_current_area_selection_context`).
- Files before schema version five kept the sidebars in `takeoff_workspace`
  (three visibility flags, `takeoff_splitter_sizes`, `left_splitter_sizes`,
  `left_column_pan_first_sizes`). `SavedSidebars` carries them to
  `WorkspaceStateCoordinator._restore_saved_sidebars`, which puts them into the
  restored or default layout once; a missing or unusable value keeps the
  default. A save before that writes them back with version four.
- `ost_pdf.PDFRenderer` keeps the two most recently loaded PDFium pages per
  instance (`page_loads()` counts real loads); render, frame, info, size, path
  and text calls on the same page reuse the parsed page instead of calling
  `FPDF_LoadPage` again, which costs about 100 ms on dense sheets. Renderers
  stay per thread under `pdfium_lock`, and `open`/`close` release the pages.
  Do not reintroduce per-call page loading. Plan View keeps one visible frame
  plus overscan rather than tiles: with page reuse a tile still costs several
  milliseconds per call, so tiling only pays off with incremental pan rendering.
- Zoomed in, Plan View paints only what is on screen. When the opaque visible
  frame (viewport plus overscan, rendered off the UI thread, stale results
  dropped by request id) covers the whole viewport, the whole-page picture of
  the same layer skips painting on that viewport only: `_background_item` under
  a base or composite frame, `_overlay_items` under an Overlay-mode overlay PDF
  frame, never in Both mode with overlay PDF frames, which lie over the base.
  The items stay visible, so scene renders such as the Pan thumbnail still draw
  them and the scene does not change (`set_covered_widget`, `paints_on` in
  `graphics_items.py`). The check runs before every viewport paint
  (`PageLoaderMixin.viewportEvent`), so a pan or zoom out past the frame paints
  the whole-page picture again in the same paint, and the picture at rest does
  not change (`tests/integration/rendering/test_overlay_zoom_painting.py`).
  The Overlay-mode PDF frame is placed with the overlay's exact page size in
  points (`LoadStrategy.overlay_pdf_width_pts`/`overlay_pdf_height_pts`, read
  by the load strategy),
  never a size inferred from the whole-page bitmap: PDFium rounds a whole-page
  render to whole pixels and stretches the page into them while frames render
  at the exact scale, so an inferred size shifted the frame by up to about 5
  device pixels at 1600 percent.
  Repainting a rotated whole-page overlay pixmap under the frame made high zoom
  slow, worst on high-DPI screens. The
  Move and Align Overlay Image previews render both drawings within the
  whole-page budget (`PageCache.BASE_RASTER_MAX_PIXELS`, 20 MP), never at the
  full interactive scale. That budget is for pictures above their native scale: a
  scan is drawn at native scale as long as its picture, counted at 72 dpi, fits the
  limit of one cached picture (96 MB); a larger one is reduced and stretched over
  the paper, so the drawn size is always the native size. "Disable high resolution
  images" never enlarges a scan. The preview of a scan spans the page width in the
  scan's own shape and is requested at the native scan scale, never at the
  overlay's raster scale. The whole-page pictures are built for the placement
  in `_current_render_identity`; the overlay writes change the page's
  placement before the view is told (the projection runs only when the write
  completes, later on SQL Server or a queued write), so before a zoom or pan
  renders a new frame `_update_tile_coverage` compares the page's overlay
  rect, rotation, deskew and units with that identity (`_loaded_overlay_placement_is_stale`) and reloads the
  page visuals when it differs. Without this the sharp frame showed the new
  placement at the current zoom while zooming out showed the old one.
- PDFium is not thread safe, even across documents, so `ost_pdf` serializes
  every PDFium call itself: init/shutdown, `open`, `close` (including the
  destructor of a renderer that was never closed) and every page, text, path
  and render method take one process-wide recursive mutex. It is a leaf lock:
  methods take it with the GIL released (only the destructor, which locks only
  while a document is still open, and library init/shutdown wait with the GIL
  held), and it is never held while running Python or acquiring another lock,
  so it always nests inside Python `pdfium_lock`, which stays the coarse
  open-read-close lock for Plan View, snap and AI takeoff. Callers outside
  those, such as `get_pdf_page_sizes` on the Cover Sheet thread pool and the
  MCP `NativePdfMetadataProvider`, rely on the native lock alone.
  Process-exit cleanup skips `FPDF_DestroyLibrary` when a killed thread still
  owns the lock. `ost_pdf.pdfium_entry_counts()` returns
  (entries, unlocked entries); `tests/integration/native/test_pdfium_lock_coverage.py`
  requires every path to keep the unlocked count at 0. Do not add a PDFium
  call outside a guarded method.
- PDF snap vectors are read on the rendering worker through
  `PDFRenderingService.run_job_async`: the GUI thread captures an immutable
  `PdfSnapSource` (cache key, source layer, fallback size, overlay rectangle and
  rotation, point-to-OST scale), and `build_pdf_snap_index` opens its own
  renderer under `pdfium_lock`, maps the segments and builds the native
  `SnapIndex` (whose `build` releases the GIL). Until the result arrives PDF
  line snapping reports no hit; a result is accepted only for the current
  request key, and `clear()` cancels a pending read. A failed read installs an
  empty index that queries never retry; the next invalidation retries it once.
  The index is reused while `_pdf_snap_cache_key()` is unchanged, so takeoff
  edits only rebuild the takeoff index. Line snaps query with intersections: a
  crossing of two non-tiny segments within the radius outranks endpoint,
  midpoint and perpendicular hits. Segments are paired nearest first and the
  search stops once no later pair can be nearer, within 32,768 pairs. Crossings
  within a float-aware tolerance of any segment end stay an `ENDPOINT`, and
  lines meeting at under about 0.06 degrees never cross. `last_candidate_count()`
  and `last_intersection_pairs()` are the deterministic work counters.
- PySide holds the GIL for each QImage/QPainter call, so Plan View render workers
  must not run one native pixel operation over a whole large frame: conversion,
  copy, invert, bitonal, tint and overlay crops use `presentation/visualization/utils/image_bands.py`,
  which caps each call at `BAND_PIXELS` so the GUI thread keeps running.
  The tint maps the grayscale through a 256-entry colour table that
  `ost_image.tint_grayscale` builds once (`mapped_through_color_table`); never
  run the native tint over a frame, because it holds the GIL for the whole call
  (a 38.9 MP scan blocked the UI for 50 to 95 ms when Align Overlay Image started).
- Font and color creation defaults plus the live inactive-object color belong to
  `Config` in `config.json`. Workspace annotation styles retain only alignment
  and unrelated tool defaults; explicit font and color columns on existing
  annotations and takeoffs remain authoritative. Do not mirror these settings
  into QSettings, the On-Screen Takeoff registry, or another JSON store.
- User-adjustable table and tree headers use semantic view and column IDs in
  `WorkspaceState.header_layouts`; do not add Qt opaque header blobs, QSettings,
  or per-dialog layout stores. Restore only after canonical columns exist, and
  reconcile saved semantic keys across added or removed columns instead of
  applying visual indexes to changed models. Duplicate, corrupt, or wholly
  unusable orders reset only that header layout. Restoration and model/schema
  rebuilds must not write their programmatic changes back as user preferences.
  Header-owning views require the workspace-state aggregate at construction;
  production callers must not silently fall back to nonpersistent headers.
- New JSON persistence should use `JsonRepositoryBase` for atomic writes.
- License machine identity uses only the canonical HWID v1 implementation. Read
  the SMBIOS System UUID through `GetSystemFirmwareTable`, normalize it as a UUID,
  and pin its source in the machine-scoped ProgramData identity record. A machine
  with a definitively unusable firmware UUID may pin one installation UUID there;
  a transient firmware or persistence failure must fail explicitly and must not
  select or regenerate another source. The unsupported per-user `install_id.txt`
  never participates. HWID v1 is `v1:` plus the complete uppercase SHA-256 digest,
  calculated from `OST_VISUALIZER_HWID|v1|<source>|<normalized_uuid>`, and
  license caches must carry the matching explicit HWID version.
  Concurrent first-run readers may observe the identity file missing before a
  competing startup creates it and its initialized marker. If the marker is then
  present, reread the record once before reporting a lost pin; a still-missing or
  invalid record remains an explicit failure, never permission to regenerate it.
- License activation requests require one versioned `activation_identity`
  object containing the Windows SAM-compatible account name, NetBIOS computer
  name, and the computer's domain/workgroup join type and name. Collect it only
  through the canonical Windows provider, keep it separate from HWID generation
  and signature inputs, and do not send an older payload without it. These
  client-reported fields are activation audit context, not trusted authorization
  claims or stable machine identity.
- Saved databases use stable backend-aware descriptors in `file_state.json`.
  SQL passwords belong only in Windows Credential Manager; never place them in
  JSON, logs, exception text, labels, command lines, snapshots, or `repr` output.
- `BidLegends.Position` stores a Legends XML blob, not a semicolon coordinate
  list. Page calibration rescales only Legends/Legend dX and dY attributes,
  preserving IDs, fonts, visibility, and extension metadata. Malformed Legend
  XML rejects the scale write. Annotation rotation slots follow the domain position
  contract (Ink first, Text index four, otherwise an odd trailing value); calibration
  preserves their precision. Annotation undo/redo snapshots and insert/paste/delete
  replay use that same rotation-slot contract when adapting to current calibration.
  Coordinate serialization uses three decimal places,
  not six significant digits. Curved Takeoff offsets remain scalable lengths.
- MDB `BidPages.OverlayRect` uses the page's calibrated OST coordinate space:
  units per sheet inch are `ScaleFactor2 / ScaleFactor1`. Its four numbers are two
  corners in unturned page coordinates: the corner shown at the top left, then the
  one shown at the bottom right. Confirmed with On-Screen Takeoff: an unturned
  page, and the first corner on a page flipped horizontally, for an overlay reset
  and moved in our app. Inferred, not proven, until the owner has tested it with
  On-Screen Takeoff: every turned page (90 is read from one untouched row), other
  flips, and an overlay with an angle on a turned page.
  We write the first corner to `OverlayOffsetX/Y` too; On-Screen Takeoff does not
  always keep them equal, so never read the position from them. Only
  `overlay_rect.py` knows this
  format; `Page.overlay_rect` is always position and size on the unturned page.
  Everything that draws, moves, aligns or snaps to the overlay works on
  `Page.overlay_frame()`, the unturned and unmirrored page, and the plan view turns
  and mirrors the finished result with the page. The PDF export uses an overlay file
  directly only when it covers the exported page, which has the size of the drawing
  file and not the stored size, and has its proportions; otherwise it is placed by
  its rect. When the drawing file has another size than the stored page, the overlay
  keeps its stored place and size in points: `CompositeRenderer._drawing_size_pts`
  gives the drawing's size, and `PageLoaderMixin._overlay_scene_transform` turns
  about the shown page (`_page_scene_size`), like the takeoffs. The native 3D plane
  follows the same rule (`NativePageImagePlaneProvider`): Original and Show Both take
  the drawing's own size, Overlay alone the stored page size, and the drawing keeps
  its place on a turned or flipped sheet. `page_width` and `page_height` of
  `PageVisualizationMetadataService` stay unturned: only the HTML export uses them,
  and it turns neither the drawing nor the takeoffs yet.
  The PDF export never drops a selected page because of its stored size:
  `PDFExporter._refuse_pages_without_a_size` stops before anything is written and
  names every page with a stored width or height of 0 whose drawing is not a PDF; a
  PDF drawing gives the size. With Show Both, an overlay without a size or on a page
  without a valid scale is left out with a warning (`left_out_overlays`). A scan
  keeps its own proportions, and picture pages use
  `QPageSize.SizeMatchPolicy.ExactMatch`, because the default policy snaps to a paper
  size within about 3 points and moves the scan.
  An overlay shown alone that cannot be read or placed (page
  without a valid scale, angle without a stored size) stops the export with a
  message (`_overlay_is_unusable`). An overlay shown alone that can be placed but lies
  completely outside the page gives a blank PDF page without a message, as the plan
  shows it: keep this. The overlay turns with the page;
  On-Screen Takeoff draws it upright and stretched, and unflipped on a flipped
  page, which is deliberately not
  copied. Page view state
  remains a separate 96-unit coordinate space: its center runs along the unturned,
  unmirrored page, as On-Screen Takeoff stores it, and Plan View converts it through
  the page transform when saving and loading (confirmed with On-Screen Takeoff for a
  page turned 90 degrees; 180, 270 and mirrored pages follow the same rule).
  Overlay loading, rendering,
  movement, scale changes, and saving must use the page calibration directly,
  without PDF-, creator-, or record-format detection. Invalid or non-positive
  page calibration values produce no overlay geometry and must be rejected by
  overlay write paths rather than replaced with another coordinate basis.
  Replacing an overlay resets its prior rectangle, offsets, rotation, deskew,
  and resized state. Removing it clears that same complete overlay-owned state
  and makes the original image the authoritative page display mode.
- The `overlay_rect.py` storage helpers raise `ValueError` for every unusable number, including an int too large for `float()` (`OverflowError` becomes 'OverlayRect values must be numeric' in the rect validator and 'Page dimensions must be finite' in `full_page_overlay_rect`); an unexpected error from `__float__` still propagates. Known gaps (owner decisions open): `overlay_units_per_sheet_inch` still leaks `OverflowError` for huge scale factors, and `full_page_overlay_rect` with a `None` or non-numeric page dimension raises a raw `TypeError`/`ValueError` (pinned as a characterization).
- Align Overlay Image (Overlay toolbar; `domain/services/overlay_alignment.py`, Plan View `components/overlay_align_mode.py`): the user picks up to three pairs, a point on the overlay, then the same point on the drawing, with numbered markers, a magnifier and the usual takeoff and PDF line snapping. The magnifier enlarges the pixels already on screen around the cursor (`_overlay_align_magnifier_source`: `viewport().render` of a 32-pixel region at the device pixel ratio, without child widgets) and does nothing while the view is hidden; never draw it with `QGraphicsView.render`, which re-renders every item at the magnifier scale and rebuilt the device cache of the whole-page pictures on each mouse move (about 2 s per move at 100 percent, over a minute at 400 percent, 5.6 GB peak memory). One pair moves the overlay; two pairs solve move, rotation and uniform scale exactly; three pairs fit move, rotation and separate width and height scales by least squares. There is no shear: the stored placement cannot hold one, so a skew shows as the "Average error", given in real inches on the page scale (`alignment_error_inches`). `solve_overlay_alignment` rejects (`AlignmentRejection`) points closer than 9 pt, three points in a line, a mirrored pick order (checked before the fit, which alone would accept a mirror with a large error), points outside the page or the overlay (0.5 pt tolerance), and a scale change outside 0.05 to 20 or an aspect change beyond 2. A rejected drawing point drops its whole pair and keeps the last good preview; the message shows in the banner. Dialogs come only after Enter, through the error helper: a validation warning when no pair is complete, a warning when the save fails or is queued. The result is stored in the existing columns, with no schema change and no migration: `OverlayRect` in calibrated units, `OverlayRotation` in radians as the solved angle minus the page's overlay deskew (which is kept), `OverlayResized` set when the size changed, `OverlayOffsetX`/`OverlayOffsetY` kept at the rect origin and `DeskewRotationOverlay` written with the rest; older placements load unchanged. Enter saves through `PlanViewActionHandler.save_current_page_overlay_placement` (feature `EDIT_PAGE_SETTINGS`, deferred queue kind `overlay_placement`, one undo step labelled Align Overlay Image), and once the view has taken the new placement its `overlay_placement_changed` signal (also sent by Move Overlay Image) makes the handler publish `PAGE_METADATA_CHANGED` with `changed_fields=("overlay_placement",)` so detached windows redraw; never publish it from inside the save handler, the view still shows the old placement then. Reset Overlay Image (next to Align Overlay Image, no shortcut) puts the overlay back exactly where adding it put it: `initial_overlay_placement` in `domain/entities/overlay.py`, which the add flow (`replacement_overlay_storage_values`) also uses, gives the page rect from the stored sheet width and height in inches (not rotated, so an overlay of another size or rotation is stretched to the page, as when added), with rotation, resize flag and overlay deskew at zero. It ends an open Move or Align first, saves one undo step labelled Reset Overlay Image through the same placement save, does nothing and adds no undo step when the overlay is already there (`overlay_is_at_initial_placement`), and is refused silently on a locked bid. The action is enabled whenever the page can be edited and has an overlay and a valid scale, also for an overlay without a stored size, which Move and Align refuse. A remote change to the page's overlay changes the render identity, reloads the page and cancels an open alignment; the align flow is not a remote-refresh blocker. The composite, PDF export and print draw the overlay with the same `overlay_placement_matrix` (`tests/integration/rendering/test_overlay_alignment_agreement.py`). Keys: Enter and keypad Enter apply, Backspace removes the last point, Escape cancels (`KEY_APPLY_OVERLAY_ALIGNMENT`, `KEY_APPLY_OVERLAY_ALIGNMENT_KEYPAD`, `KEY_REMOVE_ALIGNMENT_POINT`, context Aligning overlay). The C# BB reference's auto-align (closed native matcher, unreliable once rotation or scale differ), threshold recolor (tints scanned paper noise solid) and markup delete (the visualizer's flatten keeps the source) were evaluated and not ported.
- Overlay toolbar order: Select Overlay Image, Remove Overlay Image, Move, Align, Reset. Select and Remove are the toolbar twins of the Image menu's Select Overlay Image and Remove Overlay Image: they call `UIEventCoordinator.select_overlay_image` and `remove_overlay_image` (the dialog is `overlay_context_menu.select_overlay_image_path`, the same `QFileDialog.getOpenFileName` and `IMAGE_FILE_FILTER` as the Cover Sheet overlay column), and `ToolbarStateCoordinator` enables both on the active page in the 2D view with page-settings access, Remove only when that page has an overlay path. The filter offers PDF and TIFF; the page renderer refuses other image types. The menu items keep no icon.
- Bid Areas form a same-bid acyclic forest. MDB/SQL reconstruction, area saves,
  Duplicate Bid, and OST/OSP import reject missing, cross-bid, or cyclic area
  parents before mutation; zero-valued parents normalize to the root. Legacy
  schemas without `BidAreas.ParentUID` remain
  writable only for flat area changes. Page deletion clears surviving same-bid
  `MasterPageUID` and comment-parent references whose targets are deleted.
  Deleting takeoffs directly, through Page deletion, or through Condition
  deletion clears every surviving same-bid takeoff self-reference, including
  parent, typical-group, typical-page, and typical-group-marker links.
- Annotation insertion validates the required Page, every persisted optional
  Layer, and every positive Hotlink target against the exact target bid before
  allocating identities. Annotation creation resolves its writable default from
  that Bid's owned Layer rows, not the sidebar's cross-Bid template/visibility
  list. Without an owned Annotation Layer, retain the existing optional unassigned
  Layer contract. Explicit Layer references are never remapped by persistence.
  Unassigned annotations follow the Annotation display Layer for visibility only:
  initial Bid loading, local insertion, and remote hydration use the domain visibility
  projection without assigning its UID. Existing Plan items reproject that authoritative
  visibility on Layer changes, including hide/show and selection eligibility.
  MDB ownership rejection returns a failed mutation only after transaction rollback;
  failed annotation placement must not add model or undo state.
  OST/OSP import discards same-Bid Named Views referencing absent Pages and their
  targeting Hotlinks, matching original OST import. Normalize only when those
  absent-Page references are the remaining integrity issues; malformed/duplicate
  identities, foreign ownership, and unrelated broken references still reject.
  Runtime validation remains strict.
  Named View deletion is one atomic dependency batch:
  every targeting Hotlink must be included, while Page deletion owns the
  automatic Named View/Hotlink cascade. Direct, Page, Condition, and Bid-level
  takeoff deletion all remove line, arrow, and dimension companions linked
  through either takeoff endpoint. Condition deletion also owns
  `BidConditionUser` cleanup. Page-area selection requires its Area to belong to
  the Page's bid. Deleting a Project clears both current ownership and deleted-
  bid restore references; moving a bid with an original-project value validates
  both Project identities before mutation.
- MDB and SQL bid duplication remap layer foreign keys through the shared
  `LAYER_REFERENCE_TABLES` contract. Tables such as takeoffs, dimensions,
  arrows, annotation lines, ink, and legends do not own `BidLayerUID`; takeoffs
  inherit their layer through their condition, and layerless annotation tables
  project to the canonical annotation layer.
- `BID_RELATIONSHIPS` is the complete bid ownership/reference catalog used by
  duplication; `RAW_BID_RELATIONSHIPS` is its OST/OSP import/export subset.
  Duplicate Bid regenerates each copied entity GUID and copies each table once.
  Folder parent graphs must be acyclic during hierarchy/Cover Sheet
  reconstruction, Duplicate Bid, and OST/OSP import. Ordinary MDB loading keeps
  the established missing- or cross-bid-parent fallback at the root, but new
  folder and page assignments must resolve to the exact target bid before any
  mutation. Access UID allocation for authoritative owners must reserve IDs
  still named by canonical inbound references; otherwise a dangling row
  can acquire an unrelated newly created owner after reload. This applies to
  global master-data creation and import as well as bid-owned entities. SQL
  identity allocation remains database-generated and must not run the Access
  inbound-reference `MAX(UID)` scan. A requested Condition- or Page-folder
  parent requires the corresponding optional `ParentUID` column, and any Page
  folder creation requires the folder table; reject unsupported hierarchy
  writes before changing Bid data while retaining flat root-folder writes.
  Employee saves validate every non-null Pay Class reference for the complete
  batch before the first mutation.
  `BidSettings` is an optional singular row per bid; readers, writers, imports,
  exports, and duplication reject multiple rows instead of choosing or updating
  them arbitrarily. Known page-based Cover Sheet selection identity is remapped
  through the duplicated page graph; a missing known page target is cleared in
  the duplicate, and page deletion clears it without touching other selector
  types. A duplicate receives a fresh creation time.
  Cover Sheet picker results retain their typed UID across refresh and must not
  re-resolve by display name.
  When the table exists, global `Settings` is a zero-or-one compatibility
  record. All readers and bid number allocators reject duplicate rows; a present
  but empty Settings table is initialized on the first successful allocation, and
  allocation persistence failure aborts the owning mutation. A legacy database
  without `Settings.NextBidNo` remains readable, but bid creation, import, and
  duplication must reject it instead of allocating an undurable default number.
  `BidPageSettings` may contain multiple inactive rows, but only one positive
  selected row per page is canonical; blank, `0` and the importer's `NULL`
  page UIDs are one no-page group. Preserve inactive rows when changing or
  clearing the page filter, and use precedence `BidAreaSelected DESC, UID DESC`
  during reconstruction, import, duplication, and malformed-row normalization.
  Page, Condition, and area deletion catalogs must stay aligned with the same
  schema relationships and remove or clear all ancillary dependents before
  deleting the owner; SQL and Access share this application-level contract.
  `BidTakeoffTotals`, `BidLaborCostCodeTotals`, and
  `BidTypicalGroupTotals` are derived calculation snapshots. Duplicate
  Bid preserves valid rows for compatibility, but omits a source total row when
  any of its bid-owned references is dangling; stale totals must not block the
  authoritative Bid graph or become retargeted through destination UID reuse.

### Database backends

- Explicit MDB refresh closes both cached read and write handles for the target
  path before reparsing, so a replaced file cannot leave reads and writes bound
  to different Access file instances. A handle that fails to close remains owned
  by the connection manager and the failure stays explicit so cleanup can retry;
  partial cleanup must not drop the only reference to that handle.
  Compact/Repair reserves the MDB and closes cached handles before capturing its
  source signature: ACE may finalize bytes and timestamps during writer close.
  Preserve physical file identity across that close, retain the reservation through
  confirmation and preparation, and release it on cancellation or failure. Worker
  preparation and replacement validate the captured source and exact loaded owner;
  never recapture an external replacement as the maintenance target.
  Every outermost Access write lease opens a new connection before it closes the
  earlier one (`_renewed_write_connection`), because a kept connection can show
  pages up to about 5 seconds old; nested leases keep the connection.
  Authoritative post-write reload is a different lifecycle transition: it keeps
  that known database incarnation and reuses the shared serialized reader/writer
  handles. Do not route routine mutation completion through explicit refresh;
  ACE can retain process-level client tasks even after closed ODBC connections.
  Access `08004`/`-1036` connection exhaustion is a failed-before-commit result,
  is never retried blindly, and presentation owns its single user-visible error.
  A successful rollback permits reuse after a statement/schema error only while
  the handle passes the connection health probe. Connection-class errors, failed
  rollback, and failed cursor cleanup mark only that physical handle unhealthy;
  a failed close remains owned and must be retried before the handle can be used
  again. A failed cursor cleanup, connection-class error, failed rollback, or
  failed health probe inside a nested lease of the shared handle condemns it at
  once (no further nested lease) but closes it once, when the outermost lease
  ends; a failed close is never attempted a second time in the same release.
  Cache and path-lock identity is absolute and Windows
  case-normalized.

- Interrupt policy for writes (KeyboardInterrupt, SystemExit and any other non-`Exception` `BaseException`): `MdbWriter._connection` (outermost depth) and `SqlProjectWriter._execute_mutation_transaction` roll the transaction back and re-raise the ORIGINAL; a secondary error from the rollback (or from the SQL session-context clear) is logged with the real type name and never replaces it, while a new interrupt raised during cleanup still propagates. A nested MDB lease records the interrupt as the transaction error (first failure wins), so a swallowed interrupt still discards every write. `ConnectionWrapper.rollback` sets `rollback_failed` for a driver error or any interrupted rollback and the manager then evicts that physical handle, so an interrupted write cannot be committed by a later transaction; a rollback error of the borrowed-writer read lease is logged, not raised, while an interrupt is in flight. An interrupt during `lease.commit()` in the SQL writer keeps the commit-status-unknown rule (no rollback). `DatabaseCreator` re-raises an interrupt in every phase, closes each resource individually, logs secondary close errors naming the interrupt and discards the partial file. Ordinary exceptions keep their existing handling and log texts. A failed `conn.close()` during eviction (any `Exception`, in `_condemn_failed_lease_connection` and `_release_lease`; decided 2026-12-17) never replaces the error or interrupt in flight: it is logged once as a WARNING naming only the exception type (`CONNECTION_MANAGER_LOG_THE_MDB_CONNECTION_COULD_NOT_BE`), the existing notes stay, and the handle stays pooled and flagged unhealthy, so the next lease retries the close before it opens a new one; an interrupt raised by `close()` itself still propagates.

- Compact/Repair swap window: `_PreparedMdbMaintenance.commit()` arms `_swap_in_progress` BEFORE the swap and clears it only after the replacement is verified in place, or when `original.backup` is missing or was renamed back; `close()` keeps the work folder (and `original.backup`) while that flag or `_preserve_recovery` is set, so a second Ctrl-C anywhere inside the interrupt handler cannot delete the only copy of the original. Rule: arm the preserve state before the risky window, not inside the handler that runs after it. `_recover_swap` renames the backup back after an interrupt (a failed rename-back is logged naming the interrupt and the folder is kept); `capture_target`, `prepare`, `compact` and `close` release the lease and the work folder through best-effort cleanups (`_cleanup_after_interrupt`, secondary errors logged) and always re-raise the original interrupt. After a successful rename-back the work folder is deleted, as on any ordinary failure.

- A saved SQL descriptor's `DatabaseGuid` is the logical database identity.
  Exactly one `DatabaseMetadata` row for OST Visualizer must exist and identify
  the current SQL Server database incarnation. Schema inspection, capability
  checks, workspace identity, mutation logging, and collaboration startup use
  that same cardinality and identity predicate before cleanup, journal recovery,
  hydration, or session creation; a database recreated under the same
  server/name is a replacement and requires an explicit re-add.

- Backend selection occurs at the descriptor/adapter registry boundary. Shared
  application and domain workflows use stable database IDs and neutral ports.
- Routed writers must explicitly dispatch every backend-specific inherited
  contract. Access Plan-item preflight uses bid-scoped Access queries, while SQL
  keeps its locked JSON preflight; backend-specific SQL must never be selected
  by Python method resolution alone. Access bulk creation allocates one
  inbound-reference-safe UID range per table and batch. Bulk Page deletion owns
  one bid-scoped preflight and applies each Page, Takeoff, annotation, settings,
  Named View, and folder cleanup relation in bounded UID sets; Cover Sheet must
  reuse that batch owner rather than restarting the cascade for each Page.
  Bid-owned identity preflight and every active bulk delete/update must keep UID
  predicates in the same bounded sets, including master-data cleanup, Condition
  and folder cascades, annotation deletion, Project/Bid operations, and shared
  Page image adjustments. Complete usage and ownership validation still finishes
  before the first write. New master-data and Bid Area batches require distinct,
  nonempty correlation UIDs before allocation; a returned UID map must identify
  every submitted row unambiguously. Forward references among new Bid Areas and
  Cover Sheet Page folders retain input-order UID allocation but insert parents
  before children so Access and FK-enforcing backends reconstruct the same graph.
  Raw bid reads for Page-owned tables without `BidUID`
  resolve ownership through one bid-scoped `BidPages` subquery; do not expand the
  complete Page list into parameters or signal a missing optional column as a
  database error. Schema helpers answer yes or no: `CurrentSqlWriteSchema`
  (`infrastructure/sql/write_schema.py`) `column_exists` and `table_exists`
  return True or False for every table of the v1 model (six v1 tables have no
  `BidUID`: BidPageSettings, BidPercents, BidTimeCards, BidTypAreaCounts, Bids,
  Employees) and raise only for a table outside the model, like the Access
  inspector. The SQL builders (`require_*`, `optional_column`,
  `order_by_existing`, `log_optional_write_skip`) stay strict: SQL never
  substitutes a default or drops a value for a missing column.
  `tests/helpers/sql/sqlite_v1_database.py` runs the real `SqlProjectWriter` and
  `SqlProjectReader` with that helper on a sqlite copy of the v1 tables
  (`tests/integration/sql/test_v1_bid_paths.py`: Delete Bid, Duplicate Bid
  checked against the Access path, bid reads). Permanent Delete Bid records
  only the `bid` DELETE and the `projects_collection` UPDATE: clients drop the
  whole bid when it leaves the hierarchy, so the bid-level marker is enough and
  no child markers are written. In the same transaction, before the feed rows,
  the writer deletes every `ostv.EntityVersions` row whose `BidUID` names a bid
  that no longer exists, except the `bid` rows, which stay as tombstones
  (`_DELETE_ORPHANED_ENTITY_VERSIONS_SQL`); that also removes rows earlier
  deletes left behind. The writer's lock validation refuses a write for content
  of a deleted bid (`bid_missing`, an OPTIMISTIC CONFLICT with
  `WRITER_MESSAGE_THIS_BID_WAS_DELETED_BY_ANOTHER_USER`, so that session
  reloads), a lock of another session inside the bid still refuses the delete
  (`child_owner`), and a session whose open bid is deleted remotely closes it,
  selects the database root and shows that sentence in the status bar
  (`RemoteHierarchyChangedEvent.local_completion` keeps the deleting session
  silent; `test_lock_lifecycle.py` `DeleteBidAcrossSessionsTests`). Bid-wide Page-area selection hydration uses that same set-based
  ownership boundary and applies the canonical selected-row precedence in one
  query rather than once per Page.
  Duplicate Bid remaps relationships from the actual copied rows rather than
  scanning a parent-map Cartesian product, and its table-copy helpers reuse the
  transaction's schema inspector.
- Microsoft Access implementation remains under `infrastructure/mdb`; Microsoft
  SQL Server implementation remains under `infrastructure/sql`. Shared schema
  semantics and explicit adapter routing live under `infrastructure/database`.
- SQL connections and cursors are per-operation leases and must not cross
  threads or escape a transaction. Never retry an uncertain SQL write.
- The only SQL schema is checksummed version 1 in `SQL_SCHEMA_V1`. New databases
  are initialized directly with that complete schema under the canonical
  `sp_getapplock` schema lock. The client contains no previous SQL schema
  definitions, alternate checksums, compatibility aliases, or runtime upgrade
  paths. A database that does not validate exactly as canonical v1 is rejected.
  `SchemaRegistry` remains product data and is not the SQL schema ledger.
- External unversioned and older OST Visualizer SQL databases are not adopted or
  upgraded by the desktop client.
- Five SQL statements use `OUTPUT INSERTED...` without `INTO`:
  `_execute_insert_values`, `create_project` and `_insert_identity_raw` in
  `infrastructure/sql/writer.py`, and `heartbeat` and `renew_lock` in
  `collaboration_store.py`. SQL Server rejects such a statement when its target
  table has an enabled trigger for the same DML action. `SQL_SCHEMA_V1` defines
  no triggers, so client-created databases are unaffected. A database with an
  enabled DML trigger on a written table (INSERT on a `dbo` table, UPDATE on
  `ostv.Sessions` or `ostv.Locks`) is unsupported for writes and collaboration.
  The schema validator intentionally does not reject it: the inspector exposes
  only a trigger's name and parent schema, and non-table objects are not
  validated.
- A SQL `database_id` derived from server, database and login parts (blank
  database GUID, no explicit id) joins them with `|`, so `|` is rejected in new
  database names (`validate_sql_database_name`) and in those parts when
  `DatabaseDescriptor.for_sql_server` derives an id. Saved descriptors and
  GUID-based identities are not re-derived or rejected, and ids never change.
- Presence is informational and separate from locks. SQL write authorization
  must be enforced at the mutation boundary; toolbar/menu state is only a
  projection of the shared capability service. The current bid/page is
  session-local SQL presence; navigation must not overwrite shared bid settings
  or create a durable mutation transaction.
- Collaboration heartbeats update session presence and renew owned leases; they
  must not open a second connection to repeat the complete schema/permission
  probe. Reconnection establishes capability state, and every mutation repeats
  canonical write authorization inside its transaction.
- Normal SQL client/editor users must be explicit members of the built-in
  `db_datareader` and `db_datawriter` database roles. Schema visibility and
  collaboration permissions use the canonical definition in
  `infrastructure/sql/client_permissions.py`; normal clients must not receive
  `db_owner`, schema-ledger mutation, database creation, or server administration.
- Schema creation, validation, adoption, repair, and client-permission setup must
  never remove an existing login from `sysadmin` or `dbcreator`, remove its
  `db_owner` membership, or transfer database ownership away from it. Privilege
  demotion is a separate explicitly authorized administrative operation and is
  permitted only while a different authenticated sysadmin connection has been
  verified against the exact server and remains open until the reduced login
  reconnects successfully; failure must restore the original roles and owner.
- `SqlCollaborationCoordinator` owns SQL sessions, heartbeat, presence, lock
  renewal, polling, checkpoints, reconnect, and shutdown. It runs only for SQL
  descriptors, uses server UTC, drains workers outside the Qt thread on
  unload/shutdown, and crosses `QtCallbackBridge` before EventBus publication or
  UI changes. Cleanup failure is explicit and must not be reported as closed.
  Each connection instance advances a session generation within the database
  runtime; session-derived callbacks and projection barriers must validate both
  runtime and session generations. Trust loss invalidates the exact draft owners,
  while database-wide interaction cancellation belongs to the collaboration-state
  transition so delayed losses cannot cancel work acquired after reconnect.
  The restored (HEALTHY) state, writer-session registration and permission
  re-probe are announced once per session generation, independent of whether a
  remote batch already marked the runtime healthy.
  A worker that ended (session expired, credentials or write permission needed,
  failed open) stays stopped until an explicit `DATABASE_CAPABILITIES_CHANGED`
  re-probe; the coordinator's own state changes never restart it, and re-probe
  restarts follow `reconnect_backoff_seconds` until a HEALTHY session or local close.
  `DATABASE_REFRESHED` (also published after routine reloads, compaction and external
  reconciliation) restarts an ended worker through the same backoff only for a
  recoverable end (an operation-marker lookup blocked by another session's lock, a
  transient failed first open), never a live one; session expiry, credentials,
  permission or schema trust and other errors need an explicit Reconnect or
  credential re-entry.
  A controlled recovery resumes automatically once per attempt
  (`FULL_RECONCILIATION_REQUIRED`). A recovery request that arrives after the
  incident's automatic resume was used (that attempt failed, or a second failure
  arrived while it was starting its session) schedules up to
  `CONTROLLED_RECOVERY_AUTOMATIC_RETRIES` (3) more attempts, each after
  `reconnect_backoff_seconds[n]` (`_dispatch_due_recovery_retry`; the status is
  CONNECTING with `SQL_COLLABORATION_COORDINATOR_MESSAGE_LATEST_CHANGES_NOT_SHOWN_RELOADING_THEM`).
  After the last one the state is RECONCILIATION_REQUIRED with
  `SQL_COLLABORATION_COORDINATOR_MESSAGE_RELOAD_THE_DATABASE_TO_SHOW`, and the
  status bar's "SQL: RELOAD REQUIRED" is clickable (`StatusPanel.reload_requested`
  to `UIEventCoordinator._reload_sql_database`). Every explicit Reload (that
  click, the conflict dialog's Reload, a `DATABASE_REFRESHED`) goes through
  `request_reload`: a recovery that is requested but not ready starts a new
  attempt with a fresh retry budget, so a failed attempt never leaves the worker
  waiting for a resume that every Reload refuses. A Reload while an attempt is
  still pending or running changes nothing. A background recovery request never
  opens a dialog (`_on_full_reconciliation_required` only holds deferred writes
  and resumes), and the session start never replaces a recovery that was
  requested meanwhile with CATCHING_UP (that hid a waiting worker behind
  "SQL: SYNCING"). Each failed projection logs one WARNING
  (`_log_projection_failure`, `SQL_COLLABORATION_COORDINATOR_LOG_SQL_CHANGES_COULD_NOT_BE_SHOWN`):
  its source (local completion, remote batch, session start, completion
  callback), entity types, operations, revision, local revision, the pending
  operation's id and kind ("-" for a remote batch), a cause code
  (`ProjectionFailureCause` in `remote_projection_dtos.py`, noted on the
  `RemoteProjectionBarrier` with `note_failure`, where the first cause wins, or
  derived by `_ProjectionFailure.cause_of`: edit-in-progress,
  session-changed, navigation-changed, page-missing, surface-closed, superseded,
  preparation-error, projection-error, not-applied, malformed-payload,
  unspecified), whether a reload was started, and the exception with its
  traceback; never payloads or names. A
  failure that fails late in a local completion (the plan surface refused the
  projection) records its batch, so the log carries the batch revision instead
  of "-". The same failure arriving again while its reload is pending is not
  logged again (`_DatabaseRuntime.logged_failures`, cleared by each new
  incident). A projection failure no recovery picks up any more still logs
  once.
  Deferred projection (the user's own completion included): an edit in
  progress on a plan surface (`has_active_remote_projection_blocker`: inline
  text edit, held drag, unsaved positions; a plain selection is not one) never
  fails a projection. `RemotePlanUpdatePipeline` takes `PlanProjectionHooks`
  from `ViewerSyncCoordinator` and `DetachedPageViewManager`: a prepared result
  the surface already shows (`TakeoffPlanView.shows_overlay_state`) completes
  its barrier as shown and never costs a reload; otherwise it is held (one
  INFO, `REMOTE_PLAN_UPDATE_PIPELINE_LOG_THE_PLAN_WILL_SHOW_A_DATABASE_CHANGE`),
  later results join the held one, and a QTimer retry (250 ms, at most 2400
  tries) applies the latest state once when the edit ends. A newer local edit
  made meanwhile (`overlay_state_marker` changed) is never overwritten: the
  held completions are confirmed and the reapply waits until the surface has no
  pending mutation. Only an edit that outlasts the retries fails, with cause
  edit-in-progress, and only then does the existing bounded reload start. A
  result made obsolete by a page switch, a local refresh of the surface or a
  closed detached window counts as shown (the newer load reads the database);
  a newer request of the same surface takes over its completions instead of
  failing them. A local completion refused after its session was replaced
  (`barrier.is_current()` false) counts as shown, because the new session's
  load already contains the commit. A reload never drops the lock of an item
  that is still selected: `PlanViewActionHandler.on_edit_lease_lost` remembers
  it and `UIEventCoordinator` calls `reclaim_geometry_edit_lease` when the
  selected database is HEALTHY again; any other selection forgets it.
  An older save never replaces a newer pending preview, in the main plan and
  in detached windows (where only annotations are edited). Both count the
  unanswered saves of each item with one `PlanEditSaves`
  (`presentation/utils/plan_edit_saves.py`):
  `PlanViewActionHandler._set_plan_items_pending` and
  `AnnotationViewWindow._set_annotation_items_pending` clear an item's
  pending mark only at zero, and the handler publishes
  `PENDING_PLAN_MUTATIONS_CHANGED` with only the takeoffs it released. Items
  with an unanswered save go to
  `TakeoffPlanView.set_newer_local_edit_uids`; `refresh_current_page_overlays`,
  `shows_overlay_state` and a same-page `load_page` (the detached window's
  projection path) keep their current local model until their own save
  returns. Saves do not always finish in order: a reload cancels the queued
  newer saves at once while older ones are still running. Every refused save
  that puts a value back is therefore numbered: the detached window's
  annotation moves (`PlanEditSaves.begin`), and the main plan's moves,
  rotations, takeoff label styles, annotation text and annotation styles plus
  the detached window's annotation text and styles
  (`PlanEditSaves.begin_changes`, a separate `_plan_restore_saves` /
  `_annotation_restore_saves` instance keyed by value kind and item, whose
  finisher answers each save once). Once an item's last save has finished
  it shows the stored value when its newest save failed. `begin_changes`
  remembers that value per loaded item object and value kind (`_LOADED_VALUES`,
  shared by the main plan and the detached windows, held weakly) and a commit
  renews it. Undo steps take their old value from `PlanEditSave.answer`, which
  names only the properties that save changed, never what the plan showed. A
  detached window that is closed before the answer still settles its saves
  (`_closed_window_settlement`). Known limit: an Undo that still waits is not
  counted. A failed save never covers a newer one still being saved, and a committed
  save that finishes after a newer failed one puts its own value back. The
  main plan restores only while the save's pages are current and the user may
  edit plan items; the window restores an annotation move only while its page
  is the one the save started on or the plan still shows the item's newest
  move (a projection keeps it), never over a page a reload replaced. The
  detached manager treats a window whose plan is gone (closed, not yet
  deleted) as absent (`_projection_window`). A full reload of the same page
  keeps every item with an unanswered or unsent edit; a page switch shows the
  database.
  Reload guarantee: Reload is always reachable and always returns to healthy
  from the final state. While the state is RECONCILIATION_REQUIRED the status
  bar shows "SQL: RELOAD REQUIRED" (clickable) even when an uncertain operation
  is pending; "SQL: COMMIT UNKNOWN" shows only when no Reload is offered.
  Poison operations: a recovered committed operation whose saved result cannot
  be read is quarantined, never retried
  (`_quarantine_recovered_operation`): one WARNING names its id and kind
  (`SQL_COLLABORATION_COORDINATOR_LOG_SQL_OPERATION_WAS_QUARANTINED`, no
  payload), its pending entry and journal record go, its caller gets one
  terminal COMMITTED with an empty authoritative result, and the status says
  `SQL_COLLABORATION_COORDINATOR_MESSAGE_A_SAVED_CHANGE_COULD_NOT_BE_CONFIRMED`
  while the session start shows the database; it never requests or blocks a
  reload. Recovery accepts a stored `true` for the queued types whose save
  creates nothing (`_NON_CREATING_MUTATION_TYPES`: plan geometry, plan item
  delete, takeoff properties, annotation update, page settings), since
  `ProjectWriteService` saves return True for them. An unreadable
  `pending_sql_operations.json` is checked at every session start: it is kept
  aside byte for byte (`keep_unreadable_file_aside`, renamed to
  `pending_sql_operations.unreadable-<id>.json`) with one WARNING, the start
  goes on with the in-memory operations, and a restart never meets it again.
  A failed remote session close or lock release is logged with its failure kind
  (`_cleanup_error_text`). Application shutdown still reports it (the shutdown
  state is `CLEANUP_FAILED`), but `MainWindow` shows it once and closes anyway:
  SQL Server expires the session and its locks after
  `COLLABORATION_STALE_SECONDS`, so a dead connection or a login without write
  permission can never keep the application open.
- SQL database/session bootstrap remains on the collaboration worker, while
  explicit bid/page navigation reads use `NavigationLoadService`: prepare an
  immutable result off the Qt thread, reject stale database/bid generations,
  and project only the accepted result through `QtCallbackBridge`. Do not route
  reads through the mutation queue or expose a synchronous SQL bid-load API.
- SQL selected-page and precise page-view state are per-user workspace rows keyed
  by the authenticated SQL principal SID, database GUID, bid UID, and page UID.
  They use the dedicated asynchronous SQL workspace repository, never presence,
  local JSON, the collaboration coordinator, edit locks, mutation markers, or
  `ChangeLog`. Capture database, bid, and page identities when scheduling writes,
  restore only through an accepted navigation generation, coalesce with latest
  state winning, and bound best-effort shutdown flushes. MDB retains synchronous
  database persistence. This noncritical UI state must never prevent closing or
  own or clear live UID-based page navigation. Authoritative remote page changes
  cancel the matching deferred workspace writes only. A waiting page or layer
  setting is kept and compared when it is sent (setting comparison rule below);
  a deleted page or layer is a conflict there, so a recreated UID never
  receives it. Other deferred project settings retain strict failure handling.
  SQL layer visibility display may briefly show a stale value for layers
  outside the scope of an older in-flight bulk write; the final display always
  converges to the authoritative model.
- Long-lived SQL edit leases are requested and released through the coordinator's
  worker command queue; presentation code must not call the collaboration store
  or wait for SQL on the Qt thread. Access receives an immediate local grant.
  A Condition editor owns every Condition exposed by its Previous/Next navigation,
  collection editors own the records in their authoritative opening snapshot,
  and Cover Sheet, New Project, and page-setting editors own every record their
  nested dialogs or Apply-to-All/navigation controls can mutate. A queued
  modal save borrows that lease (`ModalEditLeaseSession.submit_mutation`): the
  mutation runs under it, nothing is released or reacquired, and the dialog
  keeps the same handle until it closes; a lease lost while a save is in flight
  rejects the dialog when the save finishes. A late modal lease result is
  rejected when its original database or bid context has changed. Condition
  editor native destruction closes its lease session immediately, before the
  modal loop unwinds; committed work still finishes and ends the lease once,
  but cannot change sidebar selection for the destroyed owner.
- SQL edit-lock lifecycle and ownership. A lock belongs to a session
  (`OwnerSessionId`), never to a user: the same Windows user on two computers is
  two owners. A selection or dialog lease holds its locks from grant until
  deselect, page switch, dialog close, lease loss or shutdown, and every write
  the owner makes on those resources (move, resize, rotate, property edit,
  undo/redo, dialog save) borrows it. The coordinator registers lease tokens as
  retained (`DatabaseSessionRegistry.register_lock(..., retained=True)`),
  `BaseWriteService` sends them as `DatabaseMutationRequest.retained_lock_tokens`,
  and the writer validates them with the other required tokens but deletes only
  the transient ones (`_consumed_lock_tokens`); never let a commit delete a
  long-lived lease. A handle-less write whose resources are all held by one of
  the session's own active leases runs under that lease
  (`_with_covering_edit_lease`). A property edit of the selected items keeps the
  selection's lease (`_hold_geometry_edit_lease_for_items` in the plan handler,
  `_hold_geometry_edit_lease_for_annotations` in the detached window): it never
  releases the lock first, counts as one write in flight and settles once, so
  its undo and redo run under the same lock. Union lock: an edit or dialog over
  items that partly overlap the selection holds the union. The selection keeps
  the locks of its own items until deselect, page switch or close; the edit
  borrows them (`_identities_held_by_leases`; `LocalDraftRegistry.begin(...,
  shared_identities=...)` ignores the overlap on borrowed items), locks only the
  extra items, and releases those once when it commits or the dialog closes
  (`_process_release_requests` keeps every lock another lease of the session
  still holds). No overlapping item is unlocked in between. A surface never
  shares with its own earlier lease: a second selection lease of the same surface
  on an item it already holds is refused with
  `LOCAL_DRAFT_REGISTRY_MESSAGE_THIS_ITEM_IS_ALREADY_OPEN_FOR`, and a lock without
  a live lease behind it is never borrowed. The main plan and detached windows count writes
  in flight (`_geometry_edit_lease_holds`) and settle once per write
  (`_settling_geometry_completion`): the lease is kept while the selection is
  unchanged and editable, otherwise released. A refused or failed request leaves
  no draft or lock behind, every release path ends a lease exactly once (a
  second end is ignored), and an expired session's locks pass to the next
  session that asks. `LocalDraftRegistry.begin` refuses only an overlap of
  affected resources: a dependency (a selected takeoff's Condition or page) never
  blocks another local edit, and a session's own commit never conflicts its own
  drafts (`RemoteChangeReconciliationService.apply` skips the check for a local
  completion). Remote-change conflict rule (`_draft_conflicts_with` in
  `local_draft_registry.py`): a remote change conflicts a draft when it touches
  the draft's affected resources (a delete of the selected item, or a change to
  what an open dialog edits). A plan selection (a lease draft owned by
  `main-plan` or `detached-plan`, `_SELECTION_SURFACES`) takes an update of its
  own item in place: the worker grants a lock before it polls, so an update
  committed before the grant arrives after it; the selection keeps its lock and
  takes the update's version as its base token (`_with_base_token`), so its next
  write is not refused as stale. A drag in progress is still guarded by the plan
  view's projection blocker. Dialogs and forms (condition sidebar, main-window
  dialogs, AI takeoff) still conflict, since they show values read before the
  update. A lease draft (a selection or a
  dialog, `begin(..., writes_dependencies=False)` from `request_local_edit`)
  only refers to its dependencies, so a remote edit of a selected takeoff's
  Condition, page or layer keeps the selection and its lock; only their deletion
  conflicts. A draft still waiting for its lock (PENDING: the click landed
  between the worker's poll and the UI projection, or the lock was refused)
  holds no lock and no edit, so it never conflicts: a selection without the
  lock and without an uncommitted edit never forces a reload, and the remote
  change applies in place. A collection UPDATE (`annotations_collection`,
  `takeoffs_collection` and every other `collection=True` resource, which each
  placement, paste and delete in the bid also writes) never conflicts a plan
  selection (`_selection_ignores`): another user placing an item is not a change
  of the selected one. Before 2026-12-18 it did, so placing on one computer
  opened Reload / Discard Draft on the other, and Reload replaced its session
  and lost every lock as trust-lost. A coalesced BULK_REFRESH still conflicts,
  since it can hide a delete of the item (`test_lock_lifecycle.py`
  `test_a_remote_placement_keeps_every_selection_and_its_lock`). The recovery hunt
  (`tests/integration/sql/test_recovery_loop.py`) counts reload starts against
  injected failures, Reloads asked for and deletes of a selected item. A queued write (`writes_dependencies=True`, the default) also
  conflicts on any change to its dependencies. A refusal names the owner and
  computer from the Sessions row
  (`COLLABORATION_STORE_MESSAGE_THIS_ITEM_IS_BEING_EDITED_BY_ON`); when others
  hold several of the requested items the -3 query returns each of them and the
  refusal names the first holder with the count
  (`COLLABORATION_STORE_MESSAGE_ITEMS_ARE_BEING_EDITED_FIRST_BY_ON`). Selecting
  is locking: every selection change of the plan view (`update_selection_visuals`
  with emit) and every text toolbar target asks for the lock of
  `TakeoffPlanView.edit_lease_uids()` (the selection plus the toolbar's item: a
  text, a dimension, or the takeoff of a Condition label; never a text or Named
  View draft), and the handler and the detached window compare grants and
  settles with that same set. A placed item is locked by its placer in the same
  SQL transaction that inserts it: `requests_placer_locks` (placements and
  pastes, so every annotation type, takeoffs, pastes, duplicates and backout
  placement) sets `DatabaseMutationRequest.lock_created_items`, and the writer
  inserts one `Locks` row per created takeoff or annotation
  (`PLACER_LOCKED_RESOURCE_TYPES`) after the version and feed batch and before
  `COMMIT`, replacing an expired row on the same item and keeping a live one; a
  failed lock insert rolls the whole insert back. The rows come back as
  `created_locks`; the coordinator keeps them in `runtime.placer_locks` for
  `PLACER_LOCK_GRACE_SECONDS`, the placer's selection adopts them (the store
  renews its own session's lock and returns the same token), and an unclaimed
  one is released after the grace (lock event reason `not-selected`). So no
  other user can take a new item before its placer selects it. A lost reply
  (commit unknown) ends the session, which drops its locks, so after the
  reconnect the placer's selection takes an ordinary lock. The text toolbar (color, size, font, alignment) and inline
  editing (text and Named View rename) start only once that lock is granted
  (`_holds_edit_lease`; drafts and Access need none): before, the toolbar stays
  hidden and a double-click waits (`_inline_edit_waiting_for_lease`) and starts
  editing at the grant. A lost lock hides the toolbar and ends the edit without
  saving; on SQL a released or lost lock leaves the view waiting
  (`set_geometry_edit_lease_pending(set())`), never unlocked, and both surfaces
  claim it again when the database is HEALTHY (the detached window listens to
  `COLLABORATION_STATE_CHANGED` itself). A write in flight keeps its lease: a
  selection change meanwhile waits and is asked for when the write settles. A
  lock refusal is never a dialog (decided 2026-12-18), on any surface: plain
  selection, double-click to edit a text, the text toolbar, dimension text,
  Condition label, Named View rename, detached windows, takeoffs, the
  Conditions sidebar, bulk edits and the leased editor dialogs. The refused
  items are dropped (`refuse_edit_lease`): no toolbar, handles, edit mode or
  inline editor. The feedback is one short status message naming the holder
  (the store's sentence, "This item is being edited by Alice on PC-7."):
  `AppEvents.LOCK_REFUSAL_NOTICE` from the plan handler, and direct calls from
  `UIEventCoordinator.request_collaboration_edit` and
  `present_queued_mutation_error`, reach `StatusPanel.show_lock_refusal_notice`,
  and the detached window shows it in its own status bar
  (`_report_lock_refusal`). It clears after `LOCK_REFUSAL_NOTICE_MS`
  (`presentation/config.py`, 4 seconds). The same text while it is shown is
  neither repeated nor extended, and another holder's sentence replaces it.
  It is never shown while the collaboration label shows a more important
  status (SQL: COMMIT UNKNOWN, SQL: RECOVERING or a terminal state such as
  RELOAD REQUIRED): such a status removes a shown notice. Two notices are
  exceptions (2026-12-24) and show beside any status: an edit was not saved,
  and an edit was dropped because another session changed the item. A write refusal
  notice (below) returns once the short notice clears. Each refusal is
  logged once at INFO by `log_lock_refusal` in
  `presentation/utils/lock_refusal.py`, with the reason code
  (`edit_lease_refused` or the outcome status), the resources and the
  holder sentence and nothing more
  (`tests/integration/annotations/test_text_toolbar_edit_lock.py`,
  `tests/presentation/components/test_status_panel.py`). A refused
  write of a move, resize, rotate or nudge is never a dialog: the handler (and
  the detached window) shows the refusal once in the status bar
  (`AppEvents.PLAN_EDIT_REFUSAL_CHANGED`, `StatusPanel.set_plan_edit_notice`;
  the detached window's own status bar) and sets the not-allowed cursor over
  the selection (`set_geometry_edit_refused`). Repeated refusals of the same
  selection are not posted again; the notice clears on another selection, a
  granted attempt, or when the refused items become editable (the plan handler
  checks each with `is_allowed(EDIT_PLAN_ITEMS, resource)` on the access
  refresh; the detached window applies the same rule through
  `set_resource_edit_check`, which `DetachedPageViewManager` wires to the same
  `is_allowed` call, and keeps the notice when it has no check). Hovering an
  item another session holds shows a tooltip naming the holder with the same
  sentence (`lock_holder_message`); the drawing itself never changes. The plan
  view asks its provider (`set_plan_item_lock_message_provider`, wired to
  `PlanViewActionHandler.plan_item_lock_message`) only on Qt's ToolTip event,
  never on a mouse move, with one hit test; the handler maps the item to its
  resources and reads the holder from the poll's lock state
  (`UIAccessManager.lock_holder`, then `DatabaseCapabilityService.lock_holder`),
  with no query. Detached windows show the same tooltip: each installs its own
  provider (`DetachedPageViewWindow._plan_item_lock_message`), maps the hovered
  annotation, or takeoff with its child takeoffs, to resources from its own page,
  and reads the holder through `set_lock_holder_lookup`, which
  `DetachedPageViewManager` wires to `UIAccessManager.lock_holder` (no query).
  The not-allowed cursor is unchanged. Holder in refusals: a write refused because another session holds the
  item names the holder. The store's failed acquire carries `LockHolder(user,
  computer, item_count)` (only those three fields, never a session id or token)
  on the `LOCKED` error (`SqlErrorDetails.lock_holder`,
  `DatabaseCatalogError.lock_holder`), and the coordinator copies it to
  `QueuedMutationResult.lock_holder` with the store's sentence as the message.
  Explicit commands show it as the same short status message
  (`lock_holder_refusal_message`, then the surface's `_notify_lock_refusal`):
  plan delete and bulk delete, plan property edits and paste in the main
  window, and annotation delete and property edits in the detached window.
  Dialog openers and Edit Condition (lease refused in
  `request_collaboration_edit`) and every write through
  `present_queued_mutation_error` that names a holder (Conditions sidebar,
  bulk field updates, layers, hierarchy, cover sheet) do the same, with no plan
  reset (`_prepare_for_modal_mutation_error` runs only before a dialog).
  Gestures (move, resize, rotate, nudge) keep the sticky status-bar notice. A
  plan edit refused because the bid was locked is told (Rules Added 2026-12-23
  and 2026-12-24). An unknown commit status is not a dialog either:
  the status panel already shows SQL: COMMIT UNKNOWN and the message is logged
  at WARNING (`log_user_notice`). Dialogs stay only where the user decides
  (`SynchronizationConflictDialog`: Reload, Discard Draft, Cancel) or where a
  user action failed and its details are needed (submit failures, open, save
  and shutdown failures).
- Other short messages use the same status-bar notice through
  `AppEvents.STATUS_NOTICE` (`UIEventCoordinator._on_status_notice`), with
  the same rules: a few seconds, no repeat, never over a more important
  status.
- Not saved notices (2026-12-24): the notice of a lost edit
  (`StatusPanel.show_unsaved_change_notice`, also in the detached window's own
  status bar) stays until it is clicked and is never modal. Several share one
  text and the tooltip lists them. `StatusNoticeEvent.repeated` marks a refused
  save that can be tried again, as in Bid Areas. Order: not saved (own place),
  dropped edits, other short notices, the refused-gesture notice. A long notice
  ends in an ellipsis with the full text as its tooltip and never widens the
  window. A page or layer setting skipped before its delayed save because the
  bid was locked says so (`ProjectWriteService.locked_bid_refusal`). A delayed
  setting refused by a shared database shows the reason of the result; the general
  sentence is only for a refusal without a reason.
- Stale write rule (decided 2026-12-18): a write refused for a stale
  revision (an optimistic-concurrency conflict) is DROPPED, never retried or
  replayed, because a replay could overwrite the other person's change.
  `UIEventCoordinator._report_dropped_stale_write` shows one status notice
  naming the kind of item (`_STALE_ITEM_LABELS`, "this item" otherwise; the
  writer does not know who made the newer change) for 4 seconds, beside any
  status (`StatusPanel.show_dropped_change_notice`; several take turns), and
  `present_queued_mutation_error` stays silent for the refused result
  (`_is_stale_write`). There is no session reset and no reload: the other
  queued writes, open editors, selections and their locks and delayed saves
  stay. The worker catches the change feed up before it serves anything else
  (`SqlCollaborationCoordinator._catch_up_after_stale_write`, flagged in
  `_finish_queued_mutation`), waiting at most `STALE_WRITE_CATCH_UP_SECONDS`
  (5 s) for the delivery to be acknowledged. A write queued before the
  refusal that touches the same item is dropped with it
  (`_drop_queued_behind_stale_write`, `stale_items` keyed by lease identity
  against each request's queue `sequence`), because a write that takes its
  version from the cache when it runs would otherwise pass after the
  catch-up and overwrite the newer change; writes on other items run with
  their own checks. A full reload stays only as the fallback: the catch-up
  not acknowledged within the bound or a recovery already requested
  (`_feed_caught_up` stops waiting then) dispatches
  `_on_session_reconciliation_required` into the bounded recovery, and a
  feed reset, a gap in the change history, a failed projection and a lost
  session reload as before. A draft that truly conflicts with the caught-up
  change (a reconciliation conflict with a draft id or draft actions) and a
  lost session (`blocks_database`) keep `SynchronizationConflictDialog`
  (Reload / Discard Draft / Cancel); writes cancelled behind that dialog's
  reload open no box and share one not saved notice (2026-12-24;
  `_stale_write_recoveries`, `_queued_behind_stale_write`). An open editor on other items no longer
  opens the dialog. "Database
  operation pending" and a rejected takeoff placement (with the count of
  takeoffs not placed) are status notices too; the placement details go to
  the log at INFO, and a locked bid gives the reason instead of the count.
- Dependency check rule (decided 2026-12-20): a write version-checks only its
  own items and the dependencies whose current value it uses; a dependency it
  only needs to exist is checked for existence, and a collection it does not
  write is not checked. `ProjectWriteService` splits `dependency_resources` with
  `_dependency_checks(resources, dependencies, value_types)`: value types join
  `resources` (lock- and version-checked), the rest go to
  `MutationGuards.required_existing` and `DatabaseMutationRequest.required_existing`,
  where the writer takes a Shared applock and refuses the write when the
  `EntityVersions` row is missing or `IsDeleted` (the `missing` violation,
  `WRITER_MESSAGE_AN_ITEM_THIS_CHANGE_NEEDS_WAS`), through the same
  optimistic-conflict catch-up as a stale write. A dependency the session has
  never loaded (no cached token) is not checked, like a version check without a
  token. The table: a placement or paste uses its Condition and parent Takeoff
  (value; a Condition's type and properties shape the item) and needs its Page,
  Area and Layer; a geometry write uses its Takeoff and needs its Page, Condition
  and Layer (positions carry the page scale they were drawn with, see the
  position scale rule below); a
  property write uses the Takeoff graph and the target Condition of
  `takeoff_condition` and needs the Page, Area and old Condition; a Takeoff
  delete keeps `takeoffs_collection` and `annotations_collection` (it detaches
  child Takeoffs and deletes attached dimensions, alines and arrows without
  recording them); an annotation-only delete needs its Page; an AI changeset
  uses its Condition. Project writes choose with
  `_QueuedWriteOptions.value_dependency_types` (`None` keeps every dependency
  value-checked: Bid Areas, Cover Sheet, Condition types, master data, Page,
  Condition, folder and Layer deletes, Layer reorder and renumbering, whose
  cascades read the listed collections). Tokens are per entity, not per field,
  so renaming a Condition still refuses a placement on it. When the refused
  resource is not one of the write's own (`pending.request.resources`, or
  `MutationGuards.own_resources` for a direct write), the conflict event carries
  `dependency` (`ConflictDependency.CHANGED` or `DELETED`, from
  `conflict_dependency`) and the status notice names the item the change uses
  instead of the item changed. `tests/integration/sql/test_dependency_checks.py`
  runs two sessions over one version table with an independent domain table and
  a seeded hunt.
- Network drop rule (decided 2026-12-18): a lost connection never opens a
  message box and keeps the user's waiting changes. A lost connection or a
  stale worker loop ends the session with `keep_queued=True`
  (`_handle_worker_failure` -> `_reset_session` -> `_keep_queued_writes`): the
  queued writes stay in their queue, their cached versions are snapshotted
  (`tokens_before_drop`) and `drop_started_at` starts the bound; writes made
  during the drop join the same queue (`_enqueue_mutation`,
  `kept_for_reconnect`), and execution re-checks editability. After the
  reconnect `_settle_kept_writes` reads the server versions of the waiting
  items, marks every item that changed meanwhile in `stale_items` (so its
  waiting write is dropped alone, like a stale write, with one status notice)
  and strips edit-lease handles whose draft is no longer active
  (`_renew_lost_lease_handles`), so those writes take fresh locks or the
  reclaimed selection; a lock now held by someone else refuses only that
  write. The other writes then run in their original order with their own
  version and lock checks. The reconnect also reloads the versions of the
  bids that were open (`loaded_bid_uids` before `load_database`), so a later
  write never adopts the server's newest version at execution time. Any
  queued write whose item another session changed while it waited is dropped
  as stale too (`_mark_items_changed_remotely` on each polled batch, own
  operations excluded through `own_operation_ids`). Bounds: the waiting
  writes are given up after `KEPT_WRITES_MAX_SECONDS` (600 s) from the drop,
  checked while reconnecting and at the reconnect, and at most
  `_MAX_QUEUED_MUTATIONS` (64) wait; either gives one status notice
  (`connection_lost=True`), no box. A write already being sent when the
  connection dropped (FAILED_BEFORE_COMMIT with `connection_lost`) and every
  refusal because the session is down (`_lost_to_the_connection`) are one
  status notice too. Delayed saves are held, not cancelled, while the state is
  connecting, disconnected, conflicted or reload required
  (`_HELD_SAVE_STATES`, `DeferredPersistenceManager.hold_file`), counted in
  the status bar ("N changes waiting to be saved",
  `StatusPanel.set_waiting_saves`, only in the connecting and disconnected
  states and never over commit unknown or recovering), and written once the
  state is healthy (`release_file`); stopped, read-only and sign-in required
  give them up: stored values restored, logged, one status notice. A dropped connection no longer hides status notices.
  Commit unknown at a drop (decided 2026-12-21): a commit whose answer is
  lost (COMMIT_STATUS_UNKNOWN) raises `DatabaseCatalogError(...,
  connection_lost=True)`, so `_recover_from_catalog_error` keeps the queue
  like any lost connection; after the reconnect the operation marker decides.
  Found: the result is confirmed (COMMITTED) with no message. Not found:
  FAILED_BEFORE_COMMIT with `connection_lost=True`, so the one "not saved"
  status notice, never a box; it is not re-sent (pinned decision D12). The
  writes kept behind it are settled as usual, except that an item the
  recovered own commit wrote is compared with that commit's own
  `resulting_version` (`_own_result_versions`, read through
  `hydrate_operation` only in this case) instead of the token before the
  drop, so the own commit never makes the next write stale and a remote
  change after it still does. A drain never waits for an UNCERTAIN write
  (recovery needs a reconnect); a closing drain during a drop counts it as
  waiting, and any other drain reports it as not confirmed yet instead of
  succeeding.
  Limits: a write that was being sent when the connection dropped is not
  re-sent (no transition back to QUEUED); restart recovery skips the
  operations that are still waiting in memory. When the versions of our own
  recovered commit cannot be read (`hydrate_operation` raises), the writes
  kept behind it on the same items are dropped with one status notice and no
  dialog: the coordinator marks those items `unconfirmed_items`, the dropped
  result carries `SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_CURRENT_VERSION_OF_THIS_SQL`,
  and `_report_dropped_stale_write` shows the neutral
  `UI_EVENT_COORDINATOR_MESSAGE_YOUR_CHANGE_TO_WAS_NOT_APPLIED_VERSION_NOT_CONFIRMED`
  (its current version could not be confirmed; the newer version is shown),
  never blaming another session.
  Persisted waiting changes (Phase F, 2026-12-21): `WaitingSqlChangeKeeper`
  journals every write kept for a reconnect (`_keep_queued_writes`, and every
  new write while the keeper still holds changes for that database) through
  `IWaitingSqlChangeJournal`. `JsonWaitingSqlChangeJournal` writes
  `waiting_sql_changes-<sha256(database_id)[:16]>.json` in the settings
  folder atomically (`JsonRepositoryBase._save_json`), one file per database,
  deleted when empty. An entry holds the operation id, type, surface, bid,
  page, resources, dependencies, canonical payload (None past 64 KiB), the
  item versions its edit was based on (`kept_bases`; all zeros when it was
  already outdated), which follow the user's own saves, and its save time; at
  most 64 changes (the queue's own bound) and 10 minutes
  (`KEPT_WRITES_MAX_SECONDS`). Nothing about a change is logged (counts and
  error type names only). `_finish_pending` forgets a change whenever its
  pending entry finishes, so a result, a refusal or a normal close empties the
  journal; only a kill or a crash leaves it. The ids of settled changes that a
  held waiting file still contains are kept in
  `waiting_sql_changes-<key>.forgotten.json`; loading leaves them out and the
  next save removes the note. Only a saved newer edit counts as the reason to
  drop an older waiting change. A delete of takeoffs names the annotations
  linked to them (`BidTakeoffFromUID`, `BidTakeoffToUID`) as dependencies; the
  coordinator checks their versions like those of the deleted items, except when
  another user deleted the annotation. The writer neither locks them nor needs
  them to exist. A page delete behind an own save whose reply was lost reads the
  change feed from the position before the drop and is refused only for a list
  change of another session, or when the feed cannot be read.
  On the first healthy session of the database (`waiting_replay_due`, on the
  worker before the mutation queue) the keeper restores the journal. A file
  that another program holds is not damaged: see "Waiting changes file in use"
  in Rules Added 2026-12-23 and 2026-12-24. A damaged file, one that names another database id or GUID, or that holds an
  operation id that is no UUID or a version that is not 8 bytes of hex, is renamed
  byte for byte to `.unreadable-<12 hex>` with one WARNING, and startup goes
  on. A file that cannot be moved either is never overwritten or deleted: the
  keeper tries again before each later save and keeps the changes in memory
  meanwhile. Changes older than 10 minutes are reported in one notice ("... more
  than 10 minutes old: <kinds>"). The rest are checked in order: one still
  pending in memory is skipped; one whose `ChangeTransactions` marker exists
  (`query_operation(...).found`) committed already and is forgotten silently;
  the item versions are read with `read_server_state`, and a change whose item
  changed or was deleted since its base is dropped with every later change on
  the same items, in one notice ("... another user changed or deleted the same
  items: <kinds>"). The others go to the replayer
  (`set_waiting_change_replayer`; `ProjectWriteService.replay_waiting_changes`,
  wired in `di_config.py`), which queues each again through its normal
  `queue_*` method (`_queue_plan_geometry` for a move) with a `_ReplayedWrite`:
  its original operation id, and its base versions passed as
  `MutationGuards.captured_versions` (after any versions the method captures
  itself), so the writer's version and lock checks still apply. It
  rebuilds moves, deletes, takeoff and annotation property changes and page
  settings; placements, pastes, project writes, imports and a change kept
  without its payload are reported in one notice ("... could not be sent
  again: <kinds>"), as is a replay the database refuses. A catalog error or
  `OSError` during the check leaves the replay due for the next loop.
  The writer's lock validation names the holder too: its `Violations` row
  carries `[Owner]` and `[Computer]` (`ostv.Sessions.MachineName`) for a held
  item, dependency, bid, child of a bid or active editor, and the CONFLICT
  carries `SynchronizationConflict.lock_holder` with the same wording as the
  store (`lock_holder_message` in `collaboration_dtos.py`; the bid kinds use
  `WRITER_MESSAGE_THIS_BID_*_BY_ON`, and an owner without a name gives the
  "another user" sentences and no holder). `list_locks` joins `ostv.Sessions`
  so each `ResourceLock.holder` is known; the coordinator's poll passes them to
  `DatabaseCapabilityService.update_collaboration_resources(lock_holders=)`, and
  the local `BaseWriteService` pre-check on a stale poll answers a held resource
  whose holder it knows (`DatabaseCapabilityService.lock_holder`) with a LEASE
  CONFLICT naming the holder, the same result shape as the writer's; without a
  known holder it is still REJECTED. A refusal never shows raw database text:
  the coordinator words lease denials, queued-mutation errors and writer
  conflicts through `_lock_refusal_text` and `_conflict_refusal_text`, which
  keep a holder sentence or a `shared/texts.py` sentence (`shared_user_sentence`)
  and otherwise log the raw text once at WARNING and show
  `SQL_COLLABORATION_COORDINATOR_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE`
  (`tests/integration/sql/test_lock_lifecycle.py` `PlainRefusalTextTests`). A
  lock refusal never reloads: `publish_synchronization_conflict` drops the
  LEASE kind (with or without a holder), so the refused session keeps its
  view, selection, edit lease and queue, and the gesture paths name the holder
  in the status bar (`_show_geometry_write_refusal` in the handler and the
  detached window). Only a stale state reloads: OPTIMISTIC_CONCURRENCY (a
  rowversion mismatch, or `bid_missing`) and SESSION (reconnect). A
  `bid_locked` refusal stays a silent REJECTED
  (`test_lock_lifecycle.py` `LockRefusalWithoutReloadTests`).
  A local overlap shows `LOCAL_DRAFT_REGISTRY_MESSAGE_THIS_ITEM_IS_ALREADY_OPEN_FOR`.
  Each lock event logs one line (`_log_lock_event`: "SQL edit lock <event>:
  <kind:key, at most five then (+N more)>; surface; session; client; database;
  reason"): acquired, refused (held-by-another-session, open-in-this-session,
  session-expired, ...), released and lost at INFO; renewed, borrowed and
  release-ignored at DEBUG; never user or computer names or payloads.
  `tests/helpers/sql/lock_hunt.py` replays seeded sequences over two to four
  real coordinators and checks these rules after every step.
- Closing with waiting changes (decided 2026-12-20): closing the app while
  changes wait for the reconnect asks once, before the window hides
  (`MainWindow._ask_about_waiting_changes`,
  `presentation/managers/waiting_changes_close_guard.py`). This is a data
  decision, so it is a dialog: "Changes Not Saved Yet" with the count
  (`WaitingChangesCloseGuard.waiting_count`: the coordinator's
  `writes_waiting_for_reconnect()` plus the held delayed saves of the
  databases in `databases_waiting_for_reconnect()`), Wait (default and
  Escape: the app stays open, logged at INFO) and Close Anyway (logged at
  WARNING with the count; the held delayed saves of the dropped databases
  are cancelled and the waiting writes are rejected when the worker stops).
  While it is open the guard checks every 250 ms; once no database waits for
  the reconnect it closes itself and the app closes without asking again, so
  the flush and drain run connected. It never closes by itself once a held
  setting was given up (`DeferredPersistenceManager.gave_up_settings`) or queued
  writes ran out of time (`ended_waits`): it stays open and says that the
  changes could not be saved. A waiting page or layer setting is given up after
  10 minutes, because a late save could overwrite a colleague's newer value.
  Repeated close requests raise the same question. The close drain (`drain_all_mutations_async`, marked
  `closing=True`) no longer waits for writes held for the reconnect: it ends
  at once with `SQL_COLLABORATION_COORDINATOR_MESSAGE_CHANGES_ARE_WAITING_FOR_THE`
  (also when a drop happens during the drain; `_keep_queued_writes`
  rechecks the drain), and `MainWindow` shows the window again with the
  question instead of Shutdown Incomplete; after Close Anyway it always goes on
  to the stop, without Shutdown Incomplete and without a second close, and logs
  at WARNING what was not saved. File drains (unload, reconnect, Open Files) still wait. A write
  that was not saved (sent when the connection dropped, dropped as stale after
  the reconnect, or out of time) fails the drain with its own message and the
  not-saved line of the next rule under Shutdown Incomplete. Bound: the close
  waits at most `SHUTDOWN_SAVE_WAIT_MS` (30 s) for writes still being sent;
  then the window comes back ("Changes are still being saved ..." under
  Shutdown Incomplete, or the question when changes now wait), and a drain
  that ends later is ignored: `abandon_close_drain()` removes that close's drain
  callbacks, so the database accepts edits again behind the slow save
  (`StatusPanel.slow_save_label` shows it), and each close accepts only its own
  drain answer. The question itself has no timeout: it is the
  user's decision, and Wait keeps the app usable.
- Unsaved writes fail every drain (decided 2026-12-20): a drain (single-file
  or closing) reports failure for every lifecycle-critical write that was
  refused, cancelled, dropped as stale or failed before commit, whatever the
  order of events, and names what was not saved by kind, never the payload ("1
  change was not saved (placement).", "N changes were not saved (kinds).";
  `_MUTATION_KINDS` covers every `CollaborationMutationType`). The coordinator
  records a given-up write in `_unsaved_writes` when its result is dispatched
  (`_note_unsaved_write`, on the worker, and for a refused submission before
  its pending entry is finished), not when the UI thread delivers it. Before,
  when `KEPT_WRITES_MAX_SECONDS` ran out in the worker turn that also
  reconnected, `_recover_journaled_operations` finished the expired writes'
  pending entries before their cancellations were delivered, so they no longer
  counted and the drain reported success. Delivery (`_settle_unsaved_write`)
  drops the record when no drain waits, unless the write had been kept for the
  reconnect (`_kept_write_ids`): a kept write that was given up stays recorded
  until the next drain of its database reports it once, so the close question
  that closes itself after the writes ran out of time still ends in Shutdown
  Incomplete. Recovery that finds the operation durable withdraws the record
  (`_withdraw_unsaved_write`); an undeliverable cancellation that recovery
  does not find is reported. Writes refused because a drain had started count
  too. `_unsaved_lock` guards the records and is never held while taking
  another lock. Tests: `UnsavedWritesFailTheDrainTests` (expiry and reconnect
  in the same turn, just before and just after the reconnect, a drain started
  after the drop, the closing question) and the expiry and file-drain steps of
  both seeded hunts in `tests/integration/sql/test_network_drop.py`.
- Delayed SQL hierarchy and Condition mutation completions may alter selection,
  placement, or inline-edit state only while their exact captured database and
  bid/project owner is still current. Pending-operation identities include that
  owner, and temporary action blocking returns control to the canonical toolbar
  projection instead of restoring a captured enabled state.
- SQL mutations must use `DatabaseMutationRequest`: validate the active session,
  acquire sorted resource application locks (Bid resources first, one shared `ordered_lock_resources` order for the store and the writer), verify owned edit-lock tokens and
  expected entity versions, change core rows, advance `EntityVersions`, and add
  operation-specific `ChangeLog` records plus exactly one `ChangeTransactions`
  marker in one transaction. Change Tracking commit versions on the marker table
  are the only durable feed checkpoints; `ChangeLog.Sequence` is diagnostic row
  order only. Each poll validates the feed epoch and minimum valid version (checkpoint 0 is a real checkpoint, never skipped),
  captures its high-water version, enumerates markers, and hydrates their complete
  payloads in one SQL `SNAPSHOT` transaction. Checkpoints advance only after a
  successful main-thread reconciliation. All presentation-triggered SQL project,
  plan, annotation, hierarchy, settings, and master-data mutations use the
  coordinator's bounded, per-database FIFO mutation queue. Modal editors submit
  asynchronously, prevent duplicate submission, and do not treat queue
  acceptance as persistence success. Queued project and catalog writes snapshot
  caller-owned changes, nested rows, and mutable dataclasses before deriving
  payload hashes, dependencies, and projection scope. Worker execution must use
  that same detached snapshot, never the caller's later draft. Each request has a
  UUID operation ID and canonical request hash; `ChangeTransactions` stores the
  operation type and recoverable authoritative result. Never retry DML after
  commit begins: query the operation marker under its operation application lock
  and reconcile the committed transaction instead. Pending presentation state is
  non-authoritative, affected resources remain non-editable until projection, and
  undo/redo history advances only after confirmed commit and successful
  main-thread projection. Geometry previews hold the selection's
  coordinator-owned edit lease through gesture completion and keep it after the
  write; selecting geometry must refresh its cursor
  affordance immediately even while a SQL lease request is pending. A queued
  mutation may be cancelled only before worker execution; if deletion is requested
  after a takeoff placement starts, retain that intent and serialize an
  authoritative delete after the placement identity commits so slow connections
  cannot resurrect the item. Provisional takeoff identities are transient,
  non-selectable pending resources; local reconciliation projects the provisional
  and authoritative UIDs as one targeted replacement and preserves other queued
  previews during unrelated remote refreshes. Queued plan geometry and property
  mutations verify every requested takeoff and annotation row inside the mutation
  transaction before any bulk write, so a concurrently deleted selection member
  rejects the whole local operation. A committed projection failure
  enters one idempotent controlled-recovery request; presentation callbacks must
  wait for the recovered completion instead of showing a premature failure or
  compensating committed data; the queued page delete keeps its staged
  post-delete Page selection through those interim results and consumes it only
  on the terminal result. A terminal callback acts once per operation: a duplicate
  or stale terminal result must not clear, restore or overwrite state that belongs
  to a newer operation. One operation ID reports at most one terminal status
  (COMMITTED, REJECTED, CONFLICT, FAILED_BEFORE_COMMIT or
  CANCELLED_BEFORE_START), only after any interim COMMIT_STATUS_UNKNOWN or
  COMMITTED_PROJECTION_FAILED results; a COMMITTED whose callback failed is
  re-delivered as COMMITTED by recovery, never as another status. Recovered
  authoritative results may project while
  editing remains disabled during catch-up, and only a failed recovery may remain
  refresh-required. Access mutation execution preserves the existing MDB behavior
  and creates no collaboration session.
  A resubmitted pending operation ID is rejected without touching the original
  submission's pending entry or journal record, and a mutation refused by
  another session's lock fails only that mutation: only retryable,
  session-expired, credential, read-only or OS-level failures end the
  collaboration worker.
- Canonical SQL validation uses parameterized set-based batches for permission/context checks,
  ordered application locks, edit-lock and rowversion validation, entity versions,
  `ChangeLog`, and the durable marker. The edit locks a mutation consumes (its
  required tokens minus `retained_lock_tokens`) are deleted in the same
  transaction; pre-commit failure and uncertain-commit paths
  retain explicit cleanup/recovery. Takeoff-only local and remote reconciliation
  uses one snapshot with bounded multi-result hydration batches that stay below
  SQL driver parameter limits while constructing the existing validated DTO graph.
  Do not reintroduce per-resource SQL loops, a post-commit release connection for
  consumed leases, or manual optimistic projection.
  A queued edit-lease release is serviced before the next mutation so an action
  submitted immediately after selection cleanup cannot conflict with its own
  local draft; server lock and rowversion checks remain authoritative.
- OSP package validation (`osp_importer.py`) runs before anything is extracted. `_is_safe_cab_member_name` rejects, per path component of every CAB member name, absolute, rooted, drive-without-root (`//?/`), UNC and alternate-stream (`:`) names, Windows reserved device names (CON, PRN, AUX, NUL, CONIN$, CONOUT$, COM1-9 and LPT1-9 including the superscript digit forms; case-insensitive, any extension or trailing spaces; the module's own `_WINDOWS_DEVICE_NAMES`, not `PureWindowsPath.is_reserved`) and components ending in a dot or a space (`Path.resolve()` drops those endings while the `\\?\` extraction keeps them). `_cab_member_destination`, called for every member by `_create_cab_member_parent_dir`, then re-checks that the resolved destination is strictly inside the extraction folder (junction escapes included). All of them raise `_OspFormatError('unsafe CAB member path: ...')`; image staging refuses reserved names as well.
- SQL OST/OSP imports use one typed `PROJECT_IMPORT` mutation per file through
  the same bounded FIFO. File inspection/extraction, SQL DML, authoritative
  identity-map creation, and hydration stay off the Qt thread. Multi-file
  selection has explicit ordered per-file outcomes: an earlier committed file
  remains committed if a later file fails. Access keeps its synchronous importer.
- OST/OSP master-data reconciliation may use a format-provided weak business key
  only when it resolves to exactly one target record. Condition Type names use
  the same trimmed, case-insensitive comparison as their editor, while Employee
  imports use the existing normalized employee-number or fallback name/email key.
  Ambiguous source or target keys reject the import; UI editors retain the
  selected Job Status, Employee, Pay Class, and Condition Type UID instead of
  resolving an editable display label back to the first matching row.
  Loaded bids likewise retain `JobStatusUID`; lock evaluation, status menus,
  and status grouping use that UID while the status name remains display-only.
  Remote Job Status and Employee changes refresh hierarchy-derived labels and
  active-bid access state, while Condition Type catalog changes refresh cached
  Condition labels through `CdnTypeUID`. Employee use/deletion covers the
  estimator, project-manager, and job-site-manager bid roles by UID. Despite its
  misleading column name, `BidDPCSubscribers.BidEmployeeUID` references the global
  `Employees.UID`; Employee deletion must use that direct schema relationship,
  while `BidTimeCards.BidEmployeeUID` references `BidEmployees.UID`.
  Master-data UIDs are authoritative primary identities. Reconstruction and
  mutation must reject a malformed table containing duplicate physical
  UIDs before choosing or changing any row; display ordering must never select
  between records that claim the same UID.
- Remote application merges are targeted by entity family. Do not publish
  EventBus events from polling workers, add remote commands to local undo
  history, reset a same-bid 3D camera, or acknowledge a batch until main-thread
  reconciliation succeeds. Annotation entity reconciliation carries the exact
  union of its previous and authoritative page ownership so Main and detached
  Plan surfaces cancel and project only affected pages; collection-level or
  unresolved annotation changes remain conservatively bid-wide, while detached
  named-view navigation still follows the authoritative bid annotation set.
  External writers that bypass OST Visualizer are not represented in this change
  feed.
- Takeoffs inherit bid-layer membership through their condition; `Takeoff` does
  not own a layer UID. SQL and Access share the canonical takeoff hydrator, and
  remote takeoff graphs must be validated before main-thread projection. Bid
  duplication reconstructs every copied internal reference from the complete
  bid relationship graph, while SQL import uses its raw interchange subset;
  regenerated row identities and GUIDs must not retain source-bid identity.
  Authoritative projects, bids, bid-owned layers, Condition/page folders, pages,
  Conditions, areas/typical areas, zones, takeoffs, and each typed annotation
  table require positive, table-wide unique integer UIDs. Access reconstruction,
  single-entity mutation/cascade, OST/OSP import, and Duplicate Bid reject
  malformed or duplicate owner identities before dictionary collapse or
  ambiguous mutation. A bid move/create must resolve its requested Project, and
  loaded takeoffs must resolve their required Page, Condition, and non-root
  Takeoff parent owners and must form an acyclic parent graph. Duplicate Bid
  and all shared Takeoff read/write/import paths require each child and parent
  to own the same Page. Failed Takeoff family reads, including deleted-record
  errors, must propagate instead of projecting an empty successful family.
  Copy, deletion, transforms, and atomic restore retain complete legacy descendant
  chains. Paste inserts those chains in topological order on both backends and
  preserves explicit external-parent markers even when UIDs overlap source IDs.
  Duplicate Bid rejects copied bid-internal references that are missing or belong to another
  bid before allocating destination identities, so a dangling source UID cannot
  bind to an unrelated regenerated row. Null optional references remain valid.
  Legacy UID-less `BidPageSettings` rows and intentionally orphaned hierarchy
  placement retain their separate supported compatibility contracts.
  Multi-resource Access mutations validate their complete target set before the
  first write: batch targets belong to one bid, relationship assignments resolve
  inside that bid, and root Layer/Condition-folder creation resolves the owning
  Bid before sequence or identity allocation. Takeoff, annotation, Area, and
  selected-page creation likewise require that authoritative Bid even if orphan
  companion rows carry the same Bid UID. New Bid page-folder references are
  local to the new bid, form one acyclic graph, and are inserted parent-first
  regardless of drag-produced payload order. Optional Bid Job Status, Estimator,
  Project Manager, and Site Manager references remain nullable; any value copied
  or written must resolve to its exact master-data table before the first write.
  Orphaned bid-owned rows may remain readable when their Bid is missing, but direct
  edits, moves, and deletes must resolve the authoritative owning Bid before the
  first write. When an optional Job Status or Employee master table is absent,
  unrelated Cover Sheet saves preserve the stored reference; an explicit new
  selection is unsupported and must fail without mutation.
  SQL plan preflight carries the expected Bid into its locked existence check,
  and queued Takeoff creation/paste locks every persisted Page, Condition, Area,
  and pre-existing parent Takeoff dependency. Plan paste also locks an external
  same-bid Named View referenced by a Hotlink; a cross-bid link retains that
  reference only when the Named View is part of the same copied payload.
  Plan clipboard snapshots use the current typed
  takeoff label-font state as authoritative over older raw storage extras.
- Unchecking or removing a SQL descriptor always detaches local state even when
  the server is unavailable. Remote session and lock cleanup is best effort for
  this path; connection-owned leases are allowed to expire after local runtime
  generations, drafts, deferred writes, tokens, and capabilities are invalidated.
- Remote plan updates use the bounded plan-update pipeline: capture an immutable
  page snapshot on the Qt thread, prepare color and render data on a worker, and
  apply one generation-guarded scene projection on the Qt thread. The SQL feed
  checkpoint remains pending until every registered plan surface completes.
  Accepted Main Plan projection rebinds the worker's detached Page snapshot to
  the authoritative Page before applying it, preserving the exact Page ownership
  used by context actions and selection projection.
- Schema v1 includes the commit-ordered feed, writer-mode gate, and mandatory
  snapshot isolation. Mixed-application editing must remain disabled unless the
  external change adapter and canonical resource-catalog checksum are validated.

### State and identity

- Treat persisted keys, protocol values, registry keys, action IDs, cursor modes, layer IDs, and annotation/tool types as contracts. Reuse the canonical owner instead of repeating raw strings.
- Keep ownership near the concept: domain for business identifiers, application for use-case/protocol DTO values, infrastructure for storage/transport details, and presentation for UI actions, cursor modes, tool metadata, and display text.
- Write user-facing English text (titles, labels, buttons, menus, tooltips, status text, message-box and user-shown error text, placeholders, report and export headings) only in `presentation/texts.py`, sectioned by area, with named `{placeholders}` filled by `.format(name=...)`; no fragments, call-site concatenation or f-strings, and separate singular and plural strings. `presentation/config.py` keeps layout and behavior values only. `tools/check_ui_texts.py` (pinned by `tests/tools/test_check_ui_texts.py`) fails on a new literal that reaches a presentation UI sink: directly, through a local, module or class constant (also a subclass value the base class shows, a parameter default or a closure), through a helper function or constructor parameter that ends in a sink, a lambda, `str()`, a menu-builder tuple, a `*_LABELS`/`*_ITEMS`/`*_STYLES`/`*_OPTIONS`/`*_CATEGORIES`/`*_CHOICES`/`*_TITLES`/`*_ORDER` display collection, an action-state `{"text": ...}` dict, `reporter.report(...)`, `ProgressDialog`, `label_text=`/`color_label=`/`dialog_title=`, or the message of an outcome type (`ApplyOutcome(...)` third argument or `message=`, `error_result(...)` second argument or `message=`; add a new outcome or result type that carries user text to `TEXT_ARGUMENT_POSITIONS`/`TEXT_ARGUMENT_KEYWORDS`). It cannot follow return values or tuple unpacking, so text returned from a function must already come from `texts.py`; an exception goes in `tools/ui_text_allowlist.json` with a reason. User-facing text raised in domain, application or infrastructure (exception messages that reach a dialog, status bar or message box, `user_message=`/`message=`/`error=`/`reason=`/`detail=` result fields, error factories, text returned by a `*_reason`/`*_message`/`*_error_text` function, and MCP replies written for people) lives in `shared/texts.py` under the same rules, sectioned by module (`# Infrastructure: infrastructure.sql.writer`); exception classes and codes stay with their owner and only the message comes from a constant, and presentation imports such text from `shared/texts.py` rather than copying it. The same guard scans these layers for people sentences (three or more words, capital start, final punctuation, no code tokens) in those positions, with the same empty allowlist; it also flags any text of two or more words in the message slot of a registered message type (`LOWER_STRICT_MESSAGE_POSITIONS`, today `TagWarning`) and literals passed to a factory function or method whose parameter flows into a raised error or result message (followed across lower-layer modules). Contracts stay where they are: SQL and `THROW` text, driver-message matches, persisted values and seeded rows ("Deleted Bids", "New Status"), developer diagnostics naming fields or tables, and log-only messages. The fallback names a writer stores for a new row without a name are constants in `shared/texts.py` ("New Folder", "New Pay Class", "New Condition Type"); "New Status" stays in `settings_operations.py` as a contract, allowlisted in `tools/ui_text_allowlist.json`, and the stored-value tests in `tests/infrastructure/mdb/components/test_settings_operations.py` pin all four. The `mcp_takeoff` proxy keeps its own text because it may import only the stdlib and `application/dtos/ai_takeoff_dtos.py`. MCP tool replies to the AI client that name tool parameters or tools (`AiTakeoffRequestError`, `McpReadError`, `RegionTooComplex`, the takeoff hints such as "call propose_scale again", and MCP reply data like the "Unassigned" area name) are API text like the JSON-RPC errors and the golden tool catalog and stay with the tool code; what the review dialog shows a person (assumption and warning values and reasons, changeset summaries, default slab names) lives in `shared/texts.py`. In the lower layers the guard also reads people sentences in return values, list and tuple elements, mapping values, `.append`/`.extend`/`.insert` arguments, assignments and parameter defaults (calls such as an exception constructor stored in a variable are not read), and in presentation people sentences passed to `.append`/`.extend`/`.insert` (lines collected for a message). The lower-layer scan also reports a capitalized text of two or more words without final punctuation in a result keyword (`error_message=`, `message=`, `error=`, `user_message=`, `server_message=`, including the `x or "..."` fallback), and progress steps in both layers (`on_progress(..., text)`, `_report_progress(callback, text)`, `report(index, total, text)`, `_report(index, total, text)`, `progress(text)`, `progress_callback(text)`; in the lower layers a single word counts). It also reports, in both layers, a sentence of three or more words with final punctuation appended to a list named `*warnings`, `*notes` or `*messages` (the tower crane warnings were built this way), an f-string with a word in a function whose name contains `filename` or `file_name` (default export file names), and a fallback display name built from a capitalized word and a value (`name or f"Project {uid}"`, `x if x else f"Bid {uid}"`; `f"Condition_{uid}"` export identifiers are not names); in presentation it also reads any keyword argument ending in `_text`, `_title`, `_label` or `_tooltip` (`accept_button_text=`). In every layer it reports an f-string with text other than an extension assigned to a variable whose name contains `filename` or `file_name` (`default_filename = f"{bid_name} - {page_name}"`; `f"{name}.{extension}"` is not text); in presentation a word used as the fallback inside an f-string (`f"AI: {summary or 'takeoffs'}"`); and in presentation and application a capitalized word or a unit (mm, cm, in, ft, px, pt, m) appended after a value in an f-string (`f"{rise}/{run} Pitch"`, `f"{value:,.2f} mm"`), outside logger calls, raised errors and `context=` log text. Still manual, because no shape separates them from data: a plain fallback word (`bid.name if bid else "Bid"`, parameter defaults such as `bid_name: str = "Bid"`; export identifiers such as "Unknown" and font names like "Arial" share the shape), `display_name` properties and names put in export or viewer dictionaries, a default file name built inline without such a variable or function name, texts composed from constants with f-strings or `"\n".join` (window titles, tooltip lines, lists of messages), a word or phrase inserted into another text through a variable (a mode or status value, an AM/PM word), a lowercase word appended after a value (notes-tag defaults such as `12 ft` and MCP replies to the AI client share the shape), a word used as an f-string fallback in the lower layers (developer diagnostics such as `'not retryable'` share it), and progress callbacks under yet other names; move them by hand. The guard also reports, in every layer, display text in a constant named as text (`*_LABEL(S)`, `*_TEXT(S)`, `*_TITLE(S)`, `*_MESSAGE(S)`, `*_TOOLTIP(S)`, `*_CAPTION(S)`, `*_HEADING(S)`, not `*_LOG_*`; identifiers, unit symbols and regular expressions excepted) and a phrase of two or more words with a capital or digit start as the default or keyword value of a name or text parameter (`name`, `title`, `text`, `label`, `message`, `tooltip`, `caption`, `heading` or a name ending in one of them, not fonts: `creator_name: str = "Fabian J"`, `name="Page 1"`, or a row field such as `"Name": row.get("name", "New Pay Class")`); in the lower layers a `Label: ` prefix joined to a value in a returned `*_message`/`*_reason`/`*_error_text` or a `*Details(...)` argument (`"Schema mismatch: " + ...`); in presentation visible text in HTML built in code (tags, entities, placeholders, style blocks and link addresses removed) and text given to a local subclass of a widget or item class; and, in presentation and application, a connector word between values (`f"{low} to {high}"`) or a word in a `strftime` format. A `presentation/texts.py` constant whose text of two or more words equals a `shared/texts.py` constant is reported as a copy; import the shared one. Contracts also stay: the default layers, registry names, config values ("Solid", "Original", "Transparent"), schema text, export identifiers and MCP replies. No production literal may repeat a texts constant: a string of two or more words (with a letter outside its placeholders) that equals a constant of either texts module exactly (placeholders normalized, case and punctuation exact; `mcp_takeoff` excluded) is reported with the constant's name, and contracts that must not follow UI wording (the data folder and registry name "OST Visualizer") go in `tools/duplicate_text_allowlist.json` with a reason. A log message that is the same text the user sees, or that passes it through `context=`, `reason=`, `detail=` or an outcome field, uses that constant. Log texts: a logger call whose literal is a plain developer message (technical names, table or field names, driver details, state dumps, terse "Failed to ..."/"Error ..." lines, cleanup step names) stays where it is; a logger call whose literal is an explanation sentence (capital start, six or more words, no code tokens, and a clause break such as ", but", ";", " so ", " because " or a final period, for example "Page {page_uid} was renamed in {db_path}, but the reload after the rename failed") is log text and lives in the texts module of its layer as a `*_LOG_*` constant, formatted with `.format(...)` at the call site. `check_ui_texts` reports any other one; `tools/log_text_baseline.json` is empty, because every log explanation is a `*_LOG_*` constant, so a new log text has no exception.
- Wording in `presentation/texts.py` and `shared/texts.py` follows the majority style measured on 2026-11-26 (counts are majority:minority before that round); `tools/check_text_wording.py` (pinned by `tests/tools/test_check_text_wording.py`) enforces the mechanical part:
  - Capitalization: Title Case for window and dialog titles (140:3), buttons (11:2), menu items and toolbar actions (34:0), menus (4:0), tabs (3:0), group boxes (10:0) and column headers (12:0); small words (a, an, the, and, or, of, to, in, on, at, for, by, with, from, as, per, while) stay lowercase. Sentence case for check boxes and radio buttons (26:10), labels (27:11) and messages. Tooltips take sentence case or Title Case (20:12 on 2026-11-26; Title Case allowed since 2026-12-16), so a tooltip that repeats its action's label may keep it ("Zoom In") or use its sentence-case form ("Zoom in"); a tooltip that is neither ("Zoom in on the Drawing area") fails the check.
  - Domain nouns (condition, takeoff, bid, project, layer, folder, page, area, annotation, scale) are lowercase in running text (168:34; most capitals were in menu-style texts); named places keep their names: Open Files, Deleted Bids, Options, Summary CSV, Takeoff tab, Named View.
  - Punctuation: messages end with a period, question mark or exclamation mark, or with an appended placeholder sentence; this includes a complete sentence passed on as an error result or refusal reason ("The active bid is locked.", "Failed to load file."), while status values, fragments inserted into other texts and log texts are not messages. Buttons, menu items, headers, group boxes and fragment tooltips have no final period. The wording guard reports a sentence (capital first letter, four or more words, a finite verb such as is, could or failed) kept as a label without its final period. Field labels in front of a control end with a colon (23:12). Commands that open a dialog to ask for more input end with three periods `...` (15:1 against the ellipsis character, counting the menu builder and status text). Hyphens only, never en or em dashes (2 en dashes in texts); straight quotes only; double quotes around a quoted name or value (11:3); no space before punctuation; slash pairs have no spaces (Hide/Show, OST/OSP, 2D/3D). Field labels that end with a colon are sentence case, and a label passed to `addRow` must end with one. A command keeps one form: never the same text both with and without `...`. Single-quoted phrases are not used; a named place needs no quotes. Lists use no serial comma (5:2); the two texts that use one are kept on purpose. A run of three or more capitalized words is reserved for SQL and license status texts; warnings say "This cannot be undone."
  - Spelling and terms: US English (meters, color, gray, predefined); hotlink, one word (57:7 across the code); errors start with "Failed to" (46:4 against "Unable to" and "Error creating"); Delete removes data, Remove takes an entry out of a list; New creates; OK, Cancel, Apply, Close. Keep "cancelled" (the codebase uses it throughout; both forms are US English). "Please" is optional and kept where it is. Reload is the command and the database reload ("Reload the database", "SQL: RELOAD REQUIRED"); Refresh is only for a list or view that updates in place without reloading ("the conditions list could not be refreshed"); Reopen means closing and opening the database or bid. The wording guard reports a sentence that uses refresh and names the database or bid but no list, tree, view or projection ("Failed to reload database file: {exc}", "a controlled database reload"). Named View keeps its capitals in running text. The narrow Conditions sidebar headers say "Qty 1" to "Qty 3" to fit the column; the Condition Summary headers have room and say "Quantity 1" to "Quantity 3".
  - Spacing: a space follows a sentence end, comma, semicolon or colon inside a text ("transaction. The", never "transaction.The"); `check_text_wording` reports a missing one, ignoring placeholders, file names and dotted names, decimals, times, drive paths, URLs and the input syntax in `INPUT_SYNTAX_TOKENS` (`host,port`).
  - Units and numbers: a space before a unit (`{point_size} pt`, `3.2 m`, `{width} px`, `Slab {thickness:g} in`; 4:2; the guard checks px, pt, in, ft, mm and cm), none before `%`; "a SQL", never "an SQL" (3:0); AI takeoff assumption values are lowercase phrases ("leak check skipped", "1 hole left out"; 8:0); feet and inches as `10' 6"`.
  - Placeholders: `{name}` for an item's name (6:5); separate singular and plural strings chosen by count, never `(s)`; full sentences only, never a verb or noun fragment inserted into a sentence. A word that changes with the case (an operation, a status, a unit or range kind, a field label that is not a control's name) gets one full string per case: the license success texts, the path-probe reasons with and without a location, the notes-tag warnings per value kind and range, the changeset status refusals and the plan view missing-file texts each have a string per case. A control's own name ("Height", "Add Length") may still fill `{label}` like `{name}`. Placeholder names say what they hold (`{bid_count}`, `{entered_value}`, `{reason}`), never `{value}`, `{text}`, a single letter or a numbered suffix. Abbreviated numbers keep their period ("No.", "Job No.").
  - Progress steps (the text a progress dialog shows in bold after its label) start with a capital letter (17:11 measured on 2026-11-27; the 11 were the Access database creation steps and the duplicate and paste steps): an action starts with an -ing verb ("Creating database", "Writing OST"), an object being processed is named ("Bid 2 of 5", "Element {uid}"). Every progress frame names its operation and shows the step or name as a value after a colon, one frame per operation family (`PROGRESS_DIALOG_LABEL_*`: "Exporting: <b>{name}</b>..." for every export, "Importing: <b>{name}</b>..." for every import, "Database setup: <b>{name}</b>..." for Access and SQL Server, "Duplicating: <b>{name}</b>...", "Pasting: <b>{name}</b>..."), so no step is spliced into a sentence. Duplicate and paste steps are verb phrases ("Writing bid data", "Reloading project data", "Assigning the project"), and a name shown before the first step starts with a capital ("New database", "Selected bid"). `check_text_wording` reports a constant passed to a progress position or as a progress dialog's first argument that starts with a lowercase letter, and a `PROGRESS_DIALOG_LABEL_*` frame of any other shape.
  - Developer wording never reaches a person: no raw exception text, `returned False`, `Error:` prefixes or file-format internals (CAB, XML element names, table and UID diagnostics) in a dialog, status line or result shown to the user. Export, import and reload failures say what failed and what the user can do (`EXPORT_SERVICE_MESSAGE_THE_FILE_COULD_NOT_BE_WRITTEN`, `EXPORT_SERVICE_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE_EXPORT`, `OST_IMPORTER_MESSAGE_*`, `OSP_IMPORTER_MESSAGE_THE_OSP_FILE_IS_DAMAGED`), and the same code path logs the developer detail (exception, native writer error, integrity issues, format key) through the error helper (`show_error`/`show_warning` with the exception) or `logger.exception`. A specific cause is named, one full sentence per cause, only when it comes from a known exception type or Windows error code (`domain/services/file_error_reasons.py`: file not found, destination folder not found on a write, access denied, file open in another program, disk full, network location unavailable); `describe_failure` and `describe_write_failure` put it into a "... {reason}" template, `user_failure_message` falls back to the action's own text, and every other error gets the generic sentence. New code does not show lower-layer `RuntimeError` or `ValueError` text because of its type alone (developer invariants use the same types; the layers dialog shows its own failure text for them); only an exception whose messages all come from a texts constant (a domain refusal such as `ActiveBidLockedError`, the Access maintenance backend, `DatabaseCatalogError`) is shown as it is. The same failure gets the same sentence on every path: a write failure is `EXPORT_SERVICE_MESSAGE_THE_FILE_COULD_NOT_BE_WRITTEN` (or its `_REASON` form) on the CSV, OST, PDF, OSP, OBJ, DXF and HTML exports, an unexpected export error is "An unexpected error stopped the export...", a damaged file is "... is damaged or uses an unsupported format, so it cannot be imported." on the local and the SQL import, and "Please ensure you have write permissions..." appears only in the generic write sentence. No text sends people to the log ("See the log for details", "Check logs"); `check_text_wording` reports one.
  - No `&` accelerators or shortcut text appear in `texts.py`; add them only together with the real shortcut. Keyboard keys are never written as text: the Keyboard Shortcuts dialog shows them with `QKeySequence.toString(NativeText)`; only mouse gestures and key descriptions that are not a sequence (`SHORTCUTS_LABEL_GESTURE_*`, `SHORTCUTS_LABEL_KEYS_*`) are texts.
  - In `shared/texts.py`, and in `presentation/texts.py` for a constant no usage reaches, the kind comes from the constant name (`_MESSAGE_` messages, `_STATUS_` status texts, `_LABEL_` labels and progress steps, `_TITLE_` titles in Title Case, `_TOOLTIP_` tooltips in sentence case); `_LOG_` constants are developer log texts that keep their wording (single quotes, `(s)`), checked only for meaningful placeholder names and spacing. Still manual: the ellipsis on a command that opens a dialog (the guard only refuses one command in both forms), field-label colons outside `addRow`, and case for a text with neither a usage nor a kind in its name; `SHOUTING_EXEMPTIONS` in the wording guard keeps SQL Server permission names such as CREATE ANY DATABASE.
  - The 3D viewer HTML template (`presentation/visualization/renderers/threejs/templates/viewer.html`) keeps its own text because it is a static export page; its buttons use Title Case like the app, and the wording guard checks them. Lookup keys that look like text (menu keys from `menu_builder.py` titles, Takeoff Toolbar group names, default names that reach the database, such as "New Folder" (proposed by the Cover Sheet and the Conditions panel) and "New Project" (stored by the project tree)) must not be reworded without changing their readers; `tests/presentation/components/test_menu_builder.py` pins the menu keys `menu_controller.py` looks up.
- Names of text constants, in `presentation/texts.py` and `shared/texts.py`: `OWNER_KIND_WORDS` (older sections `OWNER_WORDS_KIND`; both stay, never convert one to the other). `tests/architecture/test_text_constant_names.py` enforces the part a program can decide:
  - OWNER is a module that uses the text (its file name) or a feature listed with its reason in `FEATURES` in that test. A text used by several modules keeps the prefix of one of them.
  - KIND says what the text is (`MESSAGE`, `LABEL`, `TITLE`, `TOOLTIP`, `BUTTON`, `STATUS`, `LOG` and the others in `KINDS`). The wording and text guards read it, so change it only when it is plainly wrong.
  - WORDS of a `_MESSAGE_` or `_LOG_` constant are whole words of the text, in the order of the text, usually its first ones. When two texts of an owner start alike, go on to the words that tell them apart; never end in a counter (`_2`). A short text uses its own words or the true name of what it belongs to; a name with no word of its text needs an entry with a reason in `ROLE_NAMES`.
  - At most 88 characters, and 84 for a new name: the formatter puts a longer name and its text on one line, which soon passes the 120 of E501.
  - When a text changes, rename its constant in the same change if the old name no longer says it, everywhere it appears (source, tests, documents and both ledgers).
- Keyboard shortcuts: `presentation/managers/shortcut_registry.py` is the single list of every shortcut and mouse gesture the Keyboard Shortcuts dialog (Help > Keyboard Shortcuts..., `dialogs/keyboard_shortcuts_dialog.py`) shows; the dialog reads nothing else. To add a shortcut: a `QAction` or `QShortcut` key goes into `_SHORTCUTS` in `presentation/managers/shortcut_manager.py` under its `ShortcutId` (valued by the action id), is applied with `ShortcutManager.apply_to_action` or `register_shortcut`, and gets one `_action(...)` entry (the dialog takes the key from the live action); a key handled in `keyPressEvent`, `keyReleaseEvent`, `event` or `eventFilter` gets a `KEY_*` constant in the registry, the handler compares `event.key()` only with that constant, and the entry names it in `handler_keys`; a mouse gesture gets a `_labelled(...)` entry in one of the mouse categories, with any Options condition written into its context text. Texts go in `texts.py` (`SHORTCUTS_LABEL_*`). `tests/architecture/test_shortcut_key_scan.py` fails on a literal `Qt.Key` or an undeclared name compared with `event.key()` (exceptions go in `tests/architecture/shortcut_key_allowlist.json` with a reason) and when the `KEY_*` names handlers import differ from the names the entries declare; `tests/presentation/managers/test_shortcut_registry.py` checks one entry per `ShortcutManager` key, no key twice in one context, and texts from `texts.py`; `tests/integration/shortcuts/test_keyboard_shortcuts_dialog.py` checks the live main window and detached 3D window shortcuts against the registry in both directions. Delete on the Takeoff tab acts on the selection of the focused view: the 3D view shows every checked page and keeps its own selection, so with the focus inside `opengl_viewer` `MainWindow._delete_selected` calls `OpenGLViewer.delete_selected`, otherwise `plan_view.delete_selected`; both end in `PlanViewActionHandler.on_elements_deleted` (one undo entry, bid lock and SQL handling), and the 3D key handler only runs while the window action is disabled (`tests/integration/selection/test_delete_focus_routing.py`). Detached windows handle Ctrl+D in the plan view key handler with `duplicate_selected`, the same copy and paste requests their Ctrl+C and Ctrl+V send; there is no plan-item Cut in any window (`tests/integration/shortcuts/test_detached_duplicate.py`).
- Error reporting: a user-triggered action that fails (save, import, export, open, delete, paste, rename, reload, compact/repair, license and so on) shows its `texts.py` (or `shared/texts.py`) text through `presentation/utils/messagebox.py`: `show_error` (critical box), `show_warning` or `show_info`, each `(parent, title, message, exc=None, *, context=None, logger=None)` (`show_info` takes no `exc`). One call logs once and shows: the record is `title: message`, prefixed by the developer `context` (`"<context> [shown: <title>: <message>]"`), at ERROR whenever `exc` is given (with its traceback) and otherwise at ERROR, WARNING or INFO by the variant; it goes to `logger=`, else the caller's module-level `logger`/`_logger`/`LOGGER`/`_LOGGER`, else the messagebox logger, with `stacklevel` naming the caller. Text that is the exception's own message is not logged a second time. The helper never raises (a failing logger or box is swallowed; KeyboardInterrupt is not), a missing or deleted parent shows an unparented box, and while Qt is closing down or a registered shutdown probe reports a close (`MainWindow` registers `_application_shutdown_in_progress`: collaboration shutdown pending, complete or finalized) it logs with "(not shown: the application is shutting down)" and shows nothing. Pass the caught exception and fold the developer log line into `context=` instead of logging separately. Input validation (a typed or picked value rejected before any write: empty, malformed, out of range, a duplicate name, a missing required selection, or a typed name that is unknown or matches more than one item, such as "Rise must be a number.") calls `show_warning(..., validation=True)`: it logs at INFO, the level already used for other refusals the user corrects at once ("AI changeset request ignored"), never passes `exc`, and still shows the warning box; DEBUG is not used because `app.log` records INFO and above, and every shown dialog needs its log entry. Precondition refusals ("No database is loaded.", "Cannot delete the last page in the bid.") stay at WARNING. `tests/presentation/utils/test_messagebox.py` pins that every validation-vocabulary message and every plain `ValueError` handler warning passes `validation=True`. `show_warning(..., modal=False)` logs the same way and opens a non-blocking warning box (returned, deleted on close, never during shutdown); a rejected SQL takeoff placement uses it: "1 takeoff was not placed. {reason}" or "{takeoff_count} takeoffs were not placed. {reason}", the reason being the result's message, else the synchronization conflict's reason, else "The database rejected the placement."; the rejected previews leave the selection. Who triggered an action is passed explicitly, never guessed from the call stack: `UndoRedoService.undo`/`redo(user_initiated=True)` (the keyboard and menu signals keep the default; a programmatic caller passes `False`, gets `False` back and only a log record; the component builder sets the plan view as the dialog parent), and the detached window's navigation source, one `DetachedViewNavigationSource` (`application/dtos/detached_view_navigation.py`, values `hotlink`, `combobox`, `named_view_combo`, `window_toggle`, `restore` and `refresh`, never persisted). Every caller names its own: the hotlink use case passes `HOTLINK`, the page and Named View combos `PAGE_COMBO` and `NAMED_VIEW_COMBO`, the Annotation and View window actions (toolbar, menu and shortcut all arrive as `toggled`) `WINDOW_TOGGLE` through `functools.partial`, the workspace restore `RESTORE`, and `update_page` sets `REFRESH`. `open_view`, `_create_window` and `load_view` take it as a required keyword, `load_view` and `MainWindow.set_annotation_window_visible`/`set_view_window_visible(True, ...)` raise `ValueError` without a valid source (there is no `unknown`), and `tests/application/dtos/test_detached_view_navigation.py` fails on a call that omits it. `USER_NAVIGATION_SOURCES` (hotlink, both combos, window toggle) show a dialog for a failed page load or Named View focus; `restore` and `refresh` only log. `NAMED_VIEW_FOCUS_SOURCES` (hotlink, Named View combo, window toggle, restore) focus a target Named View, as an open with a Named View did before. Non-modal notices and dialog error labels call `log_user_notice(level, title, message, exc=None, ...)` (Qt message notifier, AI undo refusal, AI review errors). Background, retry, cleanup and close paths never open a modal: they log, or show a non-modal notice. A locked-bid refusal stays silent (log only); on Access it arrives as a `False` return, so only a raised exception gets a dialog there. `MainWindow` still shows the documented SQL collaboration cleanup warning once while closing. `tools/check_ui_texts.py` (pinned by `tests/tools/test_check_ui_texts.py`) also fails on `QMessageBox.warning`/`critical` calls outside the helper module and on `QMessageBox.Icon.Warning`/`Critical` in a module that never calls `log_user_notice`; exceptions go in `tools/error_dialog_allowlist.json` (empty) with a reason. The helper's `context=` and `logger=` are developer data, not UI text. The UI-text guard also follows `"sep".join(...)` over comprehensions and lists, a local mapping read with `.get(key, default)`, and a `*Details(...)` call inside a raised error.
- Do not use display labels as logic keys when a stable ID, type, enum, registry entry, or value object exists.
- Prefer registry and service lookups over type-specific branches. Special-case behavior only when the domain model proves the behavior is genuinely different.
- Mirrored UI/render state is acceptable when synchronized from an owner; avoid adding competing mutation paths or extra refresh/event dispatch paths.
- `UIEventCoordinator` owns the canonical cross-view takeoff selection and its
  takeoff-to-condition sidebar projection. Direct 2D/3D user selections update
  that owner; mirrored viewer updates remain non-emitting. Explicit Plan View
  selection commands reclaim that projection even when the selected takeoff IDs
  are unchanged. Plan cursor mode is authoritative for interaction state, and
  its toolbar actions must remain in the existing exclusive action group rather
  than using signal-blocked checked states that bypass group exclusivity.
- Annotation-layer visibility is authoritative in `ProjectDataService`. Plan
  snapshots must retain hidden annotations so every open plan surface can
  reveal the existing scene items when the layer is enabled; do not filter
  hidden annotations out during viewer hydration.
- An editable empty Bid layer collection still permits creating its first
  layer; only controls that operate on existing layers are disabled.
- Page-setting controls retain Bid-owned Area choices independently from their
  active Page projection. Losing the active Page clears and disables only the
  Page-owned scale/Area selection instead of displaying state from a deleted
  Page or treating the Bid itself as unloaded.
  Detached scale controls use the shared custom-scale formatter and clear their
  value when the Page disappears. Page Area projection, including rejection
  rollback, refreshes the Main settings bar as well as all affected canvases.
- Condition Summary authoritative refreshes preserve the current row and
  expanded branches only while their complete logical tree paths still exist;
  removed rows clear selection and action availability.
- Condition and Condition-folder inline rename labels remain authoritative until
  successful persistence projects the new name. Submission, a blocked prerequisite
  flush, or SQL rejection must not leave an unpersisted label on the tree.
- Nested picker cancellation discards drafts but retains confirmed catalog
  deletions in the parent. Cover Sheet catalog refresh preserves cancelled
  pickers' parent combo draft text separately from the selected master-data UID.
- Plan mutation completions may restore previews, selections, editor properties,
  or placement tools only while their captured database, bid, and page still own
  that surface. Pending or granted geometry edit leases are released when the
  surface loses edit access, and a delayed grant must revalidate both access and
  page ownership. Main and detached Plan surfaces retain mutation history for a
  committed operation only while its captured bid remains the active history
  owner; a stale completion must not project old interaction state or attach an
  old-bid command to a newly navigated context. If authoritative hierarchy
  refresh removes the detached surface's bid, clear its undo history before
  refreshing or retargeting the window. Exact remote annotation ownership on an
  unrelated page must not clear that detached page's local undo history.
  A replay whose page, takeoff or annotation is gone raises
  `HistoryTargetUnavailableError` (`undo_redo_service`) instead of rescaling
  against a fallback scale; `push_local` lets it reach
  `_submit_history_transition`, which keeps the entry and shows "The change
  could not be undone because the page or item it belongs to no longer
  exists. It is still in the undo history." A refused Redo leaves the redo list.
- Remote history rule (decided 2026-12-20): a remote change drops only the
  undo/redo entries it touches. `MutationHistoryEntry.identities()` is the
  entry's takeoffs (`("takeoff", uid)`, the current uid after a rebind), its
  annotations (`("annotation", "type/uid")`) and the `dependencies` its replay
  uses by value: the Conditions of a placement, paste or delete (their undo or
  redo re-inserts on them, `_condition_history_dependencies`), both Conditions
  of a `takeoff_condition` edit (`_property_history_dependencies`) and the Page
  of an overlay placement. `UndoRedoService.invalidate_remote_changes(bid_ref,
  resources, unknown_types)` removes READY entries of that bid whose identities
  meet a changed item or an unknown kind, and every entry that records nothing
  (the AI changeset entry); entries in flight are left to their result.
  `remote_content_history_changes` maps a remote bid-content event (a family
  without item uids is an unknown kind, so an unrecorded cascade still drops
  that kind) and `condition_history_changes` a Condition event (no uids: every
  Condition-dependent entry; a delete or bulk refresh also every takeoff and
  annotation entry). Main (`_invalidate_remote_bid_visuals`,
  `_on_conditions_changed`, `_on_remote_areas_changed`) and detached windows
  (`_on_remote_bid_content_changed`, `_on_conditions_changed`) call it; an Area
  is existence-only, so a remote Area change drops only the entries that record
  nothing. A full clear stays for a bid switch, an external file change, a
  removed bid or hierarchy context and a local Area delete. An undo or redo the
  server refuses (CONFLICT, or a queued write dropped by
  `_mark_items_changed_remotely` because its item changed before it ran) is
  removed from both stacks, so older entries stay usable; there is no
  `CONFLICTED` state. Its one status notice is the conflict event's stale or
  dependency notice; the history shows no dialog for it.
  `HistoryRemoteChangeHuntTests` runs a seeded model of polls, remote edits,
  local edits, undo and redo.
  A refused Undo or Redo with a known reason raises `HistoryStepRefusedError`;
  it is told in the status bar only, also for a hotlink whose Named View is
  gone.
  `ProjectDataService.add_takeoffs` takes the stored extra columns; an inserted
  or restored takeoff keeps them for the next delete, without the bid-scoped
  numbers of another bid.
  Access placements, moves and curve changes are converted from the drawn to the
  project scale like SQL ones, before the save, because the save can redraw the
  plan. A refused page scale of a detached window is told once in that window
  (`tell_lost_change`), or in the main window when it has closed; a conflict has
  its own notice. The two internal sentences about a stopped collaboration
  (`_INTERNAL_REFUSALS`) are replaced by the general one.
- Active multi-Condition placement captures the authoritative Condition
  instances selected on entry. A remote delete, retype, visibility change, or
  same-UID authoritative replacement of any captured Condition exits placement.
  Layer-visibility suspension retains the exact Bid and Condition owners of the
  interrupted tool as well; showing a layer must not resume interaction against
  a replacement object that merely reuses those UIDs.
- Plan View scene bands live in `presentation/scene/plan_view_z_order.py`. Placement previews take their z-values from that module (takeoff previews from the takeoff body band above every placed takeoff, annotation previews from the same band as the placed annotation) so a preview stacks against annotations exactly as the placed item does; do not hard-code a second z-value for a preview. Placement handles and validity outlines are interaction affordances and stay above the bands.
  Overlay-only imagery owns the primary page-image band, while Show Both may
  project its overlay into the foreground-image band. Base, overlay, composite,
  high-resolution, and overlay-move preview imagery must all remain below paper
  Highlights, while takeoff bodies remain above them; source type alone must
  not determine stacking.
- Each Plan View keeps its own viewport. A reload of the same page that only changes appearance or calibration (show mode, invert, bitonal, scale-derived overlay units, overlay rectangle, rotation, deskew) re-applies a snapshot of that view's own zoom and center taken when the reload begins, never the Page's stored state; reloads that change geometry (page, image, rotation, flip, size) still restore the stored page state. Only the main Plan View writes its viewport into the shared `Page` (`zoom_fac`, `current_x`, `current_y`); detached annotation windows hand their camera to their own view with `set_view_state_for_next_load` and are created with `set_owns_page_view_state(False)`, so no window adopts another window's viewport. Restoring a viewport flushes the view's posted scroll-bar update (`_settle_scroll_bars`) between the scale and `centerOn`, so the first frame after a page switch is painted with the final scroll bars and takeoffs do not move by half a bar; a PDF placeholder keeps the source width and height for every stored rotation, like the render it stands in for (`tests/integration/pages/test_page_switch_takeoff_stability.py`).
- Multi-takeoff transforms derive one model-space selection pivot from the
  complete footprints owned by `presentation/visualization/core/geometry/takeoff_geometry.py`.
  Linear thickness, the Plan View minimum rendered line thickness, curves, Area
  vertices, and Count/Attachment dimensions, display size, shape origin,
  rotation, and minimum rendered symbol size all contribute; convert those
  display minima through the page coordinate system once. Scene-item bounds and
  condition labels do not own transform geometry. Point symbols apply their
  dimensions and display scale in local shape space before one Cartesian
  rotation; do not fold rotation into an ellipse's parametric sample angle.
  Curved Linear reflections reverse the stored signed curve offset exactly once;
  rotations preserve it.
- Linear placement angle/distance snapping runs in OST model inches before
  transforming preview endpoints to render coordinates. Release uses the same
  model-space contract. Takeoff position writes preserve floating-point precision
  through the shared MDB/SQL serializer; do not quantize snapped coordinates again
  during insertion, geometry save, or curve updates.
  Legacy schemas may omit default-valued optional Takeoff fields, but a requested
  parent, rotation, curve, negative flag, or Bid Area assignment requires its
  persistence column. Curve changes require both Position and Curve.
- Attachment placement, paste, movement and rotation validate the full rotated
  Condition footprint against its owning Area and Backouts. Never substitute a
  center-point test. Backouts validate containment, sibling overlap and Attachment
  collision. Group preview and commit use complete candidate child geometry and
  reject invalid transforms atomically; all descendants use the same group pivot.
  Child-only paste tries every eligible Area and validates pending siblings together;
  its MDB and SQL writes use the atomic Plan-items mutation. Authoritative refresh
  cancels unflushed gestures before replacing parent objects.
  Nested Area vertex edits retain containment of their own children. Parented
  Count/Linear records remain their Condition's geometry family; they are not
  polygon cutouts. Child paste reuses shared footprints and preserves a curved
  Linear's trailing scalar offset during translation. Every Area rotation path
  rotates both Count and Attachment child orientation together with position.
- Intelligent paste: the handler passes the source anchor (first vertex of the
  first copied root Takeoff, else the first annotation anchor) and the pasted
  anchor (source anchor plus the paste delta) to
  `mark_intelligent_paste_drag_pending`; the drag anchors on the pasted anchor,
  never on the order of the pasted UIDs (the Access writer sorts its UID maps,
  and children never provide the source anchor). Without a pasted anchor the
  view falls back to the first pending item, skipping an odd ink header like
  `annotation_paste_anchor`. Snap flags are screen axes: guides use them as is,
  and the OST correction swaps them when the page transform swaps axes (90 and
  270 degrees, with or without flip). MDB, SQL and detached-window pastes arm
  the drag only when they also select the pasted items. With snap on, a
  guided axis is never rounded to the snap increment: the view records the
  guided OST axes (`intelligent_paste_guided_axes`), and the group delta, the
  single-item anchor move and the one-point handle move keep the exact
  aligned value on those axes; only an unguided axis snaps.
- A plan right-click on an Area or polygon/cloud annotation edge or vertex
  replaces the selection with that item only when it is not already selected;
  a multi-selection that contains it is kept, so the menu's Delete and other
  commands act on every selected item.
- Minimum snapped Takeoff placement tolerates floating-point subtraction roundoff;
  subminimum previews cannot become last-valid commits. Polygon validation rejects
  degenerate, self-touching and nonfinite geometry. Area and centroid calculations
  use a local origin to avoid cancellation for translated fractional polygons.
- Attachment quantities and Bid Area usage remain independent of Area Backout
  subtraction. Scoped Area totals retain child dependencies on other Conditions.
  OST exported totals honor negative quantities; PDF export treats only Area
  children as cutouts and retains parented Count/Linear geometry. MCP Takeoff
  counts likewise exclude only Area Backouts. Delayed selection and history
  projection require a live Plan Qt owner that has not entered cleanup.
- Curved Linear arc direction (`uom_service._advanced_curve_points`, used by
  quantities, and the native `linear_geom` arc builders, which share one rule)
  is the arc through start, control and end: the sweep runs counter-clockwise
  from start to end when the control point's counter-clockwise angle from the
  start is within the start-to-end angle, otherwise clockwise (angles taken
  modulo 2 pi). A sweep over 180 degrees is measured as the long arc whatever
  the control point's distance from an endpoint; On-Screen Takeoff confirmed
  start 0, control 250, end 251 degrees measures the 251 degree arc. A control
  point equal to an endpoint (within `1e-9` of the chord length) is a straight
  chord, with the chord's length. Exactly collinear controls keep the quadratic
  fallback. Python and native must change together; the native extension
  `ost_linear_geom` is git-ignored and must be rebuilt from `linear_geom.cpp`.
- `pdf_exporter` computes a curved Linear's `area_sf` from chord x thickness,
  not the arc. The native PDF writer uses it only as a `> 0` gate (page scale
  and `/Measure`, annotation `/Measure` and appearance); it is not written to
  the PDF or exposed in any API. Captions and quantities use the arc. Left
  as is.
- `calculate_condition_quantities` raises `UnsupportedConditionTypeError` (a
  `ValueError`) for a Condition type outside 0-3. `compute_page_quantities` and
  the OST exporter skip such a Condition with a logger warning (uid, name or
  type) and report zero quantities, so it appears with zero quantities in
  summaries, MCP/AI reads and the OST export; the elevation callout keeps its
  text and drops the cubic-yards line. There is no UI or DTO flag, only the
  log. Elevation text with a zero denominator (`1/0`) raises `ValueError` from
  `position_parser`; `bid_data_reader` and `settings_operations` log a warning
  per Condition and continue.
- Multi-item movement applies one grid-snapped model-space translation to the
  complete selection. Preview, commit, Access/SQL persistence, and undo/redo
  preserve every item's original offset; do not snap each item independently.
- Tracked body drags recognize validated snapped model movement even below the
  viewport selection threshold. Release compares the canonical candidate against
  original geometry; a drag returning to its origin is a no-op, not a new click.

### C++ extensions

- All 14 native modules are required and imported directly.
- Do not add Python fallback paths that hide missing native extensions.
- Third-party code (C/C++ libraries, generated loaders, prebuilt DLLs, local
  JavaScript or CSS libraries, theme data) goes under a `vendor/` folder, such
  as `cpp_extensions/vendor/` or `ost_visualizer/presentation/utils/vendor/`
  (the qt-themes theme files and their `LICENSE`), and is listed in the
  Linguist section of
  `.gitattributes` (`linguist-vendored`, or `linguist-generated` for generated
  files) so GitHub's language statistics count only our own code. Single files
  that predate the rule (`cpp_extensions/src/cgltf/`,
  `cpp_extensions/src/earcut/earcut.hpp`) are listed by path. Never mark
  first-party code, such as the 3D viewer's `viewer.html`, which loads three.js
  and pdf.js from a CDN.
- The layer check in `tools/check_architecture.py` sees every import form, also
  `importlib.import_module`; `pdf_metadata_provider` is a listed exception.
- License file: when it cannot be removed, the deactivation ends with a
  `STATUS_NOTICE`; a refusal that cannot be stored in it goes to
  `license_refusal.json`, next to a fingerprint of the license it belongs to.
- SQL admin: `provision_database` and the migration drop only a database or
  client login that their own CREATE made (`progress`, `login_created`);
  `rotate_client_password` changes nothing after the client file is replaced.
- Add new native module destinations to `tools/check_architecture.py` and the C++ table in this file. `check_architecture.py` also reads `cpp_extensions/CMakeLists.txt` and reports any `nanobind_add_module` target without a `PYD_ALLOWED_DIRS` entry, any entry CMake no longer builds, and any `install(... DESTINATION)` or post-build copy that differs from the entry (`tests/architecture/test_native_destinations.py`).
- Native CAB reads canonicalize source files to extended absolute Unicode paths
  for `CreateFileW`. The legacy FDI API receives only a short logical cabinet
  path and name; do not pass local, UNC, or extended-length user paths through
  FDI's ANSI path-concatenation boundary.
- Drawing and image paths on page load, render, the Cover Sheet and SQL
  reconciliation are probed with `domain/utils/path_probe.probe_path`,
  never with `Path.exists()`, `is_file()` or `stat()`: on Python 3.11 those
  raise for network failures such as WinError 1326 (rejected share
  credentials). The probe never raises and answers `exists`, `missing` or
  `inaccessible` (WinError 5, 53, 64, 67, 1219, 1311, 1326 or any other stat
  `OSError`, with a reason that names only the server or drive); it warns
  once per path until the path answers again. Callers treat inaccessible like
  missing: `PageRenderer` returns neutral metadata, the Plan missing-file bar
  reads the cached reason through `known_inaccessible_reason` (no file access
  on the UI thread) and the Cover Sheet path editor shows it in its tooltip.
  Do not add new probes on the UI thread, and do not retry.
  `infrastructure/pdf_metadata_provider.py` calls `probe_path(path, quiet=True)`,
  which gives the same answer without logging or recording the path, because its
  log never holds a path. It reports `unavailable` and caches no result of a file
  that is missing or could not be read (a damaged file is cached).
- Collaboration payload JSON (`ProjectWritePayload`, `PlanPropertyPayload`,
  `PageSettingsPayload` and the request hash) writes `datetime`/`date` and
  `Decimal` values in the OST row text form of
  `domain/services/ost_text_values.py` (`"2026 11 20 8 30 0"`, the form
  `serialize_value` delivers and the importer and Cover Sheet parse); any
  other non-JSON value is refused with `TypeError`. The queued write itself
  still receives the original values.
- The Cover Sheet `done()` override never lets a save-submission exception
  escape: it logs and shows it and keeps the dialog open with its draft.
  `ModalEditLeaseSession.submit_mutation` returns the lease to the session on
  any exception, interrupts included, so `close()` ends it.
- A controlled recovery (`resume_controlled_recovery`; the Reload answer of
  the synchronization-conflict dialog goes through `request_reload`) clears the
  resource conflicts before it reloads the authoritative state, like
  `DATABASE_REFRESHED`: the old session's drafts are discarded, so a stale
  conflict on `conditions_collection` must not keep Condition structure edits
  blocked.
- Two-client testing: `tests/helpers/sql/two_session_model.py`
  runs two real `SqlCollaborationCoordinator`s (same user, distinct sessions)
  over one shared fake database with a Change Tracking style feed, markers,
  sessions and locks. Each worker waits on a `Turnstile`, so `step()` runs one
  loop iteration; callbacks run only when the test pumps the client's
  `_UiThreadDispatcher`; the coordinator module's monotonic clock and the
  server clock are manual. Its hydration returns the rows as they are when the
  batch is read, like the real SNAPSHOT read. `random_sequence(seed)` and
  `run_sequence()` replay seeded interleavings and check convergence, residue
  (locks, drafts, pending operations, journal), one terminal status per
  operation, no background dialog and no stuck state; keep a minimized failing
  sequence as a regression test in `tests/integration/sql/test_two_session_recovery.py`.
  A live check against a real server is never part of the suite.
- The 3D control strip (`SectionCutControls`: section cuts, Edges, Tower
  crane) is one row with a Fixed vertical policy. Its height follows the
  toolbar given to `set_height_reference` while that toolbar is horizontal (the
  Navigation toolbar when docked, the window toolbar when detached) and the
  viewer takes
  the remaining height. Do not give it a hard-coded height.

## Rules Added 2026-12-23 and 2026-12-24

These rules are newer than the sections above and below; where a sentence there
says something else, these win.

- Position scale rule: a page scale change rescales every stored position of the
  Page but records only the Page. Every write that carries positions therefore
  carries the page scale they were drawn with, and the transaction converts them
  to the stored scale; rotation and font size stay. A missing, zero or non-finite
  factor refuses the write, and nothing is converted to or from an unusable
  scale (`TakeoffPlanView.drawn_scale_fits`). Convert values read from the plan
  view with `drawn_position_at_scale`, and project values with
  `redrawn_position` before they are drawn.
- Setting comparison rule: a queued page or layer setting carries a `SettingBase`
  (version and value of its group in `_SETTING_GROUPS`,
  `project_write_service.py`). An unchanged version is sent; otherwise the
  transaction compares the stored group before it writes. A new page setting kind
  needs an entry there. Show All and Hide All leave out only the layers in
  conflict or locked by another session and name them.
- Own saves are not a change by someone else:
  `DatabaseConcurrencyTokenService.record_own_save` remembers each confirmed step
  and `after_own_saves` follows only those. New writes wait while older kept ones
  are checked (`older_changes_first`), except while closing; an older change whose
  item such a write saved meanwhile (`overtaken_items`) is reported as not sent.
- While a reconnect loads the database, an edit is still based on what the screen
  shows: `versions_on_screen` holds the versions from before the load until the
  reload is shown. Never record a kept write with a version nobody has seen.
- Never dispatch, publish or call back while a coordinator lock is held;
  `QtCallbackBridge` runs a callback at once on its own thread.
- Waiting for a file in use: at most 0.24 s in any 2 seconds, shared by all steps
  of one repository (`json_repository_base.py`). Never give a step its own retry.
- Locked bid on a plan edit: a SQL plan edit, placement, paste, Undo or Redo that
  is refused because the bid was locked shows "Your change was not saved. The bid
  is locked." once as a not saved notice, in the window that made it
  (`is_bid_locked_refusal`, `utils/lock_refusal.py`). No dialog; the log names no
  value. Condition, folder and layer writes and a name that was being typed
  (`typed_name_lost`) are told as well; resolve the bid lock before rebuilding
  these lists. The Conditions and Layers panels keep the open name field over a
  rebuild (text, cursor and selection: `presentation/utils/typed_name.py`,
  `_continue_typed_name`). In the Conditions panel the lock is told at Enter; the
  Layers panel cannot open the field on a locked bid, so it is told at the rebuild.
  `typed_name_dropped` means that the panel was emptied, shows another bid or the
  row can no longer be edited, and is always told. `NameDelegate` fills an open
  field once and marks it when its value is entered, so the save's own rebuild does
  not open it again.
  Empty the side panels (`_reset_takeoff_workspace_state`) before `_sync_undo_bid`
  and the access refresh; `clear_sidebars` empties the Layers panel first. The
  toolbar refresh that switches this panel off first tells a new layer name when
  the selected bid is no longer the open one (`drop_new_layer`).
  `set_pending_selection` and `set_pending_folder_edit` leave an open name field
  alone.
- Waiting changes file in use: `WaitingSqlChangeKeeper` treats an `OSError` from
  the journal as in use and only a `ValueError` as damaged (kept aside as
  `.unreadable-`). A file in use is never moved, written or deleted; changes stay
  in memory, `file_in_use` is True, and one status notice per database and app
  session says that the waiting changes could not be loaded. The file is read
  again before the next change is saved (`waiting_file_in_use` in the
  coordinator), so its older changes go first, and a write saved meanwhile counts
  as overtaking them (`overtaken_items`).
- Settings file: `JsonConfigRepository.load` reads value by value
  (`Config.from_saved`), accepts a byte order mark and copies a damaged file to
  `config.unreadable-<hash>.json` first. When the file cannot be read or copied,
  changes stay in memory and are never written over it. Log the name of a
  setting, never its value.
- Deletes of items in use: the writer repeats the check inside the transaction
  (`_require_items_not_in_use`) and refuses the whole save with `ItemInUseError`.
  Used sets that reach a dialog are `UsedItems`
  (`domain/entities/identity_refs.py`) and name the kind of user and, where known,
  the bid. A writer locks the status row, then the employee rows, then the bid
  row. An employee who is estimator, project manager or job site manager of a bid
  cannot be deleted.
- Settings saves: edited rows that no longer exist refuse the whole save and are
  named; an error in one row fails the whole save. A page folder needs a name.
- Locked bid: the open Cover Sheet and a refused Bid Areas save say that the bid is
  locked and keep the draft; choosing a job status that opens a locked bid is
  allowed (`opens_locked_bid`). After a refused Bid Areas save Cancel and X
  discard.
- Cover Sheet page lists (`CoverSheetComboDelegate`): only a chosen entry is
  saved; leaving a list changes nothing. A chosen page size keeps the direction
  of the page. On Access, `get_cover_sheet_data` names the lists it could not
  read in `CoverSheetData.unread_families`; the Cover Sheet refuses to open and
  names them in one dialog, and Add Page refuses only without the pages.
- Failed reads: any window or panel that can save data refuses to open when an
  Access read it needs fails. `ProjectReadService.read_*` (and
  `get_default_layers`, `get_settings_defaults`) return None for a failed read
  and an empty list only for really empty data; name all failed lists in one
  dialog. Panels that can be unreadable extend
  `presentation/components/readable_panel.py`: `set_unread` hides the content
  behind a notice, and opening the panel again emits `read_again_requested`.
  `BidLoadResult.condition_folders_unread` carries a failed folder read to the
  Conditions panel.
- A layer or condition type that was saved for certain stays in the open list when
  that list cannot be read again (`SavedEntryList`,
  `UIEventCoordinator.show_saved_layer`), and the message says that it is shown.
  Only a rename or delete still asks to reopen the database. Never keep an entry
  after an uncertain commit. The next successful read replaces the list.
- The HTML writer reports every page whose drawing is not embedded through
  `on_page_without_drawing`. `ExportService` returns the names in
  `ExportResultDto.pages_without_drawing`, without pages that never had a
  drawing, and `ExportHandler` names them after the file is written.
- On Access, a rename of a condition type or layer passes the name the user saw
  (`shown_name`) to the writer. `require_shown_name`
  (`infrastructure/mdb/components/shown_name.py`) holds the row, reads the
  stored name in the same transaction and raises `NameChangedError` when it is
  another one, compared exactly. The window shows it with `tell_changed_name`,
  which keeps the names out of the log, and reads the list again. The queued
  SQL Server renames pass no shown name.
- On Access, a mutation request of a project or bid carries `known_entries`: the
  project or bid it belongs to, with the name in the hierarchy. Shared lists and
  resources without a bid number carry none.
  `DatabaseProjectWriter.execute` holds the row, compares the name in the same
  transaction (`infrastructure/mdb/components/known_entries.py`) and raises
  `ReplacedEntryError` before the operation runs. A name this program stored
  itself counts only until the list of that file is read again
  (`DatabaseMutationRequest.listed_in`; for a list command the list of the
  click), so a failed reload does not block the next save. When the list is read again
  and the open bid has another GUID, `OstAggregate.replaced_bid_name` keeps the
  old name for the comparison until Undo steps and waiting settings are dropped
  (`forget_replaced_bid`) or another bid is opened. A name being typed in the
  condition or layer panel is dropped with its message then. A detached window
  keeps its own Undo steps; `UndoRedoService.drop_steps_of_replaced_bids` drops
  them when the list shows another GUID for their bid. After a refusal the
  connections are discarded, waiting settings and Undo steps are dropped, and
  `save_or_reload` tells the user and reads the list again; a paste that already
  stored copies tells the user itself. Zoom and last page are left out without a
  message. SQL Server ignores `known_entries`. The list commands of
  `ProjectWriteHandler` run in `ProjectDataService.listed_names_held()`, so the
  name of the click counts even when a flush or a question lets the list be read
  again. A copy the command made itself has no listed name (`hold_own_copy`).
  When a waiting setting was already refused for the same reason in that command,
  the refusal of the command itself is not told a second time.
  While a modal window is open the replaced name is kept until it closes.
- Cover Sheet and New Project stay open when their edit lock is lost
  (`ModalEditLeaseSession(loss_recovery=...)`): OK asks for the lock again and
  compares with the versions captured at opening. On Access the save runs before
  the dialog closes, so a failed save keeps everything typed.
- Access errors: a write service command that starts from a user action catches
  the error around the write only, never around the reload, and returns a failed
  result. `WriteReloadResult.write_success` False means not stored;
  `refresh_failed` means stored but not shown.
- Page text: a `QGraphicsTextItem` never gets the page transform. Notes and view
  names turn with the drawing, dimension labels are never upside down, takeoff
  labels stay upright and letters are never mirrored (`apply_page_transform`,
  `upright_label_angle`, `text_angle_on_page`, shared with the PDF export).
  Handles, note outlines and text borders are made in scene coordinates.
- Labels of an area with a backout sit on `visible_area_anchor`; the quantity of a
  negative takeoff is signed, in the PDF too.
- Escape during a move or resize restores everything and saves nothing. Toolbar
  rotate and flip ask for the same edit lock as a drag. Undo and redo first save a
  held arrow-key move.
- PDF export keeps the units of the source page and its `/UserUnit`, writes
  highlights before takeoffs, and leaves out marks with a non-finite position or a
  size their outline needs, with a warning in `ExportResultDto.warnings`.
- AI takeoff: every takeoff adds a `page_drawing:<page>` token (time and size of the
  drawing file), read on a worker and never on the GUI thread. The first
  successful look since the region search counts; a changed file makes the
  proposal stale, one that cannot be read refuses it and leaves it open. A region
  without a gap check, or an outline given by the AI, must be confirmed in the
  review window.
- AI sheet scale: only scales on the one list in `page_scale_transform.py` are read
  without asking. Three of them (6" = 1'-0", 12" = 1'-0" and 1" = 200') are read
  from sheets only and are not offered in dialogs.
- AI regions: the fill method traces an outline again when it would touch itself
  (area within 1 %), and `split_at_repeated_corners` turns linked or
  corner-touching columns into holes. The refusal in `ai_changeset.py` is not
  loosened.
- AI and MCP readers never clamp a page index: a page the PDF does not have answers
  `page_not_found`. Unexpected errors answer `SERVER_MESSAGE_THE_READ_FAILED`; only
  `McpReadError` texts reach the client.
- Closing while a reload is needed offers Reload, Close Anyway and Cancel. The Undo
  and Redo tooltips name a waiting save.

## Rules Added 2026-12-26

These rules are newer than the sections above and below; where a sentence there
says something else, these win. Most of this work still waits for an independent
check (state in `tests/quality_review.json`).

- Edits saved to Access go through `_execute_edit_mutation` or
  `_execute_boolean_edit`: a driver refusal becomes a failed result and is logged
  by resource and SQLSTATE, never with the driver text, which can name the Windows
  user and computer. A write that raises instead must be listed in
  `tests/integration/persistence/test_driver_refusals.py`, and its caller must
  show the message.
- The writer router raises `DatabaseWriteError` only for a write that ended before
  its commit (rolled back). A failed commit is `DatabaseCommitError` and must not
  be called "not saved": slots answer it with `save_or_reload` or
  `_reloads_after_a_failed_commit`, callbacks of a data window with
  `save_for_dialog` (`presentation/utils/uncertain_save.py`). The failed commit also
  closes the connections of that database (`MdbWriter._failed_commit`), so the
  reload reads what the file holds. The importers and `import_ost_data` pass it on;
  a file given at the start becomes `COMMIT_STATUS_UNKNOWN` and is still read again.
  An uncertain AI takeoff is told in the review window, an uncertain Undo of it in
  the status bar (`AiChangesetApplierHooks.recover_uncertain_save`), never as a
  refused Undo.
  A view that raises while `recover_uncertain_save` reads again is logged by its
  type and never replaces the message. Files given at the start clear the Undo
  history through `clear_history_after_uncertain_save`, as the menu import does.
  `discard_database` only logs a failed close. The Layers window of a bid and the
  type list of Edit Condition read their list again after `is_uncertain_save`.
  Page writes catch `DatabaseWriteError` in
  `ProjectWriteService` and answer False.
- Undo of a deleted takeoff brings back what the delete removed or cleared:
  `removed_takeoff_rows` reads its percent entries and the links between takeoffs in
  the delete's own transaction, `RemovedTakeoffRows` goes into the paste payload, and
  `restore_removed_takeoff_rows` writes them with the new numbers. A link changed
  since then or a deleted target is left as it is. Lines, dimensions and
  arrows linked to the takeoff are deleted and restored with it.
  `MutationHistoryEntry.linked_takeoffs` follows a linked takeoff that has a new
  number, inside one history only; nothing is shared between two windows.
  The followed takeoff must match in number and page (`current_takeoff_links`).
  On a shared database the delete stores `{percents, references}` as its operation
  result; `_recovered_authoritative_result` rebuilds `removed_takeoff_rows` from it
  after a lost commit answer and trusts no other value.
- Refused page changes and refused Access layer changes are told through
  `UIEventCoordinator._tell_if_not_queued_by_bid_lock` and
  `_tell_refused_access_save`, in a detached window through `tell_lost_change`; an
  action lost because an earlier delayed save fails is told by
  `_flush_or_tell_lost_change`. A change that was saved but not read again is
  never called unsaved.
- SQL plan edits are prepared inside `PlanEditPreparation`: an unexpected error
  frees every mark, lease and Undo token, shows the usual message and logs only
  the error type and stack. A queued change gets at most one failure answer. After
  a refused save `_settle_refused_edit` runs every step through `run_every_step`
  and always frees Undo.
- Failed reads: `MdbReadError` (`infrastructure/mdb/schema_compatibility.py`)
  names what could not be read; `MdbReader._connection` and
  `MdbWriter._connection` convert driver errors with `naming_the_unread_table`.
  The writer's schema inspector is strict: a failed column or table lookup never
  counts as a missing table. A table an older file does not have still counts as
  empty.
- Exports read strictly: a table or column list that cannot be read raises
  `UnreadTableError`, stops the export before the older file is touched, and is
  named in the message. Tables noted unread while a bid opened stop the PDF and
  the Summary CSV.
- While `ProjectDataService.are_bid_areas_unread()` is true, `UIAccessManager`
  blocks `PLACE_PLAN_ITEMS` and `ASSIGN_AREA`. The Areas window of the page
  toolbar clears a page's area only after a save in that window removed it.
- `BidLoadResult.bid_layers_unread` and `ProjectDataService.are_bid_layers_unread`
  carry a failed layer read on SQL as well: the Layers panel is blocked, Create
  and Edit Condition and Show/Hide All refuse, and the panel reads again through
  the background bid load, never on the Qt thread. AI proposals that create
  conditions, and an undo that removes the session folder, are refused while
  layers or condition folders are unread; MCP `list_layers` answers with a read
  error. `apply_changeset` refuses a changeset with new conditions
  (`condition_folders_unreadable`) and keeps its status; the check in
  `AiChangesetApplier` stays as the second guard. MCP `get_summary` lists the
  conditions without folders and says so in `message`.
- Layers are merged by name without regard to case and outer spaces; stored names
  never change. Edit Condition keeps a stored layer that is not in the list when
  the field is left blank. Layers listed as one share one visibility in memory:
  `ProjectDataService` applies the listed layer to every uid of
  `get_layer_uids_shown_as` (conditions, annotations, page image). Only the listed
  uid is stored. The HTML export ties conditions to the listed uid with
  `get_bid_conditions_on_listed_layers`.
- A row damaged outside the app is confined to its bid: the reader notes it in
  `damaged_rows_by_bid`, the reconciliation keeps the last good picture until a
  full re-read of that bid is sound, and the connection stays healthy with the
  damage text as its message. Damaged rows of Bids, BidProjects and the default
  layers are left out and named through
  `HydratedDatabaseChangeBatch.damaged_shared_rows`. Without a `DamagedRows`
  collector the readers refuse such rows.
- The reader shows condition folders that contain each other at the top level;
  code behind it can rely on a folder graph without rings.
- Closing: a page or layer setting held for a reload counts in the close question
  like one held for a reconnect. `prepare_shutdown()` returns False when a setting
  was lost or is still held and blocked; page views never stop the close.
  `DeferredPersistenceManager.lost_settings()` counts every lost setting, and a
  loss while the question is open must be told.
- The close question says "being reloaded" while
  `SqlCollaborationCoordinator.reloading()` is true for the databases that still
  keep writes, and "connection lost" otherwise; it promises a save only while one
  of them still keeps its writes. After Close Anyway call `drop_waiting_saves()`:
  a refused last save is only logged. A setting that still waits after a refused
  last save offers Close Anyway (`confirm_close_without_settings`) and logs its
  kind, never its value.
- Settings file and database list: every save goes through
  `repository.saving_alone()`, with the re-read, the merge by single setting or
  list entry and the save inside, and no slow work such as disk checks. The lock
  is `.<file>.lock`, held open without sharing and deleted on close; a lock not
  obtained within the short wait counts as a file in use. The list is read only
  from `database_entries`; any other shape counts as damaged.
- Reset all calls `update_app_options` with `replace_stored=True`. An entry of a
  waiting list change is added to the stored list only when it was added here; a
  changed entry that is gone from the file stays removed. A change of the 2D
  display mode wins over the synced setting of the other copy.
- Edit dialogs: only `closeEvent` asks about unsaved changes, and `keyPressEvent`
  sends Esc to `close()` (`utils/dialog.closed_by_cancel_key`). `reject()` must
  not ask, because a lost edit lease and a changed owner call it.
- `_BackoutHost` keeps the outlines of a host area for one paste validation only;
  never keep it between mouse moves.
- `ai_changeset`: `_on_segment` and `_properly_cross` share one rounding limit
  (`_side_beyond_rounding`); a side value within it counts as on the line. The
  raster outline of `find_regions` never leaves out pits and columns, and
  `propose_element` says so (`_region_notes`).
- `ring_within` and `_enters_or_covers` split every edge where the other outline
  crosses it or has a corner on it (`_cuts_on_edge`) and judge the middle of every
  piece (`_middles_between_cuts`), so holes that touch only at corners are judged
  by what lies between the corners.
- `OstAggregate.stored_layer_names` keeps the name of every layer that was read,
  also of a layer the merged list leaves out; a bid load and a remote layer change
  start it again. Edit Condition gets it through `get_stored_layer_name`.
- A failed overlay alignment is told by its dialog alone: the caller passes
  `overlay_told_by_caller`, and the shared refresh message stays silent.
- A test that composes the real app calls
  `compose_isolated_application(stack, home)` from
  `tests/helpers/app_composition.py`, never `configure_application`: the hardware
  identity file is in ProgramData, which no profile variable moves
  (`tests/architecture/test_app_composition_isolation.py`).
- License: a clear refusal of the stored key still counts for the license file
  when another, unstored license was accepted meanwhile
  (`end_stored_offline_grace`). A license file in use at the start is waited for a
  fraction of a second and read again at the next check, unless a license was
  accepted meanwhile. The expiry date is read only from the signed text.
- SQL logins: a login that the container tool creates is marked in master
  (`OSTVisualizerClientLogin` = ownership marker and login SID). Migration,
  password change and uninstall touch an existing login only with that marker or
  with `OSTV_CONFIRM_CLIENT_LOGIN_CHANGE=change-client-login-<CLIENT_LOGIN>`;
  migration tries the stored client password first. Batches with several
  statements are read to the end with `drain_results`.
- `tools/check_architecture.py` reports a file Python cannot parse and checks a
  file with a byte order mark like any other. `test_ruff_guard.py` also rejects `#
  flake8: noqa` and an `extend` key in `ruff.toml`.
- Tests and probes never write at a drive root or outside the working folder of
  the review. `osp_importer` unpacks only below `tempfile.gettempdir()`: a used member
  whose path would reach 240 characters gets a short digest name there, and a
  temporary folder that is too long even for that is refused with a message.
- `BaseExporter` groups by condition and color: a condition used inside and
  outside the selected area gets a second material or layer `<name>_Inactive`,
  unique without regard to case and at most 255 characters.
- Unloading a file whose setting is refused or held asks Cancel or Unload
  Anyway. Unload Anyway only holds the settings (`hold_until_unloaded`);
  `cancel_for_file()` after the unload drops them, and every path on which the
  unload does not go ahead must call `keep_after_failed_unload()`.
- Close Anyway for a refused setting uses `give_up_all_saves()` and ends the
  called-off close first (`_resume_shutdown_deferred_callbacks`).
  `drop_waiting_saves()` is only for a close that can no longer be called off.
- A collaboration worker that ended for good (`end_reason`) keeps nothing
  waiting: `_enqueue_mutation` refuses every new write, the waiting writes are
  cancelled with one notice, and `KEPT_WRITES_EXPIRED` is published last, so
  waiting page and layer settings are dropped at once.
- The list of files remembers entries that went missing from the stored list
  during a save (`_removed_elsewhere`) until `reload()`. A new database is added
  with `FileStateAggregate.add_entry()`, which reloads first.
- While the content of the license file is unknown, a refused or released key
  goes to `license_refusal.json` as a digest (`remember_refused_key`); an
  acceptance of that key removes it, a stored license removes the whole record.
  `cancel_refusal` never reads the license file.
- Employees, Job Statuses and Payroll Classes tell a failed refresh once per
  window visit (`_warn_not_refreshed_once`).
- Tests of an Access workflow of the app use `DatabaseProjectReader` and
  `DatabaseProjectWriter`, not `MdbReader` and `MdbWriter`: the app goes through
  the routers. `_DropBase.setUp` in `test_network_drop` closes its own model; a
  test that calls `setUp()` again must not leave patches or threads behind.
- Check tools: a stale entry of any allowlist or baseline of `check_ui_texts`
  fails the check, `tools/error_dialog_allowlist.json` included. A test that
  calls `main()`, `get_hwid_provider` or `HWIDGenerator` without an identity
  path or repository must replace them so that the replacement is in force at the
  use: in the body of a `with`, under a decorator, or after `start` or
  `enter_context` (`test_app_composition_isolation.py`). `lint.select` and `lint.ignore` of
  `ruff.toml` are pinned in `KNOWN_RULES` of `test_ruff_guard.py`; change both
  together.

## Rules Added 2026-12-30

These rules are newer than the sections above and below; where a sentence there
says something else, these win.

- HTML export pages: `page_width` and `page_height` of
  `PageVisualizationMetadataService` are used only by the HTML export, which turns
  neither the drawing nor the takeoffs yet; its 2D plan squeezes the drawing of a
  page turned 90 or 270.
- `DXFExporter` also replaces the characters AutoCAD refuses in a layer name (quote,
  comma, equals sign, backquote) with `_` and shortens a name over 255 characters
  before its last 9 characters (`_` and the id part). `BaseExporter` numbers a
  material or layer name that another condition already uses (`_2`, without regard
  to case). OBJ and FBX keep the other characters and the length.
- After an uncertain save the data windows (employees, job statuses, payroll
  classes, bid areas, condition types, Default Layers) close with `reject()`; the
  window that opened them stays and reads its list again.
  `UndoRedoService.clear_after_uncertain_save` clears the lists of all windows;
  detached histories join through `set_main_undo_service` / `join_main_window`. A
  failed reload adds one sentence to the same message; `told_as_not_read_again`
  suppresses a second list-unreadable message.
- Employee Detail reads the payroll classes again (`set_pay_class_reader`) before
  its list opens or a typed name is called unknown. The job status list refreshes on
  `REMOTE_MASTER_DATA_CHANGED` like the employee list and keeps own edits. The Cover
  Sheet tells once when the entry its field shows is gone; entries gone in one
  change share one message.
- Undo of a delete writes back what was stored: `RemovedTakeoffRows` carries the
  stored GUID of each takeoff (`InsertTakeoffSpec.keeps_guid`; a copy always gets a
  new one), `BidAnnotation.stored_without_layer` marks an annotation whose layer is
  empty in the database, and `with_existing_layers` moves an annotation whose layer
  is gone to the bid's "Annotation" layer, or to none.
  `AnnotationWriteCoordinator.tell_restore_changes` shows left-out percent entries
  and replaced layers in one notice. A detached window has its own history, so on
  Access its undo restores lines, dimensions and arrows without takeoff links:
  numbers can be reused there.
- A Redo that raises `HistoryTargetUnavailableError` or `HistoryStepRefusedError`
  leaves the redo list (`_end_failed_submission`) and says so; an Undo keeps its
  entry.
- Plan text editors: when another inline edit begins, `_discard_unsaved_drafts`
  removes every draft that could not be saved (blank, or a refused view name). Blank
  text on a saved note restores the old text and shows `show_blank_annotation_text`,
  not while the plan view is cleaned up.
- Waiting changes only in memory: when a change kept for a reconnect is past the
  limit of 64, or its save to the file failed (`WaitingSqlChangeKeeper.keep_all`,
  `all_in_file`), one status notice per database and drop says so
  (`only_in_memory_told`). It is not told while a closing drain runs for that
  database, because the close question follows, and it is sent only after the
  coordinator locks are free. A notice about waiting changes passes `still_true`
  with `STATUS_NOTICE`; `StatusPanel.show_notice_when_free` shows it once when no
  more important status hides it, and only if it is still true.
- A cancelled change carries its real reason in `result.message`; surfaces add it
  with `lock_refusal.cancellation_reason`. A SESSION conflict is told only by a
  lasting status notice, and "SQL: CONFLICT" reloads on click. Only a conflict on an
  open draft opens the conflict dialog.
- A shared bid with a damaged row: new items are refused in
  `SqlCollaborationCoordinator._enqueue_mutation` with `DamagedBid.message` and
  `QueuedMutationResult.bid_damaged`; a new kind of write that adds items to a bid
  belongs in `_ADDING_MUTATION_TYPES` or `_ADDING_WRITE_KINDS`. After a reconnect
  the versions stay those on the screen (`_keep_versions_of_the_damaged_bid`), moved
  on only by own saves (`after_own_saves`), and `_record_saves_without_an_answer`
  adds a save whose answer was lost, with exactly the versions it sent. Never leave out the items of kept writes: a
  colleague's change nobody has seen would be overwritten.
  `RemoteChangeReconciliationService` names a damaged row of no bid once until the
  user closes the shared database (`FILE_UNLOADED`); reconnects stay silent.
- Page settings of several pages use `leaves_out_changed` like layers;
  `_SettingWrite.left_out` keeps what was left out until the answer arrives, also
  when the answer to the save was lost.
- The second reading of unread layers keeps ticked pages, page shown, zoom, position
  and selection (`handle_bid_selection(keep_view=True)`, `_show_bid_read_again`);
  pages and items that no longer exist are dropped.
- Hide All / Show All: annotations without a layer follow the Annotation layer the
  bid shows (`is_annotation_layer_visible`, passed to `apply_all_layer_visibility`);
  a bid without one keeps them on the plan and in a PDF. `update_layer_show` and
  `update_all_layers_show` store the value for every layer row of the same bid whose
  name is equal after `strip().lower()`, because the list shows them as one layer;
  shared template rows and other bids are never written.
- Typed names in the side panels: `typed_name_lost` goes to `_tell_typed_name_lost`,
  which shows the bid lock message or the name message, never both. A right click in
  the conditions list keeps an open name field. `rename_condition_folder_result`
  reports `condition_folder_missing` when the writer finds no folder row, and
  `on_folder_renamed` then shows the typed-name notice instead of the write-failure
  box.
- `Page.overlay_frame(drawing_size)` gives a page stored with a width or height of 0
  the size of its PDF drawing; do not read the overlay geometry of such a page from
  the stored size. `Page.takes_size_from_drawing` is the only rule for a missing
  page size: `NativePageImagePlaneProvider` and `VisualizationService` both take the
  size from the page cache of the plan then, and a scan without a stored size has no
  drawing in the 3D view. With Show Both, an overlay whose stored angle is not a
  finite number is left out of a PDF export with the same warning; the angle is
  named before the missing size.
- Align Overlay Image: points are accepted on the page and on the whole drawing
  picture shown during the alignment, and `_update_scene_rect` covers that picture
  while the alignment runs.
- Import: a row whose `BidUID` is missing, empty, 0 or NULL is stored with `BidUID`
  NULL on both backends (`_write_remapped_identity_graph` stamps the new bid only on
  rows that name one). `OstImporter` refuses a file in which a shown row needs a
  hidden one and the bid could then not be opened: a takeoff's condition, page or
  parent, and an area's parent. Other links to hidden rows are imported.
- OST/OSP export: a link to a row that is not in the file is cleared in the exported
  copy and the item stays (`_CLEARABLE_EXPORT_COLUMNS` in `raw_bid_integrity.py`).
  Only items that cannot exist without the target are left out and counted: anything
  on a missing page, a takeoff without its condition, a cut-out without its takeoff,
  pure link rows. The stored bid is never changed by an export.
- Duplicate Bid clears a link to a row without a bid number when
  `raw_bid_integrity._is_clearable_for_export` names it, leaves out rows that cannot
  exist without the target, and still refuses a takeoff without its page, condition
  or parent; links to rows that are missing or belong to another bid stay refused.
  Condition folders that contain each other are stored at the top level of the copy;
  areas, page folders and takeoffs in a ring are refused.
- A table without a plain name is shown as "other records (<table>)" in messages
  about unread tables (`unread_tables._kinds`).
  `ProjectWriteService._execute_resource_mutation` returns a `WriteReloadResult`
  with the failure reason; `_execute_boolean_resource_mutation` drops it and is only
  for callers that show no reason.
- AI Takeoff Bridge: when an accepted changeset fails because the condition folders
  are unread, `apply_changeset` answers `failed` with a `message`.
  `AiChangeset.failure_code` holds only a code; the error text shown to the user
  never goes to the AI.
- Error reporting: `show_error` and `show_warning` also take `context_only=False`;
  with `context_only=True` (needs `context=`) only the context is logged, without
  the shown text and without the traceback. Failed imports and the database reload
  use it: the log names the path of the file and the error type or state, never the
  shown text, a condition name, the error text or the path of a missing image. Lists
  of faulty rows in the log name table, column and UID, never the raw value.
- Native cursor tests: use `MessagePointer.enter` with a window outside every
  monitor where only the cursor ownership of a window is judged; use
  `NativeCursor.hover` with a window on top only where Windows' own hit testing is
  part of the test. A test that shows a modal dialog deletes it in its cleanup with
  `shiboken6.delete`; `deleteLater` alone leaves it up and blocks the keyboard of
  later tests.

## MCP Guardrails

The `ost-visualizer` MCP server (`ost_visualizer/mcp_server/`) is a read-only local adapter outside the core layers. These guardrails apply to it; the separate AI takeoff path has its own rules in "AI Takeoff Bridge" below.

Runtime shape:

- Internal stdlib stdio server in `ost_visualizer/mcp_server/internal_server.py`.
- Source command: `.\venv\Scripts\python.exe -m ost_visualizer.mcp_server.main`.
- Packaged clients launch `ostv-mcp.exe`; user-facing setup details belong in `README.md` and the Options dialog MCP setup tab.
- Production helper route: `McpServer.py` -> `ost_visualizer.mcp_server.main`.
- GUI app owns only the live-context bridge in `presentation/services/mcp_context_bridge.py`; it does not start the stdio MCP server.
- The live-context pipe `OSTVisualizerMcpBridge.v1` is created with `QLocalServer` `UserAccessOption`, so its access list grants only the current user's SID (no Everyone, Anonymous, SYSTEM or Administrators entries; pywin32 read-back test). `ostv-mcp.exe` launched by an MCP client running as the same Windows user connects normally; a helper running under another account, or under a restricted or sandboxed token that cannot use the user SID, gets `bridge_unavailable` and the registry-backed tools keep working.
- MCP helper path must not import PySide6, presentation startup, or `config/di_config.py`.

Do not add:

- FastMCP or MCP SDK runtime dependencies.
- Separate MCP dependency files, setup scripts, or CLI-extra install flows.
- `--database`, `--app-data-dir`, arbitrary database path overrides, arbitrary file reads, generic DB access, or arbitrary SQL.
- CSV/export, write/mutation, shell execution, PDF rendering, OCR, arbitrary page text dumps, or unbounded PDF text/vector extraction.

Database scope:

- MCP databases come only from checked entries in `~/.ost_visualizer/file_state.json`.
- Registry validation should keep missing, unchecked, non-MDB, and duplicate paths out.
- `DatabaseRegistry` state readers never abort server start or reload: `_read_json` turns any `OSError`, `ValueError` (bad UTF-8, invalid JSON, an integer over the 4300-digit limit) or `RecursionError` (deeply nested JSON) into an empty state, a `takeoff_workspace` that is not an object keeps the default `3d` view, and a configured database path for which `Path.resolve` raises `OSError`, `RuntimeError` or `ValueError` (including a path longer than 32767 characters on Windows) is logged ('Ignoring invalid configured database path') and ignored. Interrupts and other exceptions propagate.
- Broad MCP tools should keep bounded outputs and explicit status/metadata. `list_takeoffs` and `search_takeoffs` include hidden-layer takeoffs by default (`visible` is set on every row).
- PDF text and vector coordinates are PDF points measured from the lower-left corner of the page's visible box (CropBox, else MediaBox), unrotated. Native `ost_pdf` extraction returns absolute user-space coordinates, so `NativePdfMetadataProvider` subtracts the visible-box origin from `ost_pdf_writer` page geometry. Any code that maps extracted PDF text or segments onto the rendered page must do the same: the presentation layer uses `presentation/visualization/pdf/pdf_visible_origin.py` (`read_visible_box_origin`), already used by placement-mode PDF snapping, plan-view PDF text selection (origin computed on the render worker and passed in the text payload) and the AI takeoff PDF source.
- The `ost-visualizer` read server and the `ost-takeoff` server (`ostv-takeoff-mcp.exe`, see "AI Takeoff Bridge") overlap on pages, PDF text and lines, and quantities. `tests/architecture/test_mcp_overlap_descriptions.py` requires every overlapping tool description on both sides to contain "Use when", the tool's own server role (`(ost-visualizer server, read-only)` or `(ost-takeoff server)`) and the matching tool of the other server; the read quantity tools and the takeoff `apply_changeset` and `undo_last_ai_changeset` also say that read-server values can lag a few seconds behind a write, because Access refreshes its read cache about every 5 seconds.
- Text from drawings and project data is untrusted. `mcp_server/serializers.py` `ok()` wraps the text-bearing keys listed in `UNTRUSTED_TEXT_KEYS` (names, sheet numbers, notes, PDF snippets and text, labels, basenames) and the `folder_path` and `condition_names` lists in `UNTRUSTED_TEXT_LIST_KEYS` as `{value, untrusted: true, truncated}` through `UntrustedText` (control and bidirectional characters removed, 500-character cap), the same shape as the takeoff server. Clients that read these fields as plain strings must read `.value`. Comparison metadata `old`/`new` (when the sibling key `field` is present), `affected_pages`, `warnings` and the bid `status` (when `bid_no` is present) are treated the same way. Codes, ids, statuses, units and messages stay plain. A new text-bearing DTO field must be added to that list and to `UNTRUSTED_KEYS` in `tests/integration/ai_takeoff/test_mcp_overlap_parity.py`, which walks real outputs and fails on any unwrapped key from its own list.
- Quantity rules (the same on both servers and in `get_summary`; `compare_bids_by_ref_no` is the exception and compares visible quantities on purpose, so hiding a layer between two bids shows as a change): hidden-layer takeoffs are counted; only conditions with at least one takeoff are listed (zero-quantity ones included); `takeoff_count` excludes area holes (backouts) and `hole_count` reports them, so the listing total of `list_takeoffs` (all rows, `is_hole` flagged, hidden layers included unless `visible_only` is true) equals the sum of `takeoff_count` and `hole_count`. Quantities are not rounded on the read server and rounded to 4 decimals on the takeoff server.
- Outputs with coordinates carry `coordinate_space`, a map from field to space id: `pdf_pts_y_up` (raw PDF points, y up, lower-left of the visible box, before the page's `/Rotate`; read PDF text, search and vector tools), `page_pts_y_down` (page points, y down, top-left, with the page's `/Rotate` applied; takeoff `list_text`, `list_segments`, region gaps), `ost_inches` (OST takeoff inches, y down) and `model_units` (3D model units; `render_3d`). The ids are constants in `application/dtos/ai_takeoff_dtos.py` (`COORD_*`). The two PDF spaces differ only by y flip on an unrotated page (`y_page = visible_height - y_pdf`); on a `/Rotate 90` page `(x_page, y_page) = (y_pdf, x_pdf)`, which `test_mcp_overlap_parity.py` checks on real PDFs.

MCP ownership map:

- `ost_visualizer/mcp_server/` owns the stdio protocol surface, registry, serializers, resources, prompts, and tool registration.
- `ost_visualizer/application/dtos/mcp_context_dtos.py` owns MCP DTOs plus protocol status/source constants.
- `ost_visualizer/application/services/mcp_read_service.py` owns read-only query behavior and bounded result shaping.
- `ost_visualizer/presentation/services/mcp_context_bridge.py` owns the GUI live-context bridge only.
- `tests/mcp_server/`, `tests/application/services/test_mcp_read_service.py`, and `tests/presentation/services/test_mcp_context_bridge.py` cover public surface counts, status/source compatibility, registry filtering, and bounded outputs.

Expected public MCP counts should remain 38 tools, 1 resource, 4 resource templates, and 7 prompts unless a change intentionally updates the public surface.

## AI Takeoff Bridge

A second, separate MCP path for AI-assisted concrete takeoff. The read-only `ost-visualizer` server above stays unchanged. M1a (tools 1-7) is read-only. M1b (tools 8-15) lets the AI propose changesets; nothing is written until the user accepts the changeset in the app. M2 adds native linework attributes and smarter region finding without new tools. M2.1 (from the corpus run) adds sheet and scale hints, a default wall-width filter, box-only extraction and slab simplification, still with 15 tools. M2.2 adds dashed-outline boundaries (mats and footings past pit walls) and a leak guard for seeded regions, still with 15 tools. M2.3 (below) changes region splitting and the wall width suggestion, still with 15 tools.

Runtime shape:

- `ostv-takeoff-mcp.exe` (`McpTakeoffServer.py` -> `ost_visualizer.mcp_takeoff.main`) is a stdlib JSON-RPC stdio proxy. Source command: `.\venv\Scripts\python.exe -m ost_visualizer.mcp_takeoff.main`.
- The proxy sends each `tools/call` over the named pipe `OSTVisualizerTakeoffBridge.v1` to `TakeoffCommandBridge` (`presentation/services/ai_takeoff_bridge.py`). `MainWindow` creates, starts and cleans it up next to `McpContextBridge`. The app must be running with the bid open; otherwise the proxy returns `app_not_running` or `bid_not_open`.
- `TakeoffCommandBridge` is created with `MainWindow` as parent. `cleanup()` is
  idempotent: it stops listening, aborts its sockets, drops its command table,
  disconnects its own signals and calls `deleteLater()`, so the bridge is deleted
  on the GUI thread instead of by the cyclic garbage collector on whatever thread
  runs it. Tests release bridges through `BridgeTestCase.release_bridge`: cleanup,
  join that test's `AiTakeoffBridgeWorker` threads, then `shiboken6.delete` on the
  GUI thread, so no worker emits into a bridge being deleted.
- The proxy imports only the stdlib and `application/dtos/ai_takeoff_dtos.py`. It never imports PySide6, presentation, `config/di_config.py` or `mcp_server/`; `tests/architecture/test_ai_takeoff_rules.py` checks the module list of a fresh interpreter.
- Packaging: `scripts/build-takeoff-mcp.ps1` builds the proxy alone; `scripts/build.ps1` builds it and copies it next to the desktop exe.
- Windows only, stdio only. The proxy reads stdin as UTF-8 (a leading BOM is ignored and undecodable bytes are replaced) and writes ASCII-only JSON, so the console code page never matters; over-deep JSON gets a parse error instead of ending the process. Requests to the app are ASCII JSON too, so arguments and results with lone surrogates pass through. A JSON-RPC id that is not finite (`NaN`, `Infinity`, `1e400`) is refused with -32600, and `initialize` echoes `protocolVersion` only when it is a non-empty string.

Authentication and access:

- `QLocalServer` uses `UserAccessOption`. A pywin32 read-back test checks that the pipe's access list grants only the current user's SID. Refusal of a connection from another user's session is **unverified** (it needs a second Windows account).
- The proxy waits at most `PIPE_READ_TIMEOUT_SECONDS` (120 s, in `ai_takeoff_dtos.py`) for an answer and then returns `app_timeout` instead of blocking. When the pipe exists but every instance is in use (`WaitNamedPipeW` times out, or `CreateFileW` reports `ERROR_PIPE_BUSY`), `TakeoffPipeClient` retries for at most `BUSY_RETRY_SECONDS` (2 s) and then returns `busy`; only a missing pipe or another open error is `app_not_running`. The bridge runs at most `MAX_CONCURRENT_WORKERS` (2) worker jobs and keeps at most `MAX_OPEN_CONNECTIONS` (8) connections; extra requests or connections get `busy`, GUI-thread commands still run while workers are busy, and a connection without a complete request after `IDLE_REQUEST_TIMEOUT_MS` (10 s) is answered with `invalid_argument` and closed.
- Every request carries the session token from `~/.ost_visualizer/ai_takeoff/session.token`. The token is rotated on every bridge start, compared with `hmac.compare_digest` (a token that is not valid text, such as a lone surrogate, is `unauthorized`), and read by the proxy on each call. It never appears in logs, responses, output files or the audit. Cleanup deletes the file only while it still holds this session's token.
- `TakeoffCommandBridge.start()` stages the new token (`token_factory`, encode, write `session.token.tmp`), listens, then publishes it with `os.replace`; a failed listen never touches `session.token` (another instance may own it). A failure closes the server only if this call listened, removes the staged file and an own published token and clears the token; an `OSError` or a failed listen still returns False with the existing log texts, any other exception re-raises after the cleanup. The start cleanup and `cleanup()` run every step through `_run_steps`, which applies the interrupt policy: the first KeyboardInterrupt or SystemExit always wins over an earlier ordinary error and is never replaced, every other error is logged by type name only ('An AI takeoff bridge cleanup step failed after <leading type>: <type>'), and the winner is raised after every step ran. Known gaps (owner decisions open): a SystemExit raised by a command job in the worker thread ends the thread without `_job_finished` (no reply, the worker slot stays taken), and a second app instance listening on the same pipe name overwrites the token file.
- Commands also need `Config.ai_takeoff_enabled` (Options > MCP Setup, off by default) and `Feature.AI_TAKEOFF` (license plus an open bid; the read tools are not lock-gated). Otherwise the result is `feature_denied`.
- Accepting a changeset checks again at apply time: the toggle and `Feature.AI_TAKEOFF`, plus `PLACE_PLAN_ITEMS` and `EDIT_CONDITION_STRUCTURE` for elements or `EDIT_PAGE_SETTINGS` for a scale (`MainWindow._ai_takeoff_write_denial`). A refusal is `feature_denied`; `ProjectWriteService` then applies `ActiveBidWriteGuard` (`locked_bid`) and, on SQL bids, the lease checks (`lease_conflict`).
- The bridge command table is closed: exactly the declared tools, each with a declared argument set. Anything else returns `unknown_command` before any service is called. Requests over 64 KB and over-deep JSON are refused with `invalid_argument`. Responses are ASCII JSON, so any string (including a lone surrogate) is delivered. A worker that finishes after the bridge is destroyed drops its result instead of raising.
- No pipe command can approve a changeset, accept or override an assumption, or choose a status: from the pipe a changeset can only be discarded, sent for approval (`request_apply`) or, when it is the latest applied one, undone. The bridge and `AiTakeoffWriteCommands` only see `AiChangesetProposals` (add, get, discard, request_apply, add_assumption, revise_assumption, last_applied, applied_record). `approve`, `reject`, `accept_assumption` and `override_assumption` exist only on `AiChangesetStore` and are called only by `AiChangesetApprovalController` from the review dialog. `tests/architecture/test_ai_takeoff_rules.py` checks that no pipe-reachable module names them, `ProjectWriteService` or the applier.

Tools (at most 20 exposed, `MAX_EXPOSED_TOOLS`):

- M1a: `list_sheets`, `render_sheet`, `list_text`, `list_segments`, `get_quantities`, `list_levels`, `list_assumptions`. Envelope `{success, status, data, meta}`; units are inches. Geometry is in page points (top-left origin of the visible CropBox, intrinsic rotation applied; `PageCachePdfSource` subtracts the visible-box origin through `read_visible_box_origin`, so offset CropBoxes and non-zero MediaBox origins line up with the rendered crop) plus OST inches; images carry `px_to_page_pts` and `page_pts_to_ost` affines `[a, b, c, d, e, f]` (`x' = a*x + c*y + e`, `y' = b*x + d*y + f`).
- Server name: `ost-takeoff` (`TAKEOFF_MCP_SERVER_NAME` for the key in the generated client JSON, `SERVER_NAME` in `mcp_takeoff/main.py` for the `serverInfo` name); the executable is still `ostv-takeoff-mcp.exe`. The read server stays `ost-visualizer`. Use `ost-takeoff` for the bid open in the running app (page points, OST inches, paging, proposals); use `ost-visualizer` for read-only review of any checked database without the app. The read server's `get_current_context` gives the `database_id` and `bid_uid` of the open bid; the takeoff tools take only `bid_uid` and default to that bid.
- `get_quantities` rows carry `takeoff_count` (area holes excluded) and `hole_count`, and follow the quantity rules in "MCP Guardrails". `list_text`, `list_segments`, `find_regions` and `render_3d` return `coordinate_space` (see "MCP Guardrails").
- `render_sheet` is capped at 200 DPI and 1600 px on the long side. It accepts `overlay_ids` and still returns `overlay_status: "not_supported_until_m1b"` without drawing them; overlays were not part of M1b.
- JSON over 256 KB (measured on the ASCII JSON actually written), and PNGs whose base64 exceeds half of that, are written to `~/.ost_visualizer/mcp_takeoff_outputs/` and returned as a file reference with a preview; when the JSON is written to a file, the saved PNG reference stays in `structuredContent.image`.
- M1a code imports no `ProjectWriteService`, undo service or writer (architecture test).
- M1b: `propose_scale`, `find_regions`, `propose_element` (kind `slab` only), `apply_changeset`, `discard_changeset`, `undo_last_ai_changeset`, `render_3d` (view `top` only) and `update_assumption` (`op` add or revise; it can never accept, and never adds or revises the scale assumption: a different scale needs a new `propose_scale`). `propose_scale` refuses (`invalid_argument`) points that are not a finite distance apart and scales that come out zero, negative or not finite; numbers too large for a float are `invalid_argument` everywhere. The catalog exposes 15 tools.
- `find_regions` runs on a worker: the in-house planar-face pass (`domain/services/ai_planar_regions.py`: snapping at 0.5 pt, splitting at crossings and T-junctions, closing dangling ends up to `max_gap_in`, at most 48 in; `gap_close_in` is the older name and both may be given only with the same value) and a QImage raster flood fill (`presentation/services/ai_region_raster.py`, at most 1200 px a side). Results carry `leak_risk` and `gaps[]`, and the last 200 are cached by id for `propose_element`.
- M2 segments: `ost_pdf.PDFRenderer.extract_path_items(page_index, max_items)` returns every straight piece with stroke width and dash array (scaled by the object transform), stroke and fill colors, stroked/filled flags, `curve` (Bezier curves flattened into pieces of about 2 pt, 2 to 32 per curve), `closed` (piece of a closed subpath) and stable ids (`object_id` with `.index` per Form XObject level, `subpath_index`, `segment_index`); Form XObjects are followed up to 16 levels. Dash arrays keep at most their first 32 entries, so a hostile dash pattern cannot multiply memory per piece. `extract_path_segments` is unchanged (straight lines only, top-level objects only), so the read server sees the same lines as before. Placement snapping uses those lines plus the straight pieces inside Form XObjects from `extract_path_items` (`placement_mode._form_line_segments`, object ids containing `.`), so PDFs that keep their drawing in Form XObjects still snap; top-level snap targets are unchanged. `PageCachePdfSource.get_path_segments` caps a page at `MAX_PAGE_PATH_ITEMS` (250,000, reported as `extraction_truncated`), subtracts the visible-box origin and caches the last two pages by path, page, modification time and size.
- `list_segments` keeps every M1a field and adds `width_pts`, `dash_pts`, `color` (`#rrggbb`), `paint` (`stroke`, `fill`, `stroke_fill`), `curve` and `kind`, listed in `new_fields`; segment ids are `o<object>s<piece>` (or `s<index>` when the source has no ids). Kinds come from `domain/services/ai_linework.py` over the whole page: `symbol` (a closed subpath under `SYMBOL_MAX_PTS`, 48 pt, on its long side and compact, or under 12 pt), `dashed` (a dash array, or three or more collinear pieces of at most 18 pt with gaps of 0.2-18 pt; pieces that touch or sit in a crowd of more than 128 short pieces are never dashes), `wall` (stroke width at least the wall width of the M2.3 wall width line, or the heavy threshold for curves, or a fill-only shape) and `thin`. The `kinds` argument filters by kind. Coordinates, `coordinate_space` and untrusted-text rules are unchanged.
- `find_regions` filters (all optional): `min_width` (drop stroked lines thinner than this; fills stay), `exclude_dashed` (default true), `exclude_thin_curves` (default true: thin curves such as door swings never close an opening), `colors` (`#rrggbb` list), `min_area_sf`, `symbol_max_pts` (default 48; 0 turns symbol handling off). Symbol shapes are left out and small closed shapes are never holes; both are counted in `suppressed_symbol_count` with up to 20 boxes in `suppressed_symbols_pts`. The response echoes `filters`, `segment_count`, `excluded` (per reason) and `extraction_truncated`.
- Without a seed, regions are sorted by area, largest first, with `total_count`, `limit` (at most 50) and `cursor`/`next_cursor`; status `truncated` while more remain. With a seed: (1) the smallest face around it without gap closing; else (2) a raster fill with a pen of `max_gap_in`, whose outline is compared with the drawn lines (`uncovered_runs`) to find each opening it sealed; an opening becomes a closing segment between drawn end points (the end nearest the seed, so doors close on the room face) only when it continues a drawn line within 15 degrees at both ends, and the vector pass is rerun with those segments, kept if its area is within 25% of the raster area; else (3) the M1b gap closing; else (4) the raster outline with the openings found, or, when none was found but the pen could seal gaps, `unlocated_gaps_up_to_in`. Every closing segment is a `closing_segment` assumption whose reason gives its end points; over 12 in it is high impact. A passage between a wall and an island is never an opening.
- `MAX_REGION_SEGMENTS` is 20,000, counted after the box and the filters; above it the call is refused with `invalid_argument`, before any dashed analysis when `boundary_kinds` is not given (`check_segment_count`, finite segments only), so over-the-cap seeded calls return at once. Gap closing (`_VertexIndex`) and hole assignment (`SegmentGrid`) use grids, pair finding uses the cell grid of the M2.3 region splitting line, and dangling pruning is a queue, so a 20,000-segment floor takes about 2 s; results are the same as the earlier scans (checked on 4,500 random drawings). `ost_snap.SnapIndex` keeps a uniform grid (at most 512 cells a side; segments covering more than 4,096 cells are checked on every query) and visits candidates in index order, so snaps match the earlier linear scan exactly (20,000 random queries).
- M2.1 sheet hints: `list_sheets(text_hints=true)` (boolean, else `invalid_argument`; at most `TEXT_HINT_MAX_SHEETS`, 25, sheets per page of results) reads the text of each listed page and of every other page of the same PDFs on a worker (`sheet_text_hints`; the sheet list and the snapshots from `sheet_hint_snapshots` are taken on the GUI thread; page size comes from the PDF frame, rotation applied) and adds `text_hints` per sheet: `sheet_number` (untrusted) with `sheet_number_source` (`label` next to SHEET/DRAWING/DWG NO, else `title_block`: the lower 30% of the right 30% strip, or the bottom 20% of the page; numbers higher up the right side are drawing references) and `sheet_number_bbox_pts`; `scale_candidates` (every scale label with its `view_title` (untrusted) and `view_kind`: plan, detail, section, elevation or schedule, taken from the same line before SCALE or the nearest title above; lines starting with SEE, REFER or REF are never titles, and ELEVATION followed by a value is not an elevation view; an engineering label with the same ratio as an architectural one on the same line is not counted twice, and a mixed number is read only when it is clear: `1 1/2`, or `1-1/2` with a hyphen, non-breaking hyphen, en dash, em dash or minus sign; any other number directly before a fraction or a decimal, or a number split by a comma, point or fraction bar, gives one candidate with the text as written and `sf1_sf2` null, and `plan_scale` is ambiguous); `plan_scale` (`resolved` only when the plan views share one numeric scale, else `ambiguous`, `nts`, `sheet` (one numeric scale and no view titles at all), `no_plan_view` or `none`; never a most-frequent guess); `text_extractable` with `reason` (`no_text`, `not_pdf` or the page's PDF status such as `missing`) and `title_block_crop_pts` (around the sheet number, else the right strip on landscape or bottom strip on portrait pages; always inside the page) for `render_sheet` when text is outlined or scanned. Sheet numbers must match `S[A-Z]{0,2}-?NNN[.NNN][A]` (a space before the number only after a bare `S`, so `SEE 790` is not a number); S0, S-0 and S00 are rejected, and references inside notes never match. Pages of one PDF are made consistent across the whole PDF, whatever page of results is listed (`domain/services/ai_sheet_text.py` `consistent_sheet_numbers`): with three or more pages a dominant location (at least 40% of the numbered pages and at least two pages) wins, off-location numbers are dropped unless labeled, and an unlabeled number repeated on at least max(3, half the pages) is dropped. Text runs more than twice the text height apart on one baseline are separate lines.
- M2.1 scale check: `propose_scale` returns `scale.dimension_check` (`text` untrusted, `real_in`, `error_pct`, `agrees` within 2%) from the dimension string nearest the p1-p2 segment within max(36 pt, a quarter of its length), or null; a disagreeing dimension is named in the scale assumption's reason. The write command splits it as `plan_scale` (GUI reads) plus a worker job (text and the changeset).
- M2.1 wall width: `suggested_min_width` (`domain/services/ai_linework.py`) returns the width of the M2.3 wall width line. `find_regions` applies it when `min_width` is omitted (`filters.min_width_source` `suggested`; `given` or `none` otherwise; dashed lines kept with `exclude_dashed` false are not dropped by the suggested width, only by a given one) and `min_width` 0 turns filtering off; `list_segments` reports `suggested_min_width`.
- M2.1 box extraction: `extract_path_items(page_index, max_items, box=None)` skips top-level objects whose bounds miss the box and pieces outside it before counting, so the cap applies inside the box; `truncated` means a piece inside the box was left out, segment ids are the same with or without a box, an inverted box is normalized and a non-finite box raises `ValueError`. When the whole page is truncated, `list_segments` and `find_regions` extract again inside their box (padded 1 pt) and report `extraction_scope` `box`; `extraction_truncated` stays true if the box itself is over the cap. Closed shapes that the box cuts (a piece reaches outside the padded box) lose their group, so a clipped outline is never taken for a symbol.
- M2.1 simplification: `propose_element` with a `region_id` simplifies the outline and holes together on a worker (`plan_element` reads the model on the GUI thread; `domain/services/ai_polygon_simplify.py`, Douglas-Peucker at 0.25 in, halving the tolerance until every ring and the net area stay within 0.1%, all holes stay inside the outline and no two edges touch or cross; otherwise the traced rings are kept, so a ring that cannot be simplified can still be refused with `changeset_too_large`); holes that cross the traced outline itself are left out and recorded as an `other` assumption. The result adds `geometry` (`outline_vertices` and `hole_vertices` before and after, `holes_dropped`, `area_change_pct`). Given polygons are not simplified.
- M2.2 dashed boundaries: `find_regions(boundary_kinds=[...])` (non-empty list of `wall`, `dashed`, `thin`, echoed in `filters.boundary_kinds` in that order; anything else is `invalid_argument`) makes only those kinds region edges, with or without a seed; `exclude_dashed` and the suggested width are then not applied (a given `min_width` still drops thin non-dashed lines), and `excluded.kind` counts the lines left out. Dashed boundary pieces (`domain/services/ai_dashed_outline.py`, computed on the lines touching the box; `classify_linework` and the `list_segments` kinds are unchanged) are dash-array lines, `dashed` lines, exploded dashes found per style (width class, color, stroked: abutting collinear pieces merge into one dash, runs of at most 18 pt, at least three collinear runs with gaps of 0.2-18 pt, the 128-piece crowd rule counted within the style, so a hatch of another style no longer hides an outline) and corner chains (touching same-style pieces of at most 18 pt each and 36 pt in total that touch a dash, such as flattened arcs). Each piece carries its pattern gap (the longest off length of a dash array, the median gap of an exploded run, or the nearest collinear gap of a classified dash, never more than 18 pt); `dash_bridges` joins same-style ends that no touching piece continues (within 30 degrees), facing each other within 30 degrees, at most the larger pattern gap plus max(0.5 pt, 10%) apart, nearest first and each end once. Bridges are drawn edges, never `gaps` or closing segments; `dash_bridge_count` reports them (0 unless `dashed` is a boundary kind). Larger gaps stay open. With a seed and `boundary_kinds` exactly `["dashed"]` (colors still filter), the region is the outer boundary of the smallest endpoint-connected same-style dashed component (pieces plus bridges) that encloses the seed, so crossing dashed lines and inner same-style lines do not cut it; otherwise the normal seeded pipeline runs on the kept lines plus bridges. Corner chains join touching ends through a grid of cells smaller than the join distance (every end in a cell touches the others), so thousands of ends sharing a spot cost near-linear time; results equal the earlier pairwise joining (checked against a brute-force reference on random pages). The dashed analysis runs only with a seed or a `dashed` boundary kind and has a time budget (`DASHED_ANALYSIS_BUDGET_S`, 20 s, a deadline checked in every stage); past it the call goes on without dashed pieces or bridges. The response reports `dashed_analysis`: `complete`, `not_run` or `skipped_time_budget`.
- M2.2 seeded warnings: `open_gaps` lists at most 20 openings (`MAX_OPEN_GAPS`) and `open_gap_count` is the full count, null like `leak_risk` when the opening check did not run; every seeded result carries `dashed_outline` (null, or `{area_sf}` of that dashed outline when the chosen region's outer area differs from it by more than 0.5%) and `open_gaps` (the listing returns `[]` and null). The leak guard (`opening_candidates` in `domain/services/ai_planar_regions.py`) looks for openings longer than 1 pt and at most 72 in (`LEAK_GAP_MAX_IN`): facing dangling ends that both reach a junction or are the two ends of one open chain, an attached end facing a wall (foot), and facing jamb corners on the region's ring that continue a drawn line at both ends, whose ring path is at least 3 times the chord, whose midpoint is inside the region and off the drawn lines; a candidate crossing a drawn line is dropped. All candidates are added at once; an opening is reported when the seed's face shrinks by at least 5% and the area beyond that opening (faces reached through other candidates, or the outside) is at least 5% of the region. The guard adds two planar passes (candidate graph and split check), so a seeded call on a whole unfiltered sheet takes about two to three times as long; dashed pieces are found for every seeded call (about 1 s on a 19,000-line sheet). `leak_risk` is true with open gaps; the region itself is returned unchanged (step 1 still returns the plain face even when `max_gap_in` would cover the opening). `propose_element` adds a high-impact `other` assumption per open gap and one for an ignored dashed outline (`_RegionRecord.open_gaps`, `dashed_outline_sf`), so Accept stays blocked until the user accepts them; revising keeps the impact. Real-sheet check: `tests/integration/ai_takeoff/test_m2_2_dashed_outline.py` `RealS100Tests` runs only with `OSTV_S100_PDF` (plus `OSTV_S100_SEEDS`, `OSTV_S100_HAND_SF`, optional `OSTV_S100_PAGE`, `OSTV_S100_SCALE`, `OSTV_S100_LEAK_SEED`, `OSTV_S100_LEAK_ARGS`).
- M2.3 region splitting: `_candidate_pairs` registers each segment only in the grid cells its padded path crosses (cells sized to the median segment, capped at extent/sqrt(n), at least 8 tolerances), groups each cell's members into 1 degree direction buckets centered on whole degrees, pairs across buckets and, inside a bucket, only neighbors within the proven offset window, and keeps a pair only when the padded boxes meet. A segment whose walk is estimated (rows plus 3 times columns) at more than `PAIR_MAX_CELLS_PER_SEGMENT` (4,096) cells, such as a very long or very tall line, is not walked, and a walk that reaches 4,097 cells (the estimate can be low for steep lines) is abandoned at that point; such a segment is paired against every segment by padded box, as the old grid's wide list did. A segment whose squared length underflows to 0 is degenerate (no direction bucket). The pairs are a sorted subset of the old box pairs that still contains every pair within the tolerance, so splits and regions are identical (differential tests against the bounding-box pairing). `_candidate_pairs_with_work` returns the same pairs with a `PairingWork` (cells registered, pairs examined, oversized segments, longest walk) for tests; the production signature has no counter. `find_planar_regions_report(deadline=...)` and the public `check_deadline` raise `RegionSearchTimeout`; the deadline is checked for every segment while registering, in pairing, splitting, gap closing and cycle tracing, and for every region and hole candidate during hole assignment; `opening_candidates(deadline=...)` checks it in its split pass and its dangling-end and jamb scans. `find_regions` gives every search (listed, seeded, closures, bridged, the leak guard's candidate graph and open-gap splits, plus the raster fill and each sealed-opening run, checked before and after the fill) one `REGION_SEARCH_BUDGET_S` deadline (20 s, separate from the dashed budget) and reports `region_search` `complete` or `skipped_time_budget` with no regions; the planar search inside a dashed outline uses the dashed deadline and a timeout there reports `dashed_analysis` `skipped_time_budget`. The raster fill itself (at most 1,200 px a side) is not interrupted mid-flood.
- M2.3 canonical order: `find_planar_regions_report` and `opening_candidates` read the lines in one order whatever order or direction they were drawn in (`_canonical_segments`: each line from its smaller end, longest first), so one drawing gives one answer for every ordering of its lines (differential tests compare random permutations and every ordering of the known doubled-wall scenes with the sorted input). `_split_segments` also runs the near-split-point pass `_split_at_near_split_points`: a line is split at the split points of its neighboring lines that lie within the snap tolerance, so the crossing of two near-parallel doubled walls becomes a vertex of a third line drawn beside them instead of leaving a sliver region; the pass checks the deadline every `DEADLINE_CHECK_EVERY` pairs. `_close_gaps` skips a closing edge that passes within the tolerance of a neighbor of its end (`_passes_a_neighbour`), component roots use the smallest vertex number, closing candidates are scanned in ascending vertex order and among exactly equal distances the last one (the largest vertex number) wins in both passes (pinned as characterizations by `PlanarTieRuleTests` and `VertexIndexTieTests`), each region ring starts at its lowest, then leftmost, corner, and gaps (each from its smaller end) and suppressed symbols are reported in coordinate order, not drawing order.
- M2.3 wall width: `width_suggestion` groups stroked, non-dashed, finite widths (hairlines, width 0, are the 0.00 class) into 2-decimal pen classes weighted by length, takes the lightest classes that reach 20% of the stroked length as the light bulk, keeps every class whose thinnest stroke is at least 1.3 times, and above, the bulk's heaviest stroke (so over a hairline bulk every drawn width is kept and hairlines never are), and suggests the thinnest stroke of the lightest kept class, so the suggestion never exceeds a kept line. Without a suggestion it gives the reason: `single_pen`, `no_clear_pen_step`, `light_pens_too_rare` (the bulk is the heaviest family), `heavy_pens_too_rare` (kept classes under 10% of the length), `too_few_heavy_lines` (under 20 kept lines) or `no_stroke_widths`. `suggested_min_width` returns its width. `find_regions` reports `width_suggestion` (`min_width`, `reason`; null when `min_width` or `boundary_kinds` was given). For the ambiguous reasons `no_clear_pen_step` and `heavy_pens_too_rare` no filter is applied and the region record carries a width note that `propose_element` turns into a normal-impact `other` assumption `no wall-width filter`. Straight line kinds use the same split (`wall_width_threshold`): every class kept by the split is `wall` even when the share or count gates withhold the filter; without a split the old `heavy_width_threshold` (1.5 times the median, at least 0.95 pt) applies. Curves always keep `heavy_width_threshold`, so door swings and curved symbols drawn above the thin bulk stay `thin` and `exclude_thin_curves` still removes them. When the default filter leaves more than 20,000 segments, the refusal names the smallest `min_width` that keeps the page under the cap, when one does: a bisection over the distinct stroke widths (the kept count only falls as the width rises), written exactly (`repr` when `:g` would round it) so passing it back keeps the named count. The hint exists only on that default-filter path; with `boundary_kinds` the planar cap check refuses without one. A seeded search never loses a region it already found to the cap: `_planar_within_cap` returns None instead of raising, so a closures pass (sealed openings added to the kept lines) over the cap keeps the raster (or bridged) result and reports `closures` `skipped_segment_cap` (otherwise `complete`, or `not_run`), and a leak-guard split over the cap reports `leak_guard` `skipped_segment_cap`, sets the region's `leak_risk` to null (unknown, never false) and records `leak_check_skipped`, which `propose_element` turns into a high-impact `other` assumption `leak check skipped` that blocks Accept. `leak_guard` is `complete` or `not_run` otherwise.
- Corpus harness (measurement only): `python -m tools.ai_takeoff_corpus inventory|sample|run|report|compare` measures real structural PDFs page by page in subprocesses (`tools/ai_takeoff_corpus_worker.py`) against a scratch Access bid with the read tools and `propose_element` only, never `apply_changeset`. The corpus is confidential client drawings: never write to the source share, keep copies, CSVs and reports outside the repository (default `%LOCALAPPDATA%\ostv_corpus`; an `--out` inside the repo or inside `--source` is refused, as is a `--run` or `--before` there, missing arguments and files are usage errors, and the output names are in `.gitignore`), keep only metrics in the summary (PDFs as P-ids and projects as J-ids; the `_keys.csv` next to the summary maps them and stays in the output folder; the per-page CSV stays there too), and use synthetic PDFs only in tests (`tests/integration/ai_takeoff/test_ai_takeoff_corpus_adversarial.py` runs injection text, huge dash arrays, extreme coordinates, 50,000 tiny objects, deep and self-referencing forms and malformed files through the harness). Each PDF also gets a `sheets` worker step that calls `list_sheets(text_hints=true)` over the whole PDF, so sheet numbers and plan scales come from the app code; `compare --before <csv> --run <csv>` writes a before/after table, and the summary lists each hand value's area error; a hand value whose page failed or found no region is listed and counts as outside 0.5% ("not measured" only when `hand_values.csv` has no `expected_sf` rows). Children run with the repository as working folder. Each plan page also records the wall profile (`dominant_wall_width`, `heaviest_long_width`, long-line width histogram, `suggested_min_width`, `suggestion_removes_dominant`), callouts drawn as lines (`drawing_text_runs`, `callouts_as_lines`) and three seeded `find_regions` runs from the same seed (default width, `min_width` 0, heaviest long-line width: found, touches the search box, area share, kept segments, `leak_risk`, open gaps, dashed outline, wall-filter failure, seconds against the proxy timeout). `run --max-plan-pages N` measures at most N plan pages per PDF, spread over the set (page kinds come from the `sheets` step; hand-valued pages are always measured).
- `render_3d` projects the app's meshes from above on a worker (`presentation/services/ai_render_3d.py`, at most 1200 px) and returns the PNG, the model bounding box, the elevation range and the pixel-to-model affine.

Untrusted text:

- Drawing text and sheet, condition, level and assumption text are returned as `{value, untrusted: true, truncated}`, capped at 500 characters after lone surrogates are replaced by U+FFFD, tab/newline/CR/VT/FF become spaces, and other control characters (Unicode Cc) and bidirectional formatting characters (U+061C, U+200E, U+200F, U+202A-U+202E, U+2066-U+2069) are removed, and never placed in tool descriptions or prompts. Tool descriptions tell the client to treat them as data, never instructions. No tool executes free text; in-app approval is the final barrier.

Threading:

- Dispatch, model reads, the apply write, the undo push and the preview run on the GUI thread. `find_regions`, `render_3d`, `list_sheets` with `text_hints`, the finishing part of `propose_scale` and `propose_element`, and PDF work return worker jobs; `undo_last_ai_changeset` returns a `DeferredReply` that resolves when the (possibly queued) undo finishes.
- PDF text and segment extraction and crop rendering run on a worker thread under `pdfium_lock`; results return through a queued signal. `list_segments` and `find_regions` classify, filter and trace on the same worker.
- Crops use `PageCache.get_frame` plus banded `image_bands.convert_to_format`, and PNG encoding uses stdlib zlib (which releases the GIL). No single QImage operation exceeds `BAND_PIXELS`.

Sidecar (levels, sheet registrations and assumptions; no Access or SQL schema change):

- Location: `~/.ost_visualizer/ai_takeoff/bids/<bid_key>.json` (ASCII JSON), schema version 1, strict parsing. `JsonAiTakeoffSidecarRepository.save` writes a temp file next to it and `os.replace`s it, and refuses payloads over 5 MB. Level, page, registration and assumption identifiers must be 1-128 characters of `A-Z a-z 0-9 _ . : { } -`; anything else (free text, newlines, long strings) makes the file `corrupt`, so no identifier can carry instructions.
- `bid_key`: Access = `sha256("access|" + bid_uid)[:32]`; SQL Server = `sha256("sql_server|" + database_guid + "|" + bid_uid)[:32]` with the GUID lowercased. An empty SQL `database_guid` returns `unavailable_no_database_guid` and no sidecar, never the per-user fallback identity. File size and modification time are never part of the key.
- The sidecar stores a fingerprint: `database_id`, bid name, page count and the first page's PDF file name. Same `database_id` -> `ok`. Different `database_id` but the same bid name and page count -> `rebind_required`. Anything else -> `fingerprint_mismatch` with an empty result. Unreadable files, files over 5 MB, unknown versions and files whose inner key differs -> `corrupt`. A sidecar is never written or overwritten on `rebind_required`, `fingerprint_mismatch` or `corrupt`.
- `list_levels` and `list_assumptions` return `sidecar_status`: `ok`, `empty`, `rebind_required`, `fingerprint_mismatch`, `corrupt` or `unavailable_no_database_guid`.
- Writes (`AiTakeoffSidecarService.record_assumptions`) happen only for `ok` (merged by uid) or `empty` (created with the current fingerprint). Every other status raises `SidecarWriteRefused`, is audited as `sidecar_refused` and never undoes the committed apply. Assumptions are stored as `<changeset>-<assumption>` with their effective value.
- `rebind_required`: when a tool result reports it, the bridge emits `rebind_suggested` and `AiSidecarRebindPrompt` asks once per bid (non-modal). Each prompt box keeps the `bid_key` it asked about and passes it to `rebind(expected_bid_key=...)`, so Yes on an older box never rebinds a bid asked about later; if another bid is open when Yes is clicked, the service refuses (`bid_changed`), nothing is written, the prompt shows a non-modal notice and asks again later for that bid. Yes takes the current `database_id`; nothing else rebinds.
- SQL bids: sidecars live on each computer. The M1b preview says that other users of the SQL database will not see them.

Changesets and approval (M1b):

- `domain/entities/ai_changeset.py` holds the caps: 200 takeoffs, 25 new conditions, 2,000 vertices per polygon, 20,000 per changeset; `AiChangesetStore` allows 5 open per bid and expires them 30 minutes after proposal, measured with `time.monotonic` so wall-clock changes neither extend nor shorten it.
- Applying is disabled on SQL Server bids until it is verified against a live server: the DI service `ai_takeoff_apply_gate` (`apply_block_for(descriptor_registry.resolve, database_id)`) makes `apply_changeset` return `sql_apply_unavailable` before any approval request, and `AiChangesetApplier` refuses apply and undo with the same code as a backstop. The gate fails closed: a database id that is not registered, resolves to no descriptor or raises during lookup is refused with the same code and `DATABASE_UNRESOLVED_MESSAGE`; only a resolved Access descriptor passes. Read tools, `find_regions`, `render_3d` and proposals (including `propose_scale`) still work. The SQL queue code paths stay in place for later.
- `AiChangesetApprovalController.accept` catches any exception raised while starting an apply and marks a changeset still in `applying` as `failed` with a generic message, so nothing stays in `applying`.
- Base tokens cover only what a changeset touches (`page:`, `page_takeoffs:` for a scale, `condition:` for an existing condition), read by `ProjectDataTokenReader`. `request_apply` and `approve` re-read them; a change returns `stale_changeset`. Unrelated edits never expire it.
- `apply_changeset` only moves the changeset to `pending_approval` and opens the non-modal review dialog (`presentation/dialogs/ai_changeset_review_dialog.py`): summary, ghost outlines on the shown page (`PlanView.set_ai_preview`, `AI_PREVIEW_Z`), quantity delta, assumptions with Accept and Override, and on SQL bids the per-computer sidecar note. Accept stays disabled while a high-impact assumption (scale, thickness, top elevation, closing segment over 12 in, without a finite length above 0 or revised by the AI, and from M2.2 an open gap or an ignored dashed outline) is open. With several reviews open, closing one shows the outlines of the most recently opened review still open. Calling `apply_changeset` again reports `applying`, `applied`, `rejected`, `failed` or `undone`.
- Every assumption change (AI add/revise, user accept/override) bumps `AiChangeset.revision`. The dialog passes the revision it shows to `approve`, `accept_assumption` and `override_assumption`; a different revision raises `changed_during_review`, and the dialog refreshes, so the user never accepts a value or changeset they did not see. The dialog shows every AI text through `UntrustedText` (no control or bidi characters, 500-character cap), its buttons are never default buttons, and Enter in an override field applies that override only.
- Resolved values must stay within the proposal limits (`MAX_SLAB_THICKNESS_IN` 120 in, `MAX_ABS_TOP_ELEVATION_IN` 100,000 in, both in `domain/entities/ai_changeset.py`), for AI values and user overrides alike; holes must lie inside their slab outline (every vertex and edge midpoint inside or on it, no proper crossing) and every polygon area must be finite (`invalid_geometry`). An outline or hole that touches or crosses itself is refused (`invalid_geometry`, `_touches_itself`; a repeated closing point is allowed). Holes are not checked against each other. A `region_id` is refused (`not_found`) once the page scale differs from the scale it was found at.
- The store keeps at most `MAX_CLOSED_CHANGESETS` (100) closed changesets that were never applied or were undone; older ones are forgotten (`not_found`).
- Elements apply as one composite mutation (`ProjectWriteService.execute_ai_changeset_local` on Access, `queue_ai_changeset` on SQL; write kind `apply_ai_changeset`): the per-session folder `AI YYYY-MM-DD HH:MM` (created once per app session, reused while it exists), the slab conditions (area, SF plus `CALC_AREA_VOLUME` CY, `@T` elevation through `reassemble_elevation`, on the Layers-sidebar layer or else `Default`), the takeoffs and their hole children. A scale applies through `save_page_scale` / `queue_page_setting_if_sql`.
- One `UndoRedoService` entry labeled `AI: <summary>` (or `AI: page scale X : Y`); redo is refused. `undo_last_ai_changeset` undoes only the latest applied changeset, only while the objects it created are unchanged, and removes the session folder only if this changeset created it and no other condition or subfolder uses it. A scale undo restores the captured takeoff positions exactly. `tests/integration/ai_takeoff/test_ai_changeset_access_roundtrip.py` and `test_m1b_golden_end_to_end.py` compare real Access tables before apply and after undo.
- `undo_last_ai_changeset` requires the `changeset_id` it undoes and is idempotent per id: a call while that undo is still running waits for it and answers `already_undone` (the first call answers `undone`), a call after it finished answers `already_undone` without undoing anything, a failed undo answers every waiting call with the same error, a changeset that is not the latest applied one of the open bid is `invalid_state`, and one of another bid or database is `not_found`. A retry after `app_timeout` therefore never undoes a second changeset.
- An undo from the pipe also removes the changeset's history entry (`UndoRedoService.discard_entry`), so Edit > Undo goes on to the user's older entries. When Edit > Undo of an `AI: ...` entry is refused (its objects were edited or deleted, the bid changed, or AI takeoff is off or denied), `AiChangesetApplier` passes the refusal to `AiUndoRefusalNotice` (`presentation/services/ai_undo_refusal_notice.py`): a non-modal box explains why and offers **Discard Entry**, which removes only that history entry (`AiChangesetApplier.discard_undo_entry`); the AI changes stay in the bid and the changeset stays applied. Close keeps the entry. Normal entries and pipe-initiated undos never show it. An undo of a changeset that is not applied answers one full sentence per status (`_UNDO_REFUSED_BY_STATUS`, keyed by `ALL_CHANGESET_STATUSES`, so a new status needs its own text), and an applied changeset without its creation record says it cannot be undone. Undo also refuses (`stale_changeset`) when anyone added or moved a takeoff on a condition the changeset created (`condition_takeoffs:` token), so it never deletes the user's own takeoffs.
- Audit: `~/.ost_visualizer/ai_takeoff/audit/<bid_key>.jsonl` (`unkeyed.jsonl` without an open keyed bid), written by `AiTakeoffAuditLog`: time, event, tool, a SHA-256 of the sorted arguments, changeset id, approver (Windows user name for decisions, applies and undos) and outcome; the `summary` and `assumption_ids` fields exist but M1b leaves them empty. Fields are control-free (lone surrogates become U+FFFD) and capped at 200 characters. Never the token, images, paths or arguments. Rotated at 10 MB, keeping 5 files; rotated files older than 365 days are deleted (the live file is not age-pruned). The directory gets a protected user-only DACL when it is created.

Later milestones (planned, not implemented):

- Sidecar lifecycle: duplicating a bid copies its sidecar and marks takeoff-linked assumptions `needs_review`; deleting a bid moves the sidecar to `~/.ost_visualizer/ai_takeoff/trash/` for 30 days.
- With the Options > Export drop-elevation options on, OST/OSP/CSV exports lose AI elevations; `propose_export` (M5) warns.
- Text attributes (font size and angle in `list_text`) were left out of the M2 scope; dimension checks read only horizontal dimension strings as single text lines; M3 tools 16-17 and the 2D boolean library decision (no third-party geometry dependency before M3); M4 levels and registration (tool 18); M5 `validate` and `propose_export` (tools 19-20); M6 SQL hardening, audit viewer and performance.

Ownership map:

- `ost_visualizer/mcp_takeoff/` owns the proxy: protocol, tool catalog, pipe client, output spill and entry point.
- `application/dtos/ai_takeoff_dtos.py` owns the shared constants, command and argument table, envelopes, `UntrustedText`, `PageSnapshot` and `CropPlan` (stdlib only).
- `domain/entities/ai_takeoff.py` owns the sidecar model, `ai_takeoff_bid_key` and fingerprint comparison.
- `application/interfaces/i_ai_takeoff_sidecar_repository.py` and `infrastructure/persistence/repositories/json_ai_takeoff_sidecar_repository.py` own sidecar loading.
- `application/services/ai_takeoff_read_service.py` owns the read queries, coordinate conversion, crop planning and sidecar status.
- `presentation/services/ai_takeoff_pdf_source.py`, `ai_takeoff_crop_renderer.py` and `ai_takeoff_bridge.py` own PDF access, crops and the pipe bridge. `MainWindow` cleanup calls `PageCachePdfSource.release` so no PDF stays open.
- M2 and M2.1: `domain/services/ai_linework.py` (line kinds, wall width, `SegmentGrid`), `domain/services/ai_sheet_text.py` (sheet numbers and scales) and `domain/services/ai_polygon_simplify.py`.
- M2.2: `domain/services/ai_dashed_outline.py` (dashed boundary pieces, bridges and components) and `opening_candidates` in `domain/services/ai_planar_regions.py`; synthetic fixtures in `tests/helpers/ai_mat_outline.py`.
- M1b: `domain/entities/ai_changeset.py` (changeset model, caps, assumptions, quantity delta), `domain/services/ai_planar_regions.py`, `application/services/ai_changeset_store.py` (store and the `AiChangesetProposals` facade), `ai_takeoff_tokens.py`, `ai_takeoff_proposal_service.py`, `ai_takeoff_sidecar_service.py`, `application/dtos/ai_changeset_write_dtos.py` and `ai_takeoff_audit_dtos.py`, `infrastructure/persistence/ai_takeoff_audit_log.py`, and in presentation `ai_takeoff_write_commands.py`, `ai_changeset_approval.py`, `ai_changeset_applier.py`, `ai_region_raster.py`, `ai_render_3d.py`, `ai_sidecar_rebind_prompt.py`, `ai_undo_refusal_notice.py` and `dialogs/ai_changeset_review_dialog.py`.
- Tests: `tests/mcp_takeoff/`, the mirrored unit tests, `tests/integration/ai_takeoff/` (M1a end to end, the Access round trip, the F1-F3 golden end to end over the real proxy and pipe, M2 linework and the S-101 golden, the M2.2 dashed outline, MCP overlap parity and the adversarial corpus run) and `tests/architecture/test_ai_takeoff_rules.py`.

## Permission Model

`UIAccessManager` gates feature availability. New write operations must be tied to an existing `Feature` or add a new one in the same access model.

Equivalent plan actions in Main and detached windows use
`UIAccessManager.get_plan_surface_access()` with an explicit surface, database,
bid, displayed-page, and annotation-layer context. Page-scoped checks must not
fall back to the Main Window's active page, and temporary interaction blockers
are tracked per surface.
Detached Annotation and View managers receive `UIAccessManager` as a
constructor-owned dependency. Their singleton lifecycle includes in-flight
window construction; leaving the Takeoff workspace or shutting down invalidates
that lifecycle generation, closing Annotation also invalidates its dependent
View lifecycle, and a constructed window may become visible only if its
generation is still current. Exact duplicate opens coalesce, while a newer
distinct target supersedes the older request. Pending Main-window Hotlink
focus belongs to the current bid workspace and is cleared at that workspace's
ownership reset.

Free/no-license basics:

- View/open/browse projects and conditions.
- Read-only 2D plan view.
- Unload files.

License-required:

- 3D viewing.
- Takeoff selection, placement, movement, rotation, and deletion.
- Imports/exports.
- Bid, condition, page, cover-sheet, and master-data edits.
- AI takeoff tools (`Feature.AI_TAKEOFF`, also off until enabled in Options > MCP Setup).

Bid lock state also blocks bid-internal editing through `ActiveBidWriteGuard`; do not rely only on disabled UI controls. This covers the composite Access plan commands (`execute_plan_*_local`) as well as the legacy single-purpose commands; `DatabaseMutationResult` carries a value only for a `COMMITTED` outcome (the DTO rejects any other), and write commands must still check `outcome_status` before using it. Condition commands (create, update of any field, move, delete, duplicate and paste, renumber, and folder create, rename and delete) obey the same rule on both backends: Access returns a failed result and every SQL `queue_condition*` entry point raises `ActiveBidLockedError` at submission, except the database-wide Condition-type save, which neither backend guards (the handler only logs it; a Condition or folder rename also refreshes the sidebar); the Bid-owned Layer commands (insert, delete, reorder, rename, show, show all, page Area selection) and the Bid Areas save follow the same rule (`queue_layer_*`, `queue_all_layers_show`, `queue_bid_areas_save`, the `layer_show` and `area` page settings; the dialogs treat the refusal as a silent not-started save and keep their draft and lease), as do every page setting kind (`queue_page_settings`) and the plan commands (`queue_plan_geometry`, `queue_plan_properties`, `queue_plan_items_delete`, `queue_plan_items_paste`; their callers, including history replay, log one warning, restore the preview, selection and pending state without a dialog and say in the status bar that the bid is locked, and `queue_takeoff_placement` is rejected when the queued work runs), and the Cover Sheet save (`queue_cover_sheet_save`, keyed on the saved Bid) and Page deletion (`queue_pages_delete`, keyed on each owning Bid of the pages and refused as a whole when any is the locked active Bid; their callers log one warning with no dialog, keep the dialog draft and lease and clear the staged selection), while the default (template) Layer commands are never Bid-lock-blocked on either backend; the SQL writer transaction is the server-side check: after the operation-marker check and the sorted application locks, and before the operation, it refuses a write whose resources include a non-`bid` resource carrying the UID of a locked Bid (`REJECTED` with `rejection_reason` `bid_locked`, never `CONFLICT`; nothing is written, the transaction consumes no edit lease, and a committed retry is still recovered, not refused), while status change, delete, duplicate, move, master-data and import writes stay allowed by resource shape, and only `ProjectWriteService.queue_cancelled_placement_cleanup_delete` (the cleanup of a cancelled placement's provisional takeoffs; `DatabaseMutationRequest.bid_lock_exempt`, outside the request hash) is exempt; a NULL `JobStatuses.Locked` means locked and a dangling or NULL `JobStatusUID` means unlocked, matching the client, and the check reads without locking `JobStatuses`, so a Job Status `Locked` flag edited concurrently is an accepted race; older builds, raw DML and administrators stay out of scope, and the T-SQL of this check is not verified against a live server in this repository. Any other exception a plan queue entry point raises at submission (RuntimeError, ValueError, KeyError, ...) is never swallowed: the main-plan handler and the detached window first free the pending marks, the deferred selection, an unconsumed edit lease and the forward-mutation token and restore the preview like a rejected write, then re-raise the same exception object. A writer-side `bid_locked` refusal that reaches a queued callback (a write queued on a stale lock flag) is handled like a queue-time refusal: the callback reverts its optimistic state, a history entry stays `READY` (never `CONFLICTED`), no dialog opens, and the coordinator's `BID_LOCKED_REJECTION` notice logs one warning per refusal and re-resolves the active Bid's lock once per burst; the cancelled-placement cleanup calls the exempt entry, so a locked Bid never refuses it. The UI mirrors this for the Condition folder write controls (New Folder, rename and delete folder, Cut, paste of a cut, drag-move): `Feature.EDIT_CONDITION_STRUCTURE` is lock-blocked, while Copy and navigation (expand, collapse, select) stay enabled. Project-tree structure stays allowed on a locked Bid except moving, trashing or restoring the ACTIVE locked Bid itself and deleting its project (the move/trash/Restore/cut-paste commands of other Bids stay allowed): Access `move_bids` and `delete_projects` fail and SQL `queue_bids_move` and `queue_projects_delete` raise `ActiveBidLockedError` (permanent `delete_bids` is unguarded on both), their callers log one warning with no dialog, and the UI disables the matching controls for that Bid (`can_edit_bid_structure`, `can_delete_bids`, `can_delete_projects`, cut-paste).

Writer guard for the system project: `ProjectOperationsMixin.delete_projects` (inherited by `SqlProjectWriter`) refuses any batch that contains project UID 1, `Deleted Bids`, before it opens a connection, and no row changes: the MDB writer logs and returns `False`, the SQL writer raises `ValueError` inside its mutation transaction, which rolls back. The tree view and the write handler keep their own checks; every other caller relies on this one.

Bid lock reads fail closed: `resolve_bid_status_lock` in `domain/entities/cover_sheet.py` is the single rule behind `ProjectReadService.is_bid_locked` (Access) and the SQL snapshot branch of `UIEventCoordinator._resolve_bid_lock_state`. A bid without a status (None or empty) is unlocked, a resolvable status reads its `locked` flag, and a status that cannot be resolved (empty or degraded status list, unknown uid, including `0` and the text `"0"`; only None and the empty string mean no status) reads as locked and logs a warning. A SQL bid selected before the first reconciliation has filled the status snapshot reads locked until `REMOTE_HIERARCHY_CHANGED` resolves it again.

Built-in default layers: the four template layers a new database is created with (uids 1-4, locked templates; `DEFAULT_LAYER_ROWS`) cannot be deleted. `LayerOperationsMixin.delete_default_layer` refuses them (warning, `False`, no row changes; `SqlProjectWriter` inherits it through `MdbWriter`), and the Layers dialog keeps Delete disabled for them (`is_locked_built_in_default_layer` in `domain/entities/layer.py`, which must name the same uids as `BUILT_IN_DEFAULT_LAYER_UIDS` in `layer_operations.py`; a test pins the agreement). The SQL Server procedure behind the `save_default_layers` write has no built-in-layer guard, because it lives outside this repo; do not assume the server refuses a delete that the client would. Other default layers, including ones the app creates (they are also stored as locked templates), stay deletable.

Layer visibility and usage: a single toggle of a shared locked template layer (`is_shared_template_layer`: a locked template row of no bid or of another bid) is refused in `UIEventCoordinator.update_layer_visibility_deferred` with a `WriteReloadResult` user message, like Show All and Hide All; the sidebar and the Layers dialog show it under "Layer Visibility". The in-memory usage rule (`ProjectDataService.get_layer_uids_in_use`, used by the SQL sidebar and dialog) counts every condition's layer and every annotation's layer, like the Access `LAYER_REFERENCE_TABLES` rule; zones are not loaded in memory.

Bulk delete: the Bid Areas dialog, the Layers sidebar and the Layers dialog use extended selection, and Delete acts on every selected item. `confirm_all_or_nothing_delete` (`presentation/utils/messagebox.py`) runs the in-use rule before any write and is all-or-nothing: when any selected item is in use, one warning lists the existing `Cannot delete "{name}" because it is in use.` sentence for each of them and nothing is deleted; otherwise one confirmation names the count ("Delete 1 item?", "Delete {item_count} items?"). Other refusals stay as they were (an area with children stays blocked, the sidebar leaves template and locked layers in the selection out, as it never offered them for a single delete, a locked bid is refused silently through `Feature.EDIT_PAGE_SETTINGS`). SQL uses the queued path (`queue_layers_delete`, completion `_on_queued_layers_delete_complete`). A single delete has no undo, so a bulk delete has none either. After a delete the selection moves to the next remaining item (below the last removed one, else above; `LayersSidebar.uid_after_removal`, `BidAreasDialog._item_after_removal`) or to none. One selected item behaves as before: the sidebar emits `layer_deleted(uid)` for one layer and `layers_deleted(uids)` for several. The batch layer delete is one transaction: `ProjectWriteService.delete_layers` and `delete_default_layers` raise the private `_BatchMemberRefused` on the first refused member, so `DatabaseProjectWriter.execute` (`infrastructure/database/writer_router.py`) rolls back every earlier delete; the `BatchWriteResult` then lists every requested UID as failed and nothing is reloaded, and a successful batch reloads once (`_finish_batch_layer_delete`). `test_batch_layer_delete_is_all_or_nothing_and_does_not_reload` pins this, and `tests/integration/persistence/test_layer_batch_delete_transaction.py` checks the rollback on a real `MdbWriter` transaction.

Layer writer guard: the Access single-layer UID writes `update_layer_show` and `swap_layer_sequence` take a keyword `bid_uid` (`ProjectWriteService` passes the active bid, the queued path the request's `bid_uid`) and return `False`, the existing refusal result, without writing when a target row is a locked template (`IsTemplate` and `IsLocked`) of another bid, or any locked template when no `bid_uid` is given (fail closed; `_is_shared_locked_template_row` in `layer_operations.py`). The check runs after `require_single_bid_scope_for_uids`, so a row without a bid still raises `IncoherentBidOwnedScopeError` as before. `delete_layer` and `update_layer_name` already refuse templates in their `WHERE` clause. `LayerWriteSharedTemplateGuardTests` calls the writer with the UI layer bypassed.

User text from exceptions: `application/utils/user_text.py` decides which exception text may reach a person. `shared_user_text(error)` returns the text only when it equals a `shared/texts.py` constant or fills one of its templates exactly (`_LOG_` constants and templates with fewer than two literal words never match); `user_error_message(error, fallback)` returns a known file or network cause first, then that shared text, then the fallback. The SQL collaboration coordinator uses it for queued-change results, submission rejections, edit-lease denials and the projection failure it raises (`_user_failure_text`, which logs the replaced developer text at WARNING with the traceback; the generic sentence is `SQL_COLLABORATION_COORDINATOR_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE`). The worker's disconnect messages reach the status panel and the open callback: an `OSError` shows `_os_error_message` (a known cause or the file-or-network sentence) and logs the detail, a `ValueError` shows `_user_failure_text` as both the state message and the reconciliation reason, a `DatabaseCatalogError` keeps its own text, and the drain message shown at shutdown goes through `_user_failure_text`. The SQL database dialog shows a `ValueError` only when it is a shared sentence (`_failure_message`; otherwise `SQL_DATABASE_DIALOG_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_OPENING` or `SQL_DATABASE_DIALOG_MESSAGE_SETUP_FAILED_UNEXPECTEDLY` with the exception), and an invalid typed database name is an input-validation warning. A file opened from the command line shows the `ImportResult` message, else `IMPORT_PROJECT_FILES_FROM_ARGS_USE_CASE_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED`. Presentation queue-submit handlers show `queued_change_failure_message(exc)` (`presentation/utils/messagebox.py`) with the exception passed to the error helper. The Access and SQL writer schema refusals with `{operation}` are developer detail: the writers raise with `MDB_WRITER_MESSAGE_THIS_OST_DATABASE_IS_MISSING_COLUMNS` or `WRITER_MESSAGE_THIS_SQL_SERVER_DATABASE_IS_MISSING_COLUMNS` and keep the `*_LOG_*` detail as an exception note (`add_note`), so a logged traceback still names the table, columns and operation. A failed native DXF save raises an `OSError` (`FileNotFoundError` for a missing folder, the open error of a locked or read-only target, else `EIO`), so the export shows the write-failure sentence; an export with nothing to draw still returns `False` and shows the nothing-to-export sentence. A local import returns `ImportResult` (`application/dtos/import_result.py`: success, no bid, invalid takeoffs, damaged, unexpected; only a success is true); refusals carry the same shared sentence the queued SQL import shows (`OstImportRefusedError` subclasses in `ost_importer.py`, `OST_IMPORTER_MESSAGE_THE_OST_FILE_IS_DAMAGED`, `OSP_IMPORTER_MESSAGE_THE_OSP_FILE_IS_DAMAGED`), and an unexpected failure shows the handler's unexpected-import sentence. Compact/Repair shows an exception's own text only for `DatabaseMaintenanceError` (`application/interfaces/i_database_maintenance.py`, raised only with `shared/texts.py` constants by the MDB and SQL maintenance backends, the MDB maintenance lease and the maintenance service and handler); `maintenance_failure_message` shows a known file cause or the unexpected-maintenance sentence for anything else, and the caller logs the error with its traceback. An AI changeset apply that raises shows only a shared sentence (`shared_user_text`), else the applier's "The change was not saved.", and logs the error.

Access engine client tasks: DAO must never open an Access file while an ODBC connection to the same file is open in the same process. Each such overlap strands one engine client task until the process ends, and after about 16 the process can no longer create or open databases ("Too many client tasks", -1036). `DatabaseCreator._create_schema` commits and closes its schema connection, then runs the DAO metadata step (`_apply_reference_schema_metadata`), then writes the seed rows through a new connection (`_insert_seed_data`); `DatabaseCreatorNoDaoOdbcOverlapTests` pins the order and `DatabaseCreatorRealAccessClientTaskTests` creates 24 databases in one process. Compact/Repair closes the pooled connections of the file before its DAO work (`MdbConnectionManager.maintenance`). Separately, ACE keeps process-level resources for every distinct Access file a process has opened, even after the connection closes; after a few dozen files (the full suite opens hundreds) a second concurrent connection to one file is refused with the same error, while new single connections still work. A test that needs concurrent connections to a generated Access database (a real window, or a reader and a writer on the same file such as `test_routed_writer_duplicates_app_created_access_bid`) therefore runs in its own process: decorate it with `in_access_child` from `tests/integration/ai_takeoff/access_app_support.py` (also exported by `tests/integration/selection/real_window_support.py`) or start it with `if run_in_access_child(self): return` (as `test_native_access_global_template_and_owned_layer_creation` in `tests/integration/annotations/test_layer_ownership.py` does, which leaked connections failed when it ran after other Access tests in one process), and `RealWindow` refuses to start outside such a child. The child is marked with `OSTV_AI_TAKEOFF_ACCESS_CHILD` set to the test's own id (`in_access_child_process`); never set that variable in a test run's environment. A leaked marker made every Access child test run in the parent process, which ran out of client tasks (10 failures in one combined run); `run_in_access_child` now fails at once, naming the variable, when it is set to anything but the running test's id.

Real-window teardown and leak guards: `RealWindow` closes its window the way a person does (`MainWindow.close()`, then it waits for `_application_shutdown_finalized`), so every closeEvent cleanup step runs: plan view render workers stop, coordinators and the lifecycle participants shut down, and the shared connection pool closes. After teardown `RealWindow._assert_nothing_left_behind` fails the test when the shared pool still holds a connection, an `.ldb`/`.laccdb` lock file remains, a `PDFRenderWorker` thread is still alive or a new top-level widget survives. `tests/integration/selection/test_real_window_resources.py` proves the app closes its connections and lock file on unload and on window close. `tests/helpers/qt_leaks.py` holds the shared widget rule: `guard_top_level_widgets(self)` (call it at the start of a test or in `setUp`) fails a test that leaves an ownerless top-level widget alive after deferred deletes are flushed (it marks the existing widgets with a property, because `id()` and memory addresses are reused); popups owned by a live parent and Qt's tooltip label are not leaks. Delete every parentless widget a test creates (`shiboken6.delete` or `deleteLater`); `close()` alone keeps it alive, and a closed widget destroyed later by garbage collection or during another test's application palette change corrupted the heap (`test_plan_sidebar` left a `ConditionsSidebar` that made the cover sheet theme test crash).

On-Screen Takeoff in tests: the app turns editing off while On-Screen Takeoff is running, so a test that edits through the whole app must not see the real program. `on_screen_takeoff_closed()` from `tests/helpers/on_screen_takeoff.py` hides its events and its process from the monitor; `RealWindow` enters it for every test, and a module that builds the window another way enters it in `setUp` (`self.enterContext(on_screen_takeoff_closed())`, as `test_bid_switch_last_page` does) before the app starts.

Settings defaults: `SettingsReaderMixin.get_settings_defaults` and `_parse_settings_defaults` fall back per field. A stored value that cannot be converted keeps its own built-in default and logs `Ignoring malformed Settings.<Column> value ...`; the other fields keep their stored values. This holds for the Access reader and the SQL readers alike (a malformed value is data, not a read error); connection and query errors still follow each reader's `_record_caught_read_error` policy.

Update dialog release notes: the release notes come only from the `/version` field `release_notes_markdown`. `UpdateCheckService` keeps it with outer whitespace stripped in `VersionInfo.release_notes_markdown`; a missing or non-string value breaks the server contract, so it logs one warning that names only the response keys and stores an empty text, and the rest of the update check goes on. `UpdateDialog` renders the text in a read-only `QTextBrowser` (`changelogBrowser`) with `QTextDocument.setMarkdown` and `MarkdownDialectGitHub | MarkdownNoHTML`, so remote text is never rendered as HTML; an empty text shows "No release notes are available for this version." External links open through `setOpenExternalLinks`. The server's `changelog`, `current_version` and `timestamp` fields are not read. Do not build release-note HTML by hand.

Theme: `presentation/utils/theme.py` is the single source of the color theme. `apply_theme_choice` maps `Config.theme` (`system`, `dark`, `light`; `ConfigAggregate.VALID_THEMES`, anything else falls back to `system` with one warning) to `QStyleHints.setColorScheme` (Qt 6.8+) or `unsetColorScheme` for System, and `current_theme_choice` reports it; Qt then re-palettes every window and follows the OS only while System is chosen. `main` applies `read_startup_theme_choice()` before the splash screen (quiet fallback, the aggregate logs the warning), `AppConfigPresentationManager.apply` applies the saved choice after every options change, and View > Theme writes it through `update_app_options`. Widgets never detect the theme themselves: they read the application palette (the `get_app_*_color` helpers) and re-read it on `PaletteChange`; themed icons rebuild from `MainWindow.changeEvent`. A widget with a style sheet gets a palette of its own from Qt when the sheet polishes it and then stops following the application palette, so `apply_theme_choice` ends by applying every widget's own style sheet again (`_refresh_style_sheet_palettes`; this kept the annotation style dropdown arrows black in dark themes). A widget never copies the application palette with `setPalette`: that pinned the Area, Page and Scale popups to the theme they opened in, so `PopupFrame` only inherits (`tests/presentation/components/test_popup_frame.py`). The page combos draw the no-takeoff page indicator in the text color and rebuild it on `PaletteChange` (`_TakeoffIndicatorMixin`) behind the combo's `_block_signals`, and skip a combo released by `cleanup()` (its `_page_items` is None: an exception raised in `changeEvent` there crashed the process on a later theme switch, `test_a_released_combo_ignores_a_theme_switch`); the takeoff color (`#00BCD4`) stays. Drawing content (paper, takeoff and marker colors) keeps fixed colors in every theme. The HTML 3D export starts in the forced theme (`{{APP_THEME}}`), a theme stored in the viewer wins, and System leaves it to the browser. Never fake the OS theme through the registry or the environment. A theme change must not change model data that has handlers: page-combo folder items (`_FolderItem` in `presentation/components/page_combo.py`) return the palette's window text color from `data(ForegroundRole)` when asked (bold marks them, not gray), because a `setForeground` on a re-palette emitted `itemChanged`, which the combo took as a folder check and cleared the selected pages; any other recolor on `PaletteChange` runs behind the widget's own item-change guard (the conditions sidebar's `_block_item_changed`), so selections, current text, open folders and the loaded page stay as they were (`tests/integration/theme/test_theme_switch_keeps_selection.py`). `_refresh_style_sheet_palettes` hands every style-sheeted widget its new palette and gets the widgets from `_live_widgets`, which pauses the garbage collector while PySide converts Qt's list: a collection in the middle of `QApplication.allWidgets()` destroyed discarded widgets still waiting in that list, and the switch crashed (`DiscardedWidgetTests`). Never call `allWidgets()` or `topLevelWidgets()` in production code without that pause.

Showing the 3D view: `OpenGLViewer` is suspended (background only) while it is hidden or waits for a scene (`_scene_refresh_pending`), and no frame is drawn while hidden. Every way back to it, the 3D view of the view stack and the Takeoff tab, goes through `UIEventCoordinator._show_current_mesh_scene`: it refreshes a dirty scene once, otherwise it presents the last published scene. `present_displayed_scene` resumes a scene the viewer still holds; it must run before `prepare_scene_refresh`, because the viewer rejects a scene of the same generation and would wait forever. Whoever drops or outdates a running refresh (an edit while the view is hidden, a result during a database refresh) clears `_pending_dirty_mesh_refresh` and marks the scene dirty, otherwise the next flush is skipped. `SCENE_FRAME_CHECK_MS` after each show the viewer checks its state once; a suspended frame, a zero viewport or a camera that is not finite while the scene has content logs one WARNING (`UI_EVENT_COORDINATOR_LOG_THE_3D_VIEW_CAME_OUT`) and requests one refresh. Tests: `tests/integration/rendering/test_scene_show.py` (hunt, any platform) and `test_scene_show_native.py` (pixels; needs `QT_QPA_PLATFORM=windows`).

Timed waits in Qt tests: `QTest.qWait(ms)` can return without running a short timer, because its first pass may spend the whole time destroying widgets that earlier tests discarded. Wait for the expected state with a deadline instead (`StatusPanelLockRefusalNoticeTests._wait_for_shown`).

Palette themes: View > Theme lists System, Dark and Light, a separator, then the Dark Themes and Light Themes submenus with the 14 themes of qt-themes 0.4.1 (MIT, Beat Reichenbach), sorted by name; every entry is a radio action of the one exclusive `theme` group, so the menu builder and `MenuController._sync_variable_actions` need nothing theme-specific. The ids are the upstream file names (`atom_one`, `nord`, `github_light`, ...) and are persisted contracts: `Config.THEME_*` and `Config.PALETTE_THEMES` own them and `ConfigAggregate.VALID_THEMES` accepts them; the names are `MENU_BUILDER_ACTION_THEME_*` texts; `presentation/utils/palette_themes.py` lists each theme once in `DARK_PALETTE_THEMES` or `LIGHT_PALETTE_THEMES` as id, name and dark flag. The dark flag is measured, not taken from the name: dark means the Window and Base colors are both below relative luminance 0.18, light means both above (`tests/presentation/utils/test_palette_themes.py`). `apply_theme_choice` with a palette theme sets the color scheme of its side (`Qt.ColorScheme.Dark` or `Light`, so the title bar, scroll bars, message boxes and icon recoloring follow) and then `QApplication.setPalette(build_palette(id))`, skipped when that palette is already applied; System, Dark and Light make the same color-scheme calls as before and call `setPalette(QPalette())` only to drop a palette a theme had set, which gives back exactly Qt's palette (the System, Dark and Light screenshots of every main dialog are pixel-identical to before). `current_theme_scheme()` names the side (`system`, `dark`, `light`) for readers that need only that, such as the HTML 3D export's `{{APP_THEME}}`; never pass a palette theme id where `dark` or `light` is expected. Themes are palettes, never stylesheets: widgets keep reading the application palette and re-read it on `PaletteChange`, and a new `setStyleSheet` may only use `palette(...)` references or layout properties. The current Qt style stays (Windows 11 style on Windows 11, Fusion on Windows 10); both draw Window, Base, text, Highlight and Accent from the palette, Windows 11 drawing buttons, edits and selection as its own tinted overlays of them. The theme files are vendored verbatim as JSON text in `presentation/utils/vendor/qt_themes/theme_colors.py` (`THEME_FILES`) with the upstream `LICENSE` beside them, pinned by a digest in `tests/presentation/utils/vendor/qt_themes/test_theme_colors.py`; `build_palette` parses only the theme it builds. The About dialog lists qt-themes under Third-Party Libraries. `build_palette` is the qt-themes 0.4.1 `update_palette` role mapping plus `palette_overrides`, which moves a role to another color of the same theme, to a theme color with only its HSL lightness replaced (`PaletteOverride.lightness`, so hue and saturation stay the theme's), or to `FOREGROUND` (pure white `#ffffff` in a dark theme, pure black `#000000` in a light one). Window, view, button and tooltip text of active and inactive windows use `FOREGROUND` in every theme, so text, the icons tinted from it (`themed_icon.current_text_hex`) and the arrows Qt draws are white or black, never the theme's tinted text; disabled and placeholder text stay dimmed, and the active selected text keeps the color chosen for the theme's accent (`mantle` on the light accents). Where the upstream mapping left text below its threshold: the inactive selected text uses `FOREGROUND` in every theme (upstream kept the active selected text on `surface1`, 1.3:1 to 1.9:1), Atom One's disabled tooltip text uses `text` (2.32:1), and GitHub Light and Modern Light use `FOREGROUND` for active selected text and links (1.89:1 and 2.49:1 selection, 1.93:1 and 1.77:1 links; their accents are pastels); the Atom One and Catppuccin Latte placeholders (active and inactive; disabled stays upstream's) use `overlay1` at lightness 0.52 (`#798191`, 2.32:1 to 3.57:1) and 0.53 (`#7b7f93`, 2.83:1 to 3.52:1), still lighter than text; and Blender's active selected text uses `FOREGROUND` (`#ffffff`, its `text` too, 3.04:1 to 4.85:1 on the unchanged highlight; upstream's `mantle` is dark text on a light-valued highlight, where even black reaches only 4.33:1). The test compares every role of every group with a line-by-line port of upstream and allows only the cells written out in the test (`OVERRIDE_CELLS`, exact colors for lightness overrides; an override that names the color upstream already gives, the pure text of Blender and Modern Light, is not a difference); each lifted pair is pinned to its threshold and to the hue and saturation of the color it came from. Contrast thresholds: 4.5:1 for text on base, window, button, selection, tooltip and links, 3:1 for disabled, placeholder and inactive-link text; the pairs still below their threshold are listed in `REPORTED_BELOW_THRESHOLD` and wait for a decision (every theme: disabled selected text and the dimmed inactive link, muted on purpose; Atom One, Catppuccin Latte and Modern Dark disabled text; Catppuccin Latte selected text and links, 4.34:1 to 4.45:1; the pure text lifted the Atom One and Catppuccin Latte inactive selected text and the Catppuccin Latte and Modern Dark tooltips above theirs). To add a theme: vendor its upstream file into `THEME_FILES` (and update the digest), add the `Config.THEME_*` id to `PALETTE_THEMES`, a `MENU_BUILDER_ACTION_THEME_*` text, and one `PaletteTheme` in the dark or light tuple in name order; the data, contrast and menu tests then name anything missing.

Pages combo tree: `PageComboBox` and the detached `SinglePageComboBox` open their popup with `PageTreeExpansionMixin` (`presentation/components/page_tree_expansion.py`) instead of the base `expandAll`. Only the folders on the path to the selected page are expanded the first time; after that the in-memory `PageTreeExpansionMemory` (keyed by folder uid, never saved) restores what the user expanded or collapsed, and the path to the selected page is expanded on every open unless the user collapsed it since that page was selected. Programmatic expansion is never recorded, and when the selected page sits in a collapsed folder the popup highlights the outermost collapsed folder instead of calling `scrollTo` on the page (which would expand it). `load_bid` of the same bid (SQL page-list refresh) keeps the memory and prunes deleted folders; another bid, `clear()` and Takeoff workspace hydration (bid open, Reload) reset it through `reset_expansion_memory`. Other tree popups keep `expandAll` (`tests/presentation/components/test_page_tree_expansion.py`).

Qt event handlers on existing widgets: never assign one (`widget.mousePressEvent = handler`, also on a child such as `combo.lineEdit()`); PySide dispatches events to the C++ virtual and never calls the instance attribute. Subclass, or install an event filter. `tests/architecture/test_qt_event_handler_assignment.py` fails on any such assignment in production code. Tree popup combos that open their list when the read-only text is clicked call `TreePopupComboBoxBase._open_popup_on_line_edit_press()` (a left press on the line edit opens the popup; the arrow, F4 and Alt+Down keep the QComboBox behavior; `cleanup_popup` removes the filter): the Area combo and the detached `SinglePageComboBox`. The main `PageComboBox` does not open from its text.

Imported page names: Options > Preferences > Name imported PDF pages (`Config.pdf_page_naming`, `extracted` by default or `file_name`, validated by `ConfigAggregate.VALID_PDF_PAGE_NAMINGS`) chooses how the Cover Sheet names pages it adds from files, on both paths (Import, `_populate_imported_pages`, and the extra pages added when a page's image becomes a multi-page PDF, `_add_missing_multipage_rows`). `domain/services/imported_page_names.imported_page_name` is the one rule: extracted uses the PDF page label (`PDFRenderer.page_label`) and, for a page without one, the file name with its extension; file name uses the name without its extension; a file with more than one page numbers file-name pages ` (N)` from 1. Names are trimmed, a blank one falls back to the file name, and none exceeds `PAGE_NAME_MAX_LENGTH` (the ` (N)` suffix is kept); duplicates stay allowed, as in Rename Page. The dialog reads the option on every import (`pdf_page_naming_fn`, from `CoverSheetHandler` and the new-bid flow in `MenuController`), so a change applies to the next import and never renames existing pages. The names are saved with the Cover Sheet, so MDB, SQL Server and the other SQL client see the same names. A PDF that cannot be read imports as one 42 x 30 page named after its file in both modes.

Projects filter bar: `ProjectView` (`presentation/components/project_tree_view.py`, the main window's Projects list) shows `ProjectFilterBar` (`project_filter_bar.py`) above the tree: Project Name and Job No. text boxes, each with an X button, and Estimator and Job Status combos ("(All Estimators)", "(All Job Statuses)" first). `ProjectFilter` (`project_filter.py`, Qt-free) is the rule: the boxes match a case-insensitive part of the trimmed text (plain text, never a pattern; Project Name also matches the project folder name), a combo matches the exact value, and all filters combine with AND. The rows it judges are the bid rows (`Bid.name`, `Bid.job_id`, `Bid.estimator`, and `Bid.status` shown as in the Status column, so a bid without a status is `(unassigned)`); each bid row stores its `BidFilterFields` in `_BID_FILTER_ROLE`. The combos list the values present in the loaded bids (`distinct_choices`: trimmed, distinct, sorted); a bid without an estimator matches only "(All Estimators)", and a chosen value that disappears after a refresh falls back to "(All ...)". `apply_filter` only hides rows in memory, never queries a database: a folder, project or job-status group shows when a row inside it shows, the folders of shown rows expand with the tree's signals blocked (the remembered expansion in `expanded_nodes` stays; clearing the filters restores it), the sort column and order stay, and a selection that becomes hidden is dropped and reported through `_on_top_selection_change`, so Open, Delete and the toolbar follow. Every `build_complete_structure` (bid open, Reload, SQL collaboration refresh, Group by job status) refreshes the combos and reapplies the filters, keeping them and a still-visible selection. While a filter is active `filter_status_label` shows "{shown} of {total} projects" or "No projects match the filters.". The boxes report after `ProjectFilterBar.DEBOUNCE_MS`; combos and the X buttons (which return focus to their box) at once. Escape clears a filled box (`KEY_CLEAR_FILTER_BOX`), Enter in a box opens nothing, Ctrl+F focuses Project Name (`KEY_FIND_PROJECT`, a window shortcut of the Projects list), and Tab runs through the bar left to right and then into the tree. The filters are not saved; they last until the app closes.

## Documentation Maintenance

Update docs in the same change when behavior changes:

- Update `AGENTS.md` for architecture, DI, MCP, threading, persistence, C++ extension, or cross-layer rule changes.
- Update `README.md` for user-visible setup, packaging, or feature changes.
- Update `CHANGELOG.md` for release-facing fixes, features, stability improvements, packaging changes, and user-visible behavior.

Keep `CHANGELOG.md` focused on the current unreleased section. Do not carry old released notes into a new unreleased section.

Changelog entries are release-facing. They should describe the meaningful user-facing or maintainer-facing difference between the last released version and the next released version, not every intermediate development step.

- Use `Added` for new user-visible features or capabilities.
- Use `Changed` for user-visible behavior changes to existing features.
- Use `Fixed` only for bugs or regressions that existed in a previous release or in a build users already received.
- Use `Removed` for user-visible features, options, or workflows that were removed.
- Use `Internal` or `Developer` only if the project already has that section and the change matters after release.

If a bug is introduced and fixed entirely inside the same `Unreleased` cycle, do not add a separate `Fixed` entry. Update the original `Added` or `Changed` entry so it describes the final behavior.

Example:

```text
Bad:
- Added: Text annotation toolbar.
- Fixed: Text annotation toolbar closed when changing font size.

Better:
- Added: Text annotation toolbar with persistent font, color, and alignment controls.
```

Do not add changelog entries for test cleanup, refactors, temporary debug logging, failed attempts, fixes to same-cycle unreleased bugs, architecture cleanup, dead-code removal, or formatting unless the result is directly user-facing or important for maintainers.

Before editing `CHANGELOG.md`, ask:

- Did this affect a released version or a build users already received?
- Is this user-visible or maintainer-facing after release?
- Is this only correcting a feature already listed under `Unreleased`?
- Should an existing `Unreleased` entry be rewritten instead of adding another entry?
- Would this entry still make sense after release?

## Static Analysis Notes

Run `vulture ost_visualizer` after significant implementation work, but do not delete findings blindly. Common false positives include:

- Qt virtual methods and slots invoked by the Qt runtime.
- String-based Qt meta-object invocations.
- TypedDict fields used through dictionary serialization.
- Dataclass DTO fields serialized with `dataclasses.asdict()`, especially MCP DTOs.
- Nanobind/C++ attributes written from Python and read by native code.
- MCP tool, resource, and prompt functions registered dynamically by `OstMcpServer`.

Document a recurring false positive only when it is still useful to future cleanup.

Lint and format: `ruff.toml` at the root is the only linter and formatter configuration (ruff, not Black; `required-version` pins the installed ruff, the formatter wraps at 88 while `E501` allows 120 in `[lint.pycodestyle]`, target Python 3.11, `line-ending = "auto"` so every file keeps its CRLF or LF endings). Install ruff outside the app virtual environment (`python -m pip install ruff` at the pinned version); it is never a runtime or build dependency. One rule set applies to every Python file: production code, tests, tools, the SQL admin scripts and the entry scripts. `ruff.toml` has no `per-file-ignores` and no per-file or per-folder exemption, and new code must pass `ruff check .` and `ruff format --check .` as it is. The selected families are a broad modern set (pycodestyle, Pyflakes, isort, pyupgrade, bugbear, simplify, comprehensions, pie, perflint, Ruff, Pylint, return, raise, type-checking imports, refurb, pygrep-hooks, implicit concatenation, print, bandit, tryceratops, builtins, eradicate, exception messages, static joins, import conventions, logging and slots); the global `ignore` list stays short, and each entry, like each family left out, carries its measured count, an example and what passing would break in a TOML comment. An entry stays only for a formatter conflict or with that evidence; today the list is `S603` alone (every subprocess call with a non-literal argument list, which the rule cannot tell from a safe one; see its comment). The size limits in `[lint.pylint]` are the p99 measured over the production functions that have at least one counted item (returns 8, branches 18, arguments 10, positional arguments 9, statements 61) and are enforced everywhere, tests included; a threshold changes only with a new measurement written next to it. A function over a limit is split into named helpers called in the original order, a value-to-result `if` chain becomes a dispatch table, and a long parameter list becomes a frozen dataclass parameter object or keyword-only parameters (`PLR0917` counts positional ones only); public constructors group injected collaborators in a frozen dataclass named after the class (`AppControllerServices`, `SqlCollaborationServices`, `EditConditionDialogDependencies`), and a public `**options: Unpack[SomeOptions]` tail calls `reject_unknown_options` from `presentation/utils/keyword_options.py` first, so a misspelled option still raises `TypeError`. Comments and docstrings follow `max-doc-length = 120` (`W505`). A one-word exception message is assigned to a local (`msg = "boom"`) before the raise (`EM101`); `datetime` is imported as `dt` (`ICN001`), and a patch of that module attribute names `dt`; a log call made in a helper outside the `except` block passes the exception itself as `exc_info=exc` (`LOG004`, `LOG014`); loggers come from `logging.getLogger` (`LOG001`); a `str` subclass declares `__slots__` (`SLOT000`); a fixed string is a literal or an f-string, not a join of literals (`FLY002`), except where distinct string objects are the point. Text files are opened with an explicit `encoding="utf-8"`; `PLW1514` would check it but is a preview rule, and lint preview also widens `S311` and `S314` to the helpers that contain them. Intentional patterns are written so the rules accept them, never suppressed: a deliberate lazy import (startup cost, a native or COM module, an import cycle, or per-stage memory measured by the corpus worker) is `importlib.import_module("package.module")` at the point of use, which `check_dependencies` still sees, and every other import sits at the top of the module (`PLC0415`); a number or string with meaning is a named module constant (`PLR2004`); a callback that only forwards is the callable itself and any other callback is a local `def` with the same parameters, not a lambda (`PLW0108`); module state lives in a small class or a `functools.cache` function, never behind `global` (`PLW0603`); command-line scripts write through `echo` in `tools/console.py` or `ostv_sql_admin/console.py`, never `print` (`T201`); and a long string is split by implicit concatenation on separate lines (`E501`, `ISC001`). Never silence a rule with a comment (`# noqa`, `# type:`, `# fmt:`, `# ruff: noqa`, `# isort:`): fix the code, or, when a rule is noise for the whole code base, propose a global `ignore` entry with its count and reason. Imports used only in annotations go under `if TYPE_CHECKING:` (`TC`); a name that other modules or tests import or patch from a module stays a runtime import. Re-exports are declared in `__all__`. Section headers in the texts modules read `# Area, module package.module` so `ERA001` does not take them for code. Never apply `--unsafe-fixes` in bulk: review each unsafe fix for changes to `isinstance`, short-circuiting, raised exceptions, closure binding and runtime imports. `tests/architecture/test_ruff_guard.py` runs both ruff commands (`skips.ruff_command()`: the `ruff` executable on PATH, else `sys.executable -m ruff`; skipped with `skips.RUFF` only when ruff is not installed at all), rejects suppression comments in every Python file, and fails if `ruff.toml` gains a `per-file-ignores` table.

Rule-driven helpers, one per concern. Exception messages with words (`TRY003`) are built by named factory functions that return the same built-in or existing exception type, so `str(exc)`, the logged text and the type stay as they were: one `errors.py` per layer (`domain`, `application`, `infrastructure`, `presentation`, `mcp_server`, `ostv_sql_admin`, `tools`), and a private module-level factory for custom exception classes, the stdlib-only takeoff DTO module and tests; each layer module has a pin test (`tests/<layer>/test_errors.py`) listing every factory with its exact message, and `check_ui_texts` also reads messages returned by factories. Type-check failures on decoded or external data keep raising the type callers already recover from (`TRY004`), through a factory. SQL text that interpolates identifiers is a module-level template constant used with `.format(...)`, each identifier passing through `bracketed()` in `infrastructure/database/sql_text.py` (which refuses empty, `]`-containing or non-printable names) and every value bound with `?` (`S608`). XML is parsed only through `infrastructure/mdb/xml_documents.py`, which refuses any DOCTYPE (`S314`); outbound HTTP goes through `infrastructure/external/https_transport.py`, which accepts only `https` URLs (`S310`); non-cryptographic randomness uses `NonCryptographicRandom` in `application/utils/non_cryptographic_random.py`, seeded where tests need a repeatable sequence (`S311`); tools resolve executables to absolute paths with `tools/executables.py` and pass an argument list without a shell (`S607`). Credentials in tests are generated or named constants such as `ADMIN_CREDENTIAL`, never a literal assigned to a `password` name (`S105`, `S106`).

## C++ Extension Destinations

| Module | Destination | Purpose |
| --- | --- | --- |
| `ost_geometry` | `presentation/visualization/core/` | Manifold boolean mesh ops |
| `ost_renderer` | `presentation/components/` | OpenGL 3D with OIT |
| `ost_pdf` | `presentation/visualization/pdf/` | PDFium rendering and path extraction |
| `ost_pdf_writer` | `presentation/visualization/exporters/` | QPDF annotation export |
| `ost_earcut` | `presentation/visualization/core/geometry/` | Polygon triangulation |
| `ost_dxf` | `presentation/visualization/exporters/` | DXF export |
| `ost_image` | `presentation/visualization/utils/` | Image color processing |
| `ost_cab` | `presentation/visualization/exporters/` | CAB compression |
| `ost_winevent` | `infrastructure/monitoring/` | Windows event monitoring |
| `ost_geom_utils` | `presentation/components/plan_view/components/` | Hit testing |
| `ost_snap` | `presentation/components/plan_view/components/` | Placement snap-to-line grid index |
| `ost_coord_transform` | `domain/services/` | Coordinate math |
| `ost_linear_geom` | `presentation/visualization/core/geometry/` | Linear geometry and curves |
| `ost_dock` | `presentation/components/` | Dockable toolbars and panels; compiled against the PySide6 Qt version, and its import fails on another one |

## Text Annotation Lifecycle

Text history retains database/Bid/Page/type-scoped lifetime targets. Accepted
restore mappings rebind retained targets; UID reuse never establishes continuity.
Successful annotation deletion invalidates matching peer-window history through
ANNOTATION_LIFETIMES_DELETED without refreshing graphics. The originating history
retains its own restore mapping. Late SQL deletion completion still notifies peers
when its local history generation has been invalidated. Detached forward completion
must check its original history token before recording history. Specs that bring a
deleted annotation back set `is_restored`: the writer then keeps links to takeoffs
that still exist in the bid and the stored `Origin` of a named view. Copies never set
it. Geometry replay
uses the shared Page-scale conversion on MDB and SQL, retaining rotation values.
BidTexts Position preserves float precision, and text decoding preserves significant
whitespace. Annotation text is stored as Windows-1252, as On-Screen Takeoff does;
encoding must fail rather than substitute characters.
`ANNOTATION_TEXT_ENCODING` lives in `domain/services/annotation_text_storage.py`;
the plan view handler and the detached window refuse text and callout text that it
cannot hold before an insert or text edit, on Access and SQL ("Annotation Text", a
sentence that names the character and its code point).
Raw OST export/import uses the same Windows-1252 Name mapping for BidTexts and
BidCallOuts on MDB and SQL. `WINDOWS_1252_BLOB_COLUMNS` in
`mdb/components/serialization.py` lists every table and column stored that way; the
notes (Bids, BidConditions and BidZones `Notes`, BidComments `Comment`) belong to it. Every other text blob keeps UTF-8 until On-Screen
Takeoff's bytes were measured. Stored notes are never guessed or converted.
`refuse_unstorable_notes` (Cover Sheet, new bid, Edit Condition) refuses a note with
a character Windows-1252 lacks before the save, and `OstImporter` refuses the whole
file before the writer is called; both name the character. Raw serialization
receives table/column identity and rejects unsupported binary text encoding
instead of dropping bytes; it must not guess an encoding from byte validity.
Tab and Shift+Tab leave every inline editor (`setTabChangesFocus` in
`_begin_inline_text_edit_for_item`). `focusNextPrevChild` of the plan view commits
a text edit before the focus moves, so Tab goes past the text toolbar, which closes
with the edit, and the result is that of a click elsewhere. Tab inside the toolbar
keeps the edit open. `PlanGraphicsScene` ignores a finished text that Qt remembers
as the last focused item, which would otherwise hold Tab on the plan.
ClippedTextGraphicsItem owns wrapping/clipping; do not destructively pre-elide its
stored text. Resize keeps the rotation of the box in both preview and commit.
