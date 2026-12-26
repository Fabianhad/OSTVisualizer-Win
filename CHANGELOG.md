# Changelog

## 1.5.1 Unreleased

### Fixed

- **PDF files that Windows does not let the program open.** When access to a
  drawing's folder is denied, the MCP tools now answer for that page and say its
  PDF is unavailable. Before, one such page made the AI takeoff sheet list or the
  whole page request fail, and the error could show the full file path.
- **Backout of an area that someone else deletes.** On a shared database, the
  plan could stay in backout mode after another user deleted the area, if you
  were editing a text at that moment. The mode now ends with the area.
- **Your settings are kept.** One wrong value in the settings file no longer
  resets all settings, and a copy of a damaged file is kept. A settings file that
  another program holds when the app starts is no longer replaced by defaults.
- **Settings, list of files and window layout.** A file that is in use or damaged
  is never overwritten. Changes you make meanwhile stay for the session and are
  tried once more at closing, and you are told when they may be lost. Files on a
  drive that is away stay in the list.
- **Shared databases: no lost or overwritten changes.** Quick changes to the same
  item are all saved. Changes that wait for a lost connection survive a restart,
  are sent in order and never go over a newer change of another user. If another
  program holds the file with these changes when the app starts, the app says so
  and loads them with your next change. The app no longer hangs when you edit
  while the connection is down.
- **Waiting changes on shared databases.** Deleting a page while the connection is
  interrupted never removes a takeoff that another user added meanwhile, and an
  edit made just as another user's change arrives or the connection returns never
  replaces that change. A change you cancelled stays cancelled after a restart, a
  damaged file of waiting changes does not keep a database from opening, and the
  message after a restart says when your own newer change was the reason.
- **Deleting after a lost connection.** Deleting a takeoff is refused if another
  user changed a dimension, line, arrow or other annotation linked to it in the
  meantime. Deleting a page is refused only if another user added something to the
  bid in the meantime. A cancelled change also stays away after a restart when
  another program was using the file of waiting changes.
- **Closing with waiting changes.** The question follows the connection state and
  names only what still waits. When the waiting changes could not be saved in time,
  the app stays open and says so; Close Anyway then closes it at once.
- **Page scale changed at the same time.** Items that are moved, placed or pasted
  while a page scale change is being saved are stored where they were drawn.
- On Access, items placed or moved right after a page scale change are saved at
  the right place.
- A page scale refused in a detached plan window because the bid was locked is now
  explained there.
- **Refused changes and Undo.** When a change cannot be saved, the item goes back
  to its stored value, and Undo no longer brings back a value that was never
  saved.
- **Undo, delete and paste.** Refused changes also go back correctly after a
  reload, for a note color changed from two places, and when an item was deleted
  and brought back. Undo of a delete brings back the last saved label font. A
  refused change, delete, Undo or Redo on an Access database shows a short
  message, and a detached window shows the messages of its own Undo and Redo.
  Pasting to or from a page without a usable scale keeps the size of the items.
- Deleting a restored takeoff again and undoing it keeps its quantity, count,
  number and flip settings.
- A refused Undo or Redo shows one short message and no dialog.
- **Access databases use current data.** A save now sees what other programs
  stored a moment ago. Set Scale no longer converts with an old scale, and new
  bids and conditions no longer repeat a number.
- **Items in use cannot be deleted.** This now also holds when someone starts to
  use the item just before the delete, and for employees with a role in a bid. The
  message says what uses the item.
- **Cover Sheet.** It saves only the fields you changed, stays open with
  everything you typed when a save fails or its edit lock is lost, and says when
  the bid is locked. A page folder needs a name.
- **Cover Sheet lists.** Opening the Page Size, Scale or Show list and leaving it
  without a choice changes nothing, and a chosen page size keeps a portrait page
  portrait.
- **Set Scale and Adjust Images.** On Access databases, OK in Set Scale saves and
  closes with one click. Both windows stay locked while On-Screen Takeoff is
  running, also when a save ends meanwhile.
- **Employees.** Changes made in the employee window are saved when you click OK
  in the list. A deleted employee no longer returns when another user changes the
  list, a refused delete shows the current values, and Select and Change use the
  highlighted employee.
- **Bid Areas.** Moving an area into a new area without a name asks for the name
  first, so the moved area is kept. The order of the areas is kept, and the window
  stays locked while On-Screen Takeoff is running, also when a save ends
  meanwhile.
- **Named views.** The view you choose is linked, also when two have the same
  name.
- **Errors that were silent.** Failed changes to bids, projects, job statuses, pay
  classes, condition types, employees and bid areas now show a message.
- **Lists that cannot be read.** Areas, Employees, Job Statuses and Payroll
  Classes do not open when their list cannot be read, and say so. If the view
  cannot be refreshed after a project import, the message says that the import was
  saved.
- **Windows and panels that cannot be read.** On Access, Condition Types, New
  Condition, Edit Condition, New Project, Default Layers, Layers and the Cover
  Sheet do not open when the lists or settings they need cannot be read, and one
  message says what is missing. Add Page also stops when the pages cannot be read.
  When the layers or condition folders of a bid cannot be read, one message says
  so when the bid opens, and the panel is blocked until they can be read. Closing
  and opening the panel, or changing the bid, tries again.
- **Turned and mirrored pages.** Notes, view names and dimension labels are
  readable and in the right place, on the plan and in the PDF. Dragging the rotate
  handle and Rotate Takeoff Left and Right follow the screen.
