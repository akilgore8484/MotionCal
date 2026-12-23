# REV-PHASE review notes, MotionCal 0.40.3

Independent review of the phase-table / CoolStep rule. Reviewer did not write
the code and edits nothing in the repo except this file. Scratch work:
/tmp/build0403/revphase/ (an earlier reviewer's rig and scripts are reused).

## Checkpoints

* 0: started; contract, PHASE.md read. Earlier reviewer left a rig
  (/tmp/build0403/revphase/rig, h5/h9 homing cfgs) and scripts
  (/tmp/build0403/revphase/s: brute.py, cost.py, fields.py, raise.py) but no
  notes file. Next: read the code.
* 1: code read (coolstep.py, engine, control, runner, tables, discovery,
  the three klippy_extras edits, drivercalc.coolstep_state unchanged from
  0.40.2). tests/test_phase_coolstep.py: 69 passed. Earlier reviewer's
  brute force (s/brute.py, 4.79 million pairs, tmc2209/5160/2240/2130/5262/
  2660, new and old tables) re-run: 0 unsafe releases against an oracle that
  mirrors drivercalc. Next: own attacks (types, missing fields, tampered
  records), homing rig logs, autotune timing, cost, texts, compatibility,
  mutations, whole suite.
* 2: own attack script s/attack.py (odd types, missing/None fields, tampered
  records, wrong driver names, 2660): no release where CoolStep could act;
  only int() truncation and a hand-made fingerprint with both mode fields
  release (tamper only). Earlier reviewer's homing rig logs (h5 = TMC5160
  with CoolStep acting, h9 = TMC2209 sensorless, stock and Kalico, made
  22:09-22:11, phase code last changed 21:22) read: table back on after every
  homing move, no flapping, second calibration stores clean fields.
  Flush callbacks run before step generation on both firmwares (checked in
  motion_queuing.py). TMC2240 window checked against the Analog Devices
  datasheet text (web). Seen: PhaseMotor.coolstep() is called outside the
  try in fingerprint_diff. Next: autotune-after-ready rig, status staleness,
  cost, texts, compatibility, mutations, whole suite.
* 3: own rig (rig/mc_rev_at.py: fields written after start-up as TMC
  autotune does; at_*.cfg, at1/at2.gcode): calibration with CoolStep acting
  completes, warning/meta/report/table record read and correct for the rig's
  numbers; restart with fields written late: table judged again at every
  step generation pass, on after the write. Downgrade in Klipper batch mode
  (builder's 0.40.2 tree /tmp/build0403/phase/k0402 on a 0.40.3 data dir,
  dg.old.log): tables load, apply, hold on semin 2 -> 0, REBUILD keeps the
  record; upgrade again (dg.new.log): record still judged; REBUILD while the
  driver differs keeps the calibration-time record; RESTORE carries it.
  discovery.fingerprint(): identical hashes 0.40.2 / 0.40.3 for 6 rig
  configs (s/dfp.py). Next: raise path in Klipper, cost, texts for 2660 and
  2209, mutations, whole suite.
* 4: failure paths run inside Klipper batch mode (rig br1.gcode): a failing
  coolstep.judge is logged once and semin compared as a number (held on
  2 -> 3, applied when equal); a failing live reading (PhaseMotor.coolstep ->
  drivercalc.coolstep_state) is NOT caught and shuts Klipper down from the
  flush callback. Cost re-measured (s/cost2.py, loaded machine): about
  22-43 us per motor and pass against 8-24 us in 0.40.2. Warning texts
  printed for 2660 / 2209 / edge windows. 31 mutations of my own in a copy
  (mut/mutate.py): 28 caught, 3 survive (calibration and ACTION=SET storing
  no record in the table; the calibration-pass table). Next: whole unit
  suite once, last attacks (pre-homing pass, thigh/tcoolthrs outside
  CoolStep), then the findings list.
* 5: whole unit suite once: 1 failed, 1197 passed, 4 skipped (the failure is
  tests/test_install_moonraker.py::RepositoryFiles::
  test_the_documents_give_the_section_install_sh_writes, README text, not
  phase). coolstep tests on Python 3.8: 69 OK. TMC2240 with StallGuard4
  homing run in the rig (h4.s.log). Datasheet texts read on the web for
  TMC2240, TMC5160A rev 1.18, TMC2209 rev 1.09. All checks done; findings
  below.

## Findings

Severity: must fix / should fix / note. "Applies" = engine.fingerprint_diff
returns [] so PhaseMotor.mute_state returns None.

