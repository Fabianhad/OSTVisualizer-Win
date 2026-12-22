# OST Visualizer

Open your [On-Screen Takeoff](https://www.oncenter.com/products/on-screen-takeoff/) projects and review them in Projects, Takeoff, and Summary views. Upgrade to visualize in 3D, edit conditions, and export to OST/OSP, HTML, PDF, CSV, DXF, OBJ, and FBX.

Built for estimators and construction teams who work with OST project files daily.

**[Download](https://fabianhad.com/ost3d/download)** | **[Commercial License](https://fabianhad.com/ost3d/download)** | **[Release Notes](https://fabianhad.com/ost3d/release-notes)**

[![Version](https://img.shields.io/badge/version-1.4-blue)](https://fabianhad.com/ost3d/download)
[![License: Elastic-2.0](https://img.shields.io/badge/license-Elastic--2.0-blue)](LICENSE)
![Platform: Windows](https://img.shields.io/badge/platform-Windows%2064--bit-lightgrey)
[![Build](https://github.com/Fabianhad/OSTVisualizer-Win/actions/workflows/architecture.yml/badge.svg)](https://github.com/Fabianhad/OSTVisualizer-Win/actions/workflows/architecture.yml)

## Features

- **2D Plan View** -- Interactive view with annotations overlaid on project pages, including dimension placement and detached Annotation/View windows
- **PDF Plan Sheets** -- View PDF drawings at any scale, with snapping to PDF line ends, midpoints, crossings and edges while placing takeoffs and annotations
- **Multi-database** -- Open and browse Microsoft Access and Microsoft SQL Server databases together
- **Projects, Takeoff, and Summary Tabs** -- Navigate databases and bids, inspect 2D takeoffs, and review grouped condition quantities
- **Summary Review** -- Group condition quantities by Area, Type, and Page, with unused conditions hidden from placed-takeoff summaries
- **3D Visualization** -- See takeoff geometry rendered in full 3D with transparent overlays *(Commercial)*
- **Import/Export** -- Import OST and OSP files and export to OST, OSP, HTML, PDF, CSV, DXF, OBJ, and FBX *(Commercial)*
- **PDF Annotation Captions** -- Choose which Bluebeam-compatible measurement captions appear on exported takeoff annotations from the Options dialog *(Commercial)*
- **HTML/PDF Elevation Callouts** -- Independently include visibility-aware four-row takeoff callouts with elevations and cubic-yard quantities in HTML and PDF exports from the Options dialog *(Commercial)*
- **Condition Names Without Elevations** -- Optionally drop the elevation suffix from condition names in OST/OSP and Summary CSV exports from the Options dialog *(Commercial)*
- **Font and Color Defaults** -- Set creation defaults for text, area labels, dimensions, style labels, highlights, and hot links from the Options dialog, and choose the live inactive-object color used across 2D, 3D, and exports
- **Pan Sidebar** -- Toggle a mini-map from **View > Pan Sidebar** to see the visible area of the current Page and drag or click it to pan Main's 2D Plan view
- **Dockable Toolbars** -- Drag a toolbar of the Takeoff tab by its dotted grip to the top, left, right or bottom of the tab, to another place in its row, or away from the edges to float it. Double-click the grip of a floating toolbar to put it back, and press Escape to cancel a drag. Show or hide each toolbar under **View > Toolbars** or by right-clicking a grip. Each tab remembers its own arrangement across restarts and screen changes, and **View > Reset Layout** restores the original one
- **Dockable Sidebars** -- Drag the Pan, Conditions or Layers sidebar by its title to the left, right, top or bottom of the Takeoff tab, onto the title of another sidebar to make tabs, to the end of another sidebar to stack them, or away from the edges to float it, on another monitor too. The title buttons hide it at the edge (click its name there to slide it out), detach it, or close it; the View menu and the View toolbar bring it back
- **Takeoff Toolbar Preferences** -- Use **Tools > Options > Takeoff Toolbar** to hide or show individual controls of the Navigation, Tools, Annotation, Zoom and Settings toolbars. Apply or OK saves your choices across restarts; Cancel discards unapplied edits. **Restore Default Toolbar** restores all controls after Apply/OK. Existing menu commands and shortcuts remain available, including Tools > Options when the strip is completely hidden. Other toolbars and detached windows keep their existing layout.
- **Condition Management** -- Create, edit, duplicate, and organize conditions across bids *(Commercial)*
- **Duplicate and Reassign Takeoff** -- Right-click a Condition in Main's 2D Plan and choose **Duplicate and Reassign Takeoff** below **Duplicate** to copy the Condition and move only its displayed-Page Takeoffs to the copy in one transaction *(Commercial)*
- **Select Condition Objects** -- In Main's 2D Plan view, right-click a Condition and choose **Select Objects** below **Rename** to replace the selection with that Condition's selectable Takeoffs on the displayed Page *(Commercial)*
- **Realtime Sync** -- Detects when On-Screen Takeoff is active and picks up changes automatically ([free companion tool](https://fabianhad.com/ost3d/download))

## Windows appearance

OST Visualizer follows the Windows application color scheme by default; choose
**View > Theme > Dark** or **Light** to keep one theme, or **System** to follow
Windows again. **View > Theme > Dark Themes** and **Light Themes** offer named
color themes (Nord, Dracula, Catppuccin, GitHub and more, from the MIT-licensed
[qt-themes](https://github.com/beatreichenbach/qt-themes) project); each one
also sets the dark or light Windows color scheme. Windows 10 uses
Qt's Fusion widget style so backgrounds, menus, and application dialogs can
follow dark and light mode; Windows 11 retains its default Qt Windows 11 style.
Existing Main and detached windows update when the theme changes.
Qt manages native title-bar appearance where the Windows build supports it.
Native Open/Save dialogs and unsupported native frame effects remain controlled
by Windows; a dark application palette cannot force those surfaces to be dark.

## Download

Download the latest installer from the [download page](https://fabianhad.com/ost3d/download):

- **`ost3dvisualizer-1.4-64.msi`** -- Windows 64-bit installer (Windows 10+); install it for everyone who uses the computer or only for you (see [Installer](#installer))

> A [commercial license](https://fabianhad.com/ost3d/download) is required for production use. See [Licensing](#licensing).

## Licensing

This software is source-available under the [Elastic License 2.0](LICENSE).

| | Free (Viewer) | Commercial License |
|---|---|---|
| Open and browse projects | Included | Included |
| 2D plan view (read-only) | Included | Included |
| Summary tab review | Included | Included |
| 3D visualization | -- | Included |
| Edit takeoffs, conditions, bids | -- | Included |
| Import (OST, OSP) and export (OST, OSP, HTML, PDF, CSV, DXF, OBJ, FBX) | -- | Included |
| Production use | -- | Included |
| Support | Community | Email ([fabian@fabianhad.com](mailto:fabian@fabianhad.com)) |
| Price | Free | [Get a license](https://fabianhad.com/ost3d/download) |

### What you can do

- **View source code** -- Read, study, and learn from the codebase
- **Contribute** -- Submit pull requests and improvements
- **Non-production use** -- Run the software for development, testing, and personal evaluation
- **Production use with a license** -- Use all features in commercial environments with a valid license key

### What you cannot do

- **Circumvent the license key** -- You may not disable, remove, or bypass license key functionality
- **Offer as a hosted service** -- You may not provide the software to third parties as a managed service
- **Remove notices** -- You may not alter or remove licensing or copyright notices

### Commercial license

A commercial license unlocks 3D visualization, editing, and import/export for production use. One license key per machine.

Machine licensing uses the canonical HWID v1 identity. OST Visualizer reads the
SMBIOS System UUID directly through the supported Windows firmware-table API and
pins that normalized UUID in `C:\ProgramData\OST Visualizer\hardware_identity_v1.json`.
Machines whose firmware has no usable System UUID receive one generated
installation UUID in the same machine-scoped file. The chosen source never
changes automatically, and a temporarily unavailable or changed pinned identity
causes an explicit license failure instead of generating a different HWID.
Per-user `~/.ost_visualizer/install_id.txt` files are unsupported and ignored.
License caches without the canonical `hwid_version` value `v1` are cleared and
require activation.

Each activation also sends a required, versioned audit identity containing the
current Windows `DOMAIN\User` account, NetBIOS computer name, and whether the
computer is domain-joined, workgroup-joined, or unjoined, including its join
name when applicable. This records who initiated activation and from which
computer context. It is not part of the HWID or license-signature payload and
does not affect the machine identity when a user, computer name, or domain
membership changes. The audit values are reported by the client and should not
be treated as independently authenticated Windows claims by the license server.

**[Get a commercial license](https://fabianhad.com/ost3d/download)**

For licensing questions, contact [fabian@fabianhad.com](mailto:fabian@fabianhad.com).

## Who is this for

- **Estimators** reviewing On-Screen Takeoff projects visually before bidding
- **Project managers** inspecting bid scope across multiple databases
- **Construction teams** working with takeoff data in 2D and 3D

## Tech stack

| Component | Technology |
|---|---|
| UI | PySide6 (Qt 6.10.2) |
| Language | Python 3.10+, C++17 |
| 3D Rendering | OpenGL via custom C++ renderer |
| Geometry | Manifold, Earcut |
| PDF | PDFium, QPDF |
| Database | Microsoft Access (.mdb) and Microsoft SQL Server via pyodbc |
| Build | Nuitka, CMake |
| C++ Bindings | nanobind v2.4.0 (13 extension modules) |
| Local AI Context | Model Context Protocol via stdlib stdio helper |

## Microsoft SQL Server

Choose **Find...** in Open Databases, select **Microsoft SQL Server**, and enter a
local server, named instance (`server\instance`), or host and port
(`host,port`). Windows authentication is the default. SQL Server authentication
is also supported; its password is stored in Windows Credential Manager and is
never written to `config.json` or `file_state.json`. After the server connection
is authenticated, **Database Properties (SQL Server)** lists the accessible
databases; the descriptor and credential are saved only after its final **OK**.

Microsoft ODBC Driver 18 for SQL Server is required. New connections use
encryption with **Trust server certificate** selected for compatibility. To
validate the certificate and hostname, leave **Encrypt connection** selected and
clear **Trust server certificate** in the connection or properties form. The
server certificate must then chain to a CA trusted by Windows and its DNS name
must match the SQL Server name entered in OST Visualizer.

**File > New > Database** first offers Microsoft Access and Microsoft SQL Server. The
Access option keeps the existing local database-name workflow. The SQL Server
option opens **Database Properties (SQL Server)** directly. Enter the server,
choose Windows or SQL authentication for normal access, and enter the new
database name. Finding an existing database keeps its separate Connect step.
On **OK**, creation requests a separate temporary account in **Connect to SQL
Server - Database Creator** to initialize the database. It then provisions and
verifies the originally selected Windows or SQL account for normal access before
saving the connection. The normal-access account needs an existing individual
server login without elevated privileges; the creator needs database-creation
permission. The creator remains the database owner, and its password is never
saved for normal access.
Creation and setup run in a progress worker; completion waits for healthy opening.
See the [SQL deployment guide](sql_server/README.md) for permissions and recovery
when setup or opening fails.
Removing a saved SQL entry removes only the local entry and its saved credential.
It never drops or deletes the SQL Server database. Unchecking an entry closes the
runtime connection while keeping it available for reconnect.

OST Visualizer uses one checksummed SQL schema, version 1. New databases are
created directly with the complete current table, index, Change Tracking, and
collaboration structure. The client ships no previous SQL schema definitions,
alternate checksum acceptance, upgrade route, or external-database adoption
path. A database that does not validate exactly as canonical v1 is rejected.
Schema initialization
requires additional database permissions; ordinary readers and editors do not
need server-administrator rights.

Canonical schema-v1 SQL databases use one desktop session per loaded database,
server-timestamped heartbeats and bid presence, expiring resource edit locks,
and optimistic row-version checks. Long-running editors and geometry gestures
acquire SQL leases asynchronously without waiting on the Qt thread. Interactive
plan, annotation, page-setting, condition, layer, hierarchy, area, cover-sheet,
and master-data writes run through one bounded FIFO worker per database and keep
the interface responsive while their affected resources are pending. One paste or
duplicate gesture commits its conditions, parent takeoffs, holes, annotations,
and reference mappings in one transaction. Writes record affected resources and
one queryable operation marker, including authoritative identity mappings, in
the same SQL transaction. SQL Server Change Tracking assigns
the marker's commit version, which is the only durable feed checkpoint; identity
values are used only to order rows within a committed transaction. Snapshot
isolation is mandatory. A poll reads its feed epoch, retention boundary, high-water
version, markers, and complete payloads in one snapshot transaction. Logical
transactions are never split, and the checkpoint advances only after successful
main-thread reconciliation. A background worker polls ordered deltas
and returns them through the Qt main thread so conditions, areas, takeoffs,
annotations, pages, layers, and the project tree can refresh without repeatedly
reloading the whole database. Remote changes preserve valid selection and the
same-bid 3D camera and do not enter the local undo history. Local draft metadata
prevents a failed or conflicting merge from advancing the draft's row-version
baseline. Conflicting resources become read-only until their authoritative SQL
state is deliberately reloaded.
If the session or feed becomes unhealthy, SQL editing is disabled while cached
data remains viewable. A connection loss during commit is recovered by querying
the operation marker; OST Visualizer never blindly repeats an uncertain write.
Database unload and application close deny new deferred state, abandon
noncritical page-view persistence, drain accepted critical writes and collaboration
workers outside the Qt thread, and invalidate stale callback generations. The
window closes only after required session and lock cleanup finishes; cleanup
failure remains visible instead of being reported as success.

Pending deletions remain visible but disabled until commit. Geometry preview is
local while its lease is held and produces one SQL write when the gesture ends.
Confirmed local commits use the same authoritative hydration and projection
machinery as remote commits, and undo history is registered or advanced only
after the local projection succeeds.
Each SQL session's current bid and page are presence only; navigating does not
write another user's shared selected-page state or enter mutation history.

Collaboration covers OST Visualizer clients writing through this schema. Schema
version 1 retains an explicit writer-mode gate: mixed-application editing remains
disabled unless an external-write adapter has been validated against the canonical
resource catalog. Direct writes by another application therefore still require a
controlled reload or reconnect. Microsoft Access continues to use its existing
single-client workflow and starts no SQL session or polling worker.

Release validation for multi-user SQL requires the explicitly enabled,
ownership-marked disposable suite and its two spawned independent client stacks.
The normal test suite never opts into destructive SQL work. Active force-unlock is
not supported, and mixed external-application writes remain disabled.

### Local SQL development environment

From an elevated PowerShell session, developers can provision the dedicated
local `OSTVDEV` SQL Server 2022 Developer instance and its persistent
`OSTV_CLIENT_TEST` client database:

```powershell
.\scripts\setup-sql-development.ps1
.\scripts\run-sql-integration.ps1 -ConfirmDestructive
```

The integration tests require both destructive opt-ins (`OSTV_SQL_INTEGRATION`
and `OSTV_SQL_DESTRUCTIVE_TESTS`, set by the launcher), an explicit local
server, the expected disposable-server marker, an `OSTV_IT_...` database name,
and the matching database ownership marker. A missing gate produces a precise
skip; it never falls back to another instance. The release gate is not considered
passed when these tests are skipped.

Setup installs or repairs SQL Server, SSMS, and ODBC Driver 18; configures the
default SQL Server TCP port `1433`, trusted TLS, and a firewall rule limited to
loopback and the development machine's own addresses; and creates separate
guarded integration-executor and least-privilege client accounts. Local clients
can connect using the value of `$env:COMPUTERNAME` without an instance suffix or
explicit port. The normal client user is a member of SQL Server's built-in
`db_datareader` and `db_datawriter` database roles, matching On-Screen Takeoff's
connection requirements. OST Visualizer grants schema inspection explicitly and
denies normal clients from mutating its schema and external-adapter ledgers.
The client password is stored in Windows Credential Manager and in the
ACL-restricted, ignored `.secrets\sql-development.json` file. Rerunning setup
reuses the owned instance, database, certificates, SQL objects, and credentials.
Rotate only the client credential explicitly:

```powershell
.\scripts\setup-sql-development.ps1 -RotateClientPassword
```

Whole-instance removal is intended only for a dedicated disposable development
machine or VM. It validates every ownership marker and refuses unrelated
resources before uninstalling only the `OSTVDEV` engine instance; shared SSMS,
ODBC, SQLWriter, and unrelated SQL resources remain installed:

```powershell
.\scripts\setup-sql-development.ps1 -RemoveOwnedEnvironment -ConfirmDestructive
```

## Local MCP server

OST Visualizer includes an optional read-only local MCP server for MCP-compatible
clients such as Claude Desktop, Cursor, and Codex. It runs as a separate stdio
process and exposes only checked `.mdb` databases from
`~/.ost_visualizer/file_state.json`. The desktop GUI does not start the stdio
server; it only provides a live-context bridge when the app is running.

The MCP server exposes project, bid, page, layer, area, named-view, hotlink,
condition, takeoff, quantity, and structured Summary context. Summary reads use
the same grouping concepts as the desktop Summary tab: Area, Type, and Page.
The `compare_bids_by_ref_no` tool directly compares an old/source bid with a
new/target bid by condition reference number and returns bounded aggregates by
condition type with `affected_pages`; per-condition detail is opt-in.
It also includes bounded PDF text/vector summaries, page-scoped PDF text search,
page markup summaries, overlay summaries, selected-page and selected-takeoff
summaries, and lightweight scope-gap review tools. Broad result sets use
explicit limits and include status/metadata such as returned count, total count,
truncation state, and `has_more`. Local database and page source paths are
redacted to safe IDs, basenames, and path status fields.

Read-only prompts guide common workflows such as bid scope review, page QA,
markup and hotlink review, overlay/PDF context review, and quantity variance
review using the existing bounded tools.

It does not support `--database`, `--app-data-dir`, arbitrary database path
overrides, generic database access, arbitrary SQL, arbitrary file reads, shell
execution, PDF rendering, OCR, arbitrary page text dumps, unbounded PDF
text/vector extraction, CSV/export workflows, or write/mutation operations.
When the desktop app is running, `get_current_context` also includes a live
read-only UI snapshot through a local app bridge, including active tab/view,
selected bid/page/conditions, and selected takeoff UIDs.

Developers can run the source checkout MCP helper directly:

```powershell
.\venv\Scripts\python.exe -m ost_visualizer.mcp_server.main
```

Claude Desktop / Cursor style configuration:

```json
{
  "mcpServers": {
    "ost-visualizer": {
      "command": "C:\\path\\to\\OSTVisualizerLicense\\venv\\Scripts\\python.exe",
      "args": ["-m", "ost_visualizer.mcp_server.main"],
      "env": {
        "PYTHONPATH": "C:\\path\\to\\OSTVisualizerLicense"
      }
    }
  }
}
```

The MCP server uses an internal stdlib stdio implementation. There is no
separate MCP dependency install or extra MCP setup step. Production builds
include a lightweight `ostv-mcp.exe` helper. Use `Tools > Options... > MCP Setup`
in the desktop app to copy client configuration for the packaged helper. The
setup tab only generates and copies text; it does not edit Claude Desktop,
Cursor, or Codex configuration files. After adding the configuration, restart or
reload your MCP client so it launches the helper:

```json
{
  "mcpServers": {
    "ost-visualizer": {
      "command": "C:\\Program Files\\OST Visualizer\\ostv-mcp.exe",
      "args": []
    }
  }
}
```

Codex production setup uses the helper directly. Add this TOML to
`~/.codex/config.toml` or to a trusted project `.codex/config.toml`:

```toml
[mcp_servers."ost-visualizer"]
command = "C:\\Program Files\\OST Visualizer\\ostv-mcp.exe"
args = []
```

You can also register the same stdio helper with the Codex CLI:

```powershell
codex mcp add ost-visualizer -- 'C:\Program Files\OST Visualizer\ostv-mcp.exe'
```

If a client reports that the server is unavailable, confirm that
`C:\Program Files\OST Visualizer\ostv-mcp.exe` exists and that at least one
database is checked in OST Visualizer. The checked database list is stored in
`~/.ost_visualizer/file_state.json`; unchecked or missing databases are not
visible to MCP clients.

### AI takeoff tools (preview)

A second, opt-in MCP helper, `ostv-takeoff-mcp.exe`, lets an AI client read the
bid that is open in the running desktop app so it can help with a concrete
takeoff from structural PDFs. It offers seven read tools:
`list_sheets`, `render_sheet` (a PNG crop, at most 200 DPI and 1600 px),
`list_text`, `list_segments`, `get_quantities`, `list_levels` and
`list_assumptions`. Coordinates come back in page points and OST inches, and
images include the pixel-to-page and page-to-OST transforms. Text from drawings
and names is marked `untrusted` and capped at 500 characters, so the client
treats it as data, never as instructions. Large results are saved under
`~/.ost_visualizer/mcp_takeoff_outputs/` and returned as a file reference.

If you register both MCP helpers, use them for different jobs. The
`ost-takeoff` helper works on the bid open in the running app, in page
points (y down from the top-left) and OST inches, with paging and proposals.
The `ost-visualizer` read helper reviews any checked database without the
app and reports PDF text and lines in raw PDF points (y up from the
lower-left). Results that carry coordinates say which space they use in a
`coordinate_space` field; on a rotated page the page points of `ost-takeoff`
follow the rotation while the raw PDF points do not. Both helpers mark
drawing text and names as `untrusted` (an object with a `value` field, not a
plain string), and both count hidden layers in quantities, with area holes
reported separately as `hole_count`. The read helper can lag a few seconds
behind a change the AI just applied; check the result with `get_quantities`
from the `ost-takeoff` helper. `compare_bids_by_ref_no` compares visible
quantities only.

If your client already lists this helper under the old key
`ost-visualizer-takeoff`, remove that entry when you add the new `ost-takeoff`
one; keeping both starts the same program twice and shows every tool twice.

Eight more tools let the AI propose changes, but nothing is written until you
accept it in OST Visualizer: `propose_scale` (a page scale from two points),
`find_regions` (closed areas from the drawing's lines, with any gaps it had to
close), `propose_element` (a slab from a region or polygon), `apply_changeset`,
`discard_changeset`, `undo_last_ai_changeset`, `render_3d` (a top view of the
bid) and `update_assumption` (the AI can add or revise an assumption, never
accept one or change the proposed scale).

`list_segments` also reports each line's width, dash pattern, color, whether
it is stroked or filled, whether it comes from a curve, and a guess of its kind
(wall, dashed, thin or symbol such as a section bubble or tag). Curves and lines
inside Form XObjects are included. `find_regions` uses this: dashed lines and
thin curves such as door swings are left out by default, small symbols are
never cut out as holes, and `min_width` or `colors` can keep only the walls.
Without a seed point, regions come back largest first with a total and a
cursor for the next page. With a seed point inside a room, door openings up to
`max_gap_in` are closed on the room side, and every closed opening is listed
with its end points and length and becomes an assumption you must accept when
it is over 12 in. A whole sheet with up to 20,000 lines (after filters) can be
searched in one call; for best results call it on a small box around the area.
Without `min_width`, `find_regions` keeps the page's heavier pens: every line
weight clearly heavier than the page's bulk of thin lines, so the suggested width
never removes a wall pen (the suggestion and its reason are in the result and in
`list_segments`; a page with a single line weight is not filtered). When the line
weights are ambiguous no filter is applied and the region carries a "no wall-width
filter" assumption. Pass `min_width` 0 to keep every line. A region search that
passes 20 s is skipped (`region_search` `skipped_time_budget`); retry on a smaller
box. A page left with more than 20,000 lines after the filters is refused, and
the message names the `min_width` that would pass (not with `boundary_kinds`).
A seeded search that already found its room still returns it; if the room
is too crowded to check for openings into other rooms, `leak_guard` says so
and the region carries a "leak check skipped" assumption to accept. Very busy sheets are read again inside the
box you give, and the result says when even the box had too many lines.

Dashed lines often mark mat, footing or below-grade edges that reach past the
walls. With `boundary_kinds` `["dashed"]`, a seed inside such an outline returns
the outline itself, rounded corners included: dashes drawn as separate pieces
are recognized even inside a hatch, and the gaps of the dash pattern are
bridged without being counted as closed openings. A gap longer than the
pattern's own gap is not bridged and is listed with its end points. A normal
seeded call that ignores a closed dashed outline around the seed says so
(`dashed_outline`), and a region that runs through an opening it did not close
(up to 72 in, for example a 39 in gap between two slab areas) lists it under
`open_gaps`. Either one becomes a high-impact assumption, so Accept stays off
until you confirm it. Pits inside a slab are best proposed as holes in the slab.

`list_sheets` with `text_hints` true also reports each sheet's number, every
scale label with the view it belongs to, and a plan scale only when the plan
views agree. Scanned pages and pages whose text is drawn as outlines say so
and suggest a title block crop for `render_sheet`. `propose_scale` checks the
scale against a dimension written near the two points. Traced slab outlines
are simplified before they are proposed when that keeps the area within 0.1% without lines touching, and a hole
that crosses the outline is left out and listed as an assumption.

When the AI asks to apply a changeset, a review window opens in the app. It
shows the outlines on the plan, the added area and volume, and every
assumption the AI made, such as a missing slab thickness or a gap it closed.
Accept stays off until you accept or override each high-impact assumption
(scale, thickness, top elevation, a closing segment over 12 in, an opening the
region runs through, or an ignored dashed outline). Accepting
writes the change as one step: new slab conditions go in a folder named
`AI <date> <time>` on the layer selected in Layers (or Default), with the top
elevation in the `@T` name suffix. **Edit > Undo** or the AI's
`undo_last_ai_changeset` removes it again; the folder stays if you added your
own conditions or folders to it. If **Edit > Undo** cannot undo an AI change
(you edited what it created, or AI takeoff is off), a message explains why and
offers **Discard Entry**, which removes that step from the undo history so your
earlier steps can be undone; the AI change itself stays in the bid. The AI's
undo names the change it undoes, so asking again after a slow answer never
undoes a second change. A changeset can hold at most
200 takeoffs and 25 new conditions, and at most five can wait per bid. Each
expires after 30 minutes, and it is refused if a page or condition it touches
has changed since the AI proposed it. If the AI changes an assumption while the
window is open, the window updates and asks you to check it again before
anything is accepted.

Assumptions you settle are kept with the bid on this computer under
`~/.ost_visualizer/ai_takeoff/bids/`; on SQL Server bids other users do not see
them. On SQL Server bids the AI can read and propose, but changes cannot be
applied yet. If the database moved, the app asks once before linking the saved
data to it, and does nothing if you switched bids before answering. Each tool
call and decision is logged to
`~/.ost_visualizer/ai_takeoff/audit/` without arguments, images, paths or the
session key.

To use it:

1. Open **Tools > Options > MCP Setup**, turn on **Allow AI takeoff tools while
   OST Visualizer is open**, and click OK. The option is off by default and needs
   a license and an open bid.
2. Click **Copy AI Takeoff JSON** on the same tab, paste it into your MCP client
   configuration and restart the client:

```json
{
  "mcpServers": {
    "ost-takeoff": {
      "command": "C:\\Program Files\\OST Visualizer\\ostv-takeoff-mcp.exe",
      "args": []
    }
  }
}
```

The helper talks only to the running app, through a local pipe that only your
Windows account can open and a session key the app rotates each time it starts.
You do not copy the key anywhere. If the app is closed or the option is off, the
tools report that OST Visualizer is not running with AI takeoff enabled, or that
the feature is turned off. If the app is busy with other AI requests, the tools
say so instead.

Developers can run the source checkout proxy directly:

```powershell
.\venv\Scripts\python.exe -m ost_visualizer.mcp_takeoff.main
```

## Repository layout

This repository is the desktop client checkout:

- Client root: repository root
- App package: `ost_visualizer`
- Entry point: `Visualizer.py`
- MCP entry point: `McpServer.py`
- AI takeoff MCP entry point: `McpTakeoffServer.py`
- Setup and build scripts: `scripts/`, `build-msi.ps1` and `installer/`
- Developer tools: `tools/`; tests: `tests/` (see [tests/README.md](tests/README.md))
- C++ extensions: `cpp_extensions/`
- SQL Server deployment tooling: `sql_server/` (see [sql_server/README.md](sql_server/README.md))
- License server implementation: outside this client checkout

Run client setup, development, architecture, and build commands from the repository root.

## Building from source

Requires Python 3.10+, Visual Studio 2022 or later (MSVC x64), CMake 3.20+, and the Qt 6.10.2 SDK for MSVC 2022 64-bit (default path `C:\Qt\6.10.2\msvc2022_64`, or set `QT6_DIR`). The SDK version must equal the PySide6 version in `requirements.txt`, because the docking module shares its Qt libraries; the build stops and says what to install when it is missing or different.

```powershell
.\scripts\setup.ps1          # Create venv, install Python dependencies
.\scripts\setup-cpp.ps1      # Download vendor libs, build C++ extensions
.\scripts\run.ps1             # Run the application
```

The Python setup retains the required PySide6 6.10.2 version while allowing the
other Python packages to resolve normally. Native setup downloads pinned,
SHA-256-verified PDFium and QPDF archives, stages extraction before installation,
and validates the exact installed version before reusing an existing directory.

For release builds:

```powershell
New-Item -ItemType Directory -Force .secrets
# Copy your license_public_key.pem into .secrets\license_public_key.pem first.
.\scripts\build.ps1           # Nuitka standalone builds -> dist_visualizer/, dist_mcp/ and dist_takeoff_mcp/
.\scripts\build-visualizer.ps1 # or: desktop app only -> dist_visualizer/
.\scripts\build-mcp.ps1        # or: MCP helper only -> dist_mcp/
.\scripts\build-takeoff-mcp.ps1 # or: AI takeoff MCP helper only -> dist_takeoff_mcp/
.\build-msi.ps1               # Package dist_visualizer (from build.ps1) into an MSI with WiX Toolset 6 (see Installer)
```

The combined build copies both MCP helpers into the desktop distribution for MSI
packaging. The component build scripts leave their outputs independent.

Each build writes Windows version information into its exe (right-click the exe >
Properties > Details). The product name and company come from
`installer\ostvisualizer.json` (`product_name`, `manufacturer`). The file and
product version come from `APPLICATION_VERSION` in
`ost_visualizer\application\dtos\application_info.py`, the same version the MSI
uses, padded to four numbers (1.4 becomes 1.4.0.0, 1.4.2 becomes 1.4.2.0). The
copyright reads `(C) <build year> <company> - Elastic License 2.0`. The
description is "OST Visualizer" for `Visualizer.exe`, "OST Visualizer MCP server"
for `ostv-mcp.exe` and "OST Visualizer AI takeoff MCP server" for
`ostv-takeoff-mcp.exe`. `scripts\nuitka-version-info.psm1` makes these options
with `tools\nuitka_version_info.py` before anything is compiled, and a version
that is not 2 to 4 numbers from 0 to 65535 (such as `1.4b1` or `1.4-rc1`) stops
the build with the reason instead of being shortened.

### Installer

`build-msi.ps1` runs `tools\build_msi.py`, which turns `installer\ostvisualizer.json`
and `installer\License.rtf` into a WiX source and builds
`ost3dvisualizer-<version>-64.msi`. It needs WiX Toolset 6 and its UI extension
(`dotnet tool install --global wix`, then
`wix extension add --global WixToolset.UI.wixext`).
`python tools\build_msi.py --staging dist_visualizer\Visualizer.dist --output-dir <folder> --source-only`
writes only the `.wxs` and `.wxl` files, for review.

Setup shows Welcome, License, Installation Scope, Destination Folder and Ready to
Install. Everything installs as one feature; there is no Custom Setup page. An
upgrade skips the scope and folder pages and keeps the scope and folder of the
installed version.

| | Anyone who uses this computer (all users) | Only for me (current user) |
|---|---|---|
| Default folder | `C:\Program Files\OST Visualizer` | `%LOCALAPPDATA%\Programs\OST Visualizer` |
| Start menu and desktop shortcuts | Start menu and desktop of every user | Your Start menu and desktop |
| File associations (`.ost`, `.osp`) | `HKLM\Software\Classes` | `HKCU\Software\Classes` |
| Install record (folder, for upgrades) | `HKLM\Software\OST Visualizer` | `HKCU\Software\OST Visualizer` |
| PATH entry | System PATH | Your user PATH |
| Entry in Settings > Apps | For every user | For your account only |
| Administrator approval (UAC) | Yes, when the installation starts | No |

Silent installs (all users is the default):

```powershell
msiexec /i ost3dvisualizer-1.4-64.msi /qn                                       # all users; run it elevated
msiexec /i ost3dvisualizer-1.4-64.msi /qn ALLUSERS=2 MSIINSTALLPERUSER=1         # only the current user; no elevation
msiexec /i ost3dvisualizer-1.4-64.msi /qn INSTALLDIR="D:\Apps\OST Visualizer\"   # either scope, another folder
msiexec /x ost3dvisualizer-1.4-64.msi /qn                                       # uninstall, from the account that installed a per-user copy
```

An all-users install and a per-user install never sit side by side: setup
refuses a new install in the other scope and says how to go on (install in the
existing scope, or uninstall the existing one in Settings > Apps first). Setup
sees only the current account's per-user install, so a per-user install made by
another account on the same computer is not detected. Version 1.4 and earlier
were always installed for all users and upgrade as such. In both scopes the app keeps
its settings in `%USERPROFILE%\.ost_visualizer` (and its machine identity in
`%ProgramData%\OST Visualizer`) and never writes to its install folder.
`wix msi validate` reports ICE57 for the two shortcut components (their key path
uses HKMU, which follows the scope; ICE57 cannot model a package that installs
either way) and ICE61 for `AllowSameVersionUpgrades`; both are expected.

For development or manual repair, per-user associations can be managed without
administrator rights:

```powershell
python tools\register_file_associations.py --exe .\venv\Scripts\python.exe --script .\Visualizer.py
python tools\register_file_associations.py --unregister
```

## Contributing

Contributions are welcome under the [Elastic License 2.0](LICENSE). By submitting a pull request, you agree that your contribution will be licensed under the same terms.

Architecture rules, conventions, and development setup are documented in [AGENTS.md](AGENTS.md). Read it before making changes. CI runs the architecture check when Python sources change. Validation commands, and when to run each test suite, are in [AGENTS.md](AGENTS.md#common-commands) and [tests/README.md](tests/README.md). Tests need the client virtual environment with PySide6 and the native extensions built.

## License

[Elastic License 2.0](LICENSE)
