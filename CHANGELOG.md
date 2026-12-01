# Changelog

## Unreleased

### Added

- **Delete several items at once.** In the Bid Areas dialog, the Layers
  sidebar and the Layers dialog you can select several items (Ctrl+click,
  Shift+click) and delete them together. One confirmation names the count.
  If any selected item is in use, a message names each one and nothing is
  deleted. A layer delete that fails part way deletes nothing.

### Changed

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

### Fixed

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
