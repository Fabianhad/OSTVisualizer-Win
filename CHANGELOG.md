# Changelog

Release-facing changes to OST Visualizer, newest first.

## Unreleased

### Added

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

### Changed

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

### Fixed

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
