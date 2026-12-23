# Independent review: MotionCal 0.40.2 extruder driver tune (rework)

Reviewer scratch: /tmp/build0402/review_ext/ (rig/ = batch configs and logs, quant.py = quantisation sweep).
Status: complete (time-boxed; see "Not checked").

## Findings

### 1. BLOCKER - Kalico, TMC5160 / TMC2240 extruder with `driver_CS` set: the +10 % step shuts the printer down
Kalico's current helpers compute GLOBALSCALER with floor() and call `printer.invoke_shutdown()` when it leaves 32..256
(/tmp/kalico_src/be/klippy/extras/tmc5160.py `_calc_globalscaler`, tmc2240.py `_calc_globalscaler`). SET_TMC_CURRENT's own
maxval is only MAX_CURRENT (10.6 A) / ifs_rms, i.e. `get_current()[3]` is NOT the most the driver can set once `driver_CS`
is configured. MotionCal's only pre-check is `hi > get_current()[3]` (exp_extruder.py:1796 driver_max_current, :476 current_steps).
Evidence (batch mode, Kalico tree):
- rig/x_k_5160cs: `[tmc5160 extruder] driver_CS: 7, sense_resistor 0.075, run_current 0.70`, `MOTIONCAL_TUNE_EXTRUDER ... STAGES=current`:
  `run current: 0.63 A and 0.77 A are tried` -> `Transition to shutdown state: [tmc5160 extruder] GLOBALSCALER(257) calculation out of bounds` -> `Printer is shutdown` (exit 255).
- rig/x_k_2240cs: `[tmc2240 extruder] driver_CS: 25, rref 12000, run_current 0.52`: same, `GLOBALSCALER(260) calculation out of bounds`, `Printer is shutdown`.
The same call is reachable through `MOTIONCAL_EXTRUDER_APPLY CURRENT=<1.1x>` (same _set_current).
Fix: before any SET_TMC_CURRENT above the configured value on Kalico, ask the helper without writing: if the helper has `cs`
(not None) refuse/leave out the step up ("driver_CS fixes the current scale; Kalico would shut down"), or evaluate the same
floor() expression and leave the step out when the result is >256 or 1..31 (the -10 % step can hit the low side on a 2240, where
Kalico has no clamp at 32). Add both configs to the batch tests.

