# Changelog

## 1.5.1 2026-12-31

### Fixed

- **Overlay position and size as in On-Screen Takeoff.** They are now stored and
  read the way On-Screen Takeoff does it, also on turned and flipped pages, so
  a moved overlay covers the same place in both programs.
- **Overlays on turned pages.** The overlay now has the same place and size at
  every zoom level, also when only the overlay is shown, and turns together with
  the page. While you move or align it, you see exactly what will be saved.
- **Overlays on flipped pages.** Move Overlay and Align Overlay now show the
  overlay flipped with the page, as it is drawn afterwards, and it follows the
  mouse in the right direction.
- **Reset Overlay.** The overlay now jumps to its original place at every zoom
  level. Before, the zoomed-out page kept showing the old place. It is also
  available for an overlay that has no stored size.
- **Exporting only the overlay.** An overlay PDF whose proportions differ from the
  page now has the same place and size in the exported PDF as on the screen. When
  the overlay file cannot be opened, the page has no valid scale, or the overlay
  has an angle but no stored size, the export stops and says why. Before, it
  blamed the file you save to, or left a blank page without a word.
- **Overlay in a second window.** A page open in its own window now shows a moved
  or aligned overlay at once. Before, it kept the old place until you zoomed.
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
- A page scale refused in a detached plan window is now explained there, with the
  reason when it is known.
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
- **Shared databases after a lost connection.** A change made just as the
  connection comes back is no longer lost, and your own unconfirmed save no
  longer looks like another user's change. A shared database can be edited again
  sooner, and a placement you undid while the connection was down is no longer
  reported as not saved.
- **Damaged rows in a shared database.** When a row was damaged outside the app,
  only the bid with that row stops updating. Its last good version stays on the
  screen, one message names the table and the row, waiting changes are kept, and
  Reload works again after the repair.
- **Closing the app.** The question about waiting changes also covers page and
  layer settings that wait for a reload. The app always says why it stayed open,
  no longer reports a problem when everything was saved, and Close Anyway closes
  it also when a setting cannot be saved because its file or database is not
  available.
- **Two open copies of the program.** They keep each other's settings and
  database lists, and a removed database no longer comes back. Reset all
  settings resets every saved setting, also those changed in the other copy.
- **Refused changes on Access databases.** When Access refuses a change to a
  page, layer, takeoff, annotation, condition or condition folder, the app now
  says that the change was not saved. This also covers pasting, new condition
  types and a layer or page change lost because an earlier change could not be
  saved.
- **Refused page and layer changes.** Rotating or flipping a page, changing its
  scale or overlay image, and adding, moving or renaming a layer now say why
  when the change was not saved. On a shared database this also covers settings
  that are saved a moment later.
- **Undo and Redo.** A plan edit that fails while it is being prepared no longer
  leaves items marked as saving or blocks Undo and Redo. Undo and Redo of an
  overlay alignment now say when the bid is locked.
- **Layers.** On shared databases, the Layers panel says when the layers cannot
  be read instead of showing an empty list, and conditions cannot be created or
  edited without them. Layers whose names differ only in outer spaces are shown
  as one, and Edit Condition no longer removes a layer that is missing from the
  list.
- **Areas that cannot be read.** One message says so, the area box no longer
  shows "(All Areas)", and drawing, pasting takeoffs and "Assign to Current
  Area" are switched off until the areas can be read again. Closing the Areas
  window of the page toolbar no longer deletes the area of the page in that
  case.
- **Import, Duplicate Bid and Delete.** They stop and change nothing when
  something they need cannot be read, and the message names what it was. Opening
  a bid also names what could not be read; open the bid again to try again.
- **Exports with unreadable data.** When part of a bid cannot be read, the .ost,
  .osp, PDF or Summary CSV file is no longer written with missing data. The
  message says what could not be read, and an older file with the same name
  stays as it was.
- **Typical areas in .ost and .osp files.** The counts of typical areas are now
  exported and come back on import, and the extra user value of a condition
  stays with its condition.
- **Read-only export files.** A refused export no longer leaves a hidden
  temporary file in the folder.
- **Edit Condition.** Esc now asks first when something was changed, like the
  close button, and typed changes are kept while a save is running. Changing
  only the name no longer moves the condition to another layer of the same name
  or clears a type that is missing from the list.
- **Open Files, Employees, Job Statuses and Rename Page.** Esc in Open Files
  keeps your changes to the list. Employees and Job Statuses opened from the
  menu ask before changes are lost, and Rename Page asks before Next or Previous
  drops a typed name.
