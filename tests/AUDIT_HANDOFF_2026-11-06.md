# Second-pass test audit: handoff (written 2026-11-06, refreshed 2026-11-08 after waves 7 and 8)

The audit is **not finished**. The section "resume here" says where it stands and what comes next; every other section is history and keeps the numbers of its day. Those of waves 7 and 8 were checked against `tests/quality_review.json` and `tests/quality_inventory.json` on 2026-11-08 (HEAD `50c0d98` plus the uncommitted wave-7 and wave-8 work: 14 production files, one new tool, one test helper and 65 test modules, 3 of them new); if the ledger and this file disagree, the ledger wins.

Source of truth: `tests/quality_review.json` -> `audit_2026-11-05_checkpoint` (per-module status in `modules`, `module_counts`, `owner_decisions_needed`, `production_changes`, and the sections `resolution_2026-11-06`, `wave3_2026-11-07` to `wave6_2026-11-07` and `wave8_2026-11-08`). `tests/quality_inventory.json` is regenerated with `tools/inventory_test_quality.py --discover` (on 2026-11-08: 600 modules, 18,923 defined tests; `reconciliation_wave8_2026-11-08` lists what moved).

## Smaller commit point of 2026-12-31: resume here

Everything built since `bffcbec9`, including 368, 399, 405 and 417, was checked by an agent that wrote neither the code nor the tests, except what "Awaiting Verification" names below. It was committed on the owner's order of 2026-12-31: do not commit or push again without a new order. Patches for the next answers are prepared in the working folder only (`run/ROUND8_STATE.md` there); they are not in the program. This is the only section with the current state; everything below it is history.

