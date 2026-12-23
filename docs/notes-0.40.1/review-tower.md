# Review: shaper comparison tower (tower_print.py and hooks), MotionCal 0.40.1

Independent review, read-only on the repository. Everything below was either run by me or read in the
sources named. Scratch material (configs, scripts, logs): `/tmp/build0401/review_tower/`.

How I ran things, beyond the author's batch mode:

* **Batch mode** as the author did (`run.sh s|k <cfg> <gcode> <log>`), with my own copies of the configs and
  my own data folders.
* **Live mode** (`live.sh`, `scen.py`, `api.py`): the real host started without `-i`, with an API socket
  (`-a api.sock -o /dev/null`). This gave what the author could not test: a real `virtual_sdcard` print running
  in real time, cancelled / paused / failed from outside through the API socket (`pause_resume/cancel`, the
  call Mainsail makes), with the one-second watcher really ticking.
* **The real service** (`python3 -m motioncal.service --port 7199`) talking to that live Klipper over its API
  socket, driven with `curl`.
* The big print files were deleted afterwards to save space; `python3 mkbig.py gcodes_s/big.gcode 400000`
  makes them again (`mkbig.py` also takes extra start lines; `err`, `damp`, `early` are `big` with one line
  inserted, see the heredocs in the session; logs are kept in `logs/`).

Note on the reference trees: `/home/claude/ref/klipper` is not v0.14 but a master of 2026-11-21 (commit
9ef7a5b: Z shaper, per-type `max_damping_ratio`, parameterised types such as `mzv(n=5, t=1.0)`). Kalico is
fb4e09b (2026-11-09). An old Klipper with `max_accel_to_decel` is not on this machine.

---

## Findings

### 1. BLOCKER (printers with more than one extruder): pressure advance is put back on the wrong extruder, and reported as "Back as they were"

`Guard.snapshot` reads the pressure advance of the extruder that is active at BEGIN
(`tower_print.py:1350-1356`), but neither BEGIN nor the restore names it: `SET_PRESSURE_ADVANCE ADVANCE=0`
(`:1245`) and `SET_PRESSURE_ADVANCE ADVANCE=… SMOOTH_TIME=…` (`:1227`) carry no `EXTRUDER=`, so both act on
whichever extruder is active when they run (stock `extruder.py:90-97`, Kalico `extruder.py:354-363`). The
read-back (`:1485`) also reads "the active extruder", so it compares the wrong one and passes.

On END inside the file this is harmless (same tool). On cancel it is not: tool-changer and IDEX cancel macros
commonly select or park a tool before `CANCEL_PRINT_BASE`, and the restore runs after the macro.

Evidence (both firmwares, live mode): `p2_s.cfg` / `p2_k.cfg` = rig + `[extruder1]` (PA 0.06, smooth 0.02) and
a cancel macro that runs `ACTIVATE_EXTRUDER EXTRUDER=extruder` before `CANCEL_PRINT_BASE`; the print file
activates `extruder1` before BEGIN.

```
python3 scen.py s p2_s.cfg tool G28 "?before" "SDCARD_PRINT_FILE FILENAME=t1tool.gcode" 4 "?during" "CANCEL_PRINT" 2.5 "?after_cancel"
before        active=extruder   extruder pa 0.042 st 0.03   extruder1 pa 0.06
during        active=extruder1  extruder pa 0.042           extruder1 pa 0.0
after_cancel  active=extruder   extruder pa 0.06  st 0.02   extruder1 pa 0.0      <- both wrong
MotionCal: the tower print was cancelled. Back as they were (read back from the printer): … pressure advance 0.06 …
```
Identical on Kalico (`logs/tool.k.log`). Afterwards `extruder` prints with the other tool's values and
`extruder1` with no pressure advance, until a restart, and the console and the result card say all is well.

Fix: remember the extruder's name in the snapshot (`toolhead.get_extruder().get_name()`); send
`SET_PRESSURE_ADVANCE EXTRUDER=<name> …` at BEGIN and at restore; read back that same object
(`printer.lookup_object(name).get_status`). Same fix as finding 3.

### 2. BLOCKER by consequence, narrow trigger: BEGIN does not check that the shaper in force can be put back