- **Conditions list.** The app no longer crashes when Group by Type is off and
  folders stand beside conditions without a folder. Names are sorted without
  regard to capitals.
- **Creating a project.** It works again after you add a job status or an
  employee with the "..." buttons; before, it ended with "Failed to create bid."
- **Job statuses, payroll classes and employees.** An entry that was saved while
  the list could not be refreshed is no longer called unsaved or stored twice.
- **Cover Sheet entries.** A typed job status or estimator that is not added
  brings the previous entry back, also when another user deleted the one you had
  chosen; a message then says so. OK refuses a bid number or takeoff increment
  that cannot be used, names the field and keeps the typed text.
- **Drawing.** The plan flashes red when the closing side of an area or backout,
  or any side of a polygon or cloud, is refused. A side that runs through an
  earlier corner is refused, too. Snap to right angle lands exactly on the
  right angle, also with a mouse snap angle or a length step, unless that point is
  far from the pointer. Pasting many backouts follows the mouse much faster.
- **AI takeoff in rotated buildings.** Rooms with a recess and holes that lie
  against a wall are no longer refused. When a room is filled from the picture
  of the lines, the notice says that pits and columns inside it are not left out
  of the area.
- **AI takeoff holes.** A hole that lies against a wall and covers a column on it,
  and overlapping holes whose edges meet only at corners, are refused instead of
  giving a wrong area.
- **Edit Condition layer.** It shows the name of the condition's own layer when
  only another layer of the same name is in the list.
- **Align Overlay Image.** A failed alignment is reported once, in its dialog.
- **AI takeoff and layers.** It finds the default layer regardless of capitals
  and outer spaces, and it no longer creates conditions without a layer or a
  second folder when the layers or folders could not be read.
- **License file in use.** If another program holds the license file while the
  app starts, the app reads it at the next license check instead of staying
  without a license.
- **SQL logins.** Moving to the SQL Server container, changing its client
  password and uninstalling it no longer touch a SQL login that the deployment
  did not create, unless you confirm it. The setup refuses a client login that
  is the administrator login or sa.
- **Overlays on drawings whose file has another size than the page.** The
  overlay keeps its place and size at every zoom level, and moving or aligning
  it shows what will be saved. A PDF export of the overlay alone keeps its size
  and place, too.
- **Refused page changes on shared databases.** When a scale, rotation or flip
  cannot be saved because another user holds the page or the connection is lost,
  the app now says so.
- **Names typed while a bid gets locked.** You are told that a layer, condition
  or folder name you were typing was not saved.
- **When Access fails at the last step of saving.** For page, layer, condition,
  bid and project changes, the app now says that it is not certain whether the
  change was saved, and reads the file again. This also covers new bids, new
  projects, the Cover Sheet, the Layers windows, the Areas window of the page
  toolbar, .ost and .osp files imported from the menu or opened from Windows
  Explorer, an accepted or undone AI takeoff, added pages and delayed layer and
  image settings. The message also says when the Undo history was cleared, and the
  Layers window of a bid shows the list as it is stored.
- **Text of notes.** Characters such as the euro sign, curly quotes and long
  dashes in notes and callouts are stored and shown as in On-Screen Takeoff. A
  character that cannot be stored is refused at once and named, also on shared
  databases.
- **Shared databases after the connection has ended for good.** A later change
  is refused at once with a notice instead of waiting and being lost, and a
  waiting page or layer setting is dropped with a notice.
- **Damaged lists in a shared database.** A damaged row in the projects, the
  bids or the default layers no longer ends the connection or cancels waiting
  changes, and the database and its bids still open. The row is left out and named.
- **Condition folders that contain each other.** Such a bid now opens and shows
  these folders at the top level.
- **Bids that cannot be read completely.** When a bid cannot be opened,
  duplicated or deleted for good, the message names what could not be read. A
  metric bid is no longer shown in imperial units in that case.
- **Unloading a file.** If a page or layer setting cannot be saved, the app
  asks: Cancel, or Unload Anyway without that setting. The setting is dropped
  only when the file is really unloaded.
- **Closing called off after Close Anyway.** Later page settings are saved
  again, and the plan and 3D windows come back.
- **License file in use or damaged.** A refusal or a released license is
  remembered also while another program holds the license file. A damaged
  license file no longer stops the start of the app.
- **OSP import with long picture names.** It no longer creates a folder at the
  root of the drive. If the Windows temporary folder path is too long, a message
  says so.
- **OBJ, FBX and DXF colors.** A condition used inside and outside the selected
  area is exported in both colors.