- **Source of truth.** `tests/quality_review.json`: `owner_answers_2026-12-24.state_table_2026-12-26` (state, evidence and what is open for every answer), entries `round8_2026-12-30` (this round: verdicts with the hashes of test and production files), `resume_2026-12-24.queue_next_2026-12-27` (order), `resume_2026-12-24.round2_defects` (defects and open points), `owner_answers_2026-12-24.by_number` (answers word for word) and a "resume here" text in every unfinished entry of `audit_2026-11-05_checkpoint.modules`.
- **Official figure.** 552 of 802 modules with 19,035 of 27,822 tests are `Verified` with matching hashes; 50 modules are Awaiting Verification, 3 are In Progress. Nothing without a check of its own counts. Strict figure, with the hashes of both the test and the production file: 461 of 802 modules with 17,709 of 27,822 tests; for the other 91 modules only the test file has a hash. Every batch report gives both figures.
- **Awaiting Verification.** 175: turned pages are inferred, not proven, until the owner's test. 251: closes with 360. 50 modules, among them `test_ui_event_coordinator`, `test_project_write_service`, `test_sql_collaboration_coordinator` and `test_network_drop` (their changed lines are checked, the whole module is not) and `test_two_session_model` (no final verdict); every unfinished entry says what is missing in its `outstanding`.
- **Finish line and new questions (owner, 2026-12-29).** The finish is (b): every answer 1 to 371 built, independently checked and Verified, and every changed module rechecked. A new question goes to the owner only if data could be lost or wrong, or if a failure shows nothing. Every other one goes on `owner_answers_2026-12-24.later_list`, numbered apart from the questions sent, is not sent before (b) and not built before (b). Word for word in `owner_answers_2026-12-24.verbatim_rule_finish_line_2026-12-29`.
- **Smaller commit point.** Contains everything built up to 368. The other queued answers stay open. Exact words: `owner_answers_2026-12-24.verbatim_order_smaller_commit_2026-12-29`; list: `queue_next_2026-12-27.00_smaller_commit_2026-12-29`.
- **Queued, in order.** 100, 327, 328, 329, 330, 331, 332, 333, 334, 335, 336, 337, 338, 341, 343, 344, 345, 346, 347, 348, 350, 352, 353, 355, 356, 357, 360, 361, 362, 364, 365, 366, 363, 369, 370, 371, 374, 375, 376, 380, 386, 392, 393, 395, 396, 398, 400, 401, 402, 403, 404, 406, 407, 408, 409, 410, 411, 412, 414, 415, 416, 418, 419, 420, 421, 422, 423, 424, 425, 426, 427, 607, 608, 609, 610. 317 is the last of 304 to 326, 134 is the very last. 100 waits for a Linux test server. Failing tests first; every answer is checked by an agent that did not write it. 380 needs its rework; 336 and 337 theirs.
- **Open questions.** None. 423 to 427 and 607 to 610 were answered on 2026-12-31, 423 (b), the others (a), word for word in `owner_answers_2026-12-24.verbatim_423_to_427_607_to_610_2026-12-31` and `by_number`. 607 is the import into a replaced project, 608 a bid with the same name and number, 609 a colleague's unseen note deleted with its page in a damaged bid, 610 overlays missing in the HTML file. 417 to 422 were answered on 2026-12-30, all (a), 417 with the corrected scope and 422 with an addition, word for word in `owner_answers_2026-12-24.verbatim_417_to_422_2026-12-30` and `by_number`. 415 and 416 were answered on 2026-12-30, (a), word for word in `owner_answers_2026-12-24.verbatim_415_416_2026-12-30` and `by_number`. 414 was answered on 2026-12-30, (a), word for word in `owner_answers_2026-12-24.verbatim_414_2026-12-30` and `by_number`. 401 to 412 were answered on 2026-12-30, all (a), word for word in `owner_answers_2026-12-24.verbatim_401_to_412_2026-12-30` and `by_number`. 400 was answered on 2026-12-30, word for word in `owner_answers_2026-12-24.verbatim_400_2026-12-30` and `by_number`. 386, 392, 395, 396, 398 and 399 were answered on 2026-12-30 (393 ordered with them), word for word in `owner_answers_2026-12-24.verbatim_386_392_395_396_398_399_2026-12-30` and `by_number`; before 392 is built the owner gets the list of name patterns. 376 was answered on 2026-12-29, word for word in `owner_answers_2026-12-24.verbatim_376_2026-12-29` and `by_number`: proving test first, correct only the formats that are wrong, tell the owner which. 374, 375 and 380 were answered on 2026-12-29 (376 and 382 ordered with them), word for word in `owner_answers_2026-12-24.verbatim_374_375_380_2026-12-29` and `by_number`. 371 was answered on 2026-12-29, word for word in `owner_answers_2026-12-24.verbatim_371_2026-12-29` and `by_number`. 370 was answered on 2026-12-29, word for word in `owner_answers_2026-12-24.verbatim_370_2026-12-29` and `by_number`. 369 was answered on 2026-12-29, word for word in `owner_answers_2026-12-24.verbatim_369_2026-12-29` and `by_number`. 368 was answered on 2026-12-29, word for word in `owner_answers_2026-12-24.verbatim_368_2026-12-29` and `by_number`. 362 to 367 were answered on 2026-12-29, word for word in `owner_answers_2026-12-24.verbatim_362_to_367_2026-12-29` and `by_number`; 367 clarifies 302 and changes nothing. 356 to 361 were answered on 2026-12-29, word for word in `owner_answers_2026-12-24.verbatim_356_to_361_2026-12-29` and `by_number`. 327 to 355 were answered on 2026-12-29, word for word in `owner_answers_2026-12-24.verbatim_327_to_355_2026-12-29` and `by_number`; 349 and 354 keep today's behavior. 304 to 326 were answered on 2026-12-28, word for word in `owner_answers_2026-12-24.verbatim_304_to_326_2026-12-28` and `by_number`. 290, 291, 295, 297, 298 and 306 keep today's behavior.
- **Waiting for the owner.** 175: turned pages against On-Screen Takeoff (180, 270; resized or angled overlays; vertical flip; flipped and turned). 257: eight text fields that are empty in `test257.mdb`. 241 and 100: a Linux test server for the SQL scripts.
- **Closed by the owner on 2026-12-28; do not ask again.** Set Scale and Adjust Images: tested in the real window, both are locked while On-Screen Takeoff is open. Native modules: the reminder to rebuild. Word for word in `owner_answers_2026-12-24.verbatim_real_window_and_native_closed_2026-12-28`.
- **Zoom is closed; do not ask the owner about it again.** Owner result of 2026-12-27, word for word in `owner_answers_2026-12-24.verbatim_zoom_closed_2026-12-27`. It covers the zoom part of 79 and 189, the page turned 270 degrees and the mirrored pages. Note: closed by owner result; proven only for the cases listed; not compared with On-Screen Takeoff: 90 or 270 degrees combined with one flip, other zoom levels. The 0.333 factor and all view code stay unchanged. The rewritten 97% test and the tests for the 16 turn and flip combinations are in `test_zoom_handler.py` and stay. The turned-page overlay is still open: inferred, not proven.
- **Next.** The queued answers in the order above; 392 together with 424 and 425. The later-list items 428 to 606 still have to be judged against the rule for new questions. When 365 and 366 are merged, check that their messages for a missing project or bid say the same as 417's (owner, 2026-12-31). The import is checked with 607. Two question candidates of 2026-12-30 (a note typed while Access layers are read again; a layer delete the queue does not take) must first be reproduced in the present program: `resume_2026-12-24.stop_2026-12-30`.
- **Last validation.** 2026-12-31, on the final state: 802 modules, 27,822 tests, 59 skipped. Reversed: no failure. Forward: one failure, a stand-in in `presentation/utils/test_uncertain_save.py`, corrected and green in both orders. `test_network_drop` alone: 131 tests, forward and reversed, no failure. Details: `latest_validation.final_2026-12-31`.
- **Working folder.** `OSTV-quality-review` in the session scratch folder holds the reports under `agents/`, the ready tests under `keep/` and the runner in `run/`. `run/guard/sitecustomize.py` refuses every folder or file at a drive root and every open of the machine's identity folder; `run/full.py f|r <n>` runs the whole suite in parts. The resume note is `run/RESUME_2026-12-30.md`; every agent left `agents/<name>/RESUME.md`.

