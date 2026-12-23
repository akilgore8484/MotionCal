# Drivers tab and driver settings: build notes for MotionCal 0.40.0

What the feature does is described in the README. These notes record what it was checked against, how it was tested and what was not tested.

## Commands and options

* `MOTIONCAL_DRIVER_REPORT [STEPPER=]`: the report as text. Reads only;
  allowed while printing.
* `MOTIONCAL_DRIVER_SET STEPPER=a[,b] [COOLSTEP=0|1] [HYSTERESIS=0|1]
  [QUEUE=1|SAVE=1] [AUTOTUNE_OFF=1] CONFIRM=1`: put MotionCal's proposal into
  the driver(s); HYSTERESIS=1 adds hstrt/hend from the formula (since 0.40.1 on TMC2660
  drivers only; refused elsewhere, see "0.40.1")
  (SET_TMC_FIELD, read back). Without QUEUE/SAVE it lasts until the restart;
  QUEUE=1 puts it on the waiting list; SAVE=1 queues it and saves the whole
  list. With TMC Autotune on that motor, QUEUE/SAVE need AUTOTUNE_OFF=1.
* `MOTIONCAL_DRIVER_MOTOR STEPPER= MOTOR=<list name> | RESISTANCE= (ohm)
  INDUCTANCE= (H) HOLDING_TORQUE= (N*m) MAX_CURRENT= (A) STEPS=200|400
  [VOLTAGE=] [COOLSTEP=0|1] [SAVE=1]`: record the motor; always goes on the
  waiting list (QUEUE=1 is accepted and means the same).
* `[motioncal_driver <stepper>]` options (klippy_extras/motioncal_driver.py):
  `motor` (list name or `custom`; now optional), `resistance`, `inductance`,
  `holding_torque`, `max_current`, `steps_per_revolution`, `voltage`
  (default 24 V assumed; a TMC2240's own reading wins), `coolstep` (False).
  Documented in config/motioncal.cfg.
* Web: endpoint **`motioncal/driver_report`** (`stepper`: "" for all;
  `coolstep`: "", "0" or "1"; `hysteresis`: "" or "1"), web commands
  **`driver_set`** (now also takes HYSTERESIS) and
  **`driver_motor`**.

## What was verified against which document (this session, by fetching it)

| Rule / formula | Document |
|---|---|
| slow decay = 24 + 32*TOFF clocks; TOFF 1 "use only with TBL >= 2"; TBL 16/24/32/40 clocks, 0 or 1 recommended; 12 MHz | TMC2209 datasheet rev. 1.09, 5.5.1 |
| SpreadCycle 16 to 30 kHz; worked example 25 kHz, 50 % slow decay, TOFF 3; slow decay 30 to 70 % of a cycle | TMC2209 rev. 1.09 ch. 7; TMC2160A rev. 1.10 ch. 7 |
| the same TOFF/TBL rule, TBL 16/24/32/40 | TMC2225 datasheet rev. 1.15, 5.4.1 (used for the tmc2208 section) |
| TBL 16/24/36/54, 1 or 2 recommended; TOFF rule; TSTEP = fCLK / fSTEP256 and the three thresholds | TMC2160A datasheet rev. 1.10, 5.3.2 and 5.2 (used for tmc5160) |
| SpreadCycle 25 to 40 kHz; TBL 0 only with an external clock <= 8 MHz; TOFF 1 with at least 24 clocks blank; "CoolStep requires that StallGuard be tuned prior to use"; SG2 in SpreadCycle, SG4 in StealthChop | TMC2240 datasheet (analog.com) |
| StealthChop lower limit = tBLANK * fPWM * VM / RCOIL (example 225 mA); PWM_FREQ table; "20 to 50 kHz is good for most applications" | TMC2209 6.3.1 / table 6.1; TMC2160A 6.3.1; TMC2225 6.3.1; TMC2240 |
| lower limit for start hysteresis, with the worked example (6.4 mA, 8.5 mA, 5.2, "6 to 10 can be used"); slow decay 12 + 32*TOFF; TOFF 1 with 24 clocks blank; SEIMIN half / quarter | TMC2660 datasheet, 9.1, 6.6, 9, 6.7 |
| "20%-30% of the hysteresis value to hysteresis start" | AN-001 |
| CoolStep's window: TCOOLTHRS >= TSTEP > TPWMTHRS, "only with StealthChop"; going to SpreadCycle "also disables CoolStep and StallGuard"; SEMIN = 1 + SGTHRS/16; seimin 0 only with IRUN >= 10, seimin 1 only with IRUN >= 20 | TMC2209 rev. 1.09, TCOOLTHRS register and 12.2 / 12.3 (fetched again after the review) |
| CoolStep's window TCOOLTHRS >= TSTEP >= THIGH | TMC2160A rev. 1.10, 5.2; TMC2240 TCOOLTHRS register |
| Klipper writes tcoolthrs 0 unless coolstep_threshold is set | Klipper tmc.py, TMCVcoolthrsHelper |
| "effective hysteresis = 4 normally fits most applications"; too high "will lead to more chopper noise and motor power dissipation"; a minimum hysteresis by analog circuitry even at HSTRT 0, HEND 0; "at a current setting of max. 30 the sum is not limited" | TMC2209 rev. 1.09, 7.1 and table 7.1 (fetched again after the review) |
| the lower current limit applies to automatic tuning step AT#1 (standstill, run current); currents below it are possible after a successful tuning | TMC2209 rev. 1.09, 6.1 and 6.3.1 (fetched again after the review) |
| TMC2240: TOFF 1 with TBL >= 2 (CHOPCONF register table) as well as TBL >= 1 (table 13); its worked example uses 12, its tables 24, for the off time; TMC2660 register table: HEND+HSTRT <= 15 | taken from the independent review's reading; not fetched by me |
| clock per driver, the option list per driver section, which sections have StealthChop / virtual endstop / threshold helpers, the TMC2240 voltage conversion (9.732 mV per count) | Klipper source v0.14.0-17 (9ef7a5b), klippy/extras/tmc*.py |

The unit tests reproduce the documents' own worked numbers (5.2; TOFF 3;
225 mA; 23.4/35.1/46.9/58.5 kHz; 24.4/36.6/48.8/61.0 kHz).

