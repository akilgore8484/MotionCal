# REV-HOM: independent review of sensorless homing in MotionCal 0.40.3

Reviewer did not write the code. Scratch work: /tmp/build0403/revhom/ (an earlier
reviewer's scratch is there too; reused where checked). No source or test file edited.

## Checkpoints

- start: notes file created; reading contract, builder notes, code. Next: check 1 (re-analyse real runs).
- check 1 (python part): five real run folders re-analysed with runs.analyze_run into revhom/re2; no errors/tracebacks; fields as contract. Next: regenerated report.html text, then wording audit.
- check 1 done: regenerated report.html has no 'real printer', no undefined/None/null; it shows only the new headline (as 0.40.2 did), none of the other new fields. Wording audit of exp_homing.py and [js:homing] read through. Next: unit tests (check 6), then grades (3), batch (4), page (5).
- check 3 done (scripts/grades.py, scripts/edge.py, s2/wall.py in scratch): narrow = width 0..4, moderate = 5..13, comfortable = 14+, same on SGTHRS and SGT; margins and the side of `beside` right on both scales. Found: unjudged "wall" stops counted as "on time" in beside (s2/wall.py); KeyError 'width' on an interrupted run (also in 0.40.2). Next: unit suite result, batch (4), page (5).
- check 4 done: batch runs (stock Klipper + Kalico; tmc5160 active/off, tmc2130, tmc2240 SGT, tmc2240 SG4_THRS, tmc2209 SpreadCycle/StealthChop) with 0.40.3 in revhom/batch: no traceback, new start line on all, coolstep_info/expect/findings come out; analysis of each run dir clean. Next: page (5).
- check 6 (unit): tests/test_homing.py 87 passed; whole suite 1143 passed, 4 skipped. Page scenarios re-run with real folders (scripts/view.py; texts in revhom/web, shots in revhom/shots). Next: run_all homing_view, look at screenshots, extra page cases.
- check 6 (browser): run_all --only homing_view --theme instrument: 3 passed, 0 failed (homing_view, @none, @sgt).
- check 5 done: tab looked at in three themes with real folders (v24 narrow, v02 X moderate / Y comfortable, old stored result, 0.40.2-style printer, no sensorless axis, beside not configured, two-click beside, wall case, stale speed); confirmation as strict as 0.40.2, Cancel/Enter/stale form send nothing, Use default = recommended. Next: write findings.
- all checks done; findings below. (Files as reviewed: exp_homing.py 21:14, index.html 21:37; klippy_extras/motioncal.py and webapi.py were changed by someone else at 22:22, sample batch runs and tests/test_homing.py repeated after that: clean.)

## Findings

Reproductions are in /tmp/build0403/revhom/ (scripts/, s2/, web/*.txt = tab and dialog text, shots/*.png).

1. **must fix** - motioncal/exp_homing.py `beside()`: a stop in "plain" mode (kind "wall", never judged against a reference) is counted as "stopped at the end on time" (`n_clean = END + WALL`). Repro `python3 -I s2/wall.py`: the Voron 2.4 picture moved one count (clean at -2, configured -1). -1 is met once on the coarse grid (wall, delta +0.40 mm) and once judged (late 0.40). Output: "-1 (the value set now) was tried twice: it stopped at the end on time once and stopped 0.40 mm late (one motor step period) once", `alternative` false, headline "SGT -2 is the one value that homed cleanly every time", and the page adds "It did not home cleanly in this test". With the window one count over (the real run) the same motor gets "safer of the two". Should be: wall stops reported as "reached the end (not judged)" and left out of the on-time count and of the `alternative` rule (judge on judged tries only). Coarse SGT grid is -64+7k, so about one position in three is hit.

2. **should fix** - no automatic re-analysis; web/index.html `homAxisHtml`/`homVerdict`, History summary. Both printers hold only 0.40.2 results. After the update the Voron 2.4 card reads "In this test homing stopped cleanly at one value only: SGT -1. Klipper's documentation calls a range under about 5 unstable: expect trouble when the temperature, the current or the speed changes" (web/old_result_v24.txt), History and report.html still say "X: SGT -1 is the only value that works (narrow)", and the old fixed CoolStep sentence stays. The new text only appears after typing MOTIONCAL_ANALYZE RUN=<id> per run (that works: re2/). Fix: work out the homing part again when a stored result lacks `thermal`/`margins` (exp_homing.analyze(meta) is pure and needs only meta.json), e.g. where run data is served, or re-analyse old homing runs once after the update.

3. **should fix** - exp_homing.py `grade()`: "The value beside it ... stopped X mm late: that is not always a failing value" is added for every all-late neighbour, whatever the lateness. Repro scripts/edge.py "late 2.3 periods" / web/beside_two_clicks.txt: beside text says "pushed through more than one click, and Klipper's documentation asks for a stop with a single touch", the page says "It did not home cleanly in this test", and the verdict right below says "stopped 0.93 mm late: that is not always a failing value". Add it only when `beside["alternative"]`.

4. **should fix** - exp_homing.py `_late_words()` / `beside()`: the 0.8..1.3 band is an unstated own choice and the sentence beyond it is wrong. Repro `python3 -I s2/flip.py` on real run d (measured 0.4999 mm = 1.25 periods): 0.52 mm -> "about one motor step period ... safer of the two"; 0.53 mm -> "about 1.3 motor step periods ... That is more than one step period: the motor was pushed through more than one click". A motor falls back by whole periods; 1.3 is one click plus lag, not more than one. The real run sits 0.02 mm from the flip. Count clicks as round(periods) and say "more than one click" only from 1.5 up; say the band is MotionCal's own choice.

5. **should fix** - exp_homing.py `findings()` (both speed branches) and web/index.html HELP `hom_result`: "faster than the starting point usually widens the working window", "Faster usually widens the working window", "A faster homing speed usually widens the window", the first two with Klipper's documentation as source. Klipper (docs/TMC_Drivers.md line 343) says "may increase the range"; on the Voron 2.4 75 mm/s gave one value again. Shown on every real result (re2 output, shots). Use "may".

6. **should fix** - web/index.html `homAxisHtml` facts line: "Stops at the recommended value agreed to within N µm of each other" prints `repeat_mm`, which is a standard deviation. Real run d (shots/c_v24_clean.png): "within 85 µm"; its six stops span 207 µm (+0.200 to -0.007). Wording is from 0.40.2 but 0.40.3 now fills the number for one-value windows. Say "typical spread (standard deviation)" or send max - min.

7. **should fix** - exp_homing.py `MOVES_SEEN = (20, 85)`, `expect()` and `command()`: "Expect 20 to 85 trial moves (what the real runs so far took)" and "20 to 85 trial moves in the real runs so far". The runs took 20, 20, 20, 50, 84. Either 84, or drop the claim that 85 was seen.

8. **should fix** - exp_homing.py `beside()` text and `headline()`: "(the value set now)" / "(set now)" are stored with the result and go stale. web/wall_case.txt and after Use: box says "-1 (the value set now)", next line "SGT -1 was the value set when the test ran; the driver holds SGT 0 now"; History keeps "0 (set now)" for ever, also on earlier runs. Write "(the value set when the test ran)" / "(set at test time)".

9. **should fix** - web/index.html `homAxisHtml` "Settings around homing": findings stored with a run are shown in the present tense. web/v24off_narrow.txt, shots/v24off_narrow_instrument.png: "Your axes" says "CoolStep is off for this motor (semin 0)", the result card below says "CoolStep is on for this motor (set by TMC autotune) and acts from ... 30 mm/s". Head the list "When this run was made" (the Use dialog already takes the live state, correctly).

10. **should fix (was so in 0.40.2)** - web/index.html `homAxisHtml` `blocks`/facts and exp_homing.py `apply()`: a result is only compared with the homing speed at test time. Repro s2/view4.py part B: result measured at 75 mm/s (configured 75 then), printer homes at 50 now: card says "Tested at 75 mm/s (your homing_speed)" and Use is enabled. Compare `h.speed` with the live `p.homing_speed` and grey Use out with the existing reason.

11. **should fix (was so in 0.40.2)** - exp_homing.py `analyze()`/`grade()`: a run whose meta holds trials but neither `status` nor `error` (Klipper killed or power lost mid-test; meta is saved every 5 trials) raises KeyError 'width'; results get errors ["homing: 'width'"] and the run vanishes from the tab. Repro scripts/edge.py first case. Treat it as "broke off before it finished".

12. **should fix** - web/index.html `ask()` / `<dialog id="confirm">` as used by `homStart`: when the confirmation box opens, the focus is on its EMERGENCY STOP button (the first control in it). Repro s2/enter.py: click "Start sensorless homing tuning…", press Enter: the box closes and the page sends POST /printer/emergency_stop (M112, Klipper shuts down); nothing else is sent. A user who confirms with Enter stops the printer instead of starting or cancelling. The markup is the same in 0.40.2, but there the homing box held the form fields ahead of the buttons; now nothing focusable comes before the stop button. Put the initial focus on Cancel (autofocus), for every use of the box.

Notes

13. "Most trial moves run into the end of travel" (start line, explain-only text, tab line "most of them into the end", AH.hom): on the Voron 2.4 9 of 20 did, 11 stopped early. Errs on the careful side.
14. "N values work (a to b)" and, new, "as did every value from a to b" (`homAxisHtml`): Voron 0.2 X tried 5 of its 11 values, Y 7 of 33 (s2/tried.py). "worked at every value tried from a to b" is what was measured.
15. HELP `hom_result`: "fewer than about 5 values work, which Klipper's documentation calls unstable, because a warm motor ..." - Klipper says "may result in unstable homing" of a range under 5 (so up to 5 values, as the code does) and gives no reason.
16. report.html after re-analysis carries the new headline only (as 0.40.2 did): no grade text, margins, beside, thermal, CoolStep. No "real printer", no undefined/None/null in any of the five.
17. "one motor step period" is never explained on the card (it is one electrical period, four full steps, 0.40 mm here); temperatures print "24 C".
18. "It did not trigger falsely in this test" stands on 1 try in every real 2.4 run (the count is in the sentence before). For a one-value window the "clean" value is also the reference, so "single clean touch" is the stated assumption, not a measurement; the help says so, the card does not.
19. Result card of a run that was given CURRENT=0.55 still shows in orange "The homing macro changes the motor current ... Give the test that current (CURRENT=)" (shots/c_v02_instrument.png; stored finding, as in 0.40.2).
20. Voron 0.2 X: the configured 110 was tried twice (on time, then 1.19 mm late); the card only shows it as a mark in the grey part of the bar.
21. Window at the top of the scale (s2/flip.py last case): "255 ... has 1 count of room before the values that triggered falsely"; none did.
22. Printer answering like 0.40.2: the confirmation box starts "The first ones stop early" with no sentence before it naming the moves (web/old_printer_v24_start.txt).
23. Not HOMPY/PAGEHOM: TMC2130 text "when CoolStep acts on this driver was not read for this version of MotionCal" (drivercalc); a homing run prints "CoolStep is acting ... can make phase correction less accurate" (discovery).

## Checked and found correct

- Five real run folders re-analysed (runs.analyze_run, what MOTIONCAL_ANALYZE calls): no error or traceback; label ""; 0.2 X moderate, margins 3/7, repeat 0.0032 (3); 0.2 Y comfortable, 11/21; 2.4 a/c/d narrow, beside value 0, late 0.3971/0.3998/0.4999 mm, periods 0.99/1.0/1.25, is_original true, repeat_mm filled (6 stops); thermal cold (bed 24); CoolStep idle (0.2), active 30.09 mm/s by TMC autotune (2.4 a), off (c, d, semin 0).
- expect: 2 to 8 min for the default runs against 1.8 / 4.4 / 7.7 min real; DIST=150: 2 to 11 against 2.2 real; 160 is the real hard bound of Session._move.
- Grades on both scales, widths 0..30: narrow 0..4, moderate 5..13, comfortable 14+; margins and the side of beside right for SGTHRS and SGT.
- Batch on stock Klipper and Kalico, 16 configs (TMC5160 active/off, TMC2130, TMC2240 SGT, TMC2240 SG4_THRS, TMC2209 SpreadCycle and StealthChop): no traceback, new start line, coolstep/expect/findings present; TMC2130 says "cannot tell" and keeps the saving warning.
- Page, three themes: tab after Drivers, nothing on Experimental; pills readable; no "real printer", no stored label, no undefined/null; old stored result and 0.40.2-style printer render; no sensorless axis: Start greyed with reason.
- Confirmation: same red box and sentences as 0.40.2 minus the label; Cancel, Enter in a field and homStart() while greyed send nothing (Enter on the open box: finding 12); a form changed behind the open box is not used (sent what the box showed); CONFIRM=1 is added only after the box.
- Use: default value is the recommended one, command VALUE matches; CoolStep saving warning shown for active+SGT and for unknown/0.40.2 printer+SGT, absent for off, idle and SGTHRS.
- No "real printer" in the homing page parts, in console/help strings of MOTIONCAL_TUNE_HOMING, or in exp_homing.py texts (only the module docstring "What has run on real printers").
- tests/test_homing.py 87 passed; whole unit suite 1143 passed, 4 skipped; run_all --only homing_view --theme instrument: 3 passed, 0 failed.

## Could not check

- Anything on hardware; a finished search in batch mode (no stall there, every batch run ends "did not stop even at the most sensitive value").
- That SG4_THRS / SGTHRS never feeds CoolStep on a TMC2240 / TMC2209 in StealthChop (datasheet reading only, as HOMPY says).
- homing_view in the machined and clean themes through run_all (looked at screenshots in those themes instead).
- README and package contents (not in this review).
