# HOMPY notes, MotionCal 0.40.3 (sensorless homing, python side)

Files owned: motioncal/exp_homing.py, tests/test_homing.py (no homing text
exists in motioncal/report*.py: grep finds none, so nothing to change there).

## Checkpoints

* [1] Read the three contracts, exp_homing.py, drivercalc.coolstep_state /
  threshold_speed, the four fixtures and tests/test_homing.py. Nothing changed
  yet. Next: label removal + docstring.
* [2] Label: `LABEL` and `RUN_ON_PRINTER` removed, `label_for()` returns "".
  Module docstring rewritten (what has run: SGTHRS/TMC2209 Voron 0.2, SGT/
  TMC5160 Voron 2.4; real move counts instead of the simulated "about 40").
  Constants added: ROOM, MAX_TRIALS (=160, the number Session already had as
  its default `max_trials`), MOVES_SEEN, MOVE_OVERHEAD_S, BED_COLD,
  CHAMBER_WARM, DRIVER_FIELDS. Next: the analysis-time fields.
* [3] Analysis-time fields written in exp_homing.py: margins(), beside(),
  repeat_spread(), thermal(), driver_fields_of(), coolstep_info(),
  coolstep_finding(), expect(), grade() (new "moderate"), headline(),
  _fresh_findings(), analyze(). findings() takes its CoolStep line from
  plan["coolstep"]. live_plan() adds driver_fields, driver_clock, coolstep,
  expect; tune() stores them with the result; console lines reworded.
  All four fixtures analyse as the contract asks (checked by hand).
  Next: tests/test_homing.py.
* [4] tests/test_homing.py: old label/wording tests updated to the new
  behaviour, new classes RealRuns, Grades, RunCarriesTheNewFields added.
  `python3 -m pytest tests/test_homing.py -q`: 87 passed. Next: read the
  module once more, whole unit suite once, final notes.
* [5] Whole unit suite run: 1134 passed, 4 skipped (python 3.13). An earlier
  `-x` pass of the same suite stopped at tests/test_phase_coolstep.py::
  RunnerWarns::test_the_passes_profile_and_the_table_carry_the_record (PHASE's
  file, mid-edit at that moment; it passed in the full run right after).
  exp_homing.py and tests/test_homing.py compile under python 3.8
  (/tmp/build0401/review_gen/venv38) and the 87 homing tests pass there with
  `python -m unittest tests.test_homing` (that venv has no pytest). DONE.

## What changed

motioncal/exp_homing.py

* Module docstring: what has run (SGTHRS on the TMC2209s of a Voron 0.2, SGT
  on the TMC5160 of a Voron 2.4, December 2026; nothing else), real move
  counts instead of the simulated "about 40", the late-stop lesson.
* Removed: `LABEL`, `RUN_ON_PRINTER`. `label_for(field)` stays and returns "".
* New constants: `ROOM` (5), `MAX_TRIALS` (160), `MOVES_SEEN` ((20, 85)),
  `EARLY_SEEN` (9), `MOVE_OVERHEAD_S` (1.6), `BED_COLD` (40), `CHAMBER_WARM`
  (35), `DRIVER_FIELDS`, `AN002`.
* `Session.__init__`: the default `max_trials` is now the name `MAX_TRIALS`
  (same number, 160). Nothing else in Session, SimAxis or the trial code was
  touched.
* New pure functions: `margins`, `beside`, `repeat_spread`, `thermal`,
  `driver_fields_of`, `coolstep_info`, `coolstep_finding`, `expect`,
  `_move_time`, `_fresh_findings`, helpers `_plural`, `_times`, `_value_text`,
  `_more_sign`, `_late_words`.
* Changed: `grade` (new "moderate", new texts), `headline` (one-value
  windows), `analyze` (adds every new field), `findings` (CoolStep line from
  `plan["coolstep"]`; the fixed sentence is gone), `live_plan` (adds
  `driver_fields`, `driver_clock`, `coolstep`, `expect`), new `_back` and
  `_live_fields`, `info` (label always ""), `tune` (stores `expect`,
  `driver_fields`, `driver_clock`, `coolstep`, label ""; start line uses
  `expect["text"]`; prints `beside["text"]` after the result), `command` (the
  explain-only text: real move counts, no label sentence).