1. **must fix** (same in 0.40.2, so not a regression; graded by the brief's
   own test "0.40.3 applies the table but CoolStep's real behaviour
   differs"). motioncal/phase/coolstep.py, `FIELDS` / `ACTING_FIELDS`
   (`judge`), read by engine.coolstep_record. With CoolStep acting at
   calibration and now, the StallGuard2 setting `sgt` is neither stored in
   the record nor compared. Reproduction: TMC5160, record from
   {semin 2, tcoolthrs 156, thigh 7, seimin 1, semax 4, seup 3, sedn 2,
   sgt 0}; live the same with sgt -1: fingerprint_diff == [] (applied), and
   `"sgt" in record["fields"]` is False. MotionCal's own homing text
   (exp_homing.coolstep_info, source Trinamic AN-002) says that with CoolStep
   acting, saving an SGT homing value "changes how far the current is lowered
   while printing"; the 0.40.3 homing tab proposes exactly such a change on
   the Voron 2.4 (0 -> -1). The record format is fixed by this build: a table
   calibrated by 0.40.3 without sgt can never be judged on it later. The
   size of the effect on phase correction is not measured. Fix: add "sgt"
   (and "sfilt") to FIELDS and ACTING_FIELDS for the drivers whose CoolStep
   reads StallGuard2 (not TMC2209; TMC2240 in SpreadCycle), with a test.

2. **should fix**. coolstep.py `judge` (row "cannot act / cannot act") and
   `side` (old table, semin 0). tcoolthrs and thigh are compared only when
   CoolStep acts on both sides, but they change the driver without CoolStep
   too: on a TMC5160 TCOOLTHRS also ends StealthChop above its speed
   (TMC5160A datasheet rev 1.18, TCOOLTHRS register), and THIGH switches to
   full steps / the other chopper with vhighfs / vhighchm. Reproduction
   (TMC5160, en_pwm_mode 1, tpwmthrs 80 on both sides): table {semin 2,
   tcoolthrs 0} -> live {semin 0, tcoolthrs 156}: 0.40.3 [] (applied), 0.40.2
   ["semin: 2 -> 0"] (held). The reverse, and {vhighfs 1, semin 2, thigh 7}
   -> {semin 0, thigh 50}, likewise. An old table with semin 0 (its
   tcoolthrs unknown) -> live {semin 2, tcoolthrs 0} is released too.
   CoolStep itself cannot act on either side, so the contract's rule is met
   to the letter; the chopper above the threshold speed is not the same.
   0.40.2 has the same gap when semin is unchanged. Fix: when both sides
   have a believed record, compare tcoolthrs and thigh whenever en_pwm_mode
   is 1 or vhighfs / vhighchm is set (or always: homing puts them back
   before the next pass, checked); for an old table with en_pwm_mode 1 keep
   the number comparison of semin.

3. **should fix**. motioncal/phase/engine.py, `PhaseMotor.mute_state`:
   `self.coolstep()` is evaluated as an argument, outside the try in
   `fingerprint_diff`. Only a failing `coolstep.judge` is caught. Reproduction
   in Klipper batch mode (rig br1.gcode): judge made to raise -> logged once
   ("CoolStep rule failed; semin is compared as a number"), semin 2 -> 3
   held, equal semin applied, as the builder says. drivercalc.coolstep_state
   made to raise -> traceback through PhaseEngine._flush_cb, "Internal error
   on command", printer shutdown. No real input was found that makes it
   raise today. Fix: build the live record inside the try (or catch in
   PhaseMotor.coolstep and return None, which gives the number comparison).

4. **should fix** (tests). tests/test_phase_coolstep.py does not check that
   a calibration or ACTION=SET stores the record: with
   `table_meta = dict(chip=cname)` in runner.PhaseRunner.calibrate, or
   `meta=None` in control.cmd_PHASE (SET), or no record in
   runner._load_constant, all 69 tests still pass (mutations M15, M16, M25
   of mut/mutate.py; 28 other mutations were caught). Losing the record
   turns every new table into an "old" one without any test noticing. Fix:
   one test on the profile runner.calibrate saves and one on ACTION=SET.

5. **should fix** (text). coolstep.py `speed_words`: for a TMC2660 the
   console and report say "CoolStep is acting on this motor (from what speed
   could not be worked out), set in printer.cfg". Klipper has no CoolStep
   speed threshold for that driver; it acts at every speed. Reproduction:
   coolstep.warn on describe(record("tmc2660", {semin 2, ...})). Fix: say
   "at every speed" for a driver without tcoolthrs; keep the present words
   for a step distance that could not be read.

6. **note**. coolstep.py `side` and `_believed` use int(): a hand-edited
   fingerprint semin 0.4 or record tcoolthrs 0.9 counts as 0 (off / idle)
   and releases against a live idle driver. No version writes such values.
   Fix: accept exact integers only.

