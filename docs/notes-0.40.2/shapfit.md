# Shaper recommendations, Python side (0.40.2, helper `shapfit`)

MotionCal now has a recommendation of its own for the input shaper, beside
the firmware's own pick. This file describes the final rule ("rule B", chosen
by the owner on 22 Dec). An earlier draft that used the firmware's own
"clearly better" comparison was replaced; **the firmware's comparison is no
longer part of the rule**, and the firmware's pick is still shown.

Checked with unit tests, by re-analysing two stored test runs through the
plugin in batch mode on stock Klipper and on Kalico (bleeding-edge-v2), and
with three browser tests. Nothing here has run on a real printer.

## What changed for the user (README text)

* **A recommendation in one sentence.** MotionCal recommends the first of
  **MZV, EI, 2HUMP_EI, 3HUMP_EI** whose fit leaves **5 % of the vibration or
  less**. **ZV is never recommended**; it stays in the full list with a line
  saying why.
* **At most three rows up front**: "Recommended", "More robust" (the next
  type down the list: more forgiving if the resonance shifts, usually more
  smoothing) and, only when the recommended setting does not allow your
  `max_accel`, "Reaches your max_accel" (the same type set differently so
  that it reaches it; the row says how much vibration that leaves). Every
  other fit is still listed after them ("Show all shapers").
* **On Kalico with smooth shapers** each type has a classic and a smooth
  version (MZV: `mzv`, `smooth_mzv`; EI: `ei`, `smooth_ei`; 2HUMP_EI:
  `2hump_ei`, `smooth_2hump_ei`). MotionCal takes the version that leaves
  5 % or less; when both do, the one with less smoothing; a tie goes to the
  classic one.
* **When no type gets to 5 %** the recommendation is the fit that leaves the
  least, and its row says so and points to a mechanical cause.
* **Nothing is fitted again.** Every row is a fit the firmware's own
  `shaper_calibrate` produced, with its numbers; MotionCal only chooses among
  them. The firmware's own pick is still shown and named when it differs.