**Not covered, and said so in the report itself ("not checked") instead of guessed:**

* tmc2130 and tmc5262: no chopper timing rules and no chopper proposal
  (their datasheets' CHOPCONF pages could not be read; only the clock and,
  for the 5262, the feature list). tmc2660: rules yes, no chopper frequency
  (Klipper's module has no clock for it).
* tmc2208: Trinamic's SpreadCycle band was not found in the part of the
  TMC2225 datasheet that could be read, so its frequency is shown, not judged.
* The hysteresis formula is printed only in the TMC2660 datasheet; the
  finding says so. On low-inductance motors it asks for more than the driver
  allows; that is reported as information ("the formula cannot be met with
  this motor and voltage") and nothing is proposed.
* A doubt that is not settled: the TMC2660 datasheet defines I_COIL as the
  peak coil current "at the maximum motor current setting CS". MotionCal
  reads it as the peak at the setting in use; read as the peak at CS 31 the
  result is lower by (CS+1)/32. At irun 31 both agree; below it the finding
  shows both figures (Voron 0.2 with the review's motor: 4.6 and 3.3).
* When CoolStep acts on tmc2130 and tmc5262 (not read): the card says "not
  known" and changes nothing. The TMC2240's seimin limits (IRUN >= 16 / 28)
  are checked only in StealthChop, as that datasheet states them.
* pwm_ofs / pwm_grad formulas (not verified; left to the driver's automatic
  tuning and the StealthChop test), tpfd (left as it is), StallGuard thresholds
  (the homing test's field), TMC2240 chip features beyond voltage and
  temperature (OFFSET_SIN90 phase matching).
* Speed thresholds are shown, not set: with Autotune off they return to
  printer.cfg at the restart, as the existing dialog already says.
* "CoolStep without tuned StallGuard": MotionCal cannot read whether
  StallGuard was tuned; the warning says exactly that.

## Tested

* `python3 -m pytest -q tests/test_drivercalc.py tests/test_driver_report.py`:
  75 passed (after the review's changes). The second file runs the real Klipper module's methods
  (precheck, live set, commit, SAVE_PENDING, DISCARD_PENDING) with stand-in
  Klipper objects: nothing is sent by the report; QUEUE/until-restart/SAVE;
  Autotune section commented out with backup and its other values kept;
  included-file refusal; a field the driver refuses; the measured driver
  tune unchanged. Fixtures are the three printers of 21 Dec 2026.
* Full `python3 -m pytest -q tests`, run once after the review's changes:
  506 passed, 2 skipped, none failed.
* `python3 test/web/run_all.py --only drivers_view --jobs 1`: ALL PASS
  (three themes, 1300 px and 390 px, the motor picker inside the real view
  with a bracketed list name, one save for the whole list, put back).
  Screenshots in /tmp/drv_shots, looked at in the dark and one light theme.
* **Real Klipper in batch mode** (v0.14.0-17, /home/claude/ref/klipper) and
  **real Kalico** (bleeding-edge-v2 tree): REPORT, DRIVER_MOTOR with
  `MOTOR="ldo-42sth25-1404mac(tim)"`, DRIVER_SET QUEUE, SAVE_PENDING; after
  a restart on the saved config the record reads "saved", no problems; no
  tracebacks. Run again after the review with: semin 2 and tcoolthrs 0
  (a hint, nothing proposed), semin 2 with a threshold (warning, semin 0
  proposed), a refused save while Autotune is on, AUTOTUNE_OFF=1 (section
  commented out, dated backup, Autotune's hstrt/hend/tbl kept), and
  HYSTERESIS=1 on a motor with data (hstrt/hend set only then).
* Similarity scan against the TMC Autotune source: 0 identical runs, 0
  renamed runs, 0 shared literals.

## Not tested

* Any real printer. Every driver type in the take-over.
* The TMC2240 voltage read on hardware (a register read from a web request;
  cached 30 s and skipped while anything runs).
* Fluidd, Safari. (The full browser suite was run on the finished build: 31 of 31 in each theme.)

## 0.40.1

Two things came back from the first real printer (a CoreXY printer with Kalico
bleeding-edge-v2 with TMC2240 drivers), where the Drivers tab read the chip
correctly.

* **The hysteresis hint is gone from every driver but the TMC2660.** On the
  TMC2240 card 0.40.0 said "Hysteresis is below what the TMC2660 formula
  gives" (30.6, where the driver takes 16 at most). The formula is printed in
  the TMC2660's datasheet only, so it is now applied to TMC2660 drivers only:
  finding, proposal row and the opt-in (tick box, `HYSTERESIS=1`) exist
  there and nowhere else. Every other driver has no hysteresis finding and
  nothing in the lamp count; under "Not checked" the card says that Trinamic
  gives no hysteresis formula for this driver, what its own datasheet says
  where that sentence was read, and what is set now. `MOTIONCAL_DRIVER_SET
  ... HYSTERESIS=1` is refused for such a motor ("HYSTERESIS=1 is for
  TMC2660 drivers only ..."; a list with one such motor in it is refused as
  a whole, nothing changed). The proposal rows keep saying "kept: MotionCal
  leaves the hysteresis to the measured driver test".
  "A start hysteresis of around 4 normally fits" is cited for: TMC2209
  (datasheet rev. 1.09, 7.1, read in the review round), TMC5160 (TMC2160A
  rev. 1.10, 7.1) and TMC2240 (SpreadCycle chopper chapter, at table 14);
  the last two were read for 0.40.1 through a page-reading tool, not seen as
  raw pages. For tmc2208, tmc2130 and tmc5262 the sentence was not read, so
  the line there has only its first half.
  On a real TMC2660 the formula still cannot give a figure: it needs the
  chip's clock frequency, and Klipper has none for this chip (it is clocked
  from outside). The card says so under "Not checked", and `HYSTERESIS=1`
  lists the clock as missing. So the tick box cannot appear on a real
  printer today; it is tested with a clock handed to the stand-in.
* **The driver temperature was missing on the real TMC2240 card.** Cause,
  read in both sources (klippy/extras/tmc.py, TMCErrorCheck, stock v0.14.0-17
  and Kalico bleeding-edge-v2, the same code): the firmware reads ADC_TEMP in
  its once-a-second driver check, that check runs only from stepper enable to
  stepper disable, and `get_status()` answers `temperature: None` whenever it
  is not running. 0.40.0 took the status as it came, so with the motors off
  (after a restart, after the idle timeout) there was no temperature, while
  the supply voltage, which MotionCal reads itself, was there. That the
  printer's motors were off when the screenshot was taken is an inference:
  the mechanism is confirmed, that moment is not.
  Now: the status value is used when there is one; otherwise ADC_TEMP is read
  like the supply voltage (one read, kept 30 s, not while anything runs) and
  converted the firmware's way, (adc - 2038) / 7.7. Where a TMC2240 shows no
  value the card says why: "not read while the printer is busy", "the driver
  did not answer", "the driver gave a reading that cannot be right", or "not
  reported by this firmware" (a TMC2240 module without the register; neither
  firmware here is like that). Drivers without the sensor show nothing.
* **Console report.** `MOTIONCAL_DRIVER_REPORT` typed in the console never
  showed the supply voltage in 0.40.0: the busy check saw the report's own
  command. From the console the two reads are now allowed unless a print is
  active, a MotionCal test runs or the printer is still moving.
* **The stand-in** (test/web/mock_drivers.py) hid the temperature fault by
  handing over a value directly. It now goes through the real function with
  the firmware's behaviour (no motor switched on after a restart), and has a
  TMC2660 motor ("extruder"). `/mock/drv?enable=…&busy=…&clock2660=…&forget=1`
  steers it.

Tested for 0.40.1: tests/test_drivercalc.py and tests/test_driver_report.py
(88; the whole unit suite 519 passed, 2 skipped); browser `drivers_view` (86
checks) plus `motor_form`, `themes`, `help_view`, `stealth_view`,
`homing_view`, `exp_apply`; batch mode on stock Klipper (TMC2240 and TMC5160
configs) and Kalico bleeding-edge-v2 (TMC2240): report, motor choice, the
refusal of HYSTERESIS=1, DRIVER_SET; 0 tracebacks. In batch mode every
register answers 0, so the temperature line there reads "the driver gave a
reading that cannot be right": the read path ran, a real value did not.
Not tested: the temperature read on a real TMC2240 (the supply voltage read
by the same route did work on that printer); a real TMC2660.

## After the independent review

Changed in motioncal/drivercalc.py, driver_report.py, the page, the mock and
the tests (finding numbers of /tmp/build040/review_calc.md):

* **F1** CoolStep is "active" only with semin > 0 and a CoolStep threshold
  (tcoolthrs > 0) and a non-empty speed window; on a TMC2209 also only in
  StealthChop. Otherwise a hint "semin is set but CoolStep cannot act:
  reason" (or "not known" when the threshold cannot be read or the driver's
  conditions were not read). The proposal switches semin off only where
  CoolStep is active; an idle semin is left alone, because changing it would
  only hold a phase table back. The sentence beginning "(Measured once, on a
  Voron 0.2 with CoolStep on" is removed. A card can no longer show the
  warning beside "CoolStep and stall detection above: off" (unit test and a
  browser check).
* **F2** No TypeError when the StealthChop floor is unknown: "kept: not judged".
* **F3** Hysteresis from the TMC2660 formula is information. It is in the
  proposal only with the tick box "Also set the hysteresis from the TMC2660
  formula" (off by default; HYSTERESIS=1 on the command), never when the
  formula cannot be met (no more "16"). The I_COIL reading doubt is in a code
  comment, in the finding (both figures) and above.
* **F4** TMC2240 toff 1: tbl 2 is OK, tbl 1 a hint that the datasheet gives
  both answers, tbl 0 a warning.
* **F5** The hstrt+hend sum warning only at current setting 31 (cs on the
  TMC2660, whose limit is 15).
* **F6** StealthChop: the hold-current note is gone; the warning now reads
  "automatic tuning cannot work at this run current" and is made only with
  pwm_autoscale 1 (pwm_autoscale 0: listed as not checked).
* **F7** Comment on the TMC2240's two off-time expressions.
* **F8** toff changes only when the frequency finding is a warning, and to
  the nearest value whose estimate is inside the band.
* **F9** The hysteresis row says that its figure was worked out for the new
  toff.
* **F10** TMC2209 CoolStep text softened to what that datasheet says (SEMIN
  derived from a tuned SGTHRS); "tune StallGuard first" is cited only on the
  TMC2240 and TMC5160. Added: seimin against the smallest allowed IRUN.
* **F11** No hysteresis finding or proposal with chm 1.
* **F12** TMC2240 in StealthChop names sg4_thrs.

Not changed: nothing was left out. Two things rest on the review's reading
rather than my own fetch (the TMC2240 CHOPCONF "TBL >= 2" and the TMC2660
"<= 15"); both only make MotionCal more careful.

**What the report would say for tonight's three printers (from the values in
their reports; a live report reads more):**

* **Voron 0.2** (TMC2209, toff 1, tbl 1, hstrt 7, hend 7, semin 2,
  SpreadCycle): two warnings (toff 1 with tbl 1; chopper frequency estimated
  at 32 to 75 kHz against 16 to 30 kHz). semin 2 is a hint only: CoolStep
  cannot act in SpreadCycle on this driver. Proposal: **toff 1 to 3**,
  nothing else. Hysteresis: information once a motor is chosen.
* **Voron 2.4** (TMC5160, toff 4, tbl 1, hstrt 7, hend 9, tpfd 3, irun 31,
  semin 2, SpreadCycle): chopper timing is fine (about 20 kHz) and kept.
  Whether CoolStep is active depends on tcoolthrs and thigh, which the
  reports do not hold; the live card will read them. If it is active the
  proposal is **semin 2 to 0**; if not, **nothing**.
* **Mercury** (TMC5160, toff 4, tbl 1, hstrt 7, hend 9, tpfd 3): chopper
  timing kept. Its reports show neither semin nor the thresholds, so nothing
  can be said about CoolStep from them. From what is known: **nothing**.