### Answers 54 to 371, 374 to 376, 380, 382, 386, 392, 393, 395, 396, 398, 399, 400 to 412, 414 to 422 and C1 to C6

A partly finished answer has the state of its least finished part.

| State | Count | Answers |
| --- | --- | --- |
| built and checked | 256 | 54, 55, 56, 57, 58, 59, 60, 61, 62, 63, 64, 65, 66, 67, 68, 69, 70, 71, 72, 73, 74, 75, 76, 77, 78, 79, 80, 81, 82, 83, 84, 85, 86, 87, 88, 89, 90, 91, 92, 93, 94, 95, 96, 97, 98, 99, 101, 102, 103, 104, 105, 106, 107, 108, 109, 110, 111, 112, 113, 114, 115, 116, 117, 118, 119, 120, 121, 122, 123, 124, 125, 126, 127, 128, 129, 130, 131, 132, 133, 135, 136, 137, 138, 139, 140, 141, 142, 143, 144, 145, 146, 147, 148, 149, 150, 151, 152, 153, 154, 155, 156, 157, 158, 159, 160, 161, 162, 163, 164, 165, 166, 167, 168, 169, 170, 171, 172, 173, 174, 176, 177, 178, 179, 180, 181, 182, 183, 184, 185, 186, 187, 188, 189, 190, 191, 192, 193, 194, 195, 196, 197, 198, 199, 200, 201, 202, 203, 204, 205, 206, 207, 208, 209, 210, 213, 214, 215, 216, 217, 218, 219, 220, 221, 222, 223, 224, 225, 226, 227, 228, 229, 230, 231, 232, 233, 234, 235, 236, 237, 241, 242, 245, 246, 247, 248, 249, 250, 252, 253, 255, 256, 257, 258, 259, 260, 261, 262, 263, 264, 265, 266, 268, 270, 271, 272, 273, 274, 276, 277, 278, 279, 281, 282, 283, 284, 285, 286, 287, 288, 289, 292, 293, 294, 296, 299, 300, 301, 302, 303, 304, 305, 307, 308, 309, 310, 311, 312, 313, 314, 315, 316, 318, 319, 320, 321, 322, 324, 325, 326, 339, 340, 342, 358, 359, 382, C5 |
| Awaiting Verification | 3 | 175, 251, 368 |
| queued | 71 | 100, 134, 317, 327, 328, 329, 330, 331, 332, 333, 334, 335, 336, 337, 338, 341, 343, 344, 345, 346, 347, 348, 350, 352, 353, 355, 356, 357, 360, 361, 362, 363, 364, 365, 366, 369, 370, 371, 374, 375, 376, 380, 386, 392, 393, 395, 396, 398, 399, 400, 401, 402, 403, 404, 405, 406, 407, 408, 409, 410, 411, 412, 414, 415, 416, 417, 418, 419, 420, 421, 422 |
| decision only, nothing to build | 28 | 211, 212, 238, 239, 240, 243, 244, 254, 267, 269, 275, 280, 290, 291, 295, 297, 298, 306, 323, 349, 351, 354, 367, C1, C2, C3, C4, C6 |

## Continuation of 2026-12-24 and 2026-12-25 (older)

The round ended in the night of 2026-12-25 to 2026-12-26 with one commit that holds all the work since `bd4629c3`. Nothing runs. This section replaces the order in the next one.

- **Source of truth.** `tests/quality_review.json`: `resume_2026-12-24.queue_after_the_commit` (the next work), `resume_2026-12-24.checker_results_entered_2026-12-25` (what was entered as Verified on 2026-12-25, what was refused and why), `owner_answers_2026-12-24` (answers word for word and the table of states) and a "resume here" text in every unfinished entry of `audit_2026-11-05_checkpoint.modules`.
- **Official figure.** 311 modules with 9,735 tests are `Verified` with matching hashes; 99 modules await an independent check, 80 are In Progress.
- **Last validation.** Full suite forward and reversed, 25,450 tests each, no failure; ten real-window modules OK. The first reversed run crashed because a test left widgets to be deleted by a worker thread; fixed in the test. Other tests have the same weakness: `queue_after_the_commit.widgets_left_to_a_worker_collection_2026-12-26`. Details: `latest_validation.checkpoint_commit_2026-12-26`.
- **Order.** First `queue_after_the_commit.top_of_the_queue_2026-12-26`: the two closing defects, then the three owner answers of 2026-12-26 (Close Anyway, existing client login, nothing will reconnect), then answer 203 and the license that was accepted but cannot be stored, then `queue_after_the_commit.removals_2026-12-26` (owner answers to the backward-compatibility review: 1.1, 3.9, 3.15, 3.18 and, under a condition, 2.7), then the test clean-up in seven files.
  0. Then: the main window tells a page scale refused by a bid lock; the file of pending SQL operations waits for a short lock (answer 67); a failed SQL read of the layers must not give an empty editable list; a late refusal of an old license check.
  1. Closing: the test checks in `queue_after_the_commit.closing_checks_2026-12-25`.
  2. Answers 188 and 195 to 202, then 174 with the addition to 153.
  3. Independent checks of everything marked Awaiting Verification. Undo and Redo: include delete, undo, delete, undo, redo on an Access file.
  4. Ready tests: `saved_files_missing_tests`, `zoom_handler_missing_tests` and `zoom_97_percent_test` of the queue; the guard gaps; the export defects.
  5. The remaining groups B2 to B12, the KEEP pins and the second passes. Answer 134 last; the owner will decide it.
