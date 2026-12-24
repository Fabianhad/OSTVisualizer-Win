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
- **Shared databases: no lost or overwritten changes.** Quick changes to the same
  item are all saved. Changes that wait for a lost connection survive a restart,
  are sent in order and never go over a newer change of another user. If another
  program holds the file with these changes when the app starts, the app says so
  and loads them with your next change. The app no longer hangs when you edit
  while the connection is down.
- **Page scale changed at the same time.** Items that are moved, placed or pasted
  while a page scale change is being saved are stored where they were drawn.
- **Refused changes and Undo.** When a change cannot be saved, the item goes back
  to its stored value, and Undo no longer brings back a value that was never
  saved.
- **Access databases use current data.** A save now sees what other programs
  stored a moment ago. Set Scale no longer converts with an old scale, and new
  bids and conditions no longer repeat a number.
- **Items in use cannot be deleted.** This now also holds when someone starts to
  use the item just before the delete, and for employees with a role in a bid. The
  message says what uses the item.
- **Cover Sheet.** It saves only the fields you changed, stays open with
  everything you typed when a save fails or its edit lock is lost, and says when
  the bid is locked. A page folder needs a name.
- **Errors that were silent.** Failed changes to bids, projects, job statuses, pay
  classes, condition types, employees and bid areas now show a message.
- **Turned and mirrored pages.** Notes, view names and dimension labels are
  readable and in the right place, on the plan and in the PDF. Dragging the rotate
  handle and Rotate Takeoff Left and Right follow the screen.
- **Resizing turned shapes.** Turned notes, ovals, rectangles and highlights keep
  their rotation, and the opposite corner stays in place.
- **Dragging and backouts.** Escape cancels a move or resize that is still being
  dragged. Backouts can reach every edge of their area, and a cancelled drag
  leaves no corner behind.
- **PDF export.** Accents and the euro sign are written correctly, highlights are
  drawn under the takeoffs, and marks with invalid values are left out with a
  warning instead of damaging the file.
- **OST and OSP export.** You are told how many items were left out and why, and
  characters the file cannot store are removed so it can be opened again.
- **AI takeoff.** Unusual or unclear drawing scales are asked for instead of
  guessed, outlines that touch themselves are refused, and pages that do not exist
  are reported.

### Changed

- **Messages in the status bar.** The message that a change was not saved stays
  until you click it, and one about a change dropped because of another user is
  shown beside any status. A plan edit refused because the bid was just locked now
  says so. Long messages are shortened, with the full text in the
  tooltip.
- **Closing while a reload is needed.** The program says so and offers Reload.
- **AI takeoff review.** A region without a gap check must be confirmed before
  Accept, and a proposal is refused when its drawing file was replaced meanwhile.
