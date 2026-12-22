# Changelog

## 1.5.0 2026-12-22

### Added

- **Toolbars you can move anywhere.** In the Takeoff tab, drag a toolbar by its
  grip to any edge, reorder it in its row, or let it float, on another monitor
  too. Several toolbars share a row and move to the next one when the window is
  narrow. Double-clicking a floating toolbar's grip puts it back where it was, and
  Escape cancels a drag. The arrangement returns after a restart, and
  floating toolbars come back into view when their monitor is gone.
- **Sidebars you can move anywhere.** The Pan, Conditions and Layers sidebars
  now have a thin title bar without a name. Drag a sidebar by its title bar to
  another edge of the Takeoff tab, above or below another sidebar, onto another
  title bar to share one space as tabs, or let it float, on another monitor too.
  The buttons in the title bar hide the sidebar at the edge until you click its
  name there, detach it, or close it. The View menu, the View toolbar buttons and Ctrl+L (Layers) show
  and hide the sidebars as before.
- **Reset Layout.** View > Toolbars > Reset Layout puts every toolbar and sidebar
  back in its original place. View > Toolbars now lists every toolbar of the
  Takeoff tab.
- **Sharper plan in 3D.** The plan page on the ground of the 3D view and of
  the 3D HTML export stays sharp up close: the part near the camera is drawn
  with extra detail rendered on demand, and the far part is smoothed so it no
  longer shimmers. Options has a new 3D plan quality setting (Low, Balanced or
  High) for the memory the 3D view may use for it. The export embeds no extra
  images; the browser renders the detail from the plan it already carries.
- **Select an element in the 3D HTML export.** Click or tap an element to
  highlight it and keep its quantities on screen while the mouse moves over
  other elements. Click it again, click empty space or press Escape to clear it.
- **Play the 3D HTML export as an animation.** A player under the 3D view shows
  the model build up group by group, in the order of the Visibility list: all
  the elements of the first layer, condition or area appear together, then those
  of the next one join them. Press Select next to a group to play only that one.
  It has Play, Pause, Restart, Stop, a slider and speeds from 0.25x to 4x, and
  Space plays and pauses.
  Before the current step it shows the cubic yards built so far and the total,
  such as "493.0 CY of 3,743.0 CY".
- **Cubic yards in the HTML export's Visibility list.** Each layer, condition or
  area now shows its total volume in cubic yards (CY) next to its name, and the
  numbers follow the Show by choice. A total always counts the whole group in the
  exported pages, also while parts are hidden or the animation plays. Long names
  are shortened, and pointing at the row shows the full name. Volumes of 1,000 CY
  or more now have thousands separators, also in the element information.
- **Align an overlay by picking points.** Align Overlay Image, next to
  Move Overlay Image, lines the overlay up with the drawing: click a point on the
  overlay, then the same point on the drawing, up to three times. Numbered
  markers, a magnifier and snapping help with each click, the overlay moves
  as you pick, and the average error shows in real length. Enter applies, Backspace
  removes the last point and Escape cancels. One point moves the overlay,
  two also turn and resize it, three also fix a different width and height
  stretch. Undo, other windows, other users on a shared database, export and
  print all follow the new placement.
- **Reset an overlay to where it was added.** Reset Overlay Image, next to
  Align Overlay Image, puts the overlay back exactly as it was when it was
  added: on the page, at the page size, not turned and not deskewed. It also
  ends a move or alignment in progress. Undo brings the previous placement
  back, and nothing happens when the overlay is already there.
- **Add and remove an overlay from the Overlay toolbar.** Two new buttons
  start the Overlay toolbar: Select Overlay Image opens the same file dialog as
  the overlay column of the Cover Sheet and lays the chosen PDF or TIFF over the
  page, and Remove Overlay Image takes it off. Remove is available only when
  the page has an overlay. The Align Overlay Image icon no longer shows a plus
  sign.