- **Waiting for the owner (then).** 80, answered since, and 175. The zoom part of 79 and 189 is closed: see `owner_answers_2026-12-24.zoom_closed_2026-12-27`.
- **Seen in the real window (owner, 2026-12-28).** Set Scale and Adjust Images stay locked while On-Screen Takeoff runs.
- **Native modules (closed by the owner, 2026-12-28).** The C++ sources of `ost_geometry`, `ost_dxf` and `ost_pdf` changed; rebuild after pulling.
- **Working folder and runner.** One folder for everything outside the repository, `OSTV-quality-review` in the session scratch folder, at most 3 GB, used by its real path; no drive mapping (Q: is gone, do not recreate it). Use the runner in its `run` folder, not an older copy: `SystemDrive` points into the sandbox and every write outside it is refused. Fixed there: leftovers whose names end in a dot or a space are deleted, and a refused temp file is no longer retried almost without end. Limit: native code and child programs are not covered by the block. Details: `working_folder_rules`.
- **Repo copies.** The copies named in the notes ("copy s1" and so on) were deleted; `copies-record` in the working folder holds their changed files.
- **OSP importer.** The test sweep of 2026-12-25 (434 mutants, 417 killed, 1 timeout) left 16 survivors, recorded as unclassified in the module's entry. Earlier sweeps ran on a mapped drive and are not strictly comparable.

## Answers 54 to 203 and C1 to C6: state on 2026-12-25, before the commit

Ledger: `owner_answers_2026-12-24.state_table_2026-12-25` (task, note and place of the exact words for each). Queued means not built, or a named part not built. T = 170, W = 162, X = 175, Y = 176, Z = 177. Question 203 was answered on 2026-12-26 and is queued.

| State | Count | Answers |
| --- | --- | --- |
| built and checked | 37 | 56, 57, 59, 61, 62, 71, 89, 90, 92, 98, 103, 114, 115, 116, 118, 122, 123, 124, 125, 126, 127, 128, 132, 133, 135, 139, 146, 147, 148, 149, 151, 157, 161, 166, 170, 180, 185 |
| built, not checked | 81 | 54, 55, 58, 60, 63, 64, 65, 67, 70, 72, 73, 74, 75, 76, 77, 78, 79, 81, 82, 85, 86, 87, 88, 96, 97, 101, 102, 104, 107, 110, 117, 119, 120, 129, 130, 131, 136, 137, 138, 140, 141, 142, 143, 144, 145, 150, 152, 153, 154, 155, 156, 158, 159, 160, 162, 163, 164, 165, 167, 168, 169, 171, 172, 173, 176, 177, 178, 179, 181, 182, 183, 184, 186, 187, 189, 190, 191, 192, 193, 194, C5 |
| queued | 31 | 66, 68, 69, 83, 84, 91, 93, 94, 95, 99, 100, 105, 106, 108, 109, 111, 112, 113, 121, 134, 174, 188, 195, 196, 197, 198, 199, 200, 201, 202, 203 |
| blocked | 2 | 80, 175 |
| decision only, nothing to build | 5 | C1, C2, C3, C4, C6 |

## Continuous round of 2026-12-23 and 2026-12-24 (older)

The owner stopped the round on 2026-12-24 for one commit. Nothing runs. The sections below are older.

- **Source of truth.** `tests/quality_review.json`: `resume_2026-12-24` (order of the queued work), `owner_answers_2026-12-24` (answers 54 to 151 word for word, and one task per group with its state), `owner_questions_2026-12-24`, and a "resume here" text in every unfinished entry of `audit_2026-11-05_checkpoint.modules`.
- **Official figure.** A module counts only when it is `Verified` and the sha256 of the test and production files (LF line ends) match. Figure after this round: see `latest_validation.round_2026-12-23_test_quality_continuous.official_figure`.
- **First: separate checks of work that is built but not checked.** B2 (status notices), D1 (new Access connection for every save), D3 (AI regions, answers 144 and 145), the settings file work (B1, C4), the fixes made on 2026-12-24 after the checks of A55 and A58, and answers 150 and 151 (built on 2026-12-24).
- **Then, in this order.** D2 (143, 137, 142, 141), D4 (136, 140), B5 with D5 (139, 146, 147, 148), the rest of B2 (closing a single file offers Reload), the open defects of A55 and A58, the missing tests, B3, B4, B6, B8 with 138, B9 with C2, B10, B11, B12, C3, the pins of KEEP, the whole second passes marked In Progress, and C9 (answer 134) last.
- **Waiting for the owner.** 79 and 80 (a test in On-Screen Takeoff).
- **Rules that stay.** Author and verifier are separate; a production defect gets a failing test first; every wait for a file in use stays a fraction of a second in total; no payload in a log; no database schema change.