- **AI takeoff slabs.** A proposal whose holes cover the whole slab is refused.
- **Refresh Error.** In Employees, Job Statuses and Payroll Classes the message
  appears once per visit of the window.
- **Align Overlay and Move Overlay over a scanned drawing.** When only the
  overlay was shown at the start, the drawing had the wrong size and the overlay
  was saved in the wrong place. The drawing now has its real size.
- **3D view.** A drawing on a turned page is no longer squeezed. A drawing whose
  file has another size than the page is shown in its real size, so it lines up
  with the takeoffs.
- **Very large scanned sheets.** The plan draws them in their full size, so they
  match their takeoffs. With high resolution images turned off, a scanned sheet
  is no longer drawn larger than its page.
- **Scans in a PDF export.** A scan keeps its own proportions and the exact size
  of its page, so its takeoffs lie where they are on the plan.
- **Pages without a stored size in a PDF export.** They were left out without a
  word. A page whose drawing is a PDF is now exported in the size of the drawing.
  Otherwise the export stops, writes no file and names the pages.
- **Overlays left out of a PDF export.** When both drawings are shown and the
  overlay has no size or its page has no valid scale, a warning names the page
  and says what to do.
- **Notes and comments.** Notes of bids, conditions and zones and bid comments
  are read and stored as in On-Screen Takeoff. Characters such as the euro sign
  and curly quotes show correctly and no longer stop an .ost export. A bid or
  condition note with a character that cannot be stored is not saved, and the
  message names the character. An .ost or .osp file with such a character in a
  note or comment is not imported.
- **Accented letters in notes.** Accented letters in bid, condition and zone notes
  typed in 1.5.0 show wrongly until you type them again.
- **Dimensions in meters.** In a metric bid, a condition dimension such as "3 m"
  is read as 3000 mm instead of 3 mm.
- **Undo of a delete.** A dimension, line or arrow gets its links to takeoffs back,
  and a named view gets its stored origin back. A deleted takeoff also gets its
  percent entries and its links to other takeoffs back, and the items linked to it
  return with it. On a shared database this also holds when the connection is lost
  during the delete.
- **Undo while a label is edited.** The open text toolbar shows the label as it
  is after Undo, so the next change no longer brings the undone one back.
- **Names typed in the Conditions and Layers panels.** A name you are typing
  stays in its field while the list is refreshed, for example by another
  user's change or because a new layer or folder of your own was saved. If it
  cannot be saved because the item was deleted, or because you unload the file or
  open another file or bid, a short message says so.
- **Group by Type.** The Conditions panel remembers which type groups were open.
- **Saved entries stay listed.** A new layer or condition type that was saved is
  shown even when the list cannot be read again, so the same name is not added
  twice. The message says so and no longer asks you to reopen the database.
- **Layers shown as one.** Two layers whose names differ only in capitals or
  outer spaces both follow the one checkbox in the plan, the 3D view and the
  exports.
- **New Database and Open Files.** When the list of files is in use, a new
  database is added to the list later instead of being reported as failed. A
  removed database does not come back after the list was damaged, and a check
  mark changed in another open copy is kept.
- **Names two people change.** On an Access database, a new name for a
  condition type or layer is not stored when another user has renamed it in the
  meantime. A message says so, and the list shows the name of the other user.
- **HTML export without a drawing.** When the drawing of a page is missing,
  damaged, locked or a scan, it is not in the HTML file. The file is still
  written, and a message then names these pages.
- **Projects and bids that someone else changed.** On an Access database, every
  command on a project or bid, and every change in an open bid, first checks
  that it is still the one in the list. When another user has renamed, deleted
  or replaced it, nothing is changed, a message says so, and the list is read
  again.
- **AI tools and condition folders.** The bid summary says when the condition
  folders could not be read, and a proposal that creates conditions is not sent
  for approval until they are read again.
- **DXF layer names.** Characters AutoCAD does not accept are replaced with an
  underscore, and very long names are shortened and stay different from each
  other. In OBJ, DXF and FBX files two conditions never share one material or
  layer name.
- **Uncertain saves on Access databases.** When it is not certain that a change
  was saved, the windows for employees, job statuses, payroll classes, bid
  areas, condition types and default layers close after the message, so the same
  entry is not saved twice. The Undo list of every open window of that database
  is cleared, and one message says so.
- **Employee Detail.** It says when the chosen payroll class was deleted by
  another user and goes back to the previous one, or leaves the field empty if
  that is gone too.
- **Cover Sheet and job statuses.** The Cover Sheet says so when another user
  deletes the job status or estimator of the bid. The open job status list shows
  the changes of other users at once.