* "keep the emergency stop in reach" is still the end of the start line, and
  "Stay at the printer with the emergency stop in reach" is still in the
  explain-only text.

motioncal/report*.py: no homing text exists there; nothing changed.

## Fields, for the page owners (PAGEHOM)

Results (`results.experimental.homing.<axis>`), all added by `analyze`, so a
run stored by 0.40.2 gets them when it is analysed again:

* `label`: "" always (a stored old label is overwritten).
* `grade`: "none" | "narrow" | "moderate" | "comfortable". Not present on a
  run that ended with `error`.
* `margins`: {"less", "more"} or null (no window).
* `verdict`, `headline`: reworded. One-value window with a value beside it
  that stopped late in every try: "X: SGT -1 homes cleanly; 0 (set now) stops
  0.40 mm late (narrow)"; beside never triggered: "...; 0 does not trigger
  (narrow)"; otherwise "X: SGT -1 is the one value that homed cleanly every
  time (narrow)". A narrow window of several values keeps "recommended (works
  from a to b, narrow)" (decision: the range matters more there).
* `beside`: null unless the window is narrow and a less sensitive value was
  tried. Keys of the contract plus: `counts` (distance from the window, 1 =
  next to it), `alternative` (true only when every try stopped 0.8 to 1.3
  periods late, none early or without trigger, and it is next to the window:
  the case in which the text offers it as a possible setting). `kinds` has one
  entry per try, in order (so `kinds.length == trials`).
* `repeat_mm`, `repeat_n`: spread (sample standard deviation, mm) of the END
  stops at the recommended value whose `why` ends in "repeat", and how many
  went in. Session's own repeat_mm is kept where it exists (same definition).
  A reference stop made as part of a repeat phase counts as 0.
* `thermal`: contract keys plus `rule` (the thresholds, in words) and `source`.
  State "unknown" when the run holds neither a bed nor a chamber/enclosure
  temperature. A chamber alone decides when there is no bed reading.