## Wave 13 (2026-12-15, older)

The ledger section `audit_2026-11-05_checkpoint.wave13_2026-12-15` supersedes the counts in the wave-12 section and below.

- **Stale modules cleared.** V13a-V13d re-verified the 50 `Verified, stale` modules against everything that changed since `a2dd7c94` (ruff and feature commits): diff review, per-test notes for the tests added since, scoped sweeps of the changed production code, and a run of each module. 39 passed as they were; 11 had real gaps (refusal and success paths of `project_write_service`, two `test_server` checks a commit had made unable to fail, the condition-folder cycle guard, the OSP and PDF exporter error and picture-base branches, the status-bar Reload and tower-crane state in `ui_event_coordinator`, the page-combo folder expansion, three `**options` keys, a drain log in Open Files) and a duplicate test. A13a and A13b closed them; V13e and V13f verified the fixes.
- **Counts now:** Verified 127, Awaiting Verification 5, In Progress 12, Blocked 18, Partial 2, merged 3.
- **First-pass notes.** 4,520 defined tests still have no first-pass note in `modules.<path>.reviewed_tests` (tests added by feature commits without a ledger note); this predates waves 12-13.
- **Next.** The 12 In Progress modules (the integration modules, the corpus tools, `plan_view/test_view.py`, the MDB operations), then the Awaiting Verification and Partial ones, then the list under "Where the next round starts".

## Wave 12 (2026-12-15, older)

The ledger section `audit_2026-11-05_checkpoint.wave12_2026-12-15` and `drift_2026-12-15` supersede the counts below.

- **Drift.** Every one of the 115 modules that were Verified on 2026-11-08 changed afterwards (the ruff rounds and feature commits). V12c re-verified the 65 changed only by the four ruff commits (`8d628058`, `4fc0681f`, `6ee4760c`, `1adb24bb`): 61 by diff review, test runs and scoped sweeps; 4 had real gaps (legend_position storage checks, the AI tool option objects, two log tracebacks, a pattern-renderer epsilon), closed by A12c and verified by V12d. The other 50, also touched by feature commits, have the status `Verified, stale` and need a diff re-verification; the list is `drift_2026-12-15.with_feature_commits`.
- **Audited.** 12 In Progress modules (the A7 domain/DTO/builder modules with pending V7 notes, plus `test_collaboration_dtos`) were re-audited by A12a/A12b and verified by V12a/V12b, with per-test notes in `modules.<path>.second_pass`.
- **Counts now:** Verified 77, Verified (stale) 50, Awaiting Verification 5, In Progress 12, Blocked 18, Partial 2, merged 3.
- **StrEnum.** `4fc0681f` moved 26 enums from `(str, Enum)` to `StrEnum`; A12c and V12d found no stored, transmitted or hashed output that changed (HWID, activation identity and machine identity use `.value`).
- **Harness.** The sweeps used a new in-memory harness (more operators than in 2026-11, so the totals are not comparable); recreate it from the rules in "Running sweeps safely".
- **Next.** The 50 stale modules (diff re-verification); the 12 remaining In Progress modules (the integration modules, the corpus tools, `plan_view/test_view.py`, the MDB operations); then the list under "Where the next round starts".

## The rule that governs the numbers

A module counts as second-passed **only** if its status is `Verified`: a verifier agent separate from the auditor re-inspected the diff, re-ran the tests, reproduced the mutation results and re-argued every survivor, and the module has not changed since. `Awaiting Verification`, `In Progress`, `Blocked`, `Partial` and `Verification Failed` are not second-passed. Never let an auditor approve its own work. The percentages below count every method of a Verified module (as the earlier waves did), including first-pass tests the second pass did not touch; per-test notes were not recorded for waves 7 and 8, so the inventory's per-method `second_pass_status` (6,501 reviewed) did not move and the module status is the authority.

## Where things stood on 2026-11-08 (ledger `module_counts`, 167 tracked modules)

| Status | Modules | Before waves 7/8 |
| --- | --- | --- |
| Verified | 115 | 48 |
| Awaiting Verification | 5 | 60 |
| In Progress | 24 | 24 |
| Blocked | 18 | 18 |
| Partial | 2 | 1 |
| Verification Failed | 0 | 9 |
| Merged into another module | 3 | 3 |

Verified: **115 of 600 inventory modules (19.2 percent) and 6,542 of 18,923 tests (34.6 percent)**, against 48 of 597 modules (8.0 percent) and 2,235 of 17,965 tests (12.4 percent) at the start of wave 7. Four ledger entries are new (`test_cover_sheet`, `test_elevation_text`, `tests/helpers/test_import_workflow`, `tests/tools/test_check_stray_folders`).