* **The console line, the report and the config snippet follow the
  recommended row** (0.40.1: the firmware's pick). The default shaper of
  `MOTIONCAL_TEST_RINGING` (through `last_recommendation`) follows it too.
* **Runs analysed before 0.40.2** have no recommendation stored: they are
  shown as before until they are analysed again (`MOTIONCAL_ANALYZE RUN=…`).
  Their console line no longer proposes ZV either.

## The rule and where it comes from

Order (`motioncal/shaper_pick.py`, `FAMILIES`):

1. MZV: `mzv`, `smooth_mzv`
2. EI: `ei`, `smooth_ei`
3. 2HUMP_EI: `2hump_ei`, `smooth_2hump_ei`
4. 3HUMP_EI: `3hump_ei`

Never recommended, full list only, each with a `caution`: `zv`,
`smooth_zv`, `zvd`, `smooth_zvd_ei`, `smooth_si`, and any type MotionCal does
not know.

`GOOD_PCT = 5.0` (`shaper_pick.py`). A fit is good enough when the vibration
it leaves, rounded to one decimal as the page shows it, is 5.0 % or less
(`shaper_fit.good_enough`).

Each version's fit is that shaper's own best fit as the firmware chose it
(`all_shapers` from the firmware's `find_best_shaper`; if it has none, its
lowest-score result tried).

* **Within a type** (`member`): of the versions that are good enough, the
  one with least smoothing (tie: classic). If none is, the one that leaves
  the least vibration (ties: less smoothing, then classic).
* **Recommended**: the first type whose chosen version is good enough.
  If none is: the chosen version that leaves the least vibration over all
  types (ties: earlier type, then less smoothing), with a `why` that says no
  type gets under 5 %.
* **More robust**: the next type down the list, its version chosen the same
  way. Absent when the recommended type is the last one fitted.
* **Reaches your max_accel**: only when the recommended row does not reach
  the printer's `max_accel`: the recommended shaper's lowest-vibration fit
  that does. Absent when no fit of that shaper that was tried reaches it; the
  sentence under the rows then says so.

Sources (retold, nothing copied):

* Klipper `docs/Resonance_Compensation.md`: MZV or EI for most printers; ZV
  only for low resonances and more sensitive to errors; 2HUMP_EI and
  3HUMP_EI for several resonances, with the most smoothing. **The 5 %**: its
  shaper table gives the frequency range of each shaper at a 5 % vibration
  tolerance, and says EI, 2HUMP_EI and 3HUMP_EI are tuned to 5 %. Using 5 %
  as the line for "good enough" on a measured fit is **MotionCal's choice**,
  not a statement of the documentation.
* Kalico `docs/Bleeding_Edge.md`: smooth shapers are generally more
  effective with slightly more smoothing; documentation and use cases for
  `smooth_zvd_ei` and `smooth_si` are currently limited.
* Reth, "How to read input shaper graphs"
  (github.com/The-Original-Reth/Resonance-Stuff, commit 5846107; no licence
  given, so credit only): ZV is not recommended, it is narrow and mainly
  cancels the main peak.

## What the code returns (for the page)

`shaper_fit.choose(curves, klipper_pick, printer_accel, who, type_picks)`
returns `(options, recommend)`; `options()` is kept and returns the list.
`fit()` returns both; `runs.py` stores `recommend` in the test entry.

Every option row has, always present: `tier` ("main" | "all"), `role`
("recommended" | "robust" | "max_accel" | null), `why` (text on main rows,
null otherwise), `caution` (text on never-recommended types, null
otherwise), plus the keys it had (`id, group, label, also, target, meets,
shaper, freq, vibrations_pct, smoothing, max_accel, score`). Main rows have
`group: "recommended"`, come first, in the order recommended, robust,
max_accel, at most three. A fit that is also the firmware's pick, on the
acceleration ladder or a type's best is one row: the main row, the other
labels in `also`.

`recommend` = `{id, reaches_accel, text, firmware_pick: {shaper, freq, who,
same}, ladder, steps: [{from, to, why}], robust_id, max_accel_id}`.

* `steps` lists every version passed over on the way to the recommended
  row, each with "MZV leaves 9.4 % here, above 5 %".
* `id` is **null** when no recommendable type was fitted; `text` then says
  so.
* `text` is empty when the recommended row reaches `max_accel`; otherwise:
  "MZV 71.4 Hz allows up to 15,000 mm/s² before its smoothing passes
  Kalico's guideline; your max_accel is 20,000 mm/s². That only matters for
  moves that accelerate harder than 15,000 mm/s²."
* `why` texts: "MZV leaves 2.3 % vibration here and rounds corners least." /
  "EI leaves 2.1 % vibration here: the first type under 5 %." (when a later
  type has less smoothing) / "MZV leaves 9.4 %; EI is the first type under
  5 % (2.1 %)." / "No recommended type gets under 5 % here (EI: 8.0 %); look
  for a mechanical cause." / "EI: more forgiving if the resonance shifts;
  more smoothing." / "MZV set higher: reaches 20,000 mm/s², leaves 11.9 %."
* `t.recommended` is still the **firmware's own pick**. Use
  `shaper_pick.recommended_row(entry)` for MotionCal's row; it falls back to
  `recommended` for old results. `t.snippet` is for the recommended row.

## Files

* `motioncal/shaper_pick.py` (pure: order, `GOOD_PCT`, cautions,
  `recommended_row`, `firmware_differs`).
* `motioncal/analysis/shaper_fit.py`: `good_enough`, `choose`, `options` as
  a wrapper, `fit()` returns `recommend`. Gone: `clearly_better`, `CLEARLY`,
  `MUCH_LEFT_PCT`, the `flavour` argument of `choose`/`options`
  (`KlipperFit.flavour()` stays; `fitted_by` uses it).
* `motioncal/runs.py`: stores `recommend`; snippet for the recommended row;
  console lines name the 5 % rule.
* `motioncal/report_sections.py`: main rows first, the rule in one sentence
  with its source, reasons and cautions under the table.
* shared `klippy_extras/motioncal.py`: `last_recommendation` returns
  `runs.shaper_pick.recommended_row(e)` (unchanged by rule B).
* shared `web/index.html`: three small Edits inside `SH_HELP` only (used by
  `FH.sh_list` and `HELP.sh_axis`).
* tests: `tests/test_shaper_options.py` (40 tests, rewritten for rule B);
  `tests/test_wobble.py::ShaperOptions::test_choices` (Recommended is EI
  60 Hz there; the max_accel fit EI 81 Hz is the third main row);
  `test/web/shaper_view.py` (mock `why` texts, the max_accel sentence, and
  the stock-Y mock figures, see "For the lead" 3).
* Rule-A copies for reference: `/tmp/build0402/shapfit/shaper_fit.ruleA.py`,
  `test_shaper_options.ruleA.py`.

## Tested

* `python3 -m pytest -q tests/test_shaper_options.py tests/test_wobble.py
  tests/test_shaper_compat.py tests/test_fit_reuse.py`: 69 passed.
* Whole unit suite once on the finished code: 1020 passed, 4 skipped (it
  includes other helpers' files as they stood at 17:20).
* Real analysis through the plugin in batch mode, copies in
  `/tmp/build0402/shapfit/` (logs in `ruleB/`), exit 0 and 0 tracebacks on
  both firmwares. These are the synthetic test-rig runs, not a printer.
  * stock Klipper, run 20261222-101952-2, `max_accel` 10000. X: **MZV
    49.2 Hz** (0.5 %; allows 7,100; Klipper's own pick is EI 61.8 Hz), More
    robust EI 61.8 Hz, Reaches your max_accel MZV 58.6 Hz (6.9 %). Y: **MZV
    40.8 Hz** (0.0 %; same as Klipper), EI 50.6 Hz, MZV 58.4 Hz (25.5 %).
  * Kalico bleeding-edge-v2, run 20261222-102746-2, `max_accel` 20000. X:
    **SMOOTH_MZV 49.6 Hz** (0.0 %; same as Kalico), SMOOTH_EI 50.6 Hz,
    SMOOTH_MZV 83.8 Hz (17.8 %). Y: **SMOOTH_MZV 40.4 Hz** (same as Kalico),
    EI 48.8 Hz, SMOOTH_MZV 83.8 Hz (40.8 %).
  * Against the results 0.40.1 stored for the same runs: firmware's pick
    unchanged, the same fits listed (12, 13, 23, 25 rows). ZV kinds are all
    in the full list with a caution.
* Browser: `python3 test/web/run_all.py --only shaper_view,shaper_save,
  help_view --jobs 2`: 4 passed, 0 failed (the runner's default theme
  selection; I did not run the three themes separately).

## Not tested

* Nothing on a real printer; the owner's run on the CoreXY printer with Kalico was not re-analysed (only a
  fixture with his figures, see below).
* The three themes separately; the whole browser suite.
* Kalico main (no smooth shapers) only through the fake interface in
  `tests/test_shaper_compat.py`, not in batch mode.
* A result with no recommendable type at all (`id` null) and the
  none-under-5 % branch only in unit tests.

## For the lead

1. **SecKit-like fixture** (`tests/test_shaper_options.py::SecKitLike`,
   figures from the directive, the list of fitted types is incomplete, so an
   illustration and not his run): X **MZV 71.4 Hz**, More robust SMOOTH_EI
   64.6 Hz (Kalico's own pick); no third row, because the fixture has no MZV
   fit that reaches 20000 and the text says so. Y **MZV 58.6 Hz** (Kalico's
   own pick SMOOTH_MZV 43.8 Hz is in the full list), Reaches your max_accel
   MZV 82.8 Hz (11.9 %); no More robust row, because the fixture has no EI
   fit. ZV in the full list with its caution. Both axes give the shaper he
   runs.
2. **Classic or smooth is decided by small differences.** On the Kalico
   test-rig run both MZV versions are far under 5 %, and SMOOTH_MZV is
   recommended because its fit has slightly less smoothing (X 0.089 against
   0.091 mm; Y 0.129 against 0.130 mm). That is the rule as specified
   ("least smoothing"); a difference of 1 to 2 % decides it. Not changed;
   say if a margin is wanted.
3. **None under 5 %: "lowest vibration" can land on a hump shaper for a
   small gain.** Example (the old stock-Y mock of `shaper_view.py`): MZV
   9.99 %, EI 7.63 %, 2HUMP_EI 7.88 %, 3HUMP_EI 7.41 % would recommend
   3HUMP_EI for 0.2 points less than EI, with the most smoothing. The rule as
   specified does that; the row says no type gets under 5 % and points to a
   mechanical cause. I changed that mock's figures so MZV passes (4.2 %),
   because the test asserts MZV 84.0 Hz there. Open question for the owner or the
   lead, not decided by me.
4. The stock-Y mock in `shaper_view.py` still has Recommended MZV 84.0 Hz
   beside Klipper's pick MZV 87.2 Hz; the real code would recommend the
   firmware's own MZV fit (they would be one row). It tests the page's
   firmware-pick line, so I left it.
5. Wording changed outside the rule: "That only matters for moves faster
   than N mm/s²" is now "moves that accelerate harder than N mm/s²" (the
   unit is an acceleration). The clause "which is a lot" and the 10 %
   wording threshold are gone.
6. "Reaches your max_accel" is only ever the recommended shaper itself (the
   same version). The acceleration ladder in the full list can still be a ZV
   fit; it carries the caution and is never a main row.
7. README and NOTICE still need the shaper text (rule, the 5 % and its
   source, the three sources, the new module); that text is the lead's.

## Working log

* started: read shaper_fit.py, the firmware selection code, users of
  options / recommended / profiles.
* written: shaper_fit.py (choose, clearly_better), shaper_pick.py, runs.py,
  report_sections.py, last_recommendation.
* 16:02 tests/test_shaper_options.py 37 passed.
* 16:20 keys `why` and `caution` made always present; two sentences tidied;
  one test added (38). Batch runs on stock and Kalico, timing, comparison
  with the 0.40.1 results: done. Notes finished.
* 16:30 final whole-suite run: 1018 passed, 4 skipped.

## Rule B (16:40)

* started: the owner chose rule B (first family at or under 5 % vibration; least smoothing within the family). Reading choose()/clearly_better and shaper_pick.py.
* 16:50 shaper_fit.choose rewritten for rule B (GOOD_PCT in shaper_pick.py, good_enough, member choice by least smoothing, steps = types passed over, one-sentence why texts); clearly_better, CLEARLY, MUCH_LEFT_PCT, _nums and the flavour argument removed. Next: runs.py / report texts, tests.
* 17:00 runs.py summary line and report paragraph reworded for the 5 % rule; tests/test_shaper_options.py rewritten (rule B branches, Kalico versions by least smoothing, none under 5 %, SecKit-like fixture gives MZV 71.4 Hz / MZV 58.6 Hz). Next: the three neighbouring test files, help texts in the page, shaper_view.py assertions.
* 17:25 page help text (`SH_HELP`) reworded with three small Edits; `test/web/shaper_view.py` mock rows and wording checks brought in line; max_accel sentence now says "moves that accelerate harder than". Four unit files 69 passed; whole suite 1020 passed, 4 skipped; batch on stock Klipper and Kalico exit 0, 0 tracebacks; browser tests shaper_view, shaper_save, help_view pass. Notes rewritten for the final rule. Done.


## Added by the lead after rule B

When no type gets under 5 %, a type further down the list must leave at least
one percentage point less vibration than the one before it to be recommended
(`LATER_BY = 1.0` in `shaper_fit.py`, MotionCal's choice), so that 3HUMP_EI
is not recommended over EI for a fraction of a point (the helper's open
point 3). One unit test added
(`test_none_under_5_a_later_type_needs_a_full_point_less`).