"Not restorable" is checked only when the file is made (`klipper_info`, `:1158`, `:1194`; `check_request`
`:505`). The file stays in the G-code folder and can be printed any time later; BEGIN (`:1380`) takes whatever
is in force.

* **Kalico, `shaper_type_x: custom`** (`pF_k.cfg`, batch, `t_be.gcode`):
  ```
  before:  shaper_type_x:custom shaper_a_x:0.400000,0.400000,0.200000 shaper_t_x:0.000000,0.010000,0.020000
  MotionCal: tower print started. Remembered: X off, …
  after END: shaper_type_x:custom shaper_a_x: shaper_t_x:            <- the custom shaper is gone
  MotionCal: the tower print ended. Back as they were (read back from the printer): X off, …
  ```
  `shaper_snapshot` (`:1130-1132`) reduces a custom shaper to type + frequency 0, the restore sends
  `SHAPER_TYPE_X=custom SHAPER_FREQ_X=0.000`, Kalico's factory makes an empty custom shaper
  (`input_shaper.py` `ShaperFactory.update_shaper`), and `snapshot_differences` compares two "custom, 0 Hz"
  and finds nothing. Same for Kalico's `smoother` (custom coefficients).
* **Stock, parameterised type** (`pP_s.cfg`: `shaper_type_x: mzv(n=5, t=1.0)`): the restore line is cut at
  the space, Klipper answers `Unsupported shaper type: mzv(n=5,`, and because both axes are in one command
  (`:1215-1224`) Y is not put back either: "X input shaper is ZV 72.6 Hz, was MZV(N=5, T=1.0) 48 Hz; Y input
  shaper is EI 54 Hz, was off". This one is at least reported.

