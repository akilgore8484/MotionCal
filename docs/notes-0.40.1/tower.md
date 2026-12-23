# Shaper comparison tower: everything around the generator (helper `tower`)

Not run on a real printer yet. What follows was checked against Klipper's and
Kalico's source, in their batch mode (real host code, simulated controller),
with unit tests and in a browser against the mock printer and the real
MotionCal service.

## What it does for the user (text for the README)

**Compare shapers on one print.** A shaper test recommends a shaper from
measurements, but you only see what a shaper does to a print by printing.
After a shaper run, the "Change the input shaper" dialog now has a **Tower**
column. Tick up to three rows per axis and press **Set up the tower print…**.
MotionCal writes one print file: the standard ringing tower from Klipper's
documentation, in vase mode with a brim, whose bands each use a different
pair of shapers. This is optional: the dialog's three buttons work as before.

* **Bands.** The bottom 6 mm are printed with the input shaper off, as a
  reference. Above it come up to three bands of equal height (18 mm each for
  three). Band I uses the first tick of X and the first tick of Y, band II
  the second, band III the third. If one axis has fewer ticks, its last one
  repeats; an axis with no ticks keeps the shaper in use now. The dialog
  says which of these applies.
* **Only the shaper differs.** One acceleration is used for every band. It
  starts at the lowest "max accel" among the rows you ticked and can be
  changed, never above your `max_accel`. Pressure advance is switched off
  and the minimum cruise ratio set to 0 for the print, as Klipper's ringing
  guide asks. Pressure advance is switched off on every extruder motor that
  follows the active extruder, each by its name. Where it cannot be switched
  off (Kalico's non-linear pressure advance models, or no motor found), the
  dialog, the file's first lines, the console message and the result card
  say that it stays on; nothing claims 0.
* **Your settings come back.** The shaper, pressure advance, `max_accel` and
  minimum cruise ratio in force before the print are put back when the print
  ends, and also when it is cancelled or stops with an error. MotionCal reads
  them back from the printer and says so in the console. A Klipper restart
  loads the config's values in any case.
* **Settings are read from your config and shown.** Nozzle and filament
  diameter from `[extruder]`, the bed from the X and Y stepper limits, the
  temperature limits from the heaters' `max_temp`, the G-code folder from
  `[virtual_sdcard]`. Everything can be changed in the dialog. A temperature
  above `max_temp` is refused. If the nozzle diameter is not in the config,
  the dialog asks for it.
* **Materials.** PLA 220 / 60, PETG 250 / 70, ASA / ABS 265 / 100, with the
  part fan at 100 / 50 / 30 % as starting values, and Custom. A preset above
  your `max_temp` is greyed out with the reason.
* **Start and end of the print.** MotionCal looks for a `PRINT_START` or
  `START_PRINT` macro (and `PRINT_END` or `END_PRINT`), reads which values
  the macro takes from its call, and proposes the line, for example
  `PRINT_START BED=60 EXTRUDER=220`. You can name another macro or edit the
  lines. The first time you must tick that you have compared them with your
  slicer's start and end G-code; after that they are remembered for this
  printer, until the macro changes. Without such macros MotionCal writes a
  plain start (home, lift the nozzle 10 mm, heat, wait, a purge line at the
  bed's edge) and a plain end (retract, lift, park, heaters and fan off).
  When a macro reads two names of one kind (say `NOZZLE_TEMP` for probing
  and `EXTRUDER` for printing), both go into the line and a note asks you to
  delete or change the one that means something else. A name that looks
  like a temperature but is none MotionCal knows is named, and a macro that
  heats by itself without taking the temperature from its call is pointed
  out. A slicer's own placeholder left in a line
  (`[first_layer_temperature]`, `{BED}`) is refused: MotionCal fills in
  `{nozzle}`, `{bed}` and `{chamber}` only.
* **The model is not part of MotionCal.** It is read from the printer's own
  Klipper folder (`docs/prints/ringing_tower.stl`). If it is not there, the
  dialog asks where it is and remembers the answer.
* **The file.** `MotionCal_shaper_tower.gcode` goes into your G-code folder.
  You start it from Mainsail or Fluidd like any print. Writing it heats and
  moves nothing. The dialog then shows the printed size (and the scale on a
  small bed), layers, print time and filament length; the last two are
  arithmetic from the path, not measurements.
* **Afterwards.** The Input shaper tab shows a card "Which band looks best?"
  with a separate choice for X and for Y. **Use these…** sends the chosen
  shapers through the same path as the tab itself: in use now and on the
  waiting list, or saved straight away. Nothing changes before that.

Things worth telling the user:

* A small mark on the wall at each band change is to be expected: Klipper
  stops step generation for a moment when the shaper changes. (From the
  source; not seen on a print.)
* The first layer and the brim are printed with the shaper you had; the
  reference band's "shaper off" starts with layer 2.
* A pause longer than the idle timeout does not put the settings back (the
  print may be resumed); a cancel after it does.
* If the input shaper in use is of a kind a plain command cannot put back
  (Kalico's custom shaper or smoother given as coefficients, or a type with
  settings in brackets such as `mzv(n=5, t=1.0)` on a recent Klipper), the
  setup refuses, and so does the print's first MotionCal line, before
  anything is changed.
* On stock Klipper a damping ratio above what the firmware takes for a type
  (ei 0.4, 2hump_ei 0.3, 3hump_ei 0.2) is lowered to that limit for the
  band, with a note.
* After a cancel MotionCal's "put back" runs after your cancel macro, so for
  the shaper, pressure advance, acceleration and cruise ratio the values
  from before the print win over what the macro set.
* The MotionCal service must be running: it makes the file. Without it the
  button is greyed out with the reason.

## Commands

Written into the print file (not meant to be typed):

* `MOTIONCAL_TOWER_BEGIN ACCEL=<mm/s²>` remembers the input shaper (type,
  frequency, damping ratio per axis), the pressure advance and smooth time
  of every extruder motor that follows the active extruder (by name),
  `max_accel` and the minimum cruise ratio; then sets those pressure
  advances to 0, the minimum cruise ratio to 0 and the acceleration (capped
  at the config's `max_accel`, with a note). It refuses, before changing
  anything, when the shaper in use could not be put back. A second BEGIN
  while one is on keeps the FIRST remembered state.
* `MOTIONCAL_TOWER_END` puts everything back and reads it back. Without a
  tower print on it does nothing and says so.

For the console:

* `MOTIONCAL_TOWER_USE X=<band 1-3> Y=<band 1-3> [SAVE=1]`: the console's way
  to the result card's "Use these…". Runs `MOTIONCAL_SHAPER_APPLY` with the
  chosen bands' shapers, `QUEUE=1` unless `SAVE=1`. The reference band (0)
  is refused.

Service endpoints (the page uses these; port 7150):
`GET /api/tower/info[?start=NAME&end=NAME]`, `POST /api/tower/make`,
`GET /api/tower/plan`, `POST /api/tower/forget`, `POST /api/tower/model`.
Klipper endpoint, asked by the service over the API socket:
`motioncal/tower_info`.

Files in MotionCal's data folder: `tower_settings.json` (confirmed start and
end lines with the macro's name and a hash of its text, the model's location
when typed in, the last values used), `tower_plan.json` (the last file
written: bands and their shapers, for the result card), `tower_state.json`
(written by the Klipper part: when a tower print began and ended, and
whether everything was put back).

## How it is built

* `motioncal/tower_print.py` (mine, new). Plain Python on top: macro reading,
  proposals, checks, band plan, shaper lines, purge line, file writing, plan.
  Then `service_handle` (runs in the MotionCal service: asks Klipper for
  `klipper_info` over the API socket itself, never trusts the page for
  limits or the G-code folder, calls `motioncal.tower.build`, writes the
  file with a temporary file and `os.replace`). Then `klipper_info` and
  `Guard` (run inside Klipper: dictionary look-ups, three G-code commands,
  one small state file at begin and end).
* Nothing heavy runs in Klipper's main loop. Slicing takes about 3 s on this
  machine (the generator's figure) and happens in the service.
* The file holds plain Klipper commands where it can: each band starts with
  one `SET_INPUT_SHAPER SHAPER_TYPE_X=… SHAPER_FREQ_X=… DAMPING_RATIO_X=…
  SHAPER_TYPE_Y=… SHAPER_FREQ_Y=… DAMPING_RATIO_Y=…`. Type, frequency and
  damping ratio are always all given, so nothing carries over from the band
  before. Only per-axis parameters are used, so a Z shaper is untouched.
  "Off" is `SHAPER_FREQ_X=0 SHAPER_FREQ_Y=0`.
* A candidate without its own damping ratio gets the damping ratio the
  printer has now (or Klipper's default 0.1), which is what "Use…" would
  leave in force.
* Putting back: `MOTIONCAL_TOWER_END`; a look at `print_stats` once a second
  while a tower print is on (cancelled, error, complete, or back to standby
  after printing). That look is the path that works on stock Klipper: it
  sends no event for these, and the `CANCEL_PRINT` macros of Mainsail and
  Fluidd end in `CANCEL_PRINT_BASE`, which sends none either. The print
  state is taken at BEGIN too, so a cancel in the first second counts. Also:
  Kalico's `print_stats:cancelled_printing`, `error_printing`,
  `complete_printing`; the event `virtual_sdcard:reset_file`
  (`SDCARD_RESET_FILE`, or the next file being loaded); and
  `idle_timeout:idle` (not while paused). From an event or the timer the
  commands are run after the current G-code command has finished, never
  inside it. A shutdown sends nothing. One command per axis and per
  extruder motor, so one refusal costs nothing else; the read-back looks at
  the same objects by name.
* `[exclude_object]`: `EXCLUDE_OBJECT_DEFINE` with the print's bounding box
  (brim included), `EXCLUDE_OBJECT_START` / `_END` around the print.
  `[display_status]`: `M117 Tower band I` at each band.

## What I checked in the sources

* Stock Klipper (`/home/claude/ref/klipper`): `SET_INPUT_SHAPER` takes
  `SHAPER_TYPE_X/Y`, `SHAPER_FREQ_X/Y`, `DAMPING_RATIO_X/Y`; a frequency of 0
  gives the "none" shaper; the change flushes step generation.
  `SET_VELOCITY_LIMIT MINIMUM_CRUISE_RATIO=` exists there and in Kalico
  (same name; no separate Kalico name). `virtual_sdcard:reset_file` is sent
  by `SDCARD_RESET_FILE` and when a file is loaded (nothing is on then).
  Stock `print_stats` sends no events; `idle_timeout:idle` exists.
* Kalico (`/tmp/kalico_src/be`): `SET_INPUT_SHAPER` goes through a factory
  that makes a new shaper or smoother object when the type changes, so every
  typed shaper and smoother can be switched to mid-print; smoothers accept
  `SHAPER_FREQ_X/Y` as another name for their frequency. A `custom` shaper
  (given as `shaper_a` / `shaper_t` lists) cannot be put back by a plain
  command: with one in use, the setup refuses and says why.
* A run made under Kalico and opened under stock Klipper can list smooth
  shapers: the setup dialog names them, disables Write and asks to untick
  them; the service refuses them as well.

## Every edit to shared files

* `klippy_extras/motioncal.py`: in `__init__`, `self.tower =
  tower_print.Guard(self)` and the registration of `MOTIONCAL_TOWER_BEGIN`,
  `_END`, `_USE` (own small loop, before the existing one); after
  `homing_info`: the three help texts, the three one-line `cmd_` methods and
  `tower_info()`.
* `motioncal/webapi.py`: one `register_endpoint("motioncal/tower_info", …)`
  line and `_ep_tower_info`.
* `motioncal/service.py`: three lines in `handle`: paths starting
  `/api/tower/` go to `tower_print.service_handle`.
* `motioncal/service.py` (after the review): `_cors` in the HTTP handler and
  a gate for `/api/tower/` at the top of `_do` (JSON only, same-host origin
  only); the two fixed `Access-Control-Allow-Origin: *` lines now go through
  `_cors`, which still answers `*` for every other path.
* `web/index.html`: CSS above `/* [css:tower] */`, JavaScript above
  `/* [js:tower] */`. Hooks: in `offerShaper` a `<td class="twr-c"
  data-twr=…>` per option row, the group rows' `colspan` 7 → 8, a
  `<th class="twr-h">Tower</th>` and `twrAttach(st)` after `shDlgRefresh()`;
  `<div id="twrBox"></div>` in the `shDlg` markup between `shNotes` and
  `shWill`; `twrCard(t)` in `renderShaper` right after the "Change the input
  shaper…" button. The setup dialog (`#twrDlg`) is created by the script.
* `tests/test_webapi.py`: `tower_info` added to the expected endpoints.
* `test/web/fake_klippy.py`: one branch answering `motioncal/tower_info`
  from `test/web/mock_tower.py` (new, mine).
* `test/web/run_all.py`: `TWR` (files cleaned from the mock data folder) and
  four units: `tower_view`, `tower_view@nonozzle`, `tower_view@paon`
  (service fixture) and `tower_view@off`.
* New test-only Klipper module `test/klipper/mc_tower.py` (`MC_TOWER_INFO`,
  `MC_TOWER_STATE`, `MC_TOWER_MAKE`), linked into both Klipper checkouts'
  `klippy/extras` like the other `mc_*.py` rigs. Not for the package's
  Klipper part.

## After the independent review (`docs/notes-0.40.1/review-tower.md`)

Every finding, what was done, and how it was shown. The reviewer's rigs were
copied to `/tmp/build0401/tower/rev/` (their own logs are untouched) and
their scenarios rerun there; logs in `rev/logs/`.

1. **Pressure advance on the wrong extruder (blocker): fixed.** BEGIN
   remembers the active extruder and every extruder motor that follows it,
   by name (`pa_snapshot`); a motor "follows" when it runs from that
   extruder's move queue, which is Klipper's own test (stock Klipper leaves
   `motion_queue` empty for an `[extruder]`'s own motor, so the name alone is
   not enough). Every command is `SET_PRESSURE_ADVANCE EXTRUDER=<name> …`;
   the read-back reads those same motors. Shown: the reviewer's live
   tool-changer cancel (`p2_s.cfg` / `p2_k.cfg`, the cancel macro activates
   the other tool first): after the cancel `extruder` 0.042 / 0.03 and
   `extruder1` 0.06 on both firmwares (before: both wrong).
2. **A shaper that cannot be put back (blocker): fixed by refusing.** BEGIN
   runs the same test as the setup on a fresh reading and raises before
   anything is changed (`unrestorable`). X and Y are put back with separate
   commands. I chose refusing over quoting a parameterised type: quoting
   would have to follow each firmware's parser and the type is rare. Shown:
   `pF_k.cfg` (Kalico custom) and `pP_s.cfg` (stock `mzv(n=5, t=1.0)`): "NOT
   started and nothing was changed", shaper, pressure advance and limits
   untouched. Stock v0.14 has no parameterised types and no per-type damping
   limit; both readings fall back to "none" there.
3. **`[extruder_stepper]` and non-linear models: fixed.** Followers are
   switched off and put back by name; with a non-linear model, or no motor,
   nothing is sent and the BEGIN message, the file header, the dialog and
   the result notes say that pressure advance stays on. The watcher is
   registered before the first command; a failed begin command puts back
   what was changed, clears the memory and removes the watcher. Shown:
   `pH_k.cfg`, `pH_s.cfg` (pressure advance of `feeder` 0.042 → 0 → 0.042 on
   both; before, Kalico stopped with "missing EXTRUDER" and stock left it
   on), `pG_k.cfg` (tanh: "Pressure advance stays ON").
4. **Cancel within a second of BEGIN: fixed.** `seen_printing` is set from
   the print state at BEGIN. Shown: the reviewer's `early.gcode` FIFO run on
   stock: 9 s after the cancel the guard is off and everything is back
   (before: still on).
5. **Any web page could have the file written: fixed.** For `/api/tower/…`
   only: a POST must be `Content-Type: application/json` (415 otherwise); a
   request with an `Origin` is served only when that origin's host name
   equals the request's `Host` name (403 otherwise), and only then gets
   `Access-Control-Allow-Origin` (that origin, never `*`). How the page
   reaches the service: `location.protocol + "//" + location.hostname + ":" +
   port`, so the dashboard's origin always has the service's host name; a
   service address set by hand in `localStorage` to another host would be
   refused for the tower only. The wildcard header is in shared code
   (`service.py`, `_send` and `do_OPTIONS`); I changed it only for paths
   under `/api/tower/` (a small `_cors` method and a gate at the top of
   `_do`); every other endpoint answers `*` as before (tested, and
   `service_view`, `help_view@service`, `port_clash` rerun). In the page the
   need for the tick is worked out at send time from the lines being sent;
   a changed line loses its tick; the service's own check stays. Shown:
   the reviewer's `curl` with `evil.json` against the real service on a live
   Klipper: 403, nothing written, nothing stored as confirmed; the
   dashboard's own request still writes the file.
6. **`run` and the part file: fixed.** `run` is kept only if
   `runs.is_run_id` says so. The file is written as ASCII bytes (`?` for
   anything else), the temporary file is created with `O_EXCL | O_NOFOLLOW`
   after an unlink, and any exception removes it.
7. **Macro reading: fixed.** Comments (`#`, `;`, `{# #}`) are stripped
   first. Every name of a kind goes into the line (I chose "all into the
   line" over a gate: the line is the user's to confirm in any case, and the
   note names the names and what to do). Names that look like a temperature
   but are unknown are named with an example. A macro that contains
   `M104/M109/M140/M190/SET_HEATER_TEMPERATURE` without taking that
   temperature from its call gets "will heat to its OWN values". `NOZZLE`
   gets a note that it may be a diameter. The stored confirmation now covers
   the text of every macro, not only the top one. The reviewer's five
   macros are unit tests.
8. **Damping ratio: fixed.** `klipper_info` reports the firmware's limit per
   type where it has one; `_pick` lowers a higher value to it with a note
   (capping, not refusing: the candidate stays usable and "Use…" then sends
   the value that was printed). `result_picks` and the card always send the
   damping ratio a band was printed with and refuse one outside the save
   path's 0.01 to 0.3. Shown: 3hump_ei with 0.25 on stock → `0.2000` in the
   file, file runs in batch with no "Too high value"; Kalico has no limit
   and takes 0.25.
9. **Unknown placeholders: fixed.** After filling, a start or end line that
   still holds `{`, `}` or `[name]` is refused with the three names that
   exist. Comment lines and number lists (`[1,2]`) are left alone.
10. **Plain start: fixed.** `G28`, `G90`, `G1 Z10 F600` (capped by `z_max`),
    then the waits.
11. **Bed: fixed.** A bed outside the stepper limits Klipper reports is
    refused. A bed the user made smaller is offered again only while the
    config's bed is unchanged; otherwise the config's.
12. **Smaller things.** Timer unregistered (kept asleep until `_restore`
    takes it out; tests check the reactor is empty). The state note is
    written by a helper thread, not on Klipper's loop (inline in batch
    mode). A JSON body or `picks` that is not an object → 400. Docstring and
    notes on `CANCEL_PRINT` corrected. Open: `/api/tower/model` still tells
    a same-machine caller whether an `.stl` path exists; after a cancel the
    remembered values overwrite what the cancel macro set (said above).

From the generator's notes: `accel`, `corner_speed` (the config's
`square_corner_velocity`) and `z_max` are passed; the material's fan is
always passed; a delta gets the square inside its print radius as the
proposed bed (other printers without X/Y limits keep the clear message).

## What I tested, and how

* `python3 -m pytest -q tests/test_tower_print.py`: 98 passed, 1 skipped (the
  read-only-folder case is skipped as root); includes the service's HTTP
  handler on a real socket (origin, JSON, other endpoints unchanged). Macro reading incl. odd macros,
  call lines, temperature limits, band plan with unequal picks, shaper
  lines, the way back (END, twice BEGIN, cancelled / error / complete /
  reset seen in print_stats, the events, shutdown, a refused command, old
  Klipper without cruise ratio, a long pause), the service's make with a
  stand-in generator, file-writing refusals, result → `MOTIONCAL_SHAPER_APPLY`.
* Batch mode, stock Klipper and Kalico, configs and logs in
  `/tmp/build0401/tower/` (`p_s.cfg`, `p_k.cfg`; run with
  `klippy/klippy.py p_X.cfg -i tN.gcode -o /dev/null -d out/klipper.dict -l …`):
  * `t1`: BEGIN, band switches, BEGIN twice (also above `max_accel` on
    stock: capped), END, END again, BEGIN + `SDCARD_RESET_FILE`. After END
    and after the reset the shaper, pressure advance, `max_accel` and cruise
    ratio read back exactly as before, 0 tracebacks, on both.
  * `t2`: the whole "make" path inside the real host (`MC_TOWER_MAKE`): a
    request above `max_temp` refused, a good one written (894,677 bytes,
    26,224 lines) with the real generator and the real model.
  * `t3s` / `t3k`: that complete file run through each host: exit 0, 0
    tracebacks, no "Move out of range" or "Unknown command"; the shaper goes
    off → band I → II → III → back to the original; `MC_JSONCHECK ok`.
    `t5`: the same with the plain start (purge line) and plain end.
  * `t4` (Kalico): starting from `smooth_mzv`, bands with `smooth_ei` and
    `smooth_si`, END puts `smooth_mzv` back.
  * `t6`: `MOTIONCAL_TOWER_USE X=0` refused; `X=2 Y=1` sets and queues the
    two shapers (waiting list file checked).
* Small beds through the real generator: 120 mm bed → 88.5 % scale, inside
  the bed, no room for a purge line (said); 60 mm bed refused; Z travel
  61 mm → no lift at the end; 55 mm refused.
* Browser: `python3 test/web/run_all.py --only tower_view --jobs 1` in each
  of the three themes: `tower_view` (about 75 checks: ticks incl. the fourth
  refused and the keyboard, the box, the setup dialog's values from the mock
  config, presets, greyed-out ASA / ABS, Custom, another macro, 275 °C
  refused, no tick refused, no model asks for it, the real file written by
  the service with the real generator, the result card, Use… → waiting
  list, remembered lines, Hide), `tower_view@nonozzle`, `tower_view@off`:
  all pass. Screenshots looked at: `/tmp/build0401/tower/shots_<theme>/`.
  Also rerun: `shaper_save`, `help_view`, `themes`, `reliability` (pass).
* `python3 -m pytest -q tests` (full, after the review fixes): 837 passed,
  4 skipped.
* After the review fixes: all batch runs above repeated on both firmwares
  (0 tracebacks; klippy appends to its log, so the counts cover old and new
  runs); live mode with the reviewer's rig: cancel through
  `pause_resume/cancel`, and pause / resume / pause / cancel, on both;
  browser: `tower_view`, `@nonozzle`, `@paon` (new), `@off` in all three
  themes, plus `service_view`, `help_view`, `shaper_save`, `themes`,
  `port_clash`.

## What I could NOT test

* Anything on a real printer: the print itself, adhesion, how the band
  changes look, whether the ticks read well.
* A cancel from a real Mainsail on a real printer. (Since the review: a real
  `virtual_sdcard` print cancelled through the API socket in Klipper's live
  mode, both firmwares; and the service asking a live Klipper for
  `motioncal/tower_info` over its API socket.)
* `idle_timeout:idle` (it does not fire with a file-output controller) and a
  pause followed by the idle timeout: unit-tested only.
* An old Klipper with `max_accel_to_decel`, and stock `dual_carriage`
  (IDEX): not on this machine.
* Real users' `PRINT_START` macros. The reading is a text search for
  `params.NAME`; a macro that passes its call on (`rawparams`) or builds
  names in other ways is only partly seen, and the dialog says so.
* Delta and other printers without X/Y stepper limits: the bed must be
  typed; only the message is tested.
* More than one extruder: the first one's settings are used; not tested
  with a toolchanger config.

## For the lead to decide or know

1. **Service restart on upgrade.** The new `/api/tower/…` endpoints need the
   service restarted (and Klipper for `motioncal/tower_info`). The dialog
   says so if it meets an older one. Please check `install.sh` restarts the
   service.
2. **Time and filament.** With the base and brim the real figures are about
   35 to 39 minutes and 6.2 m at full size (generator's notes), not the 27
   minutes / 6 m the owner was told.
3. **The first layer keeps the user's shaper** (shaper off from layer 2).
   My choice, for adhesion. The reference band is 6 mm either way.
4. **The service writes a file from what the page sends.** Limits, the
   G-code folder and the macro reading come from Klipper, not from the page,
   but the start and end lines are the user's own text and go into the file
   as typed (plain ASCII, 200 characters, 30 lines at most). The service
   listens on the LAN like before. `/api/tower/model` accepts a path ending
   in `.stl` and says whether a file is there.
5. **Chamber temperature** has no limit in most configs. When the start line
   takes `{chamber}` and no chamber heater or sensor with a `max_temp` is
   found, MotionCal stops at 100 °C. That figure is mine, a sanity stop, not
   from any source.
6. **Purge line** (plain start only, or where the user writes
   `{purge_line}`): 80 mm at the front edge, 4 mm in from the bed limit,
   0.3 mm high, 1.5 × nozzle wide; skipped when it would come within 5 mm
   of the brim. These are my choices.
7. `motioncal/service.py` (shared) now has a `_cors` method and a gate for
   `/api/tower/` in `_do`; nothing else in it changed.
8. A tower file made before this build's review fixes should be made again
   (its header may claim "pressure advance off" where it is not).