- **More color themes.** View > Theme now also offers eleven dark themes (Atom
  One, Blender, Catppuccin Frappe, Macchiato and Mocha, Dracula, GitHub Dark,
  Modern Dark, Monokai, Nord, One Dark Two) and three light themes (Catppuccin
  Latte, GitHub Light, Modern Light) under Dark Themes and Light Themes, with
  colors from the qt-themes project. A theme applies at once to every open
  window and dialog, sets the title bars and message boxes to dark or light to
  match, and is remembered. Drawings, takeoffs and markups keep their own
  colors. System, Dark and Light look as before.

### Changed

- **The Takeoff toolbar spans the full width under the tabs.** It is now five
  toolbars (Navigation, Tools, Annotation, Zoom and Settings), so the sidebars
  start one row lower. The Takeoff Tools, Overlay and View toolbars moved from
  the main window into the Takeoff tab.
- **The sidebars start where you left them.** They keep the width, heights and
  visibility you had saved. The sidebar column can no longer be dragged shut;
  close the sidebars or hide them at the edge instead.
- **The Main toolbar is as wide as its buttons.** It no longer stretches across
  the window, and it has the same height, spacing and grip as the other
  toolbars.
- **Toolbars have new names.** Plan Tools is now Takeoff Tools and Overlay Tools
  is now Overlay, in View > Toolbars and wherever else they are named. Saved
  toolbar arrangements stay as they were.
- **Every toolbar shows all its buttons.** Buttons you had hidden in Options are
  visible again. To save space, hide a whole toolbar under View > Toolbars, or
  move it or let it float. The hidden buttons in an older settings file are ignored,
  and your other settings stay as they were.
- **A damaged window layout file is kept.** When the saved window or toolbar
  layout cannot be read, the program starts with the original layout and keeps a
  copy of the file instead of overwriting it.
- **Version details on the program files.** `Visualizer.exe` and the two MCP
  helpers now show their name, version, publisher and copyright in the file's
  Properties > Details and in Task Manager, taken from the same version number
  as the installer. A build whose version is not plain numbers (such as 1.4b1)
  now stops with the reason.

- **Install for everyone or only for you.** Setup now asks whether to install
  OST Visualizer for anyone who uses the computer (in Program Files, with
  administrator approval) or only for you (in your local programs folder, with
  no approval needed). Windows asks for approval only after you choose everyone
  and press Install, and a standard user can make that choice with an
  administrator's password. Shortcuts, the `.ost` and `.osp` file associations, the
  PATH entry and the Settings > Apps entry follow the choice. An upgrade keeps
  the scope and folder of the installed version, and setup refuses to add a
  second copy in the other scope. Silent installs stay for all users unless
  `ALLUSERS=2 MSIINSTALLPERUSER=1` is passed.
- **No more Custom Setup page.** Setup no longer shows the feature tree, which
  offered to leave out the whole program or install it on first use. Everything
  installs as one part, and the install folder is chosen on its own page.
- **Safer imports and license checks.** Importing an OST or OSP file that
  carries an XML document type declaration is refused with an import error
  instead of being read, which blocks entity tricks hidden in a crafted file.
  License activation and checks only talk to the license server over HTTPS.
- **Overlay pages export sharp.** Exporting a page to PDF with its overlay
  showing no longer turns the page into a picture. The drawing prints in
  red and the overlay in blue, lines both drawings share print black, and the
  page stays sharp at any zoom with its text searchable. Each drawing is a
  layer (Original, Overlay) you can hide in a PDF reader, and the export is
  much faster and smaller. An overlay shown alone keeps its own colors.
  If a page cannot be kept as lines and text, it is exported as a picture
  as before and the export message names it.
- **Options layout.** In Options > Preferences, Grayscale, Edges and Tower
  crane now sit side by side on one row.
- **About wording.** Help > About OST Visualizer now quotes model titles with
  straight quotes, labels the last library column Author/Notice and drops the
  serial comma in the highlights.