7. **note**. coolstep.py `side`, old-table rule "en_spreadcycle 1 next to
   semin = TMC2209 in SpreadCycle": (a) a hand-made fingerprint holding both
   en_pwm_mode and en_spreadcycle 1 is released on semin 2 -> 0; no Klipper
   or Kalico driver module has both fields (checked). (b) The TMC2209
   datasheet (rev 1.09, GCONF) says a high level on the SPREAD pin inverts
   en_spreadcycle; on such a board "en_spreadcycle 1" is StealthChop. With
   what Klipper writes itself (tpwmthrs 0xfffff next to en_spreadcycle 1)
   the CoolStep window is still empty. Software cannot see the pin.

8. **note** (unchanged from 0.40.2). SET_TMC_FIELD during motion: Klipper
   changes its own copy at once and schedules the write for the end of the
   queued moves; the table is judged per step generation pass from Klipper's
   copy, so the decision can switch up to the length of the look-ahead queue
   before the driver does. Read in the code, not run.

9. **note**. One pass at the start of each sensorless homing move is judged
   with the homing fields already written and `engine.homing` still False
   (engine._homing_begin flushes first): "driver setup changed: ... (thigh:
   16 -> 0)". New for a TMC5160 in SpreadCycle with CoolStep acting. It only
   holds back, and in a G28 nothing is queued at that moment.

10. **note**. klippy_extras/motioncal.py `_coolstep_refresh` runs when a run
    starts and on MOTIONCAL_STATUS only; discovery.json written at
    klippy:ready keeps the printer.cfg line. What the page shows before the
    first run was not checked here.

11. **note** (outside this change, read not run). TMC2660: its current field
    `cs` is not in engine.FINGERPRINT_FIELDS, so a run-current change there
    holds no table back. Kalico: the last retract after a sensorless home
    with a homing current is generated after Klipper's copy of irun is back.

12. Whole suite: the one failure (tests/test_install_moonraker.py, README
    text) is not in the phase files.

## Checked and found correct

* The rule itself: 4.79 million pairs (s/brute.py, six driver types, new
  and old tables) and s/attack.py (strings, None, floats, bools, missing
  fields, records that do not fit their fingerprint, wrong driver names,
  unknown driver, TMC2660): no table applied where CoolStep can act on one
  side, and no release that 0.40.2 held unless both sides cannot act.
* Sensorless homing, Klipper batch mode, stock and Kalico: TMC5160 with
  CoolStep acting, TMC2209 (earlier reviewer's logs h5, h9), TMC2240 with
  StallGuard4 (h4, stock): the table is back on at the first pass after
  every homing move, no flapping, a calibration after homing stores the
  normal fields. Records are only taken inside G-code commands, which cannot
  overlap a homing move.
* TMC autotune timing: the judgement is made again at every step generation
  pass (PhaseEngine._flush_cb, before the steps are made, both firmwares),
  nothing is cached; with fields written after start-up the table came on
  at the next pass (rig at2). Before the motors are enabled the status says
  "electrical angle unknown", so no stale CoolStep sentence shows.
* Cost: about 22-43 us per motor and pass here against 8-24 us in 0.40.2
  (loaded machine); about 4 passes a second while moving; skipped while
  homing.
* Calibration with CoolStep acting completes; console line, meta, report
  and table record agree; speed conversion matches Klipper's TMCtstepHelper
  (156 -> 30.0 mm/s for the 2.4's geometry; rig 60.1); "N of M" counts the
  motor speeds; "set by TMC autotune" is right because autotune always
  writes semin; README wording on semin 0 confirmed.
* Compatibility: 0.40.2 plugin on 0.40.3 tables in Klipper batch mode
  (apply, hold on semin 2 -> 0, REBUILD keeps the record), back to 0.40.3
  (record still judged), REBUILD while the driver differs, RESTORE.
  discovery.fingerprint() hashes identical for six configs.
* drivercalc.coolstep_state against the datasheets (web): TMC2240 and
  TMC5160 window TCOOLTHRS >= TSTEP >= THIGH, semin 0 off; TMC2209 window
  TCOOLTHRS >= TSTEP > TPWMTHRS, StealthChop only.
* tests/test_phase_coolstep.py: 69 passed (Python 3.13 and 3.8).

## Could not check

* Anything on a real printer; the real klipper_tmc_autotune (the rig writes
  the fields itself; its source was read for when and what it writes).
* How large the effect of findings 1 and 2 is on a print.
* Whether a real TMC5160 leaves StealthChop at TCOOLTHRS as its datasheet
  says.
* Kalico for the TMC2240 homing run and for the downgrade run (stock only).
* The page.

Rig residue outside the repo: mc_rev_at.py and mc_rev_dbg.py are linked
into klippy/extras of /home/claude/ref/klipper and /tmp/kalico_src/be.