- **Undo brings items back as they were.** A text without a layer stays without
  one. When the layer of a deleted annotation was deleted meanwhile, the
  annotation comes back on the layer "Annotation" and a message says so. A
  percent complete entry whose labor activity is gone is left out, with a
  message.
- **Undo in a second window.** On an Access database, a deleted line, dimension
  or arrow comes back without its links to takeoffs, so it is never linked to
  the wrong one.
- **Redo of an item that no longer exists.** The step is removed from the redo
  list after its message.
- **Notes and views.** Leaving a saved note empty shows a message and keeps its
  text. A new view whose name is already used is removed when you go on to
  another note or view.
- **Waiting changes on shared databases.** The status bar warns when changes
  that wait for the connection could be kept only in memory and would be lost if
  the app closes. The notice is no longer lost behind a more important status.
  Unloading a database whose changes wait for a reload says so and offers
  Reload.
- **Reasons for cancelled changes.** A cancelled change on a shared database
  says why, for example that the database was closed or the connection ended.
  When the session is lost, the reason is shown once in the status bar instead
  of also in a window; click the status to reload.
- **Changes in a shared bid with a damaged row.** New items are refused with the
  reason instead of being saved without being shown. After the connection was
  lost during a save, you can change the same item again, and a colleague's
  change you have not seen yet is not replaced by your next change. Damaged rows
  are named again after you close and reopen the database.
- **Set Scale and Adjust Images for several pages.** On a shared database, only
  the pages another user changed are left out, and they are named. The other
  pages are saved.
- **Layers that could not be read.** Reading them again no longer unticks your
  pages or resets the zoom, the position and the selection.
- **Hide All and Show All.** Annotations without a layer stay on the plan and in
  the PDF when the bid has no Annotation layer of its own. When the change could
  not be saved, every layer is shown as it was before. Showing or hiding a layer
  also stores the value for a second layer whose name differs only in capitals
  or outer spaces.
- **Typed names in the side panels.** You are told when a name is lost because
  you lose the right to edit or the bid was deleted elsewhere. Switching Group
  by Type keeps the name you are typing, and after an "already exists" message
  the next name is saved. The layers list scrolls to a new layer. The app no
  longer closes unexpectedly when a list is refreshed while that message is
  open.
- **Edit Condition.** A condition can be saved after you create a condition type
  or layer from its window, or hide a layer there; before, the window said that
  something had changed. When a new entry cannot be read again, one message says
  so instead of up to three.
- **Group by Type.** The open groups are also remembered after you look at
  another bid.
- **Pages without a stored size.** When the drawing is a PDF, the 3D view shows
  it in the size of the PDF, and the plan shows the overlay, which can be moved
  and aligned.
- **Align Overlay Image.** When only the overlay is shown and the scan is taller
  than its page, you can scroll to the lower part of the scan and click points
  there.
- **Overlays with an angle that is not valid.** A PDF export leaves them out
  with the same warning as overlays without a size.
- **Elevations with feet only.** A name such as "Wall @T 10'" is now read as 10
  feet everywhere. Conditions stored with feet only change from height 0 to
  their real height.
- **Feet after a plain @.** Names that end in feet after a plain @, such as
  "Posts @ 8'", are now read as 8 feet.
- **Import of .ost and .osp files.** Records without a bid number are no longer
  shown in a shared database, as in an Access database. A file is refused, and
  nothing is stored, when a takeoff or area needs such a record and the bid
  could not be opened; the message names the item. A character that cannot be
  stored in a text or callout is named, too.
- **Export of .ost and .osp files.** Items that point to a missing layer, folder
  or area are no longer left out. They are exported without that link.
- **Duplicate Bid.** It no longer fails when an item points to a row without a
  bid number; the link is empty in the copy. Notes on a page without a bid
  number are left out of the copy, and the app says how many. A bid whose
  condition folders contain each other is duplicated with these folders at the
  top level.
- **Clearer reasons.** Rename Project, changing a job status, pasting and moving
  bids and the Cover Sheet say why a change was refused. The hint about a locked
  database appears only when no reason is known.
- **AI changes that could not be applied.** When the condition folders cannot be
  read, the AI is told so and that nothing was written.
- **Log files.** A failed import or database reload records the file and the
  type of the error, no longer the error text or values from the file.

### Changed

- **Name of the installer file.** It now names the product, version and Windows
  type, for example `OSTVisualizer-v1.5.1-windows-x64.msi`.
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
- **More room in the main window.** The empty borders around the tabs below the main
  toolbar are gone.
- **Scale lists.** The scale lists offer 6" = 1'-0", 12" = 1'-0" and 1" = 200'.