- The saved view of turned and mirrored pages now uses the same position
  convention as On-Screen Takeoff.
- **Windows while On-Screen Takeoff runs.** List windows such as Payroll Classes and
  Job Statuses stay locked while On-Screen Takeoff runs, also when a save ends in
  that time.
- **Grayscale.** White and gray condition colors keep their exact color.
- **Flip, rectangles and slopes.** Flip Horizontal and Flip Vertical follow the
  screen on turned pages, rectangles are drawn without crossing lines, and the
  slope handle follows the mouse on every page.
- **Resizing turned shapes.** Turned notes, ovals, rectangles and highlights keep
  their rotation, and the opposite corner stays in place.
- **Dragging and backouts.** Escape cancels a move or resize that is still being
  dragged. Backouts can reach every edge of their area, and a cancelled drag
  leaves no corner behind.
- **Drawing outlines and backouts.** Backouts may touch each other but not
  overlap. Clicking the first point always closes an outline; a side drawn
  straight back and a corner exactly on an earlier side are refused. A backout
  dragged back to its start creates nothing, and a misplaced attachment does not
  block other backouts. Areas on hidden layers receive no attachments or pasted
  backouts.
- **Dragging.** Labels, attachments and backouts move together with their area,
  and dragging an edge rounds only the edge you move. Cancelling a backout move or
  resize brings back the grid and pattern. Placing or moving a backout is faster
  in areas with many backouts.
- **PDF export.** Accents and the euro sign are written correctly, highlights are
  drawn under the takeoffs, and marks with invalid values are left out with a
  warning instead of damaging the file.
- **PDF import, export and overlays.** An import keeps the readable pages with
  their own numbers and names the missing ones; imported page names lose control
  characters and trailing blanks. The export draws turned rectangles turned, uses
  a page scale of 0 like the plan, and warns once per page about characters drawn
  as "?". A page that shows only a PDF overlay and has no valid scale does not
  draw the overlay.
- DXF and FBX files now state their real unit (inches). No manual rescaling is
  needed after importing.
- **DXF export.** The file is written under the chosen name and folder also with
  accents or other scripts, and an export that cannot be written completely shows
  an error.
- **Cutting slabs.** A negative area is cut correctly from slabs whose holes lie
  in line or touch, and from slabs whose outline repeats a point, in the 3D view
  and in the OBJ, DXF and FBX files.
- Cutting a slab no longer produces a damaged shape in the 3D view and the OBJ,
  DXF and FBX files.
- A PDF, DXF, FBX, OBJ or HTML export that fails keeps the old file and leaves no
  unfinished file behind. For OBJ, the material file is kept as well.
- **OST and OSP export.** You are told how many items were left out and why, and
  characters the file cannot store are removed so it can be opened again.
- **File names of exports.** Every export proposes a cleaned file name. A bid
  without a name proposes "Bid", and names that Windows reserves (CON, NUL, COM1)
  get an underscore. An export that finished is reported as successful also after
  Esc.
- A page without a name is called "Page" in the proposed file name, and a bid name
  that starts with a dot no longer gets the file extension twice.
- **Summary CSV.** The app asks before it replaces an existing file, keeps the old
  file when the export fails, and says when the file may be open in another
  program. Areas follow the order of the Summary, conditions of a damaged folder
  tree are included, accents show correctly in Excel, and text that starts with
  `=`, `+`, `-` or `@` is not read as a formula, also after blanks.
- Every grouping by page in the Summary CSV lists the pages in the order of the
  Summary.
- **AI takeoff.** Unusual or unclear drawing scales are asked for instead of
  guessed, outlines that touch themselves are refused, and pages that do not exist
  are reported.
- **AI takeoff scales and outlines.** Stairs do not replace the room outline,
  touching columns are left out as separate holes, and overlapping holes are
  refused. The AI asks for a scale that is not on the list or is unclear, such as
  .6" or 1.1/2" = 1'-0". It reads 1-1/2" with every kind of dash.
- **License.** A clear refusal by the license server ends the offline grace
  period, also after a restart, until the server confirms the license again.
  Deactivating a license whose file cannot be removed from the computer says so.
  A read-only license file does not bring the offline period back after a refusal,
  and the typed key stays in the field after a failed activation.
- **File associations.** Removing the .ost and .osp associations leaves the
  entries of other programs alone.
- **SQL Server tools.** A failed setup does not remove a database or login that
  somebody else created, a failed password change leaves the server and the file
  with the same password, and restore and the backup check accept long paths.

### Changed

- **Messages in the status bar.** The message that a change was not saved stays
  until you click it, and one about a change dropped because of another user is
  shown beside any status. A plan edit refused because the bid was just locked now
  says so. Long messages are shortened, with the full text in the
  tooltip.
- **Locked bids.** On a shared database, a page, layer, condition, folder or
  project change refused because the bid was just locked shows a short message.
- **Closing while a reload is needed.** The program says so and offers Reload.
- **AI takeoff review.** A region without a gap check must be confirmed before
  Accept, and a proposal is refused when its drawing file was replaced meanwhile.
- **Summary CSV columns.** The file starts with a header row, and heights are
  plain numbers in the unit of the bid, with the unit in the header.
- **Scale lists.** The scale lists offer 6" = 1'-0", 12" = 1'-0" and 1" = 200'.
