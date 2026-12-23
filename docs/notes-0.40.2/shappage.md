# Shaper list: short list and "Show all shapers" (0.40.2, helper `shappage`)

The page side of the new shaper recommendation. The Python side is `shapfit`'s
(docs/notes-0.40.2/shapfit.md).

## What changed for the user (for the README)

* **The Input shaper tab and the "Change the input shaper" dialog start with a
  short list**: up to three rows per axis, named **Recommended**, **More
  robust** and **Reaches your max_accel** (the last only when the recommended
  row does not reach it). Each row says in a line why it is offered.
* **Recommended is selected for you.** It is never ZV, SMOOTH_ZV, ZVD,
  SMOOTH_ZVD_EI or SMOOTH_SI.
* When the recommended row does not reach the printer's max_accel, one sentence
  under the table says so (the analysis writes it; it replaces the older
  "keeps smoothing acceptable only up to…" warning for that row).
* When the firmware's own pick is another shaper, one line names it:
  "Klipper's own pick: EI 83.0 Hz". If that pick is one of the three rows the
  line says which ("the row “More robust” above"); if not, it has a link "see
  all shapers".
* **Show all shapers / Show fewer** opens the full list: the same rows as
  before 0.40.2 (the firmware's choice, by acceleration, by shaper type) under
  the heading "MotionCal's recommendation" for the three. One button for both
  axes in the dialog, one on the tab; the page remembers the choice.
* Types that are not recommended carry an **amber note** in the full list.
  They can still be chosen, sent, saved and put on a tower.
* A row chosen, or ticked for the tower, in the full list **stays in view
  after "Show fewer"**, under its own group heading (on the tab: "Your choice
  from the full list").
* Tower ticks, the green "This will be sent" box, Not now / Use now / Save
  work the same for every row and survive the toggle.
* **Results made before 0.40.2** look as they did: the whole list, no toggle.
  Only the starting row changed: it is no longer a ZV kind while another row
  exists.
* Help: the info icon beside the toggle, and the tab's "About this tab" card,
  explain the order (MZV, EI, the hump shapers), why ZV is not recommended and
  where it still is, Kalico's smooth versions and what "max accel" means, and
  name the sources (Klipper's documentation, Kalico's documentation, community
  experience collected by Reth; no wording copied).

## Decisions

* All dialog rows stay in the page; the short list hides rows by a class
  (`shhide`). The tower hangs its tick boxes on the rows once, so nothing of
  the tower had to change.
* The tower's tick buttons stop their click from travelling up, so a
  capture-phase click listener on `#shRows` re-runs `shVis` after every click.
* One stored setting for tab and dialog: localStorage `motioncal.shaperAll`
  ("1"/"0"), read and written in try/catch.
* The names of the three rows come from `role`, not from `label`.
* The "also:" line of a row shows on the tab in the full list only.

## Edits to shared files

**web/index.html** (Edit tool only; `node --check` on the extracted script
passes):

* CSS after `.shlist td.mark`: `.shlist.simple`, `.shlist tr.shhide`,
  `.shwhy`, `.shcau`, `.shviewbar`, `.shrecnote`, `.shrecnote button.shlink`.
* Dialog markup: `<div id="shView"></div>` between `#shRun` and `#shRows`.
* Near `shOptions`: `SH_NEVER`, `SH_ROLE`, `shAll`, `shAllSet`, `shNever`,
  `shHasRec`, `SH_HELP`, `shRowName`, `shGrpNames`, `shRowCell`, `shFwLine`,
  `shFwMain`; `shDefault` rewritten (recommended row; old results: the old
  rule, then never a ZV kind).
* `renderShaper`: button `#shAllTab`; rows filtered by tier; `data-tier` on
  rows; the two lines under the table (`data-shrectext`, `data-shfw`).
* `SHGRP` now calls `shGrpNames`.
* New `shVis(st)`; `shDlgRefresh` calls it and uses `recommend.text` for the
  recommended row.
* `offerShaper`: `rec` flag per axis, `data-shgrp` on heading rows,
  `data-tier` / `data-grp` on rows, the firmware line, the view bar in
  `#shView`.
* One top-level line: the capture-phase click listener on `#shRows`.
* Help: `FH.sh_list`; the "The table" paragraph of `HELP.sh_axis` rewritten,
  followed by `SH_HELP`.
* Nothing inside the tower block or another helper's block.

**test/web/run_all.py**: one unit added, `U("mock", [T("shaper_view", args=("{data}",))])`.

**New: test/web/shaper_view.py.** Writes three runs into its own copy of the
mock printer's data (stock Klipper, a Kalico run shaped like the real Kalico printer's with
max_accel 20000, a result from before 0.40.2) and checks tab and dialog.
With `MC_SHAPER_REAL=results.json[,results.json]` it also loads results the
real analysis wrote and checks them against their own `options` / `recommend`.

## Mock data and the real `options()`

* The three runs in the test are **hand-built to the interface**, not
  regenerated. They are kept because they hold cases the mock recording does
  not give (max_accel not reached, ZV as "best that allows", a firmware pick
  outside the short list).
* The real code was run end to end: `tools/motioncal_report.py` on a copy of
  mock run 20261218-090000, once with stock Klipper's source and once with
  Kalico's (/tmp/build0402/shappage/real/s and /k). Its output has the keys
  the page expects (`tier`, `role`, `why`, `caution`, group "recommended",
  `recommend.id`, `.text`, `.reaches_accel`, `.firmware_pick`), plus
  `robust_id` and `max_accel_id`, which the page does not use.
* Both real results were loaded in the page through `MC_SHAPER_REAL` and pass
  (32 more checks); screenshots `real0_*`, `real1_*` looked at.
* That run changed one thing in the page: in real results the firmware's pick
  is often the row "More robust" itself, so the firmware line now says so.

## Tested

* `python3 test/web/run_all.py --only shaper_view,shaper_save,tower_view,flows,help_view,themes --jobs 2`
  with `MC_SHAPER_REAL` set to the two real results:
  * default theme: 10 passed, 0 failed (shaper_view 109 checks, 32 of them on the real results)
  * `--theme machined`: 10 passed, 0 failed
  * `--theme clean`: 10 passed, 0 failed
* `themes` failed earlier for an outside reason (the extruder mock, while
  another helper was changing `exp_extruder.current_steps`); it passes now.
* `shaper_save`, `tower_view`, `flows`, `help_view` needed no change: their
  runs have no `recommend`, so they see the old list.
* Screenshots in /tmp/build0402/shappage/shots/ (`tab_simple`, `tab_all`,
  `dialog_simple`, `dialog_all`, `dialog_kept`, each `_instrument`,
  `_machined`, `_clean`; `real0_*`, `real1_*` in the default theme). Looked at:
  dialog simple, kept rows, tab simple (default theme), dialog full (clean),
  real Kalico dialog simple, real stock dialog full. No sideways scrolling
  (checked in the test at 1280 px).

## Not tested

* No real printer, no real Moonraker; the mock printer only.
* Phone width (390 px) for the new rows: not looked at.
* The report (report.html) is `shapfit`'s side; not looked at here.
* The machined and clean screenshots were made by the test; only the clean
  full-list dialog was looked at by eye.

## For the lead

* The mock printers' data is outside the repository (/tmp/mock*). Nothing in
  it was changed; the test writes its own runs into its private copy.
* The tab's "Every shaper" details list below the table is unchanged and
  still lists every type, ZV included.
* `shapfit` keeps `recommended` as the firmware's pick and adds `recommend`;
  the page reads only `recommend` and the per-option keys.
* The real `why` lines are three to four lines long in the dialog. The page
  copes; shorter texts would make the short list calmer. `shapfit`'s call.
* Seen in the real stock result, Y axis of the mock recording: "More robust"
  is EI 29.0 Hz with 0.392 mm smoothing and max accel 1200, while "EI: best
  that allows 12000" (81.2 Hz) is in the full list. That looks like a poor
  second row; worth a look by `shapfit` (choice of frequency for the robust
  row when the type's lowest-vibration fit is far below max_accel).
* The same Y axis leaves 10.4 % vibration on the recommended row; the `why`
  text says so ("look for a mechanical cause as well"), which reads well.
