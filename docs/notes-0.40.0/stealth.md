# StealthChop self-tuning: build notes for MotionCal 0.40.0

What the feature does is described in the README. These notes record what it was checked against, how it was tested and what was not tested.

## Commands and options

* `MOTIONCAL_TUNE_STEALTHCHOP [STEPPER=a,b] [ROUNDS=3] [RPM=] [X= Y= Z=] [TAG=] CONFIRM=1`
  STEPPER: default every motor in StealthChop. ROUNDS 1-6. RPM: motor speed
  of the tuning move. Refuses before anything moves when no motor qualifies,
  naming the reason per motor. Records an ordinary run (tests `drivers`,
  `stealth`); the result is in results.json under `experimental.stealth`
  and as summary lines in the report.
* `MOTIONCAL_STEALTH_APPLY STEPPER= PWM_OFS= PWM_GRAD= [QUEUE=1|SAVE=1] [REQ=]`
  Sets the two starting values (SET_TMC_FIELD), then: nothing more (until
  restart), QUEUE=1 (waiting list, kind `stealth`, key `stealth:<stepper>`)
  or SAVE=1 (SAVE_CONFIG now). Read back after the restart by the existing
  cfg_last check.
* Web: commands `tune_stealthchop`, `stealth_apply`; endpoint
  `motioncal/stealth_info` (which motors can be tuned and why not the rest).
* No new printer.cfg options.

## Tested

* `python3 -m pytest -q tests/test_stealth.py`: 41 passed. Planning maths
  for a Voron 2.4 Z (rotation_distance 40, gear 80:16), the Mercury's Z
  (rotation_distance 2), a Voron 0.2 X/Y motor on short travel, an asked-for
  RPM and a StealthChop threshold; the AT#1 time; TPWMTHRS to speed against
  Klipper's own formula; driver limits; the lower current limit against the
  datasheets' worked example (225 mA); the AT#2 condition; judging (agree,
  disagree, unsettled, too slow, too fast, one round, no answer, all zero);
  the whole test against a pretend printer (four Z motors in one move, Z
  never below the start or past the limits, back at the start, only
  pwm_autograd written and put back, a silent driver not holding up the
  others, an X motor moving alone); saving (queue, put back, commit, direct
  save, Autotune blocking and unblocking, included file).
* Whole unit suite on the finished build: 506 passed, 2 skipped.
* Browser: `python3 test/web/run_all.py --only stealth_view --jobs 2`:
  `stealth_view` and `stealth_view@none` pass (tile and label, start dialog
  with the motors left out and why, the command sent, report card, Use…
  dialog, waiting list, put back, one save and its confirmation, refusal
  with the reason for a motor with TMC Autotune, greyed-out tile when no
  motor is in StealthChop, text contrast of the card in the machined and
  clean themes, 390 px width, no page errors). Screenshots of the card in
  all three themes viewed: /tmp/stealth_shots.
* Klipper batch mode, stock (9ef7a5b) and Kalico bleeding-edge-v2, with a
  TMC2209 Z in StealthChop (configs and sequences in /tmp/sth): the command
  without CONFIRM, the run, QUEUE, SAVE_PENDING, the restart read-back
  ("batch saved []" on both), DISCARD_PENDING, the until-restart path, the
  refusal for a SpreadCycle motor; 0 tracebacks, 0 internal errors,
  MC_JSONCHECK ok. Batch mode has no driver, so every read-back is 0 and
  the result correctly says "PWM_OFS_AUTO read 0 every time".

## Not tested

* Anything on a real driver: whether the read-back values make sense,
  whether the driver really goes back to the printer.cfg gradient when
  pwm_autograd is switched off (stated in the TMC2240 sheet's PWMCONF
  description only; on every driver the test checks it by reading back and
  says so in the report when it did not), reading PWM_SCALE in the middle
  of a move over UART/SPI on a loaded printer.
* TMC2208, TMC5160 and TMC2240 sections beyond the pure maths (the pretend
  driver and the batch run use tmc2209 fields).