- **An item someone else is editing no longer interrupts you.** Clicking,
  double-clicking or editing an item that another computer holds, opening an
  editor for it, or deleting, pasting or changing it in bulk no longer opens
  an Editing Unavailable message box. The item is simply not selected, and the
  status bar says for a few seconds who holds it ("This item is being edited
  by Alice on PC-7."). Clicking it again does not repeat the message, and the
  message never covers a more important status such as SQL: RECOVERING,
  SQL: RELOAD REQUIRED or SQL: COMMIT UNKNOWN. An unknown commit also no
  longer opens a SQL Synchronization message box: the status bar already
  shows SQL: COMMIT UNKNOWN.
- **Fewer message boxes for routine SQL events.** When another session
  updated the plan first and your last change could not be applied, the
  visualizer no longer asks whether to reload if you had nothing open to
  lose: it reloads the plan on its own and the status bar says for a few
  seconds "The plan was updated in another session, so your last change was
  not applied." With an editor open, the Reload / Cancel choice still
  appears. Changes made just after it, which the reload set aside, no longer
  open a warning box each (a two-session test counted about 480 such boxes
  per 1,000 runs); the same status-bar message covers them. Starting a
  second database operation while one is still running,
  and takeoffs the database would not place ("3 takeoffs were not placed."),
  are now short status-bar messages instead of message boxes. Like the
  lock messages, they never cover a more important SQL status.

- **Clearer names for texts in the code.** 123 text constants whose names no
  longer matched their text were renamed, and a new check keeps names and texts
  together. No text in the program changed.

### Removed

- **The Takeoff Toolbar page of Options.** Options no longer hides single toolbar
  buttons, and its Restore Default Toolbar button is gone. View > Toolbars and
  its Reset Layout command do that job for whole toolbars.

### Fixed

- **The mouse pointer over a floating sidebar.** The resize arrow of an edge or
  corner no longer stays on the title bar and the content, and it now appears as
  soon as the pointer reaches the edge from outside.
- **Tab leaves a text you are editing.** Pressing Tab while typing a text
  annotation or a named view's name added a tab to the text. It now keeps what
  you typed and moves to the next field, and Shift+Tab moves to the previous one.
  Tab also works on the plan again after an edit, where it could do nothing.
- **Adjust Images saves a value you set back.** If you pressed Apply in
  Adjust Images and then returned a setting to what it was when the dialog
  opened, that second change was ignored. It is now saved.
- **A page without a usable order number no longer stops an OST export.** If
  the stored order number of one page was empty or had decimals, the whole
  export ended with an error. Such a page is now exported in its place.
- **A parenthesis in a text no longer stops a PDF export.** One unmatched
  parenthesis in a text annotation, such as "1) first", or in a condition name
  shown as a caption, ended the whole export with a message about write
  permissions.
- **Marks at the edge of a page stay in the exported PDF.** Lines, pen marks,
  takeoffs and other marks that ended exactly on the page edge could be missing
  from the exported file.
- **All dimension labels appear in exported PDFs.** The labels of vertical
  dimensions and of dimensions drawn from right to left were missing.
- **PDF page names keep their accents.** Page names read from a PDF showed a
  question mark for each accented or other special character. The text of a PDF
  with emoji can now be read too.
- **Clearing a page folder's name in the Cover Sheet no longer loses its move.**
  The folder now moves and keeps its name. Moving another folder into it in the
  same step could leave the Cover Sheet unreadable.
- **Very small text annotations are no longer drawn too large.** Text too small
  for the current scale was drawn at 12 points when the page loaded.
- **A takeoff that could not be placed no longer stays on the plan.** With a
  shared SQL database, a failed placement could leave its preview behind.
- **Duplicate Bid refuses a damaged bid.** A bid with a takeoff attached to a
  takeoff on another page was copied into a bid that could not be opened. It is
  now refused and nothing is written.
- **A condition that cannot be deleted now says so.** If deleting a condition
  failed, for example because the database was locked, nothing was shown and the
  condition stayed. An error message now appears. If the condition was deleted
  but the bid could not be refreshed, a warning says that instead.
- **Area labels on the plan count attached takeoffs.** The quantity written on
  an area ignored the takeoffs attached to it, so it could differ from the
  condition's total.
- **Deleting a bid removes all its progress records.** Records linked only to a
  labor activity of the bid stayed behind in the database.
- **A damaged takeoff link no longer blocks an OST export.** If a takeoff was
  left out of the export because its page or a takeoff it belongs to was missing,
  the takeoffs attached to it stopped the whole export. They are now left out
  too, and the rest of the bid is exported.
- **A damaged workspace file no longer stops loading.** A saved toolbar and
  sidebar layout from an earlier version that was damaged in one rare way
  could raise an error while the settings were read. It is now skipped over
  safely.
- **The 3D view no longer comes up empty.** Going back to the 3D view, from
  the 2D view or from another tab, sometimes showed only the background, without
  the models and the plan page, until something such as choosing an area
  refreshed it. It now always shows the current scene, including changes made
  while it was hidden.
- **Changing the theme no longer risks a crash.** In rare cases, switching the
  theme while the program was cleaning up windows you had already closed
  could show an error or close the program.
- **Changes waiting for the network now survive a crash.** On a shared
  database, edits made while the connection was down waited in memory only,
  so they were lost if the program was closed by force or crashed before the
  connection came back. Now up to 64 waiting changes are also kept in a file
  in your settings folder and sent the next time you open the same database,
  if they are at most 10 minutes old. A change is never sent twice, and never
  over a newer change by another user: such a change is skipped and one short
  status message names what was not saved. Moves, deletes, takeoff and
  annotation changes and page settings are sent again; placements, pastes and
  other changes are named in the message instead. A damaged file is set
  aside and never stops the program from starting.
- **Selecting an item someone just deleted no longer asks you to reload.** On
  a shared database, when you selected or opened an item another user had
  deleted a moment before, it was selected or opened anyway, and the deletion
  arriving next showed a Reload / Discard Draft message and reloaded the
  file. Now nothing is selected or opened, a short status message says the
  item was deleted by another user, and the item disappears from your plan.

- **Nobody else can take an item you just placed.** On a shared database,
  another user could select and edit a takeoff, annotation, pasted or
  duplicated item in the moment between your save and your own selection of
  it, and your selection was then refused. The item is now locked for you in
  the same save that adds it. If you do not select it, the lock is released
  after a few seconds.

- **A save interrupted at the moment the connection dropped is resolved
  quietly.** When the connection dropped while a save was being committed, the
  changes waiting behind it were thrown away and a save that turned out not to
  be committed opened a message box. Now the waiting changes are kept and sent
  after the reconnect; a save that was committed is confirmed without a
  message, and one that was not is reported once in the status bar. Closing or
  unloading the file while such a save is unconfirmed no longer reports it as
  saved.

- **A refused edit no longer leaves an item where you did not put it.** On a
  shared database, when you moved, rotated or restyled the same item twice in
  quick succession and both saves were refused, the plan could stay on your
  first refused change until the page was loaded again, and a refused save
  could undo a newer change that was still being saved. Now the item waits
  until its last save is answered, then shows the newest change that was
  saved, or where it was before your first refused change. This also applies
  to annotation text and styles in a detached page window.

- **Undo keeps working while others edit the same bid.** On a shared
  database, any change another user made to the bid cleared your whole undo
  history, and an undo refused because its item had just changed blocked Undo
  and Redo until then. Now another user's change removes only the undo steps
  for the items it changed (or for the condition a placement used), and a
  refused undo or redo removes only that step, with the usual status-bar
  message; your other steps stay.

- **A change is no longer refused because something it does not use
  changed.** On a shared database, moving a markup or takeoff while another
  user changed the page settings (scale, view options, the area or the name),
  renamed the layer or edited an area could be refused and shown as "changed
  in another session". Now a change is refused only when an item it really
  uses changed first, for example the condition of a takeoff being placed, or
  when an item it needs was deleted. The status bar then names that item:
  "Your change was not applied because a condition it uses was changed in
  another session first. The newer version is shown now." or "... because a
  page it uses was deleted in another session."

- **Closing while changes wait for the connection asks first.** Closing the
  app while the connection to the shared database was down hid the window
  and left the app running unseen until the connection came back or the
  waiting changes were given up, and quitting it then lost them without a
  word. Now closing with changes waiting shows one question with how many
  are waiting: Wait keeps the app open and saves them when the connection
  comes back, Close Anyway closes at once without them. If the connection
  comes back while the question is open, the changes are saved and the app
  closes without asking again. Closing never waits more than 30 seconds for
  changes still being saved; after that the window comes back.

- **Changes that were not saved are always reported when a file is closed or
  the app closes.** When changes waited too long for the connection and the
  connection came back at that same moment, unloading or reconnecting the
  file, or the close that followed the question above, could finish as if
  everything had been saved. Now every change that was refused, given up or
  dropped is reported, whatever the order of events, with how many and what
  kind (for example "2 changes were not saved (takeoff properties)."); the
  file stays loaded, or the app stays open.

- **A dropped network connection no longer loses your changes.** When the
  connection to the shared database dropped, every waiting change was
  cancelled with its own message box and the delayed saves (page view, layer
  visibility and similar) were thrown away. Now the status bar shows the
  connection state and how many changes are waiting to be saved, and nothing
  pops up. The waiting changes, including ones you make while the connection
  is down, are sent in their original order once it is back. A change to an
  item that someone else changed in the meantime, or that someone else now
  holds, is not saved, and the status bar says so once. After 10 minutes
  without a connection the waiting changes are given up with one status
  message. A change being sent at the very moment the connection dropped is
  not sent again; the status bar says it was not saved.

- **A change someone else made first no longer reloads the bid.** When your
  change could not be saved because another person changed the same item
  first, the whole bid used to reload: your other waiting changes were
  cancelled, open editors closed and selections were lost. Now only that
  change is dropped, the status bar says which kind of item was not saved,
  and the other person's version appears at once. Everything else you were
  doing carries on.

- **Editors open on the newest values.** Edit Condition now opens right after
  another computer changed the Condition; before, nothing opened. Every editor
  (Bid Areas, Employees, Job Statuses, Condition Types, Payroll Classes,
  Default Layers, Adjust Images, Set Scale, Rename Page, Cover Sheet and the
  text toolbar) waits for its lock and then shows the current values. If the
  newest changes have not arrived in time, the editor still opens and the
  status bar says some values may be out of date. A refused editor shows
  only the status-bar message naming who is editing.
- **Adjust Images no longer overwrites another person's change.** It saves
  only the settings you changed; a setting someone else changed meanwhile
  stays as they left it.

- **Editing an item another person just changed no longer conflicts.**
  When another computer had changed an item a moment before you selected or
  opened it, this computer could start the edit from the old version: the
  editor showed old values and you were then asked to Reload or Discard, or
  the save was refused. Now, when this computer takes the item, it checks
  the item's version on the server and first brings in the other person's
  change, so the edit starts from the current version.

- **Two people can place items in the same bid at once.** When two
  computers placed takeoffs or annotations, or pasted plan items, in the same
  bid within a second or so of each other, the second placement could be
  refused as out of date or because the other computer was saving. Now a
  placement only checks the items it depends on, and it waits up to a few
  seconds for the other computer's save to finish instead of failing.

- **Only the computer that holds an item can edit its text.** With two
  computers on the same bid, selecting a text, the text of a dimension or a
  Condition label showed the text toolbar on both, and the second computer
  only learned the item was taken when its first change was refused. Now the
  toolbar and text editing appear only once this computer holds the item; on
  the other computer one "This item is being edited by ..." message shows and
  the item is not selected.

- **Placing an item no longer asks the other computer to reload.** When one
  computer placed an annotation or a takeoff while the other had something
  selected, the other computer was asked to Reload or Discard, and reloading
  dropped all of its locks.

- **A newly placed item stays yours.** After placing an annotation or a
  takeoff, the new item is selected and now also locked for as long as it stays
  selected, so the other computer can no longer select or move it.

- **Edges of hidden elements no longer show through slabs when zoomed out.**
  With Edges on, the outlines of elements below a slab or area element (areas,
  walls, beams, footings, columns, counts and linear elements) showed as dark
  grids on the slab top once the view was zoomed out, in the 3D view and in
  the 3D HTML export. Hidden edges now stay hidden, and when zoomed far out
  the faces of hidden elements no longer show through either, with Edges on
  or off. Close-up views look the same as before; only when looking along a
  slab at a low angle can its far outline look slightly thinner.

- **Stopping the app while an Access connection fails to close keeps the
  stop.** When the app was stopped (for example with Ctrl+C or at shutdown)
  just as an Access database connection was being closed after an error, and
  that close failed in an unexpected way, the close error replaced the stop.
  The stop now always goes through, the failed close is written to the log
  once as a warning, and the connection is closed again before it is used
  next.

- **Moving an annotation twice in a row in a detached window no longer
  flicks it back.** The fix for the main plan now covers the Annotation
  and View windows too: the window keeps showing your latest move, the
  annotation stays marked as saving until its last save is done, and the
  main plan, when it shows the same page, follows each save in order.

- **Refused moves in a detached window end where the database is.** When
  two quick moves of one annotation were both refused, or a reload
  cancelled the second one, the window could stay on a move that was never
  saved. It now shows the last saved move, or the position before your
  moves when none was saved.

- **Closing a detached window while a move is saving no longer raises an
  error.** The save finishes quietly and nothing is shown for the closed
  window.

- **Moving an item twice in a row no longer flicks it back.** When you
  moved an item and moved it again before the first save came back, the
  first save briefly put the item back where the first move left it until
  the second save returned. The plan now keeps showing your latest move,
  and the item stays marked as saving until its last save is done.

- **Your own move no longer reloads a shared database.** When you moved an
  item and then started editing on the plan before the save came back (for
  example double-clicking a text annotation to edit its text), the plan
  refused to show the saved move, the app reloaded the database and the
  selected item lost its lock. A saved change the plan already shows is now
  just confirmed. Any other change waits and appears once when your edit
  ends, without overwriting a newer edit. A reload starts only if the edit
  never ends. After any reload, an item that is still selected gets its lock
  back, and the log names why a change could not be shown.

- **A shared database no longer gets stuck on "Reload required".** Moving a
  takeoff on the plan while another user changed the same bid could start a
  chain of reloads that ended in "SQL: RELOAD REQUIRED" and needed a restart.
  A saved move is now confirmed after a reload instead of being reported as
  unreadable. Clicking an item at the moment another user's change arrives no
  longer reloads the database. A saved change that truly cannot be confirmed
  is dropped from the retry list once, and the status bar says "A saved change
  could not be confirmed. The view is reloading from the database." The status
  bar's Reload always shows when it is needed and always works, the log names
  each failure once, and an unreadable list of pending changes is set aside
  instead of failing every start.
- **A deleted bid no longer leaves stale edits behind.** When another user
  permanently deletes the bid you have open, it closes, the database is
  selected and the status bar says "This bid was deleted by another user."
  A change still waiting for that bid is refused with the same sentence
  instead of being applied, and the shared database no longer keeps version
  records for bids that are gone. A bid someone is still editing cannot be
  deleted until they let go. Other bids are not affected.
- **Refused edits no longer reload the database.** When a change is refused
  because another user is editing the item, the status bar names them and
  your view, selection and pending changes stay as they were. The database
  reloads only when your copy is out of date.
- **See who is editing an item.** Hovering an item another user is editing,
  in the main window or in an annotation or view window, shows a tooltip such
  as "This item is being edited by Alice on PC-7."
- **Spacing in messages.** A check now catches a missing space after a period,
  comma, semicolon or colon in the program's messages.

- **Delete Bid works on SQL Server.** Deleting a bid on a shared SQL database
  failed with "The current SQL schema does not support
  dbo.BidPageSettings.BidUID." and kept the bid. Delete Bid, Duplicate Bid and
  reading a bid now work, and every row of the deleted bid is removed.
- **Refusals name who is editing.** Deleting or changing the properties of
  items another user is editing now shows "This item is being edited by
  <name> on <computer>." (or how many items are taken
  and who has the first one) instead of silently doing nothing. This also
  applies in the annotation and view windows, where the message now goes away
  only when you select something else, your next attempt succeeds, or the
  other user is done. The name also appears when the change is refused
  because of something it depends on, such as the bid or another item
  being edited, and when your copy had not yet seen the other user's
  edit. A refusal never shows a raw database error: you see a plain
  sentence, and the details go to the log.
