# Independent review: extruder tests (MotionCal 0.40.1, helper `exttest`)

Reviewer's scratch folder: `/tmp/build0401/review_ext/` (configs, G-code sequences, logs, scripts). Nothing under `/home/claude/motionlab` was changed by this review; all runs used `PYTHONDONTWRITEBYTECODE=1` and their own data folders.
Trees used: stock Klipper 9ef7a5b (`/home/claude/ref/klipper`), Kalico fb4e09b (`/tmp/kalico_src/be`), both in batch mode with the Linux MCU dictionary.
Line numbers are for `motioncal/exp_extruder.py` (unchanged since 07:49) unless another file is named. `web/index.html` was edited by someone else during the review (08:18, tower work), so the page is cited by function name.

How to repeat a batch run: `cd /tmp/build0401/review_ext && ./go.sh s|k <folder> <sequence.gcode>` (runs klippy, decodes the MCU command stream with Klipper's own `parsedump.py`, counts the extruder's steps with `stepcount.py`). Driver writes are logged by two `gcode_macro` wrappers (`macros.cfg`, lines `TMCW` / `TMCC` in the logs), because Klipper's batch mode sends no TMC UART traffic.

Severity as defined by the lead. Several BLOCKERs apply only to certain configurations; that is said in each.

---

## Findings

### 1. BLOCKER: two "Use…" in a row, then "put back", leaves the driver in StealthChop at reduced current while MotionCal says the printer is back to what it was

Evidence, `./go.sh s twouse t12.gcode` (`twouse/s.log`):

```
MOTIONCAL_EXTRUDER_APPLY MODE=stealthchop CURRENT=0.6 QUEUE=1
MOTIONCAL_EXTRUDER_APPLY HSTRT=2 HEND=3 QUEUE=1
MOTIONCAL_DISCARD_PENDING
  TMCW FIELD=hstrt VALUE=5
  TMCW FIELD=hend VALUE=0
  MotionCal: put back: extruder driver: hstrt 2, hend 3
  MotionCal: the printer is back to what it was; nothing was saved
MC_EXTSTATE  mode "stealth", current 0.612, irun 19, tpwmthrs 0     (start: "spread", 0.857, irun 27, tpwmthrs 1048575)
```

Cause: `cfgsave.pending_add` (cfgsave.py:923) replaces the waiting item of the same key and keeps the first `before`; `put_back` (1935-1949) restores only the keys of the latest item's `values`. The first row's mode and current are never restored. The same replacement means a later save writes only the second row's options, while until the restart the driver runs the first row's StealthChop and current under a waiting-list title that only says "hstrt 2, hend 3".
This is the natural page flow: click Use… on one row, then on another.

Fix: in `apply()`, when an `extruder` item is already waiting, first put that item back completely, then apply the new row (so the driver equals baseline + the new row, which is what was measured). In `put_back`, restore every key of `before` with `raw_mode`, forced, and read back; say "back to what it was" only after the read-back agrees.

### 2. BLOCKER (Kalico, `[extruder]` without its own stepper plus a synced `[extruder_stepper]`): the test crashes Klipper into shutdown

Evidence, `./go.sh k nostep_k t6.gcode` (`nostep_k/k.log`):

```
File ".../exp_extruder.py", line 1178, in _enable
    return bool(se.set_motors_enable([NAME], on))
KeyError: 'extruder'
Transition to shutdown state: Internal error on command:"MOTIONCAL_TEST_EXTRUDER"
```

Stock Klipper with the same config refuses cleanly ("this printer has no [extruder] with a motor of its own", `nostep_s/s.log`). Cause: `_extruder()` (836-842) takes `ex.extruder_stepper.stepper`. In Kalico `extruder_stepper` is a property returning `extruder_steppers[0]` (kinematics/extruder.py:538-540), which is the synced `[extruder_stepper belted]` when `[extruder]` has no motor. The test then plans from the wrong stepper and enables a motor named `extruder` that does not exist. No step was sent (step count 0), but the printer shuts down.

Fix: take the stepper by name, `force_move.lookup_stepper("extruder")` (exists in both trees), and refuse when it is missing or when `stepper.get_name() != "extruder"`. Catch `KeyError`/other non-command errors from `_enable` and turn them into `ExtruderError`.