### 2. BLOCKER - Kalico, TMC5160 / TMC2240 extruder (default config, no driver_CS): the tune leaves the run current changed
`restore()` (exp_extruder.py:2575) puts the current back with `SET_TMC_CURRENT CURRENT=<the current read back at the start, %.3f>`.
On Kalico the 5160/2240 helpers are not idempotent on their own read-back (floor() for GLOBALSCALER): asking for the held 0.694 A
gives a lower GLOBALSCALER and 0.682 A.
Evidence (Kalico tree, STAGES=current):
- rig/d_k_5160 (run_current 0.70, sense 0.075): `extruder driver: NOT everything could be put back: run current is 0.682247558410458 A, was 0.694 A. Restart Klipper to return to printer.cfg`; MC_EXTSTATE before 0.6942, after 0.6822.
- rig/d_k_2240 (run_current 0.70, rref 12000): `NOT everything could be put back: run current is 0.6905339660024877 A, was 0.696 A`.
Stock Klipper with the same two sections: put back exactly (rig/d_s_5160, rig/d_s_2240).
The message is honest, but the driver is left changed and the tune ends in an error on every such printer.
Fix: put the current back by the value that produced the starting state, not by its read-back: on Kalico `current_helper.req_run_current`
(and hold via req_hold_current), on stock the run_current of the config when the starting IRUN/IHOLD/vsense/GLOBALSCALER equal what the
config gives; skip the write altogether when irun/ihold/vsense/globalscaler/current_range already equal the starting ones; add
`globalscaler` and `current_range` to the fields compared in restore() (they are not in driver_state()'s raw today, :1601).

### 3. BLOCKER - `MOTIONCAL_EXTRUDER_APPLY CURRENT=nan` shuts stock Klipper down
`_apply_values` (exp_extruder.py:2956) takes CURRENT with `gcmd.get_float(above=0., maxval=10.)`; NaN passes both tests, and passes
the 0.9x..1.1x test in `_save_precheck` (:3020 `cur < lo - 2e-3 or cur > hi + 2e-3` is False for NaN). `SET_TMC_CURRENT CURRENT=nan`
then raises ValueError inside Klipper's command, which Klipper turns into a shutdown.
Evidence: rig/ap_s (stock, tmc2209 0.85 A), console `MOTIONCAL_EXTRUDER_APPLY CURRENT=nan`:
`Transition to shutdown state: Internal error on command:"SET_TMC_CURRENT"` ... `MotionCal: extruder driver settings NOT changed. Klipper refused the setting: cannot convert float NaN to integer. Setting the driver back failed too (...)` ... `Printer is shutdown`.
Console only (the page sends numbers). Fix: in `_apply_values` reject non-finite values (`if cur != cur or cur in (inf, -inf)`), and write the
range test positively (`if not (lo - 2e-3 <= cur <= hi + 2e-3): raise`).
(Finding 3 is not new in 0.40.2: 0.40.1's CURRENT test was also a one-sided `>` comparison; Kalico's parser refuses "nan" itself: rig/ap_k `unable to parse nan`.)

### 4. SHOULD-FIX - "+10 %" is the nearest driver step, which is often MORE than +10 %; up to +13.5 % is accepted in the tune and there is no such limit at all in MOTIONCAL_EXTRUDER_APPLY
Klipper's helper (tmc2130.py `_calc_current_bits`, used by the TMC2209/2208 too) rounds to the NEAREST of 32 steps and may switch vsense,
so the asked +10 % can be rounded up by half a step. `current_step()` (exp_extruder.py:2775) accepts whatever is within
CURRENT_STEP + CURRENT_SLACK = 13.5 % of the configured value. Evidence, batch runs on both trees (rig/c_{s,k}_<run>_<sense>, results meta.json):
- run_current 0.85, sense 0.110: asked 0.935 A, driver holds 0.9485 A = +11.6 % of printer.cfg (measured as the "+10 %" row).
- run_current 1.00, sense 0.100: asked 1.10 A, holds 1.1196 A = +12.0 % (vsense switched to 0).
- run_current 0.95, sense 0.100: asked 1.045, holds 1.0607 = +11.6 %;  0.30 / 0.110: holds 0.3366 = +12.2 %.
- 0.70 / 0.110 (the real printer): 0.7649 A = +9.3 %; 0.70/0.100 +8.9 %; 0.95/0.110 +8.8 %; 1.0/0.110 +8.8 %: fine.
quant.py over run_current 0.10..1.82 A at sense 0.110: 972 values land at or below +10 %, 681 between +10 and +13.5 % (accepted), 66 above (left out).
The console line and the dialog say the asked figure ("0.77 A and 0.94 A are tried"); the result rows carry the held one.
`_apply()` checks only the ASKED value against 1.1x (:3020) and the held value only against the motor rating (:3117): with no motor named,
`MOTIONCAL_EXTRUDER_APPLY CURRENT=<1.1x>` holds whatever the nearest step is (0.20 A / 0.110: 0.2448 A = +22 %), and SAVE=1 writes the asked 1.1x
which Klipper rounds the same way at every start. Also `hi + 2e-3` lets 0.937 through for a bound of 0.935 (rig/ap_s).
Fix: after setting, if held > 1.10 x configured (+1e-3), ask one driver step lower (asked - step, or bisect) and take the highest step that is
<= 1.10 x configured and <= motor rating; apply the same rule in `_apply()` and save the value that was held, not 1.1x. State the held amperes in the
start message. If +13.5 % is to stay, say "about 10 % (the driver's nearest step, at most 13.5 %)" wherever "10 %" is promised.

### 5. SHOULD-FIX - the motor-rating guard works after the fact: the driver is first SET above the rating, then put back
`current_steps()` compares the asked value with max_current; the held one is only compared after `apply_state()` has written it (:2789-2796).
Evidence: rig/m_s_c098 and rig/m_k_c098 (custom motor max_current 0.98, run 0.89, sense 0.100): console `Run Current: 0.99A Hold Current: 0.99A`
then back, note `run current +10 % (0.98 A) left out: the nearest current the driver can set, 0.99 A, is above the motor's rated 0.98 A`;
rig/m_s_c102 (rated 1.02, run 0.92/0.110): driver set to 1.03 A (1.0335, vsense switched) before being put back. Motor at standstill, about half a
second, 1.3-1.5 % over: harmless in practice, but "never above the rated max_current" is not literally true. Nothing is recorded at that current (checked).
Fix: predict first. Both trees' 2130-family helper has `_calc_current(run, hold)` and `_calc_current_from_bits(irun, vsense)` (5160/2240:
`_calc_current` + the from-field formula) that compute without writing; leave the step out (or step down, see 4) before any write.
With the named LDO motor (1.0 A): rig/m_s_ldo_095 leaves +10 % (1.04 A) out before any write - correct; rig/m_s_ldo_090 runs 0.99 -> 0.979 A - correct.

