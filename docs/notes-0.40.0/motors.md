# Motor list and the Custom motor: build notes for MotionCal 0.40.0

What the feature does is described in the README. These notes record what it was checked against, how it was tested and what was not tested.

## Commands and options

None of my own. The picker calls the web command `driver_motor` (owned by `drivers`) with:

* a list motor: `STEPPER=<name> MOTOR=<list name> QUEUE=1`
* a typed-in motor: `STEPPER=<name> QUEUE=1` plus those of `RESISTANCE=` (ohm), `INDUCTANCE=` (H), `HOLDING_TORQUE=` (N·m), `MAX_CURRENT=` (A), `STEPS=` (200/400) that were filled in. Blank fields are left out. (I first used `STEPS_PER_REVOLUTION`; changed to `STEPS` to match what `drivers` registered.)

New web call `motioncal/motors`: no argument returns `{motors: [...], read_on, torque_units, inductance_units}`; with `custom: {resistance, inductance, inductance_unit, holding_torque, torque_unit, max_current, steps_per_rev}` it returns `{record, warnings}` or `{error}` (the check runs on the printer side, in `motors.custom()`, so the page and the module cannot disagree).

Python interface (`motioncal/motors.py`), unchanged from the stub: `names()`, `get(name)`, `custom(...) -> (record, warnings)`, `MotorError`. Added: `records()`, `check(record) -> warnings`, `torque_to_nm()`, `inductance_to_h()`, `web_list()`, `web(custom_values)`. `get()` ignores case, `-`, `_`, spaces and brackets, and returns a copy.

## Tested, and how

* `python3 -m pytest -q tests/test_motors.py`: 15 passed. Covers the interface, every record complete with an https source, list values pass the same checks typed-in motors get (so no list entry is in the wrong unit), no duplicate names, aliases, name matching, unit conversions (N·m, N·cm, mN·m, kg·cm, oz·in, mH, H, decimal comma), blanks, six kinds of warning, impossible values, the web entry, and that `docs/motors-sources.md` names every motor with its source.
* `python3 test/web/run_all.py --only motor_form --jobs 1`: ALL PASS, 55 checks: list from the printer, in-use motor shown whatever its spelling, unknown and typed-in motors in use, datasheet links (https, new tab, noopener), search by number / maker / older part number, no-match text, focus kept while typing, state kept when the view is rebuilt, what Use sends, the pair tick, a refusal by the printer shown and not reported as sent, the form (conversions, warnings, refusal, blanks, what Use these values sends), both info texts, no other project named, text contrast in all three themes, 390 px width, no page errors, nothing loaded from outside. Screenshots viewed: instrument, machined, 390 px.
* The full unit-test run on the finished build: 506 passed, 2 skipped.

## Not tested / could not verify

* The picker inside the real Drivers view (it did not exist while I worked; the test uses hosts of its own). Whether `drivers` sets `data-motor`.
* What the printer does with `driver_motor` (owned by `drivers`); my browser test answers that command itself.
* Anything on a real printer. Fluidd, Safari.
* The data: each value was read once by eye from the maker's sheet (LDO and StepperOnline sheets are pictures without text) or from the page's table (MOONS', Motech). Three StepperOnline models were cross-checked against a second page of the maker; the rest have no second reading. Details and the list of what was left out: `docs/motors-sources.md`.
* E3D: no entries; "E3D motors are Motech's" could not be confirmed from a primary source (details in `docs/motors-sources.md`).
* The motors on the owner's Voron 0.2, Voron 2.4 and Mercury are not recorded anywhere, so nothing was assumed; the `ldo-42sth48-2804ah` of the CoreXY printer with Kalico is in the list (0.7 ohm, 0.6 mH, 0.42 N·m, 2.8 A, 1.8°).