- **Editing more than you selected keeps your selection reserved.** When a
  change or dialog covers the selected items plus others, the selected items
  stay reserved for you the whole time, and the others are reserved only until
  the change is saved or the dialog closes.
- **A selected item stays yours on a shared SQL database.** After you moved a
  selected takeoff, another user could select and move it while you still had
  it selected. Now an item stays reserved for you through moves, resizing,
  rotating, edits and undo until you deselect it, change pages or close the bid.
- **Edit Condition opens while a takeoff is selected.** Edit Condition no
  longer refuses with "A local edit already owns one of the requested
  resources." because a takeoff on that Condition is selected, and the refusal
  no longer stays after the other dialog closes. When another user is editing
  an item, the message now names them and their computer ("This item is being
  edited by <name> on <computer>.").
- **Another user's Condition edit no longer takes your selection.** On a shared
  SQL database, when another user edits the Condition, page or layer of a
  takeoff you have selected, your selection and its reservation now stay; only
  deleting them, or a change to the item itself, ends it.
- **Changing properties keeps the item reserved.** Changing the color, style
  or text of the selected item, and undoing or redoing that change, no longer
  releases the item for a moment so another user could take it.
- **You are told when someone else is editing an item.** Moving, resizing,
  rotating or nudging an item another user is editing now shows "This item is
  being edited by <name> on <computer>." in the status bar and the not-allowed
  cursor over it, instead of silently doing nothing. For several items it names
  the first user and how many are taken. The message shows once per attempt
  and goes away when you select something else or the other user is done.
- **Edit Condition follows the item you right-click.** The Edit Condition
  button and menu items now follow whether that Condition is free at that
  moment, so they no longer stay enabled for a Condition another user is
  editing, and come back as soon as that user is done.
- **Themes change the whole window.** After switching themes, the Page,
  Area and Scale lists and the menus of the annotation tools no longer keep the
  colors of an earlier theme, and the arrow that opens an annotation tool's
  menu is no longer black in dark themes. In the color themes, text and icons
  are now white in a dark theme and black in a light one. Folder names in the
  page list use the same color as the pages, and so does the page icon of a
  page without takeoffs. Dimmed text, such as disabled items, is still dimmed.
- **Rotation handle follows the selection.** After pressing Ctrl+R to
  rotate a selected object, clicking the 3D view (or anything else that
  changes the selection from outside the drawing, such as undo or delete)
  now leaves rotate mode and removes the handle, instead of leaving it on the
  drawing with nothing selected.
- **3D export with special characters.** Exporting to OBJ or FBX no longer
  fails when a condition name contains a character outside the Windows code
  page, such as a greater-than-or-equal sign. The OBJ, MTL and FBX files are
  now written as UTF-8, so accented letters in names are also stored as UTF-8.
- **Passwords stay out of the log.** When creating a SQL Server database fails
  unexpectedly, the log no longer contains the passwords typed in the dialog.
  A task that fails behind a progress window is now written to the log once
  instead of twice.
- **New databases use the system's script host.** Creating a database now
  starts the Windows script host from the Windows system folder, never a
  program of the same name in the current folder.
- **Overlay pages stay fast zoomed in.** With an overlay showing, panning,
  zooming and redrawing a page zoomed in far no longer slow down, most
  noticeably on high-resolution screens. Moving or aligning an overlay on a
  large sheet also uses much less memory.
- **Align Overlay Image stays fast zoomed in.** Moving the mouse while
  aligning an overlay no longer slows the program down when zoomed in. The
  magnifier now enlarges what is on screen around the cursor.
- **The overlay shows its new place at every zoom.** After Reset Overlay
  Image, an alignment, a move or a change from another user, zooming out no
  longer shows the overlay where it was before.
- **The sharp overlay lines up at every zoom.** In Overlay mode, the sharp
  overlay drawn when zoomed in no longer sits a few pixels off the rest of the
  overlay at high zoom on sheets whose size is not a whole number of points.
- **No internal error text in Compact/Repair or AI apply.** When Compact/Repair
  or applying an AI takeoff changeset fails for an unexpected reason, the
  message is a general one and the technical details go to the log.
- **The 3D view's hand cursor no longer sticks.** If a message opened, or
  the view was hidden, while you were dragging in the 3D view, the closed
  hand stayed on the cursor and the view kept redrawing until the next click.
  The drag now ends and the cursor goes back to the tool's cursor.