- **Wave 7 (2026-11-07 to 11-08)**: independent verifiers re-ran the sweeps of the wave-3 to wave-6 modules. Every module of the earlier Awaiting Verification, Verification Failed and wave-4/5/6 lists that was in scope is now Verified (57 modules; the full list, with the modules of wave 8, is `wave8_2026-11-08.verified`), among them eight of the nine former Verification Failed modules (`ai_changeset_store`, `ai_takeoff_tokens`, `bridge_client`, `registry`, `main`, `output_artifacts`, `proxy`, `composite_renderer`); the ninth, `ai_takeoff_bridge`, was verified after its rework in wave 8.
- **Wave 8 (2026-11-08)**: fixers closed the verifier findings and the owner decisions with a failing test first (`production_changes.wave8_2026-11-08`: 14 production files, the new `tools/check_stray_folders.py`, the `FakeOspCab` guard); verifiers re-checked and approved every production change. Modules verified in wave 8 (most after rework): `test_database_maintenance`, `test_mdb_writer`, `sql/test_writer`, `test_database_creator`, `test_ai_takeoff_bridge`, `test_osp_importer`, `test_ost_importer`, `tests/helpers/test_import_workflow`, `test_import_operations`, `test_annotation_operations`, `domain/entities/test_layer`, `test_registry`, `test_overlay_rect`, `test_progress_dialog`, the three orchestrator modules and `tests/tools/test_check_stray_folders`.
- No module needed the "Awaiting Verification (wave-8 additions)" downgrade: every changed test file has a recorded verdict (checked against `git status` and the inventory sha256 values). Four modules differ in sha256 from the previous inventory with no test change (`test_uom_service`, `test_bid_data_reader`, `test_condition_folder_operations`, `test_project_operations`: formatting only).

### Open modules (7), left open by owner decision (reduced scope)

- **Partial, `infrastructure/mdb/test_connection_manager` (137 tests)**: widening the two eviction `close()` guards (`connection_manager` L213 and L239, `pyodbc.Error` -> `Exception`) survives; that is the owner-pending behaviour (a non-driver exception from `conn.close()` during eviction replaces an in-flight interrupt; data safe). Also unclassified, pre-existing and untouched: L78 (default argument), L110, L115 (keep operand 1) and L241 (const 0 -> -1). The production fix (wrapper, manager, SQL writer) is Approved.
- **Partial, `domain/services/test_ai_planar_regions` (246 tests)**: V1d round 2 found two real gaps, `_runs_along_an_edge` const 0.0 -> -1.0 (anti-parallel closing edge at unit scale) and `_VertexIndex._cell` const 1 -> 0 (low). `SmallScaleGapClosingTests` and `VertexIndexTieTests` were added afterwards to close them and have no independent verification. The tie rule (last vertex wins) is pinned by `PlanarTieRuleTests` and `VertexIndexTieTests`; AGENTS.md M2.3 now states the code's rule.
- **Awaiting Verification, `application/services/test_ai_takeoff_proposal_service` (297 tests)**: V2h round 2 was interim (stopped): the full sweep of the final file is clean (2,346 mutants, 2,272 killed, 65 survivors) but the operator, constant and default sweeps and the probes were not re-run, so four round-1 gaps are not mutation-confirmed killed (`_touches_box` y orientation, L437 text centre, L712 gap order, L1382 cap hint, plus L1614/L1615). Seven timeouts were argued, not re-run.
- **Awaiting Verification, `presentation/test_main_window` (343 tests)**: A3m only (2,825 mutants, 12 survivors argued equivalent); no verifier. Open question on the `bool()` coercion of four sidebar/status setters.
- **Awaiting Verification, `infrastructure/mdb/test_raw_bid_integrity` (118 tests)**: one real gap open, L408 keep operand 0 (a duplicate UID with a self-parent row plus a null-parent twin); the 3,868-mutant sweep was not re-run on the final file.
- **Awaiting Verification, `presentation/managers/test_deferred_persistence_manager` (216 tests, unchanged)**: A3l stopped early; the supplementary sweep (1,007 mutants) stopped at 300 with 40 survivors unanalysed, 121 hand mutants and the multi-seed sweep not run, four hang-only mutants have no assertion-based kill.
- **Awaiting Verification, `presentation/handlers/test_plan_view_action_handler` (590 tests, unchanged)**: A3n stopped early; 237 survivors in 67 functions are not classified (likely real gaps: warning text at L3486-3487, history keys and kind strings, error messages, `_execute_local_plan_properties` text/style branches, deepcopy deletions).

Other statuses are as in the earlier handoff: **Blocked (18)** (`bid_operations`, `condition_operations`, `settings_operations`, 11 native PDF integration modules, 3 PDF renderer modules, `ai_takeoff_pdf_source`), **In Progress (24)** (including `plan_view/test_view.py` with 1,085 tests, `page_operations`, `takeoff_operations`, `ost_exporter`, the corpus tool modules), and about 430 inventory modules with only the 2026-10-01 first-pass review (and some of the 2026-10 targeted second passes).

## Owner questions of wave 8 (18, state of 2026-11-08, full text in `wave8_2026-11-08.owner_questions_open`)

