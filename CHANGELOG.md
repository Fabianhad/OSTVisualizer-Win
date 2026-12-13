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
- **No internal error text in Compact/Repair or AI apply.** When Compact/Repair
  or applying an AI takeoff changeset fails for an unexpected reason, the
  message is a general one and the technical details go to the log.

## 1.4 2026-12-02

### Added

- **Filter the Projects list.** Above the Projects list, type part of a
  project name or job number, or choose an estimator or job status, to show
  only the matching projects. The filters combine, the list keeps its sort,
  and a line shows how many projects match. Press Ctrl+F to jump to Project
  Name; Escape or the X button clears a box.
- **Name imported PDF pages after the file.** Options > Preferences > Name
  imported PDF pages chooses between the page name stored in the PDF (as
  before) and the file name. With the file name, a one-page file "A101.pdf"
  becomes "A101", and the pages of a longer file become "A101 (1)",
  "A101 (2)" and so on. Only new pages are named this way.
- **Delete several items at once.** In the Bid Areas dialog, the Layers
  sidebar and the Layers dialog you can select several items (Ctrl+click,
  Shift+click) and delete them together. One confirmation names the count.
  If any selected item is in use, a message names each one and nothing is
  deleted. A layer delete that fails part way deletes nothing.

### Changed

- **Pages list opens tidy.** The Pages list now opens with only the folders
  that lead to the current page expanded, with that page in view. Folders
  you expand or collapse stay that way each time you open the list until you
  open another bid or reload; a newly selected page always has its folders
  opened. In the Annotation and View Window, clicking the page name now opens
  the list too.
- **Clearer error messages.** A failed SQL change, a change that could not be
  queued, an import of a damaged or invalid OST or OSP file and a database
  that is missing columns now show one sentence that says what happened
  instead of internal text. A local import shows the same message as the
  SQL import (no bid, invalid takeoffs, damaged file), and so does a file
  opened from the command line or by double-clicking it. Opening or creating
  a SQL Server database and a lost SQL Server connection also show a sentence
  instead of internal text; a database name that is not allowed is reported
  as an input problem.
- **Missing cover sheet paths** are shown in a red that stays readable in the
  dark theme and follows a theme change.
- **Reload from the status bar.** When "SQL: RELOAD REQUIRED" shows, click it
  to reload the SQL Server database.

### Fixed

- **Log file.** A burst of "QPainter ... Painter not active" warnings (seen
  when switching to the Takeoff tab) is now one warning a minute that says
  where the paint came from and how many were left out.
- **Area list.** Clicking the area name now opens the list, like the arrow.
- **Pages added from PDFs.** A page added because a page's image is a
  multi-page PDF now takes the page name stored in the PDF, like the Import
  button. A page name longer than 255 characters is shortened instead of
  making the cover sheet save fail, and a blank page name in the PDF falls
  back to the file name.
- **SQL Server: stuck on "SQL: SYNCING".** When a saved change could not be
  shown on one computer while the same bid was open on another, the app could
  show "A committed SQL mutation could not be projected locally." and then stay
  on "SQL: SYNCING" with editing turned off until it was closed. It now reloads
  the latest changes by itself (up to three more times, a few seconds apart),
  shows no message box for it, and if that still fails the status bar says
  "SQL: RELOAD REQUIRED". The Reload answer of the "changed in another session"
  message now always reloads; before, a second conflict during a reload left
  the bid on "SQL: CONFLICT".
- **Opening the app.** The app could not start after the tower crane update
  (a module import loop); it starts again.
- **Adjust Images.** OK closes the dialog with one click (or Enter) after a
  change; before, the first click only saved and a second click was needed.
- **Creating Access databases.** After about 16 new Access databases in one
  session, creating or opening another one failed with "Too many client
  tasks". Each creation now releases the database engine before it finishes,
  so there is no limit within a session.
- **DXF export.** When the file cannot be written (for example the folder no
  longer exists), the message now says the file could not be written, with
  the reason when it is known, instead of asking you to check that the
  selected pages have takeoffs.