### 6. SHOULD-FIX - wrong caution after a current "Use now": a current ABOVE printer.cfg is announced as "A lower run current..."
`cautions(values, before, ...)` compares with the live state, not with printer.cfg. Evidence rig/ap2_s and rig/ap_k (cfg 0.85 A): the driver already
holds 0.948 A from an earlier Use now; `MOTIONCAL_EXTRUDER_APPLY CURRENT=0.937` answers `run current 0.94 A now` + `A lower run current also means less
pushing force...` and neither the heat caution nor "MotionCal does not know this extruder's motor". The same would happen for QUEUE=1/SAVE=1 of a +10 % row
chosen a second time. Fix: choose the caution by comparing the asked current with the run_current of printer.cfg (cfg_cur), as `back` already does.

## Verdict statistics (item 3) - checked, no defect found
Own score-level replay (/tmp/build0402/review_ext/replay.py: the shipped `tune_sequence` + `pooled_scatter` + `judge_row`, all five levers, 3000 tunes per line):
- identical states, Gaussian spread 3/5/10/15 %: a lever called "quieter" in 0.000 / 0.000 / 0.067 / 0.033 % of tunes; with heavy-tailed noise (Student t, 3 df): 0.000 / 0.067 / 0.200 / 0.167 %. Closing rounds start in 1-52 % of null tunes (time only). Agrees with the authors' 0-0.175 %.
- a true 30 % gain in one chopper row: confirmed in 99.9 % of tunes at 5 % spread, 56 % at 10 %, 14 % at 15 % (otherwise "not confirmed": the safe side); another lever/row named in 0.000 / 0.033 / 0.167 %.
- NOTE: when the spread is large the confirmed percentage is flattered by the confirmation threshold itself (true 30 %: mean shown 32 % at 10 % spread, 38 % at 15 %).

### 7. NOTE - repeated tune-and-save can walk the current up 10 % at a time when no motor is named
The bound is taken from the run_current of printer.cfg as it is NOW (`current_plan`, exp_extruder.py:1836-1846; `_save_precheck` :3013-3024); nothing
remembers the value before the first MotionCal save. After a saved +10 % row (0.70 -> 0.77) the next tune offers 0.85, and so on; only a motor named in
`[motioncal_driver extruder]` stops it. Code reading only, not run. Within one Klipper session it does NOT compound: the bound stays on printer.cfg
(rig/ap_k: after "Use now" 0.937 A, `CURRENT=1.0285` and `CURRENT=1.03 QUEUE=1` are refused with "between 0.765 and 0.935 A"). Fix: keep the first
configured value in MotionCal's data folder and say so in the dialog, or require the motor to be named for the step up.

### 8. NOTE - smaller points
- A tune started while a current "Use now" is in effect measures "-10 %" against the live (raised) current and puts the live current back, not printer.cfg's (rig/t2_s: base 0.948 A, cfg 0.85 A). Consistent, but the row label "-10 %" is then relative to something else than what it is compared with.
- `analyze_tune` raises AttributeError when meta has no "exttune" key at all (real.py, "no exttune"); the other missing-key cases open cleanly.
- The confirmed percentage is flattered at large spreads (see statistics).
- Dialog: "0.98 A is within the rated current of the motor" can be followed by the step being left out because the driver's nearest step is 0.99 A (rig/m_s_c098): true but confusing; solved by finding 5's fix.