### 3. BLOCKER (driver with a speed threshold, `stealthchop_threshold` above 0): after the first StealthChop row every later measurement runs in StealthChop but is recorded as another state

Evidence, `./go.sh s mixed t3.gcode` (config as the rig's, `stealthchop_threshold: 5`, so TPWMTHRS 220; `mixed/s.log`):

```
TMCW pt=111.019 tpwmthrs 1048575, en_spreadcycle 0      (SpreadCycle row)
TMCW pt=119.434 tpwmthrs 0, en_spreadcycle 0            (StealthChop row)
TMCW pt=139.555 ... hstrt/hend only ... until pt=206.875 (baseline again, 4 chopper rows, baseline, confirm rounds)
TMCW pt=216.591 ... tpwmthrs 220                         (final restore)
Result: "StealthChop at low speed, SpreadCycle above · ... hstrt 4 hend 2 ... was 32 % quieter (not a clear win)"
```

Between 119 s and 216 s no write touches the mode. `apply_state` (1425-1431) only knows `spread` and `stealth`; for a wanted `mixed` state it writes nothing, so "the settings at test time" are re-measured in StealthChop, and the chopper stage (hysteresis, which acts only in SpreadCycle) is run in StealthChop. Baseline mean, scatter and every "against test time" figure are then wrong. The final restore is exact.

Related, same root: with no `stealthchop_threshold` option at all (GCONF en_spreadcycle 1) the repeats of "the settings at test time" are measured with en_spreadcycle 0 and TPWMTHRS at maximum, not in the register state the test started from (`./go.sh s nothr t4.gcode`, `nothr/s.log`, writes at pt 122.7, 142.8, 163.0). While turning both are SpreadCycle, so this one is small, but it is not "measured again" as the notes say.

Fix: keep `raw_mode` in the baseline state and let `apply_state` write exactly those register values whenever the wanted state is the baseline (as `restore` already does); for a `mixed` baseline derive chopper candidates from a real SpreadCycle state. After each `apply_state` compare the returned mode with the wanted one and stop if they differ.

### 4. BLOCKER: the vibration test names a worst flow, a frequency and a wall spacing taken from noise when the motor only adds vibration that is not at 1x/2x/4x of the electrical frequency

Evidence, `cd sim && python3 t_verdict.py` (the module's own `analyze_test` on synthetic recordings with ADXL345-like noise; case B adds broadband noise while the motor turns, case C a strong line at a non-electrical rate such as a gear mesh; in both no line is flagged `seen` at any flow):

```
B: verdict: The extruder motor shakes the toolhead most at about 21 mm3/s (1.84 motor turns per second), mainly at 369 Hz.
   A vibration at that rate would repeat every 0.69 mm along a wall.     points: all "-F" (no line seen, overall above floor)
C: verdict: ... most at about 27 mm3/s ..., mainly at 478 Hz ... every 0.69 mm ...
```

Cause: lines 679-699. A point enters `seen` when a line is seen OR the overall level is 15 % above the standstill floor; the worst list is then sorted by `locked` and the "mainly at" line is the largest of three numbers that are all noise. The same list is written to `extruder_worst.json` and decides the flow rates of the driver tune. The Orbiter is a geared extruder, so vibration that is not locked to the electrical cycle is plausible.

Fix: name a flow, a frequency and a spacing only from lines with `seen` true, and rank by those lines. When only the overall level rises, say that (with the two overall figures) and that nothing in time with the motor's electrical cycle was found, so no spacing can be given; write no worst flows.

### 5. BLOCKER: with nothing but sensor noise the driver tune can announce a clear win, and the row it names is usually not the row that was confirmed head-to-head

The tune has no "is anything above noise" test (the vibration test has one). A real ADXL345 at 3200 Hz reads about 12 mm/s² per line and 21 mm/s² "in time with the motor" from noise alone (`python3 t_measure.py`, T2; noise taken as 160/160/240 mm/s² rms per axis with 37 mm/s² steps, ADXL345 datasheet figures from the reviewer's own knowledge). If the motor's lines are below that, which the notes themselves allow, the tune ranks noise.

Evidence A, full pipeline (`sim/nulltune.py`: the real `run_tune` and `analyze_tune`, every driver state identical, ADXL345-like noise, default options): 53 tunes with no motor signal at all, 1 called a clear win (seed 37):

```
'headline': 'SpreadCycle · 0.60 A · toff 3 hstrt 6 hend 5 tbl 2 · interpolation on was 13 % quieter; read the cautions ...',
'clear': True, 'leader': 'stealth|0.728|3/5/0/2|1', 'best': 'spread|0.600|3/6/5/2|1'
```

In 44 of the 53 the row reported as best was not the leader that the closing rounds measured. (54 more tunes with an identical 40/20/10 mm/s² signal at 1x/2x/4x in every state: 0 clear, best differs from leader in 51. Every tune put the driver back. The run was stopped there for time; results in `sim/null_amp0.json`, `sim/null_amp40.json`.)

Evidence B, the same order of measurements replayed at score level with the real `stage_*`, `state_key` and `judge` (`python3 fastjudge.py`, 20 000 tunes each; the spread 0.075 is what the full pipeline showed):

```
NULL sigma 0.075: CLEAR win in 2.11 %; 61.6 % of those name a row measured once, not the confirmed row
NULL sigma 0.100: 2.65 %        NULL sigma 0.150: 2.85 %
with "the named row must be the confirmed row": 0.90 % (sigma 0.075)
StealthChop truly 30 % quieter, nothing else matters: 47 % of the clear wins name a row that was not the one confirmed;
  76 % of the clear wins name a lower current or interpolation off although neither changes anything
```

Cause: `judge` (470-502) picks the lowest mean over all rows, where a row measured once competes with rows measured three or seven times, and then accepts the confirmation rounds of `tn["leader"]` (769-771) for whatever row it picked. A false clear win here tells the user to cut the extruder current by 30 %.

Fix: (a) before ranking, require the baseline's level to be clearly above the noise reference (the `noise` values `measure` already returns), else report "the motor's shaking is not measurable with this sensor; nothing can be ranked"; (b) "clear" only for the leader, judged on the closing rounds alone (they are independent of the selection), with at least three rounds; (c) when two rows are within the spread, name the one that changes least, and never present a current reduction as the gain when the same mode at full current is within the spread.

### 6. SHOULD-FIX: one failed write stops the whole restore, and on an error exit the console never says the driver was left changed

Evidence, `cd sim && python3 t_restore.py` (author's pretend printer; Stop arrives in StealthChop at 70 % current; the first write of the restore, `toff`, fails once):

```
after:  stealth 0.6 {'en_spreadcycle': 0, 'tpwmthrs': 0, 'irun': 19}
after text: NOT everything could be put back: Klipper refused while putting the settings back (...); tpwmthrs is 0, was 1048575; irun is 19, was 27; ...
```

`restore` (1466-1476) calls `apply_state` once; the first exception ends it, so mode and current are never attempted. It is reported honestly, but only in the result and `meta["errors"]`.
`python3 t_restore2.py` (a move fails and the driver stops answering): the only console line of the whole run is the opening one, which promises "every setting is put back at the end"; the line `extruder driver: ...` at 1719 sits after the `finally` and is skipped when an exception passes through. On a non-Stop error no analysis runs either, so no card shows it.

Fix: restore field by field, each in its own try, current and mode first, one retry; print the restore outcome inside the `finally`; when not restored, raise a message that says so.

### 7. SHOULD-FIX: `MOTIONCAL_EXTRUDER_APPLY` accepts what the tune itself rules out

Evidence, `./go.sh s save_s t10.gcode` (same on Kalico, `save_k`):

```
MOTIONCAL_EXTRUDER_APPLY TOFF=1 TBL=0     -> written: toff 1, tbl 0 "applied until the next restart"
MOTIONCAL_EXTRUDER_APPLY CURRENT=0.01     -> written: irun 0, ihold 0 (0.03 A) "applied until the next restart"
```

The project's own table has `toff1_tbl: 2` for the TMC2209 (drivercalc.py:41; TOFF 1 only with TBL 2 or more is also the datasheet rule as the reviewer knows it) and the tune enforces it through `chop_ok`, but `_save_precheck` (1773-1787) only calls `check_chop`. There is no lower bound for CURRENT and no IRUN minimum for StealthChop, although the tune leaves such rows out. With SAVE=1 these go to printer.cfg. The page only sends measured rows; the console and the web command accept anything.

Fix: run `chop_ok` on the merged state, refuse a current below the lowest the tune would try (70 % of the configured run_current) and StealthChop below the driver's IRUN minimum.

### 8. SHOULD-FIX: switching TMC autotune off for the extruder does not keep what autotune set outside the `driver_*` options, and the dialog says it does

Evidence, `./run.sh s at t13.gcode` then `t14.gcode` (rig's stand-in autotune, which sets hstrt, hend, tbl and TCOOLTHRS 120):

```
before:  TCOOLTHRS: 00000078 tcoolthrs=120
MOTIONCAL_EXTRUDER_APPLY HSTRT=2 HEND=3 SAVE=1 AUTOTUNE_OFF=1 -> saved: driver_tbl = 1, driver_hstrt = 2, driver_hend = 3; record "saved"
after the restart:  TCOOLTHRS: 00000000
```

`commit` (1911-1919) carries over `driver_*` fields only. The real klipper_tmc_autotune also sets TPWMTHRS and the StealthChop switch (reviewer's knowledge of that plugin, not checked here), so after the save the motor can run in another mode than the one measured, with nothing said. The X/Y dialog lists such thresholds (`threshold_changes`); the extruder dialog (`extApply` in web/index.html) says it "keeps the other driver values autotune had set".

Fix: when autotune is switched off, always save the mode of the driver as it is now (`stealthchop_threshold`), list threshold registers that will change as the X/Y dialog does, and correct the sentence.

### 9. SHOULD-FIX: options are checked after the run has started

Evidence, `forbid/s.log`: `MotionCal: run 20261222-080716: drivers, extruder` precedes `ACCEL may not be above the extruder's max_extrude_only_accel`; the same for `STAGES=bogus`, `FLOWS=900`, a wrong `CHIP`, `FLOW_MIN=300`. By then the toolhead has travelled to the middle of the bed (klippy_extras/motioncal.py:1581 runs before 1642) and a run folder exists. `CANDIDATES=0:5:2` is refused only after the baseline has been measured (`cand/s.log`: three strokes, then "toff must be 1 to 15"; driver put back). The notes say "a refused option changing nothing at all".

Fix: parse and plan in `precheck` (everything `plan_test`, the STAGES/FLOWS/CANDIDATES parsing and `_chips` need is available there).

### 10. NOTE: what the "read back" covers on a TMC2208/2209

`chip_state` (1443-1463) reads CHOPCONF and GCONF. TPWMTHRS and IHOLD_IRUN are not readable on these drivers (not in Klipper's `ReadRegisters`, tmc2208.py:19-23), so the mode threshold and the current are confirmed from Klipper's record only, while the text says "every driver setting was put back and read back (from the driver chip and Klipper's record)". DRV_STATUS is readable and has `stealth` and `cs_actual` (tmc2208.py:148-149): reading it at standstill after the restore would confirm mode and current scale from the chip. Also compare `vsense` from the CHOPCONF read.

### 11. NOTE: sensitivity on a real ADXL345 is far below what the author's rigs assume

The unit fake uses 2 mm/s² noise, the batch accelerometer and the synthetic recordings 20 mm/s²; an ADXL345 at 3200 Hz has roughly 160 (X, Y) to 240 (Z) mm/s² rms (reviewer's datasheet knowledge). `python3 t_measure.py`, T1b: with that noise a true 50 mm/s² line is flagged in 18-19 of 20 recordings, a 30 mm/s² line in 3-5 of 20, a 20 mm/s² line never. Amplitudes are recovered correctly (51 ± 3 for 50). Expect "does not measurably shake" from the vibration test unless a line exceeds about 40 mm/s², and see finding 5 for what the tune does then.

### 12. NOTE: no check against the sensor's Nyquist frequency

`python3 t_edge.py`: with a 1600 Hz sensor (LIS2DW) and a 0.9 degree motor the 4x line at 35 mm³/s is at 1241 Hz; an unrelated 359 Hz vibration is reported as that line (101 of 100 mm/s², seen). Same with an ADXL345 and FLOW_MAX=100 (1773 Hz). The owner's Orbiter with an ADXL345 and default flows tops out at 621 Hz, which is fine. Fix: leave out orders above 0.45 x the measured sample rate and say so.

### 13. NOTE: the "at least 8 electrical cycles" rule is capped at twice HOLD

Line 218. For a geared extruder it holds (13 cycles at 2 mm³/s). For an ungeared one (rotation_distance 33.5) at 2 mm³/s it gives 3.7 cycles and a strong line is never flagged: `t_edge.py`, "200 mm/s2 line reads 201, noise reference 149, seen 0/10". Fix: skip such flows with the reason, or widen the detune distance with the window.

### 14. NOTE: smaller points

* `max_extrude_only_distance: 0` (allowed by Klipper, meaning no extrude-only move) is taken as "no limit": `plan_points` with `max_dist` 0 plans a 22.3 mm stroke (line 203 `or 0.`, 190 `if max_dist and`). Treat 0 as "refuse".
* A Stop before the first measurement produces the headline "the settings at test time were as quiet as any tried" with zero rows (`python3 t_stop0.py`).
* `hot()` (954-972) swallows any exception from the heater status; temperature and target are then unknown and nothing is refused. Refuse when the hotend cannot be read.
* Only `filament_switch_sensor` and `filament_motion_sensor` are recognised; `hall_filament_width_sensor`, `tsl1401cl_filament_width_sensor` and third-party sensors are not, and the page then says no sensor is set up (true as far as the check goes). A sensor section name with a space would make `SET_FILAMENT_SENSOR SENSOR=a b` fail (1199 uses everything after the first word, Klipper the last word); the test then ends before the motor moves.
* Saving "SpreadCycle" writes `stealthchop_threshold: 0`, which in both trees means StealthChop while standing and SpreadCycle while turning (tmc.py `TMCStealthchopHelper`), exactly the state measured. The dialog should say that in words; true SpreadCycle at standstill needs the option removed.
* `now["current"]` is the driver's quantised current (0.612 A for a 0.600 request), so `apply_state` writes SET_TMC_CURRENT again at every change of state (21 writes of 0.600 in the full tune, `tune_k/k.log`); harmless, same IRUN each time. Rows are labelled 0.60 A while the driver holds 0.61 A.

---

## Checked and found correct

Motor motion (priority 1)
* `force_move.manual_move` is the same function in both trees (diff read). Read `stepper.py`, `kinematics/extruder.py`, `toolhead.py`, `stepper_enable.py`, `tmc.py` in both. Kinematics and trapq are swapped and restored, the MCU position is kept by `set_stepper_kinematics`, the extruder's own commanded position is not touched.
* Step counts from the MCU command stream, both trees identical: vibration test 12 recordings, out by -852 ... -15182 microsteps and back to 0 each time (`base`, `basek`); full tune 99 strokes (93 recordings and 6 warm-ups of 6400 microsteps), position never above the start, 0 after every pair (`tune`, `tune_k`). A following `G1 E-1` gives exactly -682 steps.
* With `gear_ratio: 50:10`, `full_steps_per_rotation: 400`, 32 microsteps and `pressure_advance: 0.04`: 4.54 mm per motor turn and 0.045 mm per cycle reported (correct), extrusion moves before and after the test land on the exact step (final 8466 = 3 mm) in both trees (`gear_s`, `gear_k`).
* A synced `[extruder_stepper]` sends no step during test and tune; unsync and resync of the extruder's own stepper changes nothing (`sync_s`, `sync_k`, `t6.gcode`, `t7.gcode`).
* Speed, acceleration and stroke stay within `max_extrude_only_velocity/accel/distance` (`plan_points`, `stroke`, `_warm_up` read; a 10 mm limit shortens the hold to 0.66 s). Top step rate with the Orbiter figures: 9 928 microsteps/s at 35 mm³/s (smallest interval in the stream 96.5 µs), 81 876/s at 120 mm/s; no load for any MCU.
* Recordings are aligned by print time on both sides (accelerometer samples and `get_past_mcu_position`), so a driver on another MCU than the accelerometer is handled by Klipper's clock sync; the lock-in uses magnitudes only.

Interlocks (priority 2)
* Without NO_FILAMENT or without CONFIRM nothing moves; not homed, heater target set (M104 S200), a print active (`_guard`), another MotionCal test, are refused (`forbid/s.log` and code). The web command adds CONFIRM=1 itself as for every moving test; NO_FILAMENT is sent only from the ticked box, and the server needs it. No other command can start these tests (`TESTS` does not contain them).
* Sensor object names and status keys (`filament_detected`, `enabled`) are the same in both trees. Disabling motion sensors is justified: during `manual_move` Klipper's `find_past_position` uses the temporary position offset, which can read as a runout. Re-enabling sits in the `finally` of both tests.
* Idle timeout cannot fire while the command holds the G-code mutex (`check_idle_timeout` in both trees). In a shutdown the restore fails fast and a restart reloads printer.cfg.

Driver writes (priority 3)
* All writes go through SET_TMC_FIELD / SET_TMC_CURRENT on the reactor, after `wait_moves` and a 0.25 s dwell, and before another 0.25 s dwell; none from a worker thread. Values in the full tune: toff 3-5, tbl 0-2, hstrt 0-6, hend 0-5, intpol 0/1, tpwmthrs 0 or 1048575, currents 0.600 / 0.728 / 0.857 A (never above the start). TPWMTHRS semantics match `TMCStealthchopHelper`/`TMCtstepHelper` in both trees (0 gives 0xfffff; 999999 gives 0 for any real extruder).
* Quantised current restores to the same IRUN/IHOLD/vsense (Klipper's rounding is idempotent; checked in the logs: irun 27 before and after).
* `ml.offload(ml.samples_of, ...)` predates this work and reads a finished client; `measure` and `save_npz` touch no Klipper object.

Save path (priority 4)
* Written to `[tmc2209 extruder]`: `driver_toff/hstrt/hend/tbl`, `stealthchop_threshold` (999999 or 0), `run_current`, `interpolate = False/True`. Lower-case option names are read by Klipper; existing upper-case lines (`driver_TOFF: 3`) are commented out by SAVE_CONFIG. After a restart both trees hold toff 4, hstrt 2, hend 3, tbl 1, StealthChop (tpwmthrs 0), irun 19, intpol 0 and the record says "saved" (`save_s`, `save_k`). CURRENT above the configured run_current is refused.
* With the extruder and its driver in an included toolboard file (as with LDO's nitehawk-36.cfg) everything is read without pointing MotionCal at the file; a save is refused naming the lines, and with INCLUDES=1 the lines are commented out in the include file and the values saved; read-back "saved" (`inc`, `t15.gcode`).

Measurement and arithmetic (priority 5)
* Derived independently: filament area 2.4053 mm², line 0.0814 mm², 100 mm/s of wall = 8.14 mm³/s = 3.385 mm/s of filament = 0.7217 turns/s = 36.09 Hz; 2.771 / 1.386 / 0.693 mm per cycle / half cycle / full step. The module agrees.
* Lock-in: exact without noise at 2, 9, 18, 35 mm³/s; ramps and 60 ms at each end are excluded (2 x 1.38 s used of 2 x 1.5 s). False "seen" from noise alone: 0 of 900 recordings.
* Klipper's own sample time-stamping (its `ClockSyncRegression`, restarted for each recording, chip rate taken 0.5 % off nominal) costs under 1.5 % at 621 Hz (`python3 t_clock.py`). A constant clock error of 0.1 % would cost 39 % there; white jitter of 100 µs costs 8 %.

Time and blocking (priority 6)
* The full tune queues about 285 s of motion (print time 99.6 to 384.5 s); with per-recording overhead "about 6 to 7 minutes" is plausible. Work on the main loop is the position lookup (2 000 small calls per recording with a pause every 1 000) and two small JSON reads in `info()`.

Regression (priority 7)
* In the shared file the extruder work adds an `elif` in `_execute_tests`, the commands, and loops for kind `extruder`; the one changed condition (`_cfg_after_restart`, driver read-back only for `driver_*` options) gives the same result for the existing driver, StealthChop and homing saves. Whole unit suite: no failure (4 skipped); `tests/test_extruder_tests.py`: 54 passed.

## Not checked

* Anything on hardware: real UART writes and their timing, the StealthChop warm-up, real vibration levels, a real filament motion sensor, chip read-back, "Timer too close" margins on a toolboard.
* TMC2208, 2130, 5160, 2240 inside Klipper (field logic read only). Dual carriage / IDEX. A hot nozzle and a switch sensor reporting filament in batch mode (batch mode cannot produce either; the author's unit tests cover them with fakes, and the code was read).
* The browser page was read, not run.
* The full-pipeline null experiment was stopped at 53 + 54 tunes; the 2 % figure rests mainly on the score-level replay.
* TMC datasheet statements (TOFF 1 with TBL 2 or more, TBL recommendations, write-only registers, ADXL345 noise) and the behaviour of the real klipper_tmc_autotune are from the reviewer's own knowledge.