1. Bridge worker-thread `SystemExit` (`_run_worker_job`): no `_job_finished`, no reply, the slot stays unreleased.
2. Bridge test-teardown deadlock hygiene (`handle.Close()` while a helper blocks in `ReadFile`; an additive `CancelIoEx` fix exists).
3. `overlay_units_per_sheet_inch` leaks `OverflowError` for huge scale factors.
4. `full_page_overlay_rect` with a `None` or non-numeric page dimension (pinned as a characterisation).
5. Maintenance work folder deleted after a successful rename-back (kept and pinned).
6. `MdbWriter` catches any `BaseException` (manager and SQL writer were aligned up, not narrowed).
7. `import_operations._convert_access_value`: `OverflowError` from an absurd datetime text propagates (characterisation).
8. Padded or float uids accepted by annotation position saves (characterisation).
9. Manager `conn.close()` non-driver error during eviction (decides `test_connection_manager`).
10. Orchestrators: unguarded non-blocking calls (`is_alive`, logger), a raising logger, an interrupt after the OS thread started.
11. Pre-existing: a failing `request_callback` leaves `_operation_in_progress` True.
12. A second Windows instance overwrites the bridge token file.
13. OSP names ending in a dot or space are now rejected.
14. OSP superscript device names and `CONIN$`/`CONOUT$` are rejected (the module's own table).
15. `Path.resolve()` maps a subst drive to its real folder (see "Running sweeps safely").
16. `check_stray_folders` state version 1: an older state is rejected.
17. `test_main_window`: the `bool()` coercion of the sidebar/status setters.
18. `deferred_persistence_manager` L698 mutants (unreachable only if a database never converts between SQL and MDB).

Decisions already taken (ledger `owner_decisions_taken`): the planar tie rule, OSP reserved names, the interrupt policy, a too-long configured path in `file_state.json` is ignored, the `test_layer` fixture change, the `None`-overlay `TypeError` in `render_composite_frame` left alone, and the test-hygiene rules below.

## Running sweeps safely (the stray-folder lesson)

All three folders that appeared under `C:\` (`T`, `outside`, `OSTVTemp`) were side effects of in-memory mutants of `osp_importer` exercised by `test_osp_importer` with the real working folder and TEMP and literal `C:\` fixtures; there is no production defect. An empty `C:\OSTVTemp` from 11-08 12:05 is still on the owner's disk (the stray tool does not fail on an old untouched copy). Rules (also in `AGENTS.md`, "Stray-folder check" and "Mutation sweeps and probes"):

1. Never run a sweep or a probe with the repository as working folder or with the real TEMP. Since 2026-12-25 every sweep runs in the working folder `OSTV-quality-review` without a drive mapping, with the runner described under "Working folder and runner" above; the rule is in `AGENTS.md`, "Mutation sweeps and probes". The older runner of this audit (`w7/runner/sandbox_run.py`) mapped its sandbox with `subst`; do not rebuild it.
2. Older sweeps of the OSP importer ran on a `subst` drive, where path-equality tests can fail: three OSP tests were rewritten to compare resolved paths, and 13 tests of `tests/mcp_server/test_registry.py` failed only there. This no longer applies without a mapping.
3. Tests never use literal `C:\` names for hostile paths: derive them from the test's own folder with `hostile_cab_member_names(outside_dir, extract_root)`; `FakeOspCab` raises `AssertionError` instead of writing outside its output folder.
4. Before and after every full suite run or sweep: `python tools\check_stray_folders.py snapshot --state <file>` and `python tools\check_stray_folders.py compare --state <same file>` (the file outside the repo and outside any drive root; exit 1 = findings, exit 2 = tool error; one stderr warning past 20,000 entries).
5. A harness that imports the repo package must still chdir to a sandbox; `ost_visualizer/**/__pycache__` folders are git-ignored but must not be created by agents (`PYTHONDONTWRITEBYTECODE=1`).

## Test quality review, phase 1 (2026-12-22)

- Official figure: 133 Verified modules, all with test and production file unchanged since their verdict. The hashes (LF text) are in `phase1_2026-12-22` of each re-verified module.
- Re-verified: the 28 Verified modules that had changed. Closed: `test_ai_planar_regions`, `test_connection_manager`, `test_page_operations`, `test_takeoff_operations`, `test_hierarchy_reader`, `test_ost_exporter`.
- Still open: 5 Awaiting Verification, 8 In Progress and 18 Blocked. `test_main_window` waits for question 17 and `test_deferred_persistence_manager` for question 18.
- New owner decisions: what an OST export does with characters that XML forbids, and with tabs (`known_defects_2026-12-22` of `test_ost_exporter`).

## Test quality review, continuous round (2026-12-22, stopped by the owner)

Older. The ledger section is `audit_2026-11-05_checkpoint.continuous_2026-12-22`.

- Official figure: 135 Verified modules, all with test and production file unchanged since their verdict (133 before the round).
- Closed: `test_raw_bid_integrity`, `test_pdf_elevation_callout`, `test_pdf_physical_geometry`, `test_pdf_annotation_captions`.
- Reopened: `test_project_write_service` and `test_ui_event_coordinator` changed with the condition delete dialog; only that difference needs a verifier.
- Open: 15 Awaiting Verification, 12 In Progress, 2 Blocked. Each has its next step in `modules.<path>.outstanding`, starting with "resume here". For the modules a verifier sent back, the gaps are in `continuous_unverified_2026-12-22.rework_verdict`.
- Partial sweeps of stopped agents were discarded. Start those sweeps again.
- Decided by the owner: deleting conditions stays refused on an Access file with a partial labor or takeoff schema (`owner_decision_2026-12-22` of `test_condition_operations`). Opening an old file does not upgrade its schema.
- Still to decide: `owner_questions` of the section (39 questions). Suspected defects nobody confirmed: `stopped.suspected_defects_not_confirmed`.
- Next: write the tests for the modules sent back, then verify every Awaiting Verification module with a new agent, then audit `test_input_handler`, `test_drag_handler`, `test_annotation_renderer`, the first half of `test_main_window` and the four small integration modules.

## Where the next round started (2026-11-08, older)

1. **Decide the owner questions** above; questions 9 (manager `close()` guards) and 17/18 unblock modules directly.
2. **Close the seven open modules**: have a verifier confirm the two planar killers (`SmallScaleGapClosingTests`, `VertexIndexTieTests`); pin or fix the manager eviction guards, then re-verify `test_connection_manager`; finish V2h for `test_ai_takeoff_proposal_service` (operator sweep of 277, constants 36, defaults 14, the probes, the four gaps); write the L408 test for `test_raw_bid_integrity` and verify; classify the 237 survivors of `test_plan_view_action_handler` and the 40 of `test_deferred_persistence_manager`, then verify both; verify `test_main_window`.
3. **Split the Blocked and large In Progress modules** (`bid_operations`, `settings_operations`, `condition_operations`, `page_operations`, `takeoff_operations`, `plan_view/test_view.py`) into several agents each; build `ost_pdf`/`ost_pdf_writer` before the PDF modules.
4. The AI modules never reached (`not_started.other` in the ledger) and the 15 PDF modules of `not_started.A6b`.
5. Commit the waves 7 and 8 (nothing is committed): run the full suite first (`QT_QPA_PLATFORM=offscreen .\venv\Scripts\python.exe -X faulthandler -m unittest discover -s tests -t .`, about 8 minutes) between the stray-tool snapshot and compare, compare with `wave3_2026-11-07.validation`, and regenerate the inventory.

## Production changes since the checkpoint

Recorded in the ledger under `production_changes` (`resolution_2026-11-06`, `wave3_2026-11-07` to `wave6_2026-11-07`, `wave8_2026-11-08`). The wave-8 changes were each proven by a failing test and approved by an independent verifier (V9a, V9b, V8c, V2f, V3h, V9c, V9d, V10); the earlier waves' fixes are approved only where the ledger names a verifier.

## Audit evidence not retained

`tests/_audit_progress/` (agent and verifier reports, per-test notes, survivor dispositions, killer-test drafts, harness copies), `tests/_audit_backup_2026-11-05/`, `_audit_snapshots/` and the `base_ai.json.cov` / `base_tk.json.cov` files no longer exist. The owner deleted them on 2026-11-06; none was ever in git and none is recoverable. Do not look for them. The reports of waves 7 and 8 lived in the coordinator's session scratch folder outside the repository and are likewise not part of the repository. The ledger keeps the conclusions it records (module statuses, mutation totals, remaining gaps, owner decisions and questions, the resolution sections). Modules that are not `Verified` must be re-audited, not resumed from reports.

## How to resume on another computer

1. `git pull` branch `main`. Create the venv and build the native extensions as described in `AGENTS.md` (the `.pyd` files are git-ignored and must be rebuilt per machine).
2. Work from the ledger only.
3. Run the suite and compare with `wave4_2026-11-07` / `wave3_2026-11-07.validation` in the ledger: `QT_QPA_PLATFORM=offscreen .\venv\Scripts\python.exe -X faulthandler -m unittest discover -s tests -t .` (about 8 minutes; 44 tests are skipped for environment reasons, plus one symlink test in `test_check_stray_folders` and the six `FullSizeSeededSegmentCapTests` without `OSTV_SLOW_TESTS`). Compare discovery with `.\venv\Scripts\python.exe tools\inventory_test_quality.py --discover --output <file>`.
4. New test files must mirror a production module (`tests.architecture.test_test_layout`; `tests/helpers/test_X.py` is allowed when `tests/helpers/X.py` exists); put scripts and scratch output outside the repository (`tests/` is not a scratch folder) and run Python with `PYTHONDONTWRITEBYTECODE=1`.
5. Tests that create Access databases do it in a child process (in-process creation exhausts DAO client tasks); gate them with `tests.helpers.mdb.schema_support._access_available()`.
6. Keep every ledger entry honest: set `Verified` only after separate-agent approval, merge verified per-test notes into the module entry at the end, regenerate the inventory, and keep both ledgers' CRLF line endings.