## Item 1 answers (read in both trees)
- `get_current()`: stock returns (run, hold, req_hold, max) - 4 values; Kalico returns 5 (adds req_home_current). Index 3 is the helper's maximum in both: 2.0 A for tmc2130/2208/2209, 10.0 A (stock) / 10.6 A (Kalico) for tmc5160, and for tmc2240 the full-scale RMS current of the configured current_range. It is the limit SET_TMC_CURRENT enforces, NOT what the hardware can reach (see finding 1 for Kalico driver_CS; on a 2209 it is 2.0 A whatever the sense resistor, the helper then clamps IRUN to 31 = rounds DOWN).
- SET_TMC_CURRENT without HOLDCURRENT keeps the requested hold current; IHOLD = min(hold, run), so with the default hold_current IHOLD follows the run current up to +10 % and comes back with it (seen in every log: "Run Current: 0.95A Hold Current: 0.95A" then back). On Kalico SET_TMC_CURRENT also overwrites `req_run_current` (the value used after homing) - the restore leaves it at the read-back figure (0.704 for a configured 0.70), not the configured one.
- Rounding: nearest step, so up to half a step above the asked value; a vsense switch (to 0) happens above about 0.98 A at 0.110 ohm / 1.06 A at 0.100 ohm and doubles the step (0.054 / 0.059 A). Figures in finding 4. With a motor rating the step is never MEASURED above the rating (finding 5 for the brief set).
- Put back on exit: normal end verified in 30 batch tunes (stock and Kalico, TMC2209 at 0.30/0.70/0.85/0.95/1.0 A x 0.110/0.100 ohm): IRUN/IHOLD/vsense identical before and after. TMC5160/TMC2240: stock put back exactly, Kalico NOT (finding 2). Stop / exception paths: code reading only (`except BaseException` -> `restore()` writes the current first, each write retried, read back, and the outcome printed and raised, :2909-2932); not injected by me.
- Saved without choosing: "Use now" +10 % followed by `HSTRT=4 SAVE=1` writes only `driver_hstrt = 4` (rig/sv_s/printer.cfg, run_current untouched); a waiting +10 % row replaced by a second Use... is put back first and only the second row waits (rig/ap_k); the autotune carry-over (`cfgsave.driver_plan`) carries only driver_* fields, never run_current (cfgsave.py:93-106).

## Item 2: the 0.40.1 findings
1 still fixed: rerun old/twouse (t12 with CURRENT=0.765): "put back first: ... StealthChop; run current 0.77 A", after DISCARD the state equals the start (spread, 0.8567 A, hstrt 5).
2 still fixed: rerun old/nostep_k t6 on Kalico: "this printer has no [extruder] with a motor of its own. Nothing moved", no shutdown.
3 still fixed as far as checked: old/mixed with all five stages: ends "every driver setting was put back: StealthChop at low speed, SpreadCycle above", tpwmthrs 220 before and after; per-measurement mode labels not re-derived from the write log.
5 still fixed: see statistics (false "quieter" <= 0.2 %).
6 still fixed by reading (:2575-2607 each write by itself, retried; the outcome printed on every exit) and seen live in rig/d_k_5160 ("NOT everything could be put back ... Restart Klipper").
7 still fixed by reading (:3000-3008 `check_chop` + `chop_ok` in `_save_precheck`) and by the refused CURRENT values in rig/ap_k.
4, 8, 9, 10-14: NOT re-run by me. The authors' tests/test_extruder_tests.py passes (106 tests) with the kenv python.

## Items 4 and 5
- The real 0.40.1 result opens through the new analysis (real.py): headline "StealthChop at 0.70 A: 27 % quieter than SpreadCycle; chopper timing, off time and interpolation: no useful difference; the two run-current steps are on the card". 27 % is correct arithmetic: 1 - exp(mean log score of the 3 StealthChop closing rounds - mean of the 3 SpreadCycle closing rounds) = 1 - exp(-0.3121) = 26.8 %; 0.40.1's 32 % was 1 - exp(-0.3839) over all four readings including the one that got the row picked. The wording "in all 3 closing rounds" is accurate. Caveat for this old run: its chopper/off-time rows were measured at 0.50 A and its interpolation row in StealthChop at 0.50 A (measurement list), so "no useful difference" in the headline is not "at the set current" for those three; I did not check whether the card says so.
- The headline never names a current change (`tune_headline` skips the current lever, :1353-1376). The Run current line can call -10 % "quieter" (authors say so); +10 % can also be called "quieter" by the same code path - not exercised.
- Missing keys / no measurements / no baseline: open with "ended before anything was measured" or "no sensor gave a usable reading".
- Page (read, not run in a browser): mode and current are never pre-ticked and never remembered (`on=kept.filter(k=>dflt.includes(k))`, storage keeps only default levers); STAGES is built from the ticked boxes only; the dialog names both currents in amperes (the ASKED ones, see finding 4) and the left-out reason; with no motor it says the higher one is not checked.

## Not checked
Stop and injected exceptions during the +10 % step; shutdown mid-step; `[autotune_tmc]` configs; a driver without StealthChop with every stage ticked; one-stage tunes other than STAGES=current; 20 full-pipeline null tunes (only score-level replays were run); the page in a browser / node; test/web/*.py; TMC2130; real hardware.