* The TMC5160's own datasheet could not be read past its register chapter
  in this session; the tmc5160 section uses the TMC2160A sheet (same
  Klipper section, same StealthChop2 text). Its TPOWERDOWN note was read in
  TMC5160 rev. 1.03 and is the same.
* The lower-current-limit check with a real motor record: it reads
  `printer.lookup_object("motioncal_driver <stepper>")` for `.record` or
  `.motor` (then `motors.get`) and `.voltage`; with the stub it reports
  "not checked: the motor's coil resistance is not known".

## After the independent review

The reviewer found the test safe to try and listed five points; all are in.

1. **Restarting the gradient.** Each round switches pwm_autograd off and on,
   which puts PWM_GRAD_AUTO back to the printer.cfg value, so the first pass
   of a round is like the first move after power-up. Checked again in the
   TMC2209 sheet (sections 6.1 to 6.5 and PWMCONF): it names no other way to
   restart the learning than power-up, and it confirms that with
   pwm_autograd at 0 the gradient is held at PWM_GRAD (so that rule is now
   read in two sheets, TMC2209 and TMC2240). It also says high acceleration
   during AT#2 asks for a faster regulator. Kept the restart; the passes now
   accelerate gently (Z_ACCEL 50 mm/s^2, XY_ACCEL 1000 mm/s^2, own choices,
   set as a toolhead limit for the test and put back by the run); a Z
   result, the console and the run summary say "Home Z and level the gantry
   again (for example QUAD_GANTRY_LEVEL or Z_TILT_ADJUST) before printing"
   ("Home Z again" for a single Z motor); the start dialog says it too.
2. **stealthchop_threshold: 0** is now reported as "this motor runs
   SpreadCycle (stealthchop_threshold is 0, so StealthChop only holds it at
   standstill); nothing to tune", not as StealthChop "ending at 0.00 mm/s".
   A small but real threshold reads "in StealthChop only below 0.00937 mm/s
   (0.07 RPM, its stealthchop_threshold) and in SpreadCycle above".
3. **Console start behind a running test** is refused: `refuse_if_busy()`
   in exp_stealth.py, called first by `precheck()`. It refuses while
   `web.task` is set, and refuses a command that begins within 2 s
   (QUEUED_WINDOW) of the end of a MotionCal test, because such a command
   waited behind it in Klipper's own queue. Side effect to know: a macro or
   G-code file that chains this test directly behind another MotionCal test
   is refused as well; put a pause of 3 s between them. Klipper's batch mode
   never waits, so there only the first check applies (the batch sequences
   in /tmp/sth still pass on stock Klipper and Kalico, 0 tracebacks).
4. **stealth_info and the main loop.** `info()` reads printer.cfg and its
   includes only while the printer is idle. While a MotionCal test runs or
   the printer prints or moves (`web._moving()`), it serves the last answer
   again (`held: true`); if there is none yet, it answers without the part
   that needs files (`can_save: null`, "not checked while the printer is
   moving"), and the Use… dialog then shows saving as not possible for the
   moment. No shared file was touched for this.
5. **Outcome box:** after a save of pwm_ofs / pwm_grad the page no longer adds the phase-correction note; those two values are not part of what a phase table depends on.

Tests added for 2, 3, 4 (and 1): `test_threshold_zero_is_spreadcycle_not_stealthchop`,
`test_threshold_zero_motor_is_reported_as_spreadcycle`,
`test_stealthchop_only_at_a_crawl_is_refused_with_a_readable_figure`,
`test_refused_while_a_test_runs_or_right_behind_one`,
`test_status_reads_no_files_while_the_printer_is_busy`,
`test_passes_accelerate_gently_and_z_asks_for_levelling_afterwards`.
`tests/test_stealth.py`: 41 passed. `run_all.py --only stealth_view --jobs 1`:
both pass. Still nothing run on a real driver.

Files changed in this round: `motioncal/exp_stealth.py`,
`tests/test_stealth.py`, `test/web/stealth_view.py`, this file, and two
small Edits inside my block of `web/index.html` (the "after" line on the
card, one sentence in the start dialog's text).