* `coolstep`: contract keys plus `speed_to` (upper end of the window, mm/s),
  `semin`, `affects_saving` (true only for state "active" with field SGT),
  `text` (ready sentence; every state's text begins with "CoolStep"),
  `source`. null when the result has no `field` (cannot happen for a real
  run). State "unknown" when neither the result nor the run's driver snapshot
  holds the fields; then `why` says so.
* `findings`: the stored list with the CoolStep line replaced; the new line
  carries `"topic": "coolstep"` (use that, or the text beginning "CoolStep",
  to tell it apart).
* `expect`: contract keys plus `minutes_max`, `seconds_per_move`, `repeats`,
  `text`. `minutes` can be null (no speed or distance known).
* `moves`: number of trial moves made.
* New raw keys stored with a 0.40.3 run: `driver_fields`, `driver_clock`.

homing_info axes (tunable ones only): `label` "", `coolstep`, `expect` (for
the default options), `driver_fields`, `driver_clock`; findings as above.
The top-level `label` of homing_info is "".

## The worst case of the search

Session._move is the only place a trial move is made, and it refuses the move
when `len(self.trials) >= self.max_trials` (default 160, tune() uses the
default). So 160 is a hard bound that was already there; nothing was added.
The phases have no smaller bound of their own:

* upper edge: at most 22 moves on each of the three scales (1 at the top, up
  to 17 coarse steps on SGTHRS / SG4_THRS or 19 on SGT, then up to 4 halving
  steps; the longest coarse run leaves nothing to halve);
* confirming the upper edge: every false trigger lowers the edge by one count
  and starts the count of `repeats` good stops again, with nothing to stop
  that but the end of the scale;
* lower edge: up to 9 doubling steps and 7 halving steps, each one judged
  move plus, when needed, a reference stop (up to 8 moves, which may itself
  lower the upper edge); then the repeat phase raises the edge by one count
  after every failed streak, again with nothing to stop it but the upper edge.
  That phase is what took 45 of the 84 moves on the Voron 0.2 X axis.

Tests: RealRuns.test_the_search_never_makes_more_than_the_bound (an axis
whose upper edge keeps giving way makes exactly 160 moves, also with 8
repeats) and RealRuns.test_the_search_replays_every_real_run_within_its_bound
(the stops of the four real runs fed back in order: same values asked, same
judgement, same window, 20/20/50/84 moves).

Observation, not changed (the search was to be left alone): on the Voron 0.2 X
axis 15 values in a row stopped on time once and late on the repeat, at 3
moves each. A zone like that about 40 values wide would reach 160 moves and
the run would end "gave up after 160 trial moves without a clear result"
after about 15 minutes.

## Numbers that are MotionCal's own choice (said so where a user reads them)

* ROOM = 5 (moderate), BED_COLD = 40, CHAMBER_WARM = 35.
* MOVES_SEEN = (20, 85): the real runs took 20, 20, 50, 84.
* MOVE_OVERHEAD_S = 1.6 s and EARLY_SEEN = 9: fitted to the two timed runs
  (84 moves in 7.7 min, 50 in 4.4 min); the estimate lands within 10 % of
  both. The Voron 2.4 runs are only known as "about 2 minutes".

## Needs from others

* README.md line 552 still says "Expect about 40 trial moves (60 ..." (lead).
* web/index.html HOM_D / HOM_CONTACT and test/web/homing_view.py still held
  "about 40" when I looked (PAGEHOM; `expect` is the replacement).

## Tests

tests/test_homing.py: 67 tests before, 87 now.
`python3 -m pytest tests/test_homing.py -q`: 87 passed.
Updated to the new behaviour (none deleted): Results.test_analysis_headline_
and_bar (that window is "moderate" now), Runner.test_voron_24_x_..., AfterReview.
test_7_sgt_with_autotune_carries_the_coolstep_note (now test_7_the_coolstep_
line_follows_what_the_driver_holds and test_7_without_live_fields_nothing_is_
claimed_about_coolstep), AfterReview.test_10_a_window_of_one_value_reads_
correctly, Command.test_without_confirm_* (two), Apply.test_the_label_follows_
the_driver_path (now test_there_is_no_label_on_any_driver_path),
Apply.test_info_for_the_page. New classes: RealRuns (13), Grades (4),
RunCarriesTheNewFields (2).

## Could not verify

* Nothing was run on a printer by me. The new fields were checked against the
  four stored real runs only.
* `coolstep.speed` uses drivercalc's default clock (12 MHz) for stored runs;
  a run made by 0.40.3 stores the driver's real clock (`driver_clock`).
* That a 0.40.2 run's meta "drivers" snapshot has the shape I read
  (`drivers[stepper]["registers"][REG]["fields"][name]`) is from the code of
  `_driver_snapshot` in klippy_extras/motioncal.py, not from an uploaded run.
* The sentence for CoolStep acting on a driver whose homing value is SGTHRS or
  SG4_THRS ("only sets when a stall is reported, so saving it does not change
  what CoolStep does") follows the datasheet sentence quoted in this file
  (a stall is signalled with SG_RESULT <= SGTHRS*2); no real printer in that
  state (TMC2209 in StealthChop with CoolStep acting) has been seen.
* The minutes for settings far from the real runs (long DIST, slow speed) are
  arithmetic on top of two timed runs.
* Browser tests were not run (PAGEHOM's).

# Fix round after the review

Helper FIX-HOM, working through docs/notes-0.40.3/review-hom.md (findings 1
to 23). Scratch: /tmp/build0403/fixhom (copies of the five real 0.40.2 run
folders under runs/, scripts under scripts/). Files touched in this round:
motioncal/exp_homing.py, motioncal/rundata.py (the place where stored results
are read for the page and History; not runs.py or webapi.py, see finding 2),
motioncal/webapi.py (one word, finding 10), tests/test_homing.py,
web/index.html (homing blocks and the confirmation box's focus),
test/web/homing_view.py, test/web/mock_homing.py.

## Checkpoints

* [F1] finding 1 (python): `beside()` counts a "wall" stop as "reached the
  end (not judged: that move only checked whether the value triggers before
  the end)"; `judged` (tries that are not wall) is new in the payload;
  `alternative` and the headline's "stops ... late" go by judged tries only.
  The review's s2/wall.py now gives "safer of the two", alternative true.
* [F3] finding 3: `grade()` adds "The value beside it ... is not always a
  failing value" only when `beside["alternative"]`.
* [F4] finding 4: new constant `ONE_PERIOD = (0.8, 1.5)` (MotionCal's own
  choice, said in its comment), `clicks(periods)` = lateness in periods
  rounded to a whole number, in the payload as `beside.clicks`. "one motor
  step period" from 0.8 to under 1.5, "about N motor step periods" and "more
  than one click" from 1.5. The band test uses the same rounded figure the
  words use. Real run d (0.4999 mm, 1.25): "about one motor step period",
  alternative true, "safer of the two".
* [F5] finding 5 (python): both speed branches of `findings()` say "Klipper's
  documentation says a faster homing speed may widen the working window";
  `_fresh_findings` rewrites the stored line of older runs the same way.
* [F7] finding 7: `MOVES_SEEN = (20, 84)`.
* [F8] finding 8: "(the value set when the test ran)" / "(set at test time)".
* [F11] finding 11: `analyze()` gives a result with trials but neither status
  nor error the error `BROKE_OFF` ("the test broke off before it finished
  ...") and `broke_off` true; `grade()` no longer raises on such a result.
* [F6] finding 6 (python): `repeat_range_mm` (largest minus smallest of the
  repeated stops at the recommended value) is new; `repeat_mm` stays the
  standard deviation.
* [F2] finding 2 (python): `exp_homing.is_current`, `exp_homing.refresh(meta,
  results)` (pure), `rundata.fresh_results`, used by `RunStore.read` and by
  the summary in `RunStore._entry`. Checked on copies of the five real
  folders with scripts/real.py: new headline in the History summary, new
  fields in the data, the 15 files of the folders byte-identical afterwards.
* [N] notes 13 ("Many trial moves"), 14 (verdict: "both ends were found by
  search, the values between them were not each tried"), 17 (python part:
  "24 °C"), 21 (no "values that triggered falsely" when none did) done in
  exp_homing.py. tests/test_homing.py updated to the new wording: 87 passed.
  Next: new unit tests, then the page.
* [T1] tests/test_homing.py: new class FixRound (13 tests: findings 1, 2, 3,
  4, 5, 7, 10, 11, notes 17 and 21) and `old_run()` (a run folder's two files
  as 0.40.2 stored them, from a fixture). 100 passed (python 3.13 with
  pytest; python 3.8 with unittest). Finding 10, python side: `apply()` takes
  `TESTED_AT=` (the speed the value was measured at) and refuses when the
  axis homes at another speed now; "TESTED_AT" added to the homing_apply
  whitelist in motioncal/webapi.py. Next: the page (web/index.html), Edit
  tool only.
* [P1] page, finding 12: `<dialog id="confirm">`: Cancel has `id="cfNo"` and
  `autofocus`; `ask()` focuses it after `showModal()`, for every use of the
  box. Browser check: focus is on Cancel, Enter closes the box, no POST to
  emergency_stop or run, Klipper state still "ready".
* [P2] page, finding 2: `homData(id)` in [js:homing] asks for a run again
  (MotionCal service `/api/run`, else Klipper `run_data`) when the fetched
  results hold a homing part without the 0.40.3 fields, or none because the
  analysis failed; `homRuns` uses it. The MOTIONCAL_ANALYZE note is gone
  from the card and the help; `data-hom-older` now only marks a result that
  could not be worked out again, in words without a command.
* [P3] page, findings 5, 6, 8, 9, 10 and notes 13, 14, 15, 17, 22: help
  `hom_result` reworded ("may result in unstable homing", "may increase the
  range", the step period and its band, repeat figures, "When this run was
  made"); facts line prints `repeat_range_mm` ("lay within N µm of each
  other") with the standard deviation named; findings list headed "When this
  run was made"; `homAxisHtml` compares the result's speed with the live
  homing_speed (facts line, `blocks`, Use… greyed out), `homApply` checks
  again and sends `TESTED_AT` (only to a printer that answers like 0.40.3);
  "many" for "most" in six places; fallback sentence naming the moves for a
  printer without `expect`; the card explains "one motor step period" once
  (`data-hom-period`). `homApply` takes CoolStep from the live answer only.
* [P4] test/web/mock_homing.py: `handle()` refuses like the real command
  (TESTED_AT); `make_fixture_run(change=, no_trials=, cut=)`.
  test/web/homing_view.py: wording updated, new function `old_results`
  (stored 0.40.2 result worked out again; one that cannot be; History line;
  old printer answer; a test that broke off; speed changed since the test).
  `run_all.py --only homing_view --theme instrument`: 3 passed. Next: the
  other two themes, the other tests that use the confirmation box, help_view,
  themes, the whole unit suite, final notes.
* [E] all done. homing_view in three themes, every other browser test once
  in the instrument theme, the whole unit suite once, Python 3.8 compile,
  `node --check` on both script blocks. Counts below.

## Fix round: what changed, per finding

1. `beside()` (exp_homing.py): "wall" stops are "reached the end (not
   judged: that move only checked whether the value triggers before the
   end)"; new payload key `judged`; `alternative` and `headline()` go by the
   judged tries. Page: `HOM_KIND.wall` reads "reached the end (not judged)",
   `homAlt` (the fallback without the printer's word) leaves walls out.
2. Old results. `exp_homing.is_current(h)`, `exp_homing.refresh(meta,
   results)`: pure; returns a copy of the results with `experimental.homing`
   worked out again by `analyze(meta)` and the "Sensorless homing ..." lines
   of `summary` replaced, or None (nothing to do, no homing part in the
   meta, or the analysis raised: the stored result is then used).
   `rundata.fresh_results(meta, results)` calls it; `RunStore.read` (the
   service's `/api/run` and Klipper's `run_data`) and the summary in
   `RunStore._entry` (the run list, History) use it. The place is
   motioncal/rundata.py: that is where stored results are read for the page
   and History; runs.py and webapi.py only call it.
   The page normally fetches results.json itself through Moonraker's file
   server, which is the stored file. So `homData()` in [js:homing] asks for
   the run once more through the service or Klipper when the fetched homing
   part lacks the 0.40.3 fields (or is missing after a failed analysis), and
   keeps the answer per run; a failure is not retried for a minute and the
   stored result is shown meanwhile, with a short note (`data-hom-older`)
   that names no command. Nothing is written to a run folder.
   `_fresh_findings` also rewrites the stored speed line ("usually widens").
3. `grade()`: the "not always a failing value" sentence only with
   `beside["alternative"]`.
4. `ONE_PERIOD = (0.8, 1.5)`, `clicks()`, `_one_period()`; `_late_words`:
   "0.75 of a motor step period" below the band, "one" / "about one" inside
   it, "about 1.5" / "about 2" / "about 2.3 motor step periods" from 1.5.
   "More than one click" only from 1.5. The band is MotionCal's own choice:
   said in the comment above `ONE_PERIOD`, in the help text `hom_result`
   ("this band is MotionCal's own choice") and here.
5. `findings()` and help: "may widen" / "may increase the range"; the help
   quotes Klipper's documentation for "a range under about 5 may result in
   unstable homing" and gives no reason in its name (note 15).
6. `repeat_range_mm` (new, `repeat_range()`): largest minus smallest of the
   repeated stops at the recommended value. Card: "The 6 repeated stops at
   the recommended value lay within 207 µm of each other (typical spread 85
   µm, the standard deviation)." (real run d).
7. `MOVES_SEEN = (20, 84)`.
8. "(the value set when the test ran)" in `beside.text` and the verdict,
   "(set at test time)" in the headline.
9. Card: the stored findings stand under "When this run was made", with one
   line saying that Your axes shows the settings as they are now.
10. Card: the result's speed is compared with the live `homing_speed`
    (`hsNow`): facts line "(your homing_speed is 50 mm/s now)", the existing
    reason greys Use… out. `homApply` checks again and sends `TESTED_AT`;
    `apply()` refuses when `TESTED_AT` differs from the axis' homing speed
    ("TESTED_AT" added to the `homing_apply` whitelist in webapi.py).
    `TESTED_AT` is only sent to a printer whose answer has `expect`, so a
    Klipper still running 0.40.2 after an update is not sent a parameter it
    refuses. Without `TESTED_AT` the command behaves as before.
11. `analyze()`: trials but neither status nor error -> `error` =
    `BROKE_OFF` ("the test broke off before it finished (Klipper was stopped
    or lost power while it ran), so there is no result; run the test
    again"), `broke_off` true. `grade()` returns ("none", that sentence) for
    such a result when called directly. `refresh()` also fills in a homing
    part that 0.40.2 left out with the error "homing: 'width'".
12. `<dialog id="confirm">`: Cancel is `#cfNo` with `autofocus`, and `ask()`
    focuses it after `showModal()`.
Notes: 13 "many" (start line, explain-only text, `check_inputs`, six places
on the page); 14 verdicts say "both ends were found by search, the values
between them were not each tried", the card says "every value that was
tried"; 17 the card explains one motor step period once (`data-hom-period`)
and the help does, temperatures print "24 °C" (and a reading is not rounded
across the limit it is judged by: "39.9 °C"); 21 a window with no false
trigger above it gets "... homes with a single clean touch, and no value
triggered falsely in this test" instead of "safer of the two"; 22 a printer
without `expect` gets "The test makes many trial moves: one homing move
toward the end of travel for each value it tries." before "The first ones
stop early".

Also changed, not asked for by number: `homApply` takes the CoolStep state
from the live answer only (`p.coolstep`), no longer falling back to the
state stored with the result, because a result worked out again now always
carries the state of the day it was made.

## Known and not changed (as instructed)

* 16: report.html of a run carries the headline only.
* 18: "It did not trigger falsely in this test" can stand on one try; for a
  one-value window the clean value is also the reference.
* 19: a run given CURRENT= still shows the stored orange finding "The homing
  macro changes the motor current ...".
* 20: Voron 0.2 X: the configured 110 is only a mark in the grey part of the
  bar.
* 23: the TMC2130 CoolStep text (drivercalc) and the phase-correction
  sentence printed by a homing run (discovery).

## Needs from others

* klippy_extras/motioncal.py `help_MOTIONCAL_HOMING_APPLY` does not mention
  the optional `TESTED_AT=` (the command works without it).
* docs/release-notes.md line 74 says "20 to 85 moves": it is 20 to 84.
  README / release notes do not yet say that old homing results are worked
  out again when read.
* tests/test_install_rev.py::StatusCard::test_the_page_draws_the_log_in_the_
  status_card fails: it looks for `expLive();renderMotors()}` in the page,
  and renderStatus now ends with a `decorateHelp()` call (FIX-PAGE's edit,
  see FIXPAGE.md checkpoint 2). Not a homing file.

## Tests of the fix round

* `python3 -m pytest tests/test_homing.py -q`: 100 passed (87 before; new
  class FixRound, 13 tests; 12 older tests updated to the new wording). The
  same 100 pass under Python 3.8 (`python -m unittest tests.test_homing` in
  /tmp/build0401/review_gen/venv38).
* Whole unit suite once: 1268 passed, 4 skipped, 1 failed (the
  test_install_rev test named above).
* `python3 test/web/run_all.py --only homing_view --theme <theme>`, checks
  passed / failed: instrument 218 / 0, 20 / 0 (@none), 18 / 0 (@sgt);
  machined the same; clean the same.
* Every other browser test of run_all once, instrument theme: 45 runs, all
  passed (among them every test that drives the confirmation box, help_view,
  help_view@service, themes, history_view).
* Real folders: copies of /tmp/hom24/a, c, d and /tmp/hom02/a, b under
  /tmp/build0403/fixhom/runs, read with `python3 -I`:
  scripts/real.py (run store: new History lines and fields, 15 files
  byte-identical afterwards) and scripts/realview.py (the tab and History in
  a browser with the folders as the printers hold them: new cards, no old
  wording, folders unchanged; texts in fixhom/web, pictures in fixhom/shots).
* The review's s2/wall.py, s2/flip.py and scripts/edge.py run again: wall
  case "safer of the two"; 0.4999, 0.52 and 0.53 mm all "about one motor
  step period" with alternative true, 0.60 mm "about 1.5 motor step
  periods" with "more than one click"; the interrupted run no longer raises.

## Could not verify (fix round)

* Nothing ran on a printer. The Enter key was tried in Chrome only.
* The MotionCal service path of `homData` (`/api/run`): the homing browser
  test runs without the service, so the page took the Klipper path
  (`run_data`) there. Both paths end in the same `RunStore.read`.
* A Klipper that was not restarted after the update serves the old
  `run_data`: old results then stay as stored until the restart (the card
  says so).
