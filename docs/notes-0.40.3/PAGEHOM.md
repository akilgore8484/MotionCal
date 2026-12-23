# PAGEHOM notes, MotionCal 0.40.3

Owner of: web/index.html `[css:homing]` and `[js:homing]` blocks, the TABS / nav /
render entries for the new tab, the `<section id="t-homing">` line, the homing
help entries; test/web/homing_view.py and test/web/mock_homing.py.

## Checkpoints

* 0: contracts (0.40.1, 0.40.2, 0.40.3), the homing block, the Drivers tab
  pattern, renderExp's two homing lines, the tests and the four fixtures read.
  motioncal/exp_homing.py had none of the new fields yet (file untouched since
  14:48). Next: step 1, the new tab (CSS, section, registration, renderHoming).

* 1: page edits done (all with the Edit tool; both script blocks pass
  `node --check`, see /tmp/build0403/pagehom/check.sh): CSS, `<section
  id="t-homing">`, tab registration, `render(k)` line, new help entries, the
  tab (`renderHoming`), the confirmation dialog (`homStart`), the result card
  (`homAxisHtml`), earlier runs, the Use… dialog (`homApply`). Homing removed
  from Experimental (see "Told PAGEEXP"). Not yet run in a browser. Next:
  step 2, the mock (new fields from the fixtures) and homing_view.py.

* 2: HOMPY's fields were in motioncal/exp_homing.py by the time of the first
  browser run, so the mock builds nothing itself: test/web/mock_homing.py calls
  `hm.analyze`, `hm.coolstep_info`, `hm.expect`. New in the mock: printers
  v02 / v24 / v24off and "+old", `set_mode`, `make_fixture_run`. The page now
  takes the CoolStep sentence and the "Expect ..." sentence from the printer
  (`coolstep.text`, finding with topic "coolstep", `expect.text`) and only
  builds its own when they are missing.
* 3: test/web/homing_view.py rewritten for the tab; first full run passed in
  all three themes (instrument, machined, clean). Screenshots looked at.
* 4: after looking at the old-result screenshot: an old one-value result is
  shown without the stored opening sentence "Only one value works.", and a
  result analysed by 0.40.2 or earlier carries a note naming
  `MOTIONCAL_ANALYZE RUN=<id>` (which adds the new fields from the stored
  trials). Minutes are left out of the expectation when an option that
  changes the timing is filled in. Next: final runs in three themes,
  themes.py, help_view.py, final notes.

* 5: a value beside the window that failed (`beside.alternative` false) is
  not offered as one to keep; earlier-runs table left-aligned. Final runs
  done (counts at the end of this file). Finished.

## Design decisions (so a successor does not have to guess)

* The tab is registered the way the Drivers tab is: `TABS.splice` after
  "drivers", `ICON.homing`, a nav button placed after the Drivers button, all
  inside `[js:homing]`. The section itself is a static line in the section list.
  `render(k)` got one `else if(k==="homing")` line. `showTab` is not changed.
* The run form (axis and options) lives on the tab. "Start sensorless homing
  tuning…" opens the confirmation dialog: the same red box, the same sentence
  in the dialog body, the chosen axis with its findings, the options that were
  filled in. Start is greyed out with the reason when the command would refuse
  the inputs; the inputs and the printer state are checked again after the
  confirmation, as before.
* Use… buttons on the tab are wired by `data-hom-use` (no `xsBtn`), because
  `renderExp` empties `xsActs` whenever it runs.
* CoolStep: with a `coolstep` field the page writes the CoolStep line itself
  (one per state) and leaves out findings that say the same thing: the fixed
  0.40.2 sentence ("CoolStep, which TMC autotune switches on") and any finding
  whose text begins with "CoolStep". The finding about TCOOLTHRS switching the
  stall signal off below a speed is kept. The saving warning is shown only for
  state "active" on an SGT driver (on a TMC2209 SGTHRS does not feed CoolStep).

## Needs from HOMPY

Nothing open. What the page relies on, beyond the contract's keys:

* `coolstep.text`, `coolstep.source`, `coolstep.affects_saving` and the
  finding with `"topic": "coolstep"`: the page shows your sentence and adds
  none of its own when these are there (its own per-state sentences are only
  a fallback for a payload with the contract's keys alone).
* `expect.text`: shown in the confirmation box as it is, followed by the
  page's sentences about frame contact. `expect` in homing_info is for the
  default options, so when REPEATS, DIST, SPEED or ACCEL is filled in the page
  drops the minutes and says "how long they take depends on the options you
  set".
* `beside.alternative`: decides whether the card says "Keeping <value> needs
  no change" (true) or "It did not home cleanly in this test" (false) for a
  value that was the original one.
* `beside.text` says "(the value set now)" at analysis time. When the driver
  holds another value by the time the card is shown, the card adds "<value>
  was the value set when the test ran; the driver holds <now> now".

## Told PAGEEXP

Removed from your part of the page (three lines, nothing else touched):

* in `renderExp`: the line `homTile();   /* sensorless homing tuning: ... */`
  (between `sthTile();` and `extTile();`), and the two lines
  `// sensorless homing tuning (0.40.0)` / `await homReport(add,runTag);`
  (between `await sthReport(add,runTag);` and the extruder comment).
* in my block: `EXP_ACTIONS.push({k:"hom",...})` and
  `EXP_SLOTS.push(["ex_homing",...])`.

What that means for your tests:

* `#expActs` has one button fewer: no `[data-exp=hom]`.
  test/web/service_view.py line 88 counts nine experimental tests; it is
  eight now (ring, bed, tune, lim, tagged, sth, extv, extt).
* `#expReports` has no `[data-rep=ex_homing]` tile; the help key `ex_homing`
  no longer exists (the result help is `hom_result` on the new tab).
* Functions that are gone: `homTile`, `homTileApply`, `homReport`,
  `homByAxis`, `homD`, `homNot`; constants `HOM_D`, `HOM_D0`, `HOM_CONTACT`,
  `HOM_NOTYET`; CSS class `.hom-tag`.
* New tab: `nav button[data-tab=homing]`, `#t-homing`, help key `tab_homing`.
  test/web/help_view.py and themes.py have their own TABS lists (without
  "drivers" and "homing"); my own test covers the new tab's help and themes.
  If you want it in your lists too: every card on it has `data-help`.
* The tab does not use the camera (`camTab()` is unchanged) and does not use
  `xsBtn`/`xsActs`.

## What changed

web/index.html (Edit tool only):

* `[css:homing]`: `.hom-tag` removed; added `.hom-intro`, `.hom-card`,
  `.hom-head`, `.pill.hom-mod`, `.hom-two`, `.hom-opt`, `.hom-note`,
  `.hom-go`, `.hom-runs`.
* section list: `<section id="t-homing" class="hidden"></section>`.
* `render(k)`: `else if(k==="homing")await renderHoming();`.
* `[js:homing]`:
  - removed: `HOM_D`, `HOM_D0`, `HOM_CONTACT`, `HOM_NOTYET`, `homNot`, `homD`,
    `homTileApply`, `homTile`, `homByAxis`, `homReport`, `HELP.ex_homing`,
    the `EXP_ACTIONS.push` / `EXP_SLOTS.push` lines, the `#homNotYet` sentence.
  - new: `HOM_FIELDS`, `homRange`, `homCount`, `homOwn`, `homExpect`,
    `homCool`, `homFind`, `homIsCool`, `homFld`, `homVals`, `homPick`,
    `homScaffold`, `homLive`, `homFormCheck`, `homRuns`, `HOM_GRADE`,
    `homPill`, `homVerdict`, `homAlt`, `homOlder`, `homRunLine`,
    `renderHoming`; state `homSeq`, `homTabSig`, `homShow`, `homLatest`; the
    tab registration (TABS.splice after "drivers", `ICON.homing`, nav button)
    and a 1.5 s interval that keeps the Start button and the waiting-list
    state current while the tab is open.
  - rewritten: `homStart` (form on the tab, confirmation box), `homAxisRow`
    (no label, CoolStep line), `homAxisHtml(a, rec, latest)` (a card with the
    grade pill, two values side by side, margins, thermal, CoolStep, the note
    for results of earlier versions), `homApply` (beside text, CoolStep
    warning by state, no label), `homLoad` (redraws the tab).
  - help: `tab_homing`, `hom_about`, `hom_axes`, `hom_run`, `hom_result`,
    `hom_runs`; `AH.hom` now points to "the box you confirm before the start".
* renderExp: the two homing lines removed (see "Told PAGEEXP").

test/web/mock_homing.py: printers v02, v24, v24off and "+old"; `mode_of`,
`set_mode`, `fixture`, `make_fixture_run`; `info` adds `driver_fields`,
`driver_clock`, `coolstep`, `expect` through exp_homing's own functions;
`result` stores what `tune()` stores now. `label_for` is still imported and
used (returns "").

test/web/homing_view.py: rewritten for the tab (see its docstring).

## Tests (final runs, 2026-12-22)

`python3 test/web/run_all.py --only homing_view --theme <theme>`; checks that
passed / failed:

| theme      | homing_view | homing_view@none | homing_view@sgt |
|------------|-------------|------------------|-----------------|
| instrument | 185 / 0     | 17 / 0           | 18 / 0          |
| machined   | 185 / 0     | 17 / 0           | 18 / 0          |
| clean      | 185 / 0     | 17 / 0           | 18 / 0          |

Inside each run the result cards are also switched through all three themes
(bar colours, pill contrast, value boxes, no sideways overflow).
Also run at the end, with the page as it then was: test/web/themes.py 103
passed, help_view.py 83 passed, help_view@service 83 passed.
Unit suite once: `python3 -m pytest tests -q`: 1143 passed, 4 skipped (I
changed no file under tests/ or motioncal/).
Both `<script>` blocks pass `node --check` (/tmp/build0403/pagehom/check.sh).
Screenshots: /tmp/build0403/pagehom/shots/<theme>/ (not in the repo).

## What I could not verify

* Nothing here ran on a real printer or against a real Klipper / Kalico; the
  browser tests use the mock printer, with HOMPY's analysis of the four
  fixture runs.
* That `MOTIONCAL_ANALYZE RUN=<id>` brings a real 0.40.2 run directory up to
  date: I only checked `exp_homing.analyze` on the fixtures' meta (temps and
  driver snapshot), and that runs.analyze_run reaches it through
  analysis/experimental.py. The card of an old result names that command.
* PAGEEXP was still editing the page while I tested; my last runs passed with
  the page as it was then. test/web/run_all.py as a whole was not run.
* README.md still says "about 40 trial moves" (HOMPY noted it for the lead).
