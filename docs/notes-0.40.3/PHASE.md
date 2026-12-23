# PHASE notes, MotionCal 0.40.3

Owner of motioncal/phase/*.py, the phase parts of klippy_extras/motioncal.py,
motioncal/discovery.py and their tests.

## Checkpoints

* 0: contracts and the code read (engine, control, runner, tables, report,
  calibrate, discovery, drivercalc.coolstep_state). Nothing changed yet.
  Next: step 1, the table rule (new module motioncal/phase/coolstep.py, then
  engine.fingerprint_diff / mute_state).
* 1a: rule written: motioncal/phase/coolstep.py (judge, side, record,
  describe, warn); engine.fingerprint_diff takes the two CoolStep records,
  PhaseMotor.mute_state passes them (table: profile.meta["coolstep"], live:
  PhaseMotor.coolstep()); control.coolstep()/coolstep_all(); runner stores the
  record in new tables and warns before the passes. Next: tests for the rule
  (tests/test_phase_coolstep.py), then discovery and the klippy hooks.
* 1b/2a: discovery.coolstep_warning / apply_coolstep (discover() takes
  coolstep=); klippy_extras/motioncal.py: three small edits (_coolstep_refresh
  method after _phase_has_previous, one call in _new_run, one in
  cmd_MOTIONCAL_STATUS). Next: tests/test_phase_coolstep.py.
* 1c/2b/3a: tests/test_phase_coolstep.py written (65 pass), incl. three table
  files written by the real 0.40.2 plugin in Klipper batch mode
  (tests/data/phase_table_0402_*.json). Batch runs on stock Klipper and Kalico
  done (rig in /tmp/build0403/phase). Next: Python 3.8 compile, timing of the
  per-pass check, whole unit suite once, final notes.
* 3b: tests extended (old tables written by 0.40.2 itself, the Klipper-module
  hook, the fall-back when the rule itself fails). 69 pass on Python 3.13
  (pytest) and on Python 3.8 (unittest). Whole unit suite run once:
  1143 passed, 4 skipped, 0 failed. All steps done.

## The rule as built (motioncal/phase/coolstep.py, `judge`)

`semin` is no longer compared as a number where it is certain on both sides
whether CoolStep can act. "Cannot act" = drivercalc.coolstep_state says "off"
or "idle". Every other compared field (engine.FINGERPRINT_FIELDS and
MSLUT_FIELDS, unchanged) is compared as a number exactly as before.

| table side | live side | semin | result |
|---|---|---|---|
| cannot act | cannot act | same or different | used (not a change) |
| acting | cannot act | same or different | held back: "CoolStep was acting when this table was calibrated and is off now (semin: 2 -> 0)" / "... and cannot act now (tcoolthrs: 156 -> 0)" |
| cannot act | acting | same or different | held back: "CoolStep was off when this table was calibrated and is acting now (semin: 0 -> 2)" / "CoolStep could not act when ... and is acting now (tcoolthrs: 0 -> 156)" |
| acting | acting | different | held back: "CoolStep is acting with a different setting than when this table was calibrated (semin: 2 -> 3)" |
| acting | acting | same | used, unless tcoolthrs, thigh, seimin, semax, seup or sedn differs (see below) |
| not certain on either side | | different | held back, as 0.40.2: "CoolStep setting changed (semin: 2 -> 0); whether CoolStep was acting when this table was calibrated was not recorded" |
| not certain on either side | | same | used, as 0.40.2 |
| one side has no semin field at all | | | raw comparison, as 0.40.2 ("semin: None -> 0") |

The reason is shown as before behind "driver setup changed: ", the CoolStep
sentence first, then the other fields that differ ("irun: 22 -> 20").

Two things go beyond the three rows of the contract, both only ever hold a
table back, never release one:

1. Row 2 also catches a change of state with the SAME semin (calibrated with
   semin 2 and tcoolthrs 0, now tcoolthrs 156). 0.40.2 compared semin only
   and used the table there. This follows from "acting on one side and not on
   the other -> a change"; it needs the stored record, so it applies to new
   tables (and to old tables with semin 0).
2. With CoolStep acting on both sides and the same semin, a table is also
   held back when tcoolthrs, thigh, seimin, semax, seup or sedn differs
   (`coolstep.ACTING_FIELDS`): they move the speed range CoolStep acts in and
   how far it lowers the current. MotionCal's own choice. Setting
   `ACTING_FIELDS = ()` in coolstep.py removes it (one test,
   test_acting_on_both_sides_other_coolstep_settings_count_too, then has to
   go).

### Where the state is stored

In the table file (`<data>/phase/phase-<stepper>.json`), under
`meta.coolstep`:

    {"state": "off" | "idle" | "active" | "unknown",
     "why": text or null,              # drivercalc's reason for idle/unknown
     "driver": "tmc5160",              # Klipper's section prefix
     "fields": {"semin", "tcoolthrs", "thigh", "tpwmthrs", "en_spreadcycle" or
                "en_pwm_mode", "seimin", "semax", "seup", "sedn"}}   # those the driver has

`fingerprint` in the file is unchanged (same fields as 0.40.2), the schema
number stays 1, so 0.40.2 can still read a 0.40.3 table (it ignores the
record and compares semin as a number). REBUILD and the previous-table swap
carry the record (it is in meta). The record is believed only if it fits the
fingerprint it is stored with (semin, tpwmthrs, en_spreadcycle, en_pwm_mode
equal) and drivercalc still derives the stored state from the stored fields;
otherwise the table counts as an old one.

### Tables of 0.40.2 and earlier (no `meta.coolstep`)

State taken as certain only for: `semin` 0 -> off; `en_spreadcycle` 1 next to
`semin` -> idle (only Klipper's and Kalico's [tmc2209] module has both fields;
checked in both source trees, test FieldsInKlipper). Everything else is "not
certain": semin is compared as a number, i.e. 0.40.2's decision exactly. A
rebuilt old table stays an old table (no record is invented).

A guard of my own on top of drivercalc (which I do not own): a TMC2209 whose
en_spreadcycle field cannot be read counts as "unknown", not "idle"
(`coolstep.state_of`); drivercalc.coolstep_state alone would say "idle".

If `judge` itself ever raises, engine.fingerprint_diff logs it once and
compares semin as a number (0.40.2 behaviour); step generation goes on.

## New fields for the page owners

* Run meta (`meta.json` of a phase calibration or verification):
  `meta["phase"]["coolstep"][<stepper>]` =
  `{"state": "off"|"idle"|"active"|"unknown", "why": str|null,
    "speed": float|null, "speed_to": float|null, "by": "TMC autotune"|"printer.cfg"|null,
    "driver": "tmc5160", "section": "tmc5160 stepper_x", "fields": {...},
    "speeds_in": [n, of]|null, "text": str|null}`.
  speed / speed_to: motor speed in mm/s from which / up to which CoolStep
  acts (null: no such limit, or not acting). by: null unless acting.
  speeds_in: how many of the calibration's speeds lie in that range.
  text: the ready warning sentence (only for a calibration with CoolStep
  acting, else null). A driver without semin has no entry. Runs of 0.40.2
  have no `phase` key at all.
* Results (`phase.json`): `results[<stepper>]["coolstep"]`: the same object
  (calibration only; null when the driver could not be read).
* `meta["warnings"]` of a calibration holds `text` when CoolStep was acting;
  the phase report shows it at the top (`<p class='warn'>`), as every
  warning. Discovery's shorter line about the same motor is taken out so it
  is not said twice.
* The hold-back reason (`muted` in the phase status, "held back: ..." on the
  console) can now be a full sentence, see the table above.
* discovery: `info["steppers"][name]["driver"]["coolstep_threshold"]` (new,
  from printer.cfg; not part of the fingerprint that marks results stale).

## Exact wording, CoolStep acting (Voron 2.4 numbers from the unit test)

Console, before the first pass of the motor:

> stepper_x: CoolStep is acting on this motor above about 30 mm/s of motor
> speed (up to about 671 mm/s), set by TMC autotune; 7 of the 14 speeds of
> this calibration are in that range. CoolStep changes the motor current with
> the load, which can make phase correction less accurate. The calibration
> goes ahead all the same. The table from this run is used only while CoolStep
> stays as it is now: after a change to it MotionCal holds the table back
> until the motor is calibrated again. To switch CoolStep off, add 'semin: 0'
> to [autotune_tmc stepper_x] (TMC autotune's README: with semin 0 CoolStep is
> disabled), restart Klipper and calibrate again.

Report (and meta["warnings"]):

> stepper_x: CoolStep was acting on this motor during the calibration, above
> about 30 mm/s of motor speed (up to about 671 mm/s), set by TMC autotune; 7
> of the 14 calibrated speeds were in that range. CoolStep changes the motor
> current with the load, which can make phase correction less accurate. The
> table from this run is used only while CoolStep stays as it is now: after a
> change to it MotionCal holds the table back until the motor is calibrated
> again. To switch CoolStep off, add 'semin: 0' to [autotune_tmc stepper_x]
> (TMC autotune's README: with semin 0 CoolStep is disabled), restart Klipper
> and calibrate again.

Without [autotune_tmc <stepper>]: "..., set in printer.cfg; ..." and "To
switch CoolStep off, set 'driver_SEMIN: 0' in [tmc5160 stepper_x] or remove
coolstep_threshold from that section, restart Klipper and calibrate again."
(TMC2660: only the driver_SEMIN part.)

Discovery's line (MOTIONCAL_STATUS, and the warnings of every other run):
"stepper_x: CoolStep is acting above about 30 mm/s of motor speed (up to
about 671 mm/s), set by TMC autotune; it varies the motor current with the
load, which can make phase correction less accurate." Off or idle: no line.
State unknown or driver not read: the 0.40.2 line, word for word, for a
section with coolstep_threshold.

The speed is Klipper's own conversion backwards (tmc.py TMCtstepHelper):
clock x step distance at 256 microsteps / threshold, with the clock from the
driver object (get_tmc_frequency). In batch mode `coolstep_threshold: 30`
came back as "about 30 mm/s" on both firmwares.

## What changed

* motioncal/phase/coolstep.py (new): state_of, record, side, judge, describe,
  speed_words, how_to_switch_off, in_range, warn; constants FIELDS,
  ACTING_FIELDS, NAMED_FIELDS.
* motioncal/phase/engine.py: _read_fields, driver_type, coolstep_record (new);
  driver_fingerprint (same result, uses _read_fields); fingerprint_diff(want,
  have, want_cool=None, have_cool=None); PhaseMotor.__init__(...,
  driver_section=None), .driver_type, .driver_section, .coolstep();
  PhaseMotor.mute_state passes the records; PhaseEngine.add_motor(...,
  driver_section=None).
* motioncal/phase/control.py: _setup_meta; PhaseControl._lookup_tmc(name,
  with_section=False); .coolstep(name); .coolstep_all(); ACTION=SET's
  constant table carries the record.
* motioncal/phase/runner.py: PhaseRunner._coolstep; calibrate() (warning,
  record in the table and in the result); verify() (record in meta only);
  _load_constant (record in the pass's table); _cool_meta.
* motioncal/phase/tables.py: MotorProfile.constant(..., meta=None); comment.
* motioncal/discovery.py: discover(settings, live=None, coolstep=None);
  coolstep_warning; apply_coolstep; driver dict gets "coolstep_threshold".
  discovery.fingerprint() gives the same hashes as 0.40.2 (checked against
  /tmp/build0403/repo.before for one config).
* klippy_extras/motioncal.py (Edit tool, three small replacements):
  _coolstep_refresh() added after _phase_has_previous; one call in _new_run
  just before the discovery warnings are copied into the run; one call at the
  top of cmd_MOTIONCAL_STATUS. Why not at klippy:ready: TMC autotune writes
  its settings in a callback after that event, so the drivers do not hold
  them yet.
* tests/test_phase_coolstep.py (new, 69 tests);
  tests/data/phase_table_0402_tmc2209.json, _tmc5160_semin2.json,
  _tmc5160_semin0.json (new: table files written by the 0.40.2 plugin itself
  in Klipper batch mode, with the test rig's made-up printer).

## Tests

* `python3 -m pytest tests/test_phase_coolstep.py -q`: 69 passed.
  Python 3.8 (`/tmp/build0401/review_gen/venv38/bin/python -m unittest
  tests.test_phase_coolstep`): 69 OK.
* Eleven deliberate mistakes put into coolstep.py one at a time (always "not
  a change", old TMC5160 table treated as "cannot act", record believed
  blindly, ...): each made at least one test fail.
* Whole suite once (`python3 -m pytest tests -q`): 1143 passed, 4 skipped,
  0 failed (while the other helpers were still editing).
* Klipper batch mode, stock Klipper and Kalico (rig: /tmp/build0403/phase,
  run.sh; logs a.s.log, a.k.log, b.*.log, c.*.log, d.*.log there):
  - full calibration with semin 2 / tcoolthrs 156 / thigh 7 and
    [autotune_tmc stepper_x]: console line before the passes, meta, report,
    table record; then semin 0, semin 3, tcoolthrs 300, tcoolthrs 0 each held
    the table back with the sentence above, semin 2 again and a G28 put it
    back on; REBUILD kept the record;
  - CoolStep from printer.cfg (driver_SEMIN 2, coolstep_threshold 30): "set
    in printer.cfg", "about 30 mm/s";
  - tables written by the real 0.40.2 plugin (stock Klipper, same rig):
    0.40.2 itself held both back on semin 2 -> 0. With this build the TMC2209
    SpreadCycle table stays on for semin 0 and for semin 7 with a threshold;
    the TMC5160 table is held back ("... was not recorded"); the TMC5160
    semin-0 table stays on for semin 2 without a threshold and is held back
    once tcoolthrs is set.
  The rig's debug command (mc_phase_dbg.py, linked into the two Klipper test
  trees' klippy/extras, not part of the repo) forces a step generation pass
  before it reads the state: in batch mode Klipper generates steps lazily, so
  MOTIONCAL_PHASE right after SET_TMC_FIELD still shows the state of the last
  pass. That is how 0.40.2 behaves too.
* Cost of the check that runs before every step generation pass, on this
  machine: about 19 us per motor (TMC5160), against about 8 us for the
  0.40.2 comparison alone.

## Could not verify / left undone

* Nothing was run on a real printer by me. The real Voron 2.4 and 0.2 values
  in the tests are the ones in the contract; semax, seup, sedn and seimin of
  the 2.4 were not in it and are TMC autotune's README defaults in the test.
* The real klipper_tmc_autotune was not run in batch mode (the rig has a
  stand-in that only writes fields at connect); "set by TMC autotune" rests
  on [autotune_tmc <stepper>] being a loaded section.
* Real sensorless homing with a table in use was not run here. Klipper
  changes tcoolthrs/thigh/en_spreadcycle for the homing move and puts them
  back; the engine mutes for homing anyway (unchanged code).
* Kalico with the old TMC5160 table: the table had been written on stock
  Klipper, and Kalico works out globalscaler 116 where stock gives 117, so
  that table was held back for globalscaler there (the CoolStep sentences
  were the same). A rig artefact, not a finding about printers.
* Not mine, but now out of date: README.md around lines 426-428 ("a changed
  semin would only cost a phase recalibration" where CoolStep cannot act) and
  docs/behaviour-spec.md lines 88-92 (table tied to "CoolStep (semin)").
* The page: nothing in web/index.html reads the new fields yet. The warning
  and the hold-back sentence reach the user on the console, in
  MOTIONCAL_PHASE's status, in the phase report, and in fields that already
  go to the page (the phase status `muted`; each run-list entry's `warnings`,
  rundata.py). I did not check in a browser how the page shows those two for
  a phase run. Its help text "held back for a motor as soon as its driver
  settings change" is still true in general, but no longer for semin where
  CoolStep cannot act.

## Needs from others

(nothing)

## Fix round after the review

Helper FIX-PHASE, working from docs/notes-0.40.3/review-phase.md (findings 1
to 6). Files touched: motioncal/phase/coolstep.py, engine.py, control.py,
tests/test_phase_coolstep.py. The files as they were before this round are in
/tmp/build0403/fixphase/phase.before (scratch, not part of the repo).

### Checkpoints

* F0: contract, builder's notes, the review and the code read. Nothing
  changed yet. Next: the code for findings 1, 2, 3, 5, 6, then the tests.
* F1 (code for findings 1, 2, 3, 5, 6 written, old tests still to be
  brought up to date): coolstep.py (SG_FIELDS, MODE_FIELDS,
  THRESHOLD_FIELDS, _is_int, _fits, _believed, side now returns four
  values, _mode_set, reads_stallguard2, _sg_names, _differ, judge,
  _every_speed), engine.py (_rule_failed; fingerprint_diff takes the live
  record as a function and calls it inside its try; mute_state passes
  self.coolstep), control.py (_setup_meta catches). Next: tests for every
  finding, then the batch rigs, the brute force and the mutations.
* F2 (tests for findings 1 to 6 written; tests/test_phase_coolstep.py: 118
  passed on Python 3.13): new classes StallGuardSetting (finding 1),
  ThresholdsWithoutCoolStep (2), SensorlessHoming (2, unit level),
  SafetyNet (3), TheTableStoresTheRecord (4), ExactIntegers (6); finding 5
  in Warning; the random-pairs class NeverAcrossARealChange now also varies
  en_pwm_mode, vhighfs/vhighchm and sgt and has an oracle for the two new
  hold-back cases, plus a comparison against the rule as it stood before
  this round (never looser). Next: reviewer's brute force and attack
  scripts, the batch rigs for homing, the mutations, Python 3.8, the whole
  suite once.
* F3 (brute force and mutations done): reviewer's s/brute.py unchanged: 4.79
  million pairs, 0 bad; my extended copy (/tmp/build0403/fixphase/brute2.py,
  adds sgt and vhighfs, compares with the code before this round): 3.37
  million pairs, 0 bad, never looser than before. Reviewer's 31 mutations:
  all caught (8 needed their search text brought up to the new code); 28
  more of my own for the new code: all caught. Next: batch rigs.
* F4 (batch rigs done, stock Klipper and Kalico): homing rigs for eight
  driver setups, the builder's a/b/c/d rig, the reviewer's autotune-timing
  and downgrade rigs, and a failure-path rig. Results below. Next: Python
  3.8, compile, whole suite once, these notes.
* F5: Python 3.8 (unittest) 118 OK; compiled with 3.13 and 3.8; whole unit
  suite run once. All six findings done.

### What each finding became

1. sgt / sfilt. `coolstep.SG_FIELDS = ("sgt", "sfilt")`, part of `FIELDS`
   (stored in the record where the driver has them) and of `ACTING_FIELDS`
   (compared while CoolStep acts on both sides). Not compared where CoolStep
   does not read StallGuard2 (`coolstep.reads_stallguard2`): a TMC2209, and
   a TMC2240 with en_pwm_mode 1 and tpwmthrs not above thigh (its whole
   CoolStep range is StealthChop). Reason: "CoolStep is acting with a
   different setting than when this table was calibrated (sgt: 0 -> -1)".
   Two choices of mine, both only hold back:
   * A record that lacks sgt while the other side has it counts as a
     difference ("sgt: not recorded -> 0"): it cannot be shown that the
     setting is the same. Neither side having it: nothing to compare.
   * The TMC2130 was named in the task, but drivercalc.coolstep_state says
     "unknown" for it with semin above 0, so the rule never reaches "acting"
     there. So that sgt counts on it too: where the state is not certain,
     semin is the same and both sides have a record, sgt and sfilt are
     compared ("CoolStep may be acting, and its StallGuard setting differs
     from when this table was calibrated (sgt: 1 -> -1)"). Tables without a
     record (0.40.2) are not judged on sgt. To take this out again: the
     `if tr and lr:` block in `judge`.
2. tcoolthrs / thigh without CoolStep. `coolstep.MODE_FIELDS =
   ("en_pwm_mode", "vhighfs", "vhighchm")`: when any of them is not exactly 0
   on either side and CoolStep cannot act on both sides, a different semin
   is released only if both sides have a believed record and tcoolthrs and
   thigh are equal; a difference there holds the table back ("a speed
   threshold that switches the driver's mode differs from when this table
   was calibrated (tcoolthrs: 0 -> 156)"), also with the same semin. A side
   without a believed record (a table of 0.40.2): semin by its number, as
   0.40.2 ("CoolStep setting changed (semin: 0 -> 2); the driver's speed
   thresholds were not recorded when this table was calibrated").
3. Safety net. `engine.fingerprint_diff` accepts the live record as a
   function; `PhaseMotor.mute_state` passes `self.coolstep` and it is called
   inside the same try as `coolstep.judge`. A fault is logged once
   (`engine._rule_failed`) and semin is compared as a number. Also
   `control._setup_meta` (ACTION=SET) now catches a failing record and stores
   the table without one, like `runner._cool_meta` already did.
4. Tests only (class TheTableStoresTheRecord): calibrate() runs end to end
   against a stand-in motor that answers a correction linearly.
5. `coolstep._every_speed`: "at every speed" also for a driver without
   tcoolthrs (TMC2660), and its speeds are then all counted "in that range".
   A threshold that is there but could not be turned into a speed keeps
   "(from what speed could not be worked out)".
6. `coolstep._is_int` (type is int): used for everything read from a stored
   table or record (`_fits`, `side`, `_mode_set`, `reads_stallguard2`).
   A record with any value that is not an exact integer, or next to compared
   fields that are not, is not used at all.

### The rule now

"cannot act" = off or idle; "mode field set" = en_pwm_mode, vhighfs or
vhighchm not exactly 0 on either side; "record" = meta.coolstep that fits the
table and whose state is certain.

| table side | live side | condition | result |
|---|---|---|---|
| cannot act | cannot act | no mode field set | used, whatever semin is |
| cannot act | cannot act | mode field set, both sides have a record, tcoolthrs and thigh equal | used, whatever semin is |
| cannot act | cannot act | mode field set, both sides have a record, tcoolthrs or thigh differs | held back (new) |
| cannot act | cannot act | mode field set, a side without a record (0.40.2 table) | semin as a number: held back if it differs (as 0.40.2; before this round: used) |
| acting | cannot act | | held back |
| cannot act | acting | | held back |
| acting | acting | semin differs | held back |
| acting | acting | semin equal; tcoolthrs, thigh, seimin, semax, seup or sedn differs | held back |
| acting | acting | semin equal; sgt or sfilt differs and the driver reads StallGuard2 | held back (new) |
| acting | acting | nothing of the above differs | used |
| not certain on a side | | semin differs | held back (as 0.40.2) |
| not certain on a side | | semin equal, both sides have a fitting record, sgt or sfilt differs, StallGuard2 driver | held back (new) |
| not certain on a side | | semin equal otherwise | used (as 0.40.2) |
| a side has no semin field | | | raw comparison (as 0.40.2) |

Every other compared field: as a number, unchanged. The two real cases:
Voron 0.2 (TMC2209, en_spreadcycle 1, semin 2 -> 0): used, new and old
table. Voron 2.4 (TMC5160, en_pwm_mode 0, vhighfs 0, vhighchm 0, CoolStep
acting, semin 2 -> 0): held back, new and old table.

### Batch results (Klipper batch mode, stock Klipper and Kalico)

Rigs are copies in /tmp/build0403/fixphase (rig/, phase/), so the builder's
and the reviewer's logs are untouched.

* Sensorless homing (rig/h*.cfg, h*.gcode, check.py): the reviewer's h5
  (TMC5160, CoolStep acting), h9 (TMC2209), h4 (TMC2240, StallGuard4) and
  five more: h6 (TMC5160 StealthChop, semin 2, no threshold), h7 (TMC5160
  SpreadCycle, CoolStep off), h8 (TMC5160 with vhighfs), h3 (TMC2130,
  semin 2), h2 (TMC2240 homing on StallGuard2). 16 runs: stock 16 homing
  moves each (10 with both tables on; h8: 8), Kalico 10 each (6; h8: 5).
  In every run the first step generation pass after every homing move
  applied what was applied before it; no pass was held back anywhere else
  up to the second calibration; no error. The one pass just before a move
  (review note 9) is held back as before in h5, h9, h4, h6, h8, h2 (8 per
  stock run, 4 per Kalico run) and not in h7 and h3. The second calibration
  stored the normal fields.
* The same runs, field changes after the second calibration: sgt 1 -> -1
  held back on h5, h2 ("is acting ... (sgt: 1 -> -1)"), h4 (0 -> -1) and h3
  ("may be acting ..."), back on when put back; not held on h6 and h7
  (cannot act); sgthrs and sg4_thrs changes: not held; h6 tcoolthrs 0 -> 156
  and thigh 0 -> 50 with semin 0: held ("a speed threshold ..."), semin
  2 -> 0 alone: used; h8 thigh 16 -> 50: held, also after a G28.
* Builder's rig a, b, c, d (phase/): every line the same as in the
  builder's logs, on both firmwares (Kalico d: the same globalscaler rig
  artefact).
* Reviewer's autotune-timing rig (at1, at2) and downgrade rig (dg): the
  0.40.2 plugin loads tables whose record now holds sgt and sfilt, applies
  them, holds on semin 2 -> 0, REBUILD keeps the record; back on this
  build the record is judged as before. Stock Klipper only, as the
  reviewer ran it.
* Failure paths (rig/f3.gcode, mc_fix_dbg.py): drivercalc.coolstep_state
  made to raise: passes go on with semin as a number (same setup used,
  semin 2 -> 3 held, another field held), a G28, MOTIONCAL_PHASE,
  MOTIONCAL_STATUS, ACTION=SET and a whole calibration complete; tables
  made meanwhile carry no record and are judged as 0.40.2 tables afterwards.
  "Internal error": 0, shutdown: 0, "CoolStep rule failed" logged once, on
  both firmwares. mc_fix_dbg.py was linked into the two Klipper test trees
  for the run and the links are removed again.

### Tests and checks (exact counts)

* tests/test_phase_coolstep.py: 118 passed (pytest, Python 3.13);
  118 OK (unittest, Python 3.8.20). Was 69.
* Reviewer's s/brute.py, unchanged: 4,792,392 pairs, 0 bad; releases against
  0.40.2 down from 53,296 to 30,000 (TMC2209: unchanged).
* brute2.py (mine): 3,365,136 pairs, 0 bad; 36,436 pairs held that the code
  before this round applied, 0 the other way.
* Reviewer's s/attack.py, unchanged: no exception; three releases left, all
  intended or known: a TMC2209 old table with en_spreadcycle exactly 1; an
  idle table against an idle driver; the hand-made setup with en_spreadcycle
  1 next to en_pwm_mode 0 (review note 7a, not in this round's list). The
  int() truncation releases (0.4, 0.9) are gone.
* Mutations: reviewer's 31: 0 survive (M15, M16, M25 are caught now). 23
  applied as written; M01, M02, M07, M10, M11, M12, M31, M32 needed their
  search text adapted to the new code (mut/mutate2.py). 28 new ones for the
  new code (N01 to N28): 0 survive.
* Whole unit suite once: 7 failed, 1246 passed, 4 skipped. All 7 in
  tests/test_homing.py, which another helper was editing in that minute
  (exp_homing.py and the test file changed at 23:14 and 23:15); the file
  alone passed a minute later (87 passed).
  tests/test_install_moonraker.py passed.
* Cost of the per-pass check here (reviewer's cost2.py, loaded machine):
  about 32 to 38 us per TMC5160 motor and pass with a table of this version
  (25 to 27 before this round, 15 to 19 in 0.40.2); TMC2209 about 20 to 24.

### Could not verify / left as it is

* Nothing on a real printer. How much a changed sgt or threshold moves the
  motor's error is not measured.
* That a TMC2240 reads StallGuard4 for CoolStep over its StealthChop range
  rests on drivercalc.stall_field (not on a datasheet page read by me).
* TMC autotune was read, not run: its source sets sgt and sfilt when it
  tunes (from its own `sgt:` option), so on a printer with [autotune_tmc]
  that option, not driver_SGT, is what the record holds.
* Review notes 7 to 11 are untouched (7a still releases with en_pwm_mode 0;
  with en_pwm_mode set it no longer does).
* motioncal/discovery.py's short line for a TMC2660 ("CoolStep is acting,
  set in printer.cfg; ...") names no speed; not my file in this round.
* TMC2130 with semin above 0: the state stays "unknown", so apart from the
  sgt check it is 0.40.2's comparison (tcoolthrs and thigh are not compared
  there).

### Needs from others (fix round)

* Homing tab and its texts (exp_homing.py, the page): with CoolStep acting,
  saving a different SGT now also holds the phase table of that motor back
  until it is calibrated again. The text about saving a homing value could
  say so.
* The page's help text on held-back tables and README lines 426-428, as
  noted above, plus the three new hold-back sentences.
* Run meta `phase.coolstep.<stepper>.fields` now also holds `sgt` and
  `sfilt` where the driver has them.