Fix: in `begin`, run the same test as `klipper_info` on the fresh snapshot (type in the typed shaper/smoother
names) and raise `gcmd.error` before anything is changed ("the input shaper in use cannot be put back; make
the tower file again"). Restore X and Y with separate commands so one refusal does not cost the other axis.

### 3. SHOULD-FIX: pressure advance on an `[extruder_stepper]`: on Kalico every tower print aborts at BEGIN after heat-up; on stock it is silently left on while the messages say 0

Config `pH_k.cfg` / `pH_s.cfg`: the motor and `pressure_advance` are in `[extruder_stepper feeder]`,
`[extruder]` has no stepper (belted / remote-feeder setups).

* Kalico (batch, `t_be.gcode`): Kalico's extruder status includes the first synced stepper's pressure advance
  (`extruder.py:546-547`), so the snapshot has one, and BEGIN sends `SET_PRESSURE_ADVANCE ADVANCE=0`, for
  which no default handler exists:
  ```
  Error on 'SET_PRESSURE_ADVANCE ADVANCE=0': missing EXTRUDER
  ```
  BEGIN raises, so in a real print the job stops with that message after the whole `PRINT_START`. The
  restore fails the same way. Also, the watch timer is registered only after the begin commands
  (`:1397-1401`), so after such a failure the guard stays "on" with no watcher (log: `"active": true`).
* Stock: the extruder status has no pressure advance without its own stepper (`extruder.py:195-196`), so
  nothing is sent: PA stays on for the whole test, while BEGIN says "Remembered: … pressure advance none …
  For this print: pressure advance 0" (`:1404-1412`, unconditional) and the file header and the dialog say
  "pressure advance off". Same on Kalico with a non-linear model (`pG_k.cfg`, `pressure_advance_model: tanh`:
  status has `linear_advance`, no `pressure_advance`).

Fix: find the extruder stepper(s) that follow the active extruder (`[extruder]` itself or
`extruder_stepper` objects whose `motion_queue` is that extruder), act on each with `EXTRUDER=<name>`; where
pressure advance cannot be switched off (non-linear model), say so in the BEGIN message and in the result
notes instead of claiming 0. Register the timer before running the begin commands, and on a failed begin
command put back what was already changed and clear `saved`.

### 4. SHOULD-FIX (stock Klipper): a cancel within one second of BEGIN is not followed by the restore

`begin` sets `seen_printing = False` (`:1386`); the watcher sets it on its first tick one second later
(`:1459-1460`) and restores only if it was set (`:1461`). Stock Klipper sends no event for a cancel, and the
Mainsail/Fluidd client `CANCEL_PRINT` ends in `CANCEL_PRINT_BASE`, not `SDCARD_RESET_FILE` (a real one:
`/tmp/audit/up/u1/lava/fluidd.cfg:279`). So for a cancel in that first second nothing fires.

Evidence (live-style FIFO run, `early.gcode` = `UPDATE_DELAYED_GCODE ID=cancel_soon DURATION=0.2` right after
BEGIN, the delayed G-code runs `CANCEL_PRINT`): 8 s after the cancel
```
STATE[5s_after_early_cancel] guard active=true  pa 0.0  max_accel 6000  cruise_ratio 0.0
SDCARD_RESET_FILE  ->  MotionCal: the tower print was reset. Back as they were …
```
Kalico is fine (its `print_stats:cancelled_printing` event restored at once). The settings do come back at
the next `SDCARD_RESET_FILE`, the next print start, or the idle timeout, so the exposure is manual use of the
printer in between; in the real file only PA, acceleration and cruise ratio are changed that early.

Fix: in `begin`, `self.seen_printing = self._print_state() in ("printing", "paused")`.

### 5. SHOULD-FIX: any web page can make the service write the print file with its own start lines, and those lines are then stored as "confirmed"

The service answers every request with `Access-Control-Allow-Origin: *` (`service.py:592`, `:601`) and parses
the body whatever its content type (`:614`), so a cross-site "simple" POST needs no preflight. The
confirmation is one boolean from the request (`tower_print.py:1033-1037`, `:577`), and after a successful
make the lines are saved as the confirmed ones (`:1066-1069`).

Evidence (real service on my live Klipper):
```
curl -X POST -H "Content-Type: text/plain" -H "Origin: http://evil.example" --data-binary @evil.json http://127.0.0.1:7199/api/tower/make
HTTP/1.0 200 OK   Access-Control-Allow-Origin: *
head of gcodes_s/MotionCal_shaper_tower.gcode:
  PRINT_START BED=60 EXTRUDER=220
  SET_HEATER_TEMPERATURE HEATER=extruder TARGET=285
  M118 planted by another site
GET /api/tower/info afterwards -> start.confirmed=True source=saved lines=[…the planted lines…]
```
The dialog then shows "You confirmed these lines for this printer earlier" and writes them again without a
tick. Klipper still enforces `max_temp` and travel limits, and the user must start the print; but the file
has a trusted name, and free text allows any command the printer has. Before this feature the service had no
endpoint that changed anything lasting. (Whether a public page can reach a LAN address at all depends on the
browser's local-network protection; a page served from any device on the LAN can.)

Related, in the page: `confirmed:!!F.confirmed||!$("twrOk")` (`web/index.html:2798`). The tick box is drawn
only when `needTick` was true at the last redraw (`:2726`), and typing in the start/end boxes does not
redraw (`:2783`). So after an earlier confirmation, edited lines go out with `confirmed:true` and are
accepted and stored without the box ever being shown.

Fix: POST only with `Content-Type: application/json` (else 415), which forces a preflight; answer the
preflight and set `Access-Control-Allow-Origin` only for an `Origin` whose host equals the request's `Host`
name (the dashboard is on the same machine, another port), no `*`. In the page, compute `needTick` at send
time. Optionally keep the server-side list of confirmed lines keyed by a hash and show the stored lines'
date in the dialog.

### 6. SHOULD-FIX: the `run` field is written into the file unchecked (a line of the caller's choice; a non-ASCII character leaves a `.part` file)

`check_request` keeps `str(req.get("run"))[:40]` (`:578`); `header_lines` puts it into a comment line
(`:590-591`). The start/end lines are checked for control characters (`check_lines`), `run` is not.

```
make(run="x\nSET_KINEMATIC_POSITION Z=0\n; ")
file lines 2-4: '; MotionCal 0.40.1 … from run x', 'SET_KINEMATIC_POSITION Z=0', '; '
```
This runs before the start lines and is outside what the user confirmed (also with `confirmed:false` when the
lines are the stored ones). With a non-ASCII character and a C locale (`LC_ALL=C`, no UTF-8 mode):
`UnicodeEncodeError`, which `write_file` does not catch (`:742` catches `OSError` only), so the request ends
in a 500 and `.MotionCal_shaper_tower.gcode.part` stays in the G-code folder.

Fix: accept `run` only if `runs.is_run_id(run)` (the service already has this), else drop it. Open the file
with `encoding="ascii", errors="replace"` (or utf-8) and catch every exception around the temp file to remove
it.

### 7. SHOULD-FIX: the macro reading drops parameters silently and reads comments, so a proposed line can leave a temperature at the macro's default with no note

`describe_macro` gives each role to the first matching name (`roles.setdefault`, `:140`); a second name of
the same role lands neither in the call nor in `other`, so no note mentions it. `_PARAM` (`:89-92`) scans the
raw text, comments included. Run: `python3 macros_test.py` (18 macros; Voron, RatOS, Klippain, `params['X']`,
`params.get`, lower case, rawparams, rename_existing: all right, see "checked"). Wrong proposals:

| macro text (shortened) | proposal | what happens |
|---|---|---|
| `# old: params.BED_TEMPERATURE` (a comment), then `params.BED\|default(60)`, `params.EXTRUDER_TEMP` | `PRINT_START BED_TEMPERATURE={bed} EXTRUDER_TEMP={nozzle}` | bed stays at the macro's 60 whatever the dialog says (ABS chosen at 100); no note |
| `params.NOZZLE_TEMP\|default(150)` (probing temperature), then `params.EXTRUDER`, `params.BED` | `PRINT_START BED={bed} NOZZLE_TEMP={nozzle}` | probes at print temperature, prints at the macro's default; `EXTRUDER` not mentioned |
| `params.TOOL_TEMP`, `params.EXTRUDER_TEMP`, `params.BED_TEMP` | `PRINT_START BED_TEMP={bed} TOOL_TEMP={nozzle}` | `EXTRUDER_TEMP` dropped, not mentioned |
| `params.BED_TARGET\|default(110)` (soak), `params.BED_TEMP` | `START_PRINT BED_TARGET={bed} EXTRUDER_TEMP={nozzle}` | `BED_TEMP` dropped, not mentioned |
| `params.TEMP\|default(200)`, `params.BEDT\|default(60)` with `M140`/`M109` inside | `M140/M104/M190/M109` lines, then `START_PRINT` | the macro re-heats to its own 200 / 60 after MotionCal's lines; only the generic "also reads TEMP, BEDT" note |

No case passed a nozzle temperature as a bed temperature. `NOZZLE` is in the nozzle-temperature list; in
some macros it is the nozzle diameter (not run, from general knowledge).

Fix: strip `#` and `;` line comments and `{# … #}` before scanning; when a role has more than one candidate,
do not pick: list all of them in a note that must be resolved (or put all into the line as
`NAME={nozzle}` for the user to delete), and never leave a role-like name unmentioned. For the last row:
when the macro contains `M104/M109/M140/M190` or `SET_HEATER_TEMPERATURE` driven by names MotionCal does not
pass, say plainly that the macro will set its own temperatures.

### 8. SHOULD-FIX: a damping ratio the firmware refuses for the chosen type gets into the file and stops the print at that band

`_pick` allows any damping ratio up to 1.0 and gives a candidate without its own the printer's current one
(`:295-305`). This stock Klipper has a limit per type (`shaper_defs.py`: ei 0.4, 2hump_ei 0.3, 3hump_ei 0.2);
the page sends the run's value when it is 0.01 to 0.3 (`web/index.html:2795`).

```
make(picks x=[3hump_ei 80 Hz damping 0.25])  -> written: SET_INPUT_SHAPER SHAPER_TYPE_X=3hump_ei … DAMPING_RATIO_X=0.2500 …
make(x=[3hump_ei], printer now zv damping 0.35) -> written: … DAMPING_RATIO_X=0.3500
live print of that line (damp.gcode, stock): "Too high value of damping_ratio=0.250 for shaper 3hump_ei on axis X"
   -> print state error, heaters off by on_error_gcode; the restore ran and read back correctly
```
Fix: let `klipper_info` report `{type: max_damping_ratio}` from `shaper_defs` where it exists and refuse (or
cap with a note) in `_pick`. The existing "Use…" path has the same range but fails at once in the console;
here it costs a print one third of the way up.

### 9. SHOULD-FIX: placeholders MotionCal does not know are written into the file as they are

`fill` (`:260-274`) replaces `{nozzle}`, `{bed}`, `{chamber}` only. The dialog asks the user to compare with
the slicer's start G-code, which is where `[first_layer_bed_temperature]`, `{first_layer_temperature[0]}`
come from; `{BED}` or `{nozzle_temp}` are easy slips.

```
start=["PRINT_START BED=[first_layer_bed_temperature] EXTRUDER={first_layer_temperature[0]}"]  -> written as is
start=["PRINT_START BED={BED} EXTRUDER={NOZZLE}"]                                              -> written as is
```
The only hint is the generic note "The start lines do not name the nozzle temperature". In the macro
`params.BED|float` of such text is 0 (Jinja's `float` filter), so the print runs through homing and levelling
unheated and then stops at the first extrusion; a bare `M104 S{x}` is a parse error. Not run on a host.

Fix: after `fill`, refuse any start/end line that still holds `{`, `}`, or `[name]` with a message naming the
three placeholders that exist.

### 10. SHOULD-FIX: the plain start heats the nozzle for minutes where `G28` left it

`propose_start(None, …)` (`:171-174`): `M140`, `G28`, `M190`, `M109`, purge. After `G28` nothing lifts Z.
With a Z endstop at 0 the nozzle rests on the bed, with a probe 1 to 3 mm above it, through the whole bed and
nozzle heat-up: a mark in the sheet or a blob that the first move drags. The first lift is the purge line's
`G1 Z2` after `M109`. With no room for a purge line there is none before the print's own first move.

Fix: `G28`, `G90`, `G1 Z10 F600` (capped by `z_max`), then the waits. The note already says the plain start
does not level a gantry or load a bed mesh; that part is in order.

### 11. NOTE: the bed sent by the page is not held against the stepper limits

`check_bed` (`:438-453`) takes any range. With Klipper reporting 0 to 300: `bed {x:[0,600], y:[0,600]}` is
accepted and the tower is placed at 235 to 365 mm; `x:[-3000,-2800]` likewise. Klipper refuses the first move
out of range, so this is a print that fails after heat-up and the purge line, not a crash. The page also
prefers the remembered bed over the config's (`web/index.html:2711`, `L.bed||info.bed`), so a changed
`position_max` is not picked up. Fix: when Klipper gives stepper limits, refuse a bed outside them; prefer
`info.bed` unless the user changed it.

### 12. NOTE: smaller things

* The notes and the `Guard` docstring say the usual `CANCEL_PRINT` macros call `SDCARD_RESET_FILE`. The
  Mainsail/Fluidd client macros do not; on stock Klipper the one-second watcher is the path that works (it
  does, see below). Worth correcting in the README text.
* `_watch` sets `self.timer = None` and returns `NEVER` (`:1464-1466`) without unregistering: one dead timer
  stays in the reactor per tower print that ends this way. Call `unregister_timer` in `_restore` for the
  handle kept aside.
* `_state` reads and writes a JSON file on Klipper's main loop at BEGIN, at the restore and inside the
  `klippy:shutdown` handler. Small, guarded, and at moments without queued moves; still file work in the
  reactor.
* A JSON body that is not an object (`[]`) gives a 500 with a Python message
  (`'list' object has no attribute 'get'`); same for `picks` that is not an object.
* `write_file` refuses a link at the final name but opens `.MotionCal_shaper_tower.gcode.part` through an
  existing link (tested: the target file was written and the final name became a link). Needs someone who can
  already create links in the G-code folder. `os.open(tmp, O_WRONLY|O_CREAT|O_EXCL|O_NOFOLLOW)` after an
  unlink closes it.
* `/api/tower/model` and `stl` in `/make`: for any path ending in `.stl` a caller learns whether a file is
  there (and whether it is over 20 MB), and `/make` parses it. `~/..` is accepted. As the notes say; low.
* `result_picks` (`:843`) and the card drop a band's own damping ratio when it is outside 0.01 to 0.3; the
  band was printed with it. Refuse instead of dropping (cannot arise through the page today).
* The stored confirmation hashes the top macro's text only, not the macros it calls.
* After a restore following a cancel, the remembered values overwrite whatever the user's cancel macro set
  with `SET_VELOCITY_LIMIT` / `SET_PRESSURE_ADVANCE`.

---

## Checked and found correct

Exit paths, live mode unless said (stock and Kalico, read back with `MC_TOWER_STATE` and status queries):

* **END in the file**: shaper (type, frequency, damping per axis), pressure advance and smooth time,
  `max_accel`, minimum cruise ratio back exactly; END runs before the user's end lines. Second END: "nothing
  to put back". BEGIN twice keeps the first memory; ACCEL above `max_accel` capped (batch `t1`, rerun).
* **Cancel from Mainsail's path** (`pause_resume/cancel` on the API socket, and `CANCEL_PRINT` typed), with a
  client-style macro ending in `CANCEL_PRINT_BASE`: restored within about a second on stock (watcher) and at
  once on Kalico (event). The restore is run from a reactor callback with `run_script`, which waits for the
  G-code mutex: it runs after the cancel macro, never inside it; no deadlock, no traceback.
* **Print error** (move out of range; a refused band line): state `error`, restore ran and read back right on
  both. Commands are settings only, safe in an error state. **Shutdown**: `_drop` sends nothing and clears the
  memory; a firmware restart loads the config (read; `RESTART` mid-print leaves "began" without "ended", and
  the card then says "printing now, or it was interrupted").
* **Pause, resume, pause, cancel**: test settings stay through pause and resume, restore on cancel.
* **Events and timers**: nothing runs G-code inside an event handler or timer; the timer exists only between
  BEGIN and the restore. `SDCARD_RESET_FILE` restores (batch).
* **input_shaper.py, both**: a frequency of 0 switches an axis off and keeps type and damping; type,
  frequency and damping given together re-enable it (stock skips validation while the old frequency is 0, no
  harm for the six types); per-axis names only, Z shaper untouched; Kalico smoothers take `SHAPER_FREQ_X/Y`,
  type changes shaper ↔ smoother work, `smooth_mzv`/`smooth_ei` come back with their damping (`pS_k.cfg`).
  Shaper on one axis only: the other stays off and is restored as off.
* **Limits**: `MINIMUM_CRUISE_RATIO` exists and is reported in both; old `ACCEL_TO_DECEL` branch read only.
* **The service**: file name fixed, folder taken from Klipper over the API socket (run for real:
  `motioncal/tower_info` answered, file written); temperatures above `max_temp`, speed above `max_velocity`,
  acceleration above `max_accel` refused from Klipper's values, not the page's; Klipper enforces `max_temp`
  itself in any case. Start/end lines: newlines, control and non-ASCII characters, more than 200 characters or
  30 lines refused; placeholders expand to plain numbers only. Write is temp file + fsync + `os.replace`
  (read: a failed or full-disk write leaves the old file); missing folder refused (run). No tick the first time and changed lines
  without the flag are refused; a changed macro hash asks again (author's test, logic read).
* **Purge line**: inside the given bed and at least 5 mm from the brim on 180, 235, 300 mm and centred-origin
  beds; left out with a note on 131 mm. Plain end: lift capped by `z_max`, park, heaters and fan off.
* **Macro reading**: Voron (BED/EXTRUDER/CHAMBER), RatOS-like, Klippain-like, `params['BED']`,
  `params.get("BED")`, lower-case names, rawparams pass-through and rename_existing (noted to the user),
  macros without parameters (heating lines first): proposals right.
* **Result card / USE** (read, not run by me): only non-reference bands can be chosen; `result_picks`
  refuses band 0; values go through `MOTIONCAL_SHAPER_APPLY` with type, frequency to 0.1 Hz and the run's
  damping. Page output is escaped; the shaper dialog is not rebuilt while open, so ticks survive.
  `tests/test_tower_print.py` rerun: 54 passed, 1 skipped.

## Could not check

* A real printer; real Mainsail; Moonraker's handling of the file.
* `idle_timeout:idle` (does not fire with a file-output controller; code read only) and pause + idle.
* An old Klipper with `max_accel_to_decel`; stock `dual_carriage` (IDEX) shaper handling.
* The page in a browser (read only; the author's browser tests not rerun).
* `motioncal.tower.build` itself (black box, as agreed).
