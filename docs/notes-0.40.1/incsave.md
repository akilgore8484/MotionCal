# Saving a setting that an included file already sets (0.40.1)

Not run on a real printer yet. Checked with unit tests on real folders,
fuzzing against Klipper's and Kalico's own config readers, in a browser
against the mock printer, and with both firmwares in batch mode.

This is the second design. The first (comment the line out, let SAVE_CONFIG
save the value) was reviewed (docs/notes-0.40.1/review-inc.md) and replaced on
the lead's decision; what became of each finding is at the end.

## What it does for the user (README text)

Many printers keep part of their configuration in extra files that
printer.cfg pulls in with `[include ...]`. A toolboard file such as
`nitehawk-36.cfg` usually holds the extruder's driver settings.

Klipper cannot save a setting that such a file sets: SAVE_CONFIG refuses, and
when Klipper starts, the included file wins over the saved block at the end
of printer.cfg. Until 0.40.0 MotionCal stopped with a message in that case.
From 0.40.1 MotionCal writes such a value where it lives, after asking:

1. **You see the change first.** A change that needs this goes onto the
   waiting list instead of being saved at once. The list shows file, line,
   old and new text, and "Save all and restart Klipper" opens a dialog with
   the same: "MotionCal changes this line in boards/nitehawk-36.cfg:
   `run_current: 0.85` becomes `run_current: 0.6`; the old line is kept above
   it as a comment and a copy of the file goes to MotionCal/backups."
   Nothing in a file changes before you press "Change the file, save all and
   restart Klipper". "Not now" leaves everything in use and on the list.
2. **What you agreed to is what is done.** If the file changes between the
   dialog and the save, nothing is changed; the list then shows the lines as
   they are now.
3. **A dated copy** of the file goes into `MotionCal/backups` first (the ten
   newest copies of each file are kept).
4. **The new value is written on the setting's own line**, in the file's own
   style. The old line stays directly above as a comment:

       #MotionCal-moved 2026-12-22# run_current: 0.85
       run_current: 0.6

   Every other byte of the file stays as it is. MotionCal reads the whole
   configuration before and after, with the firmware's own reader, and puts
   the copy back if anything but that setting reads differently.
5. **Klipper restarts** and MotionCal reads the value back, as with every
   save. Settings that no included file sets are saved by Klipper's
   SAVE_CONFIG exactly as before.

Because the setting never leaves its file, it is never missing: if the power
goes in the middle of a save, Klipper starts normally, with the new value
for whatever was already written and the old one for the rest, and MotionCal
says which values were not saved.

Saving the same setting again later changes MotionCal's own line; the
original old line stays above it and no second comment is added.

To undo: delete the new line and the mark in front of the old one, or copy
the file back from `MotionCal/backups`, and restart Klipper.

If you later replace the file with a fresh copy from its maker, the maker's
value is simply back. MotionCal tells you once, with the value that applies
now; OK ends the note. Save the setting again if you want the earlier value.

MotionCal will not change a file, and names the line to edit by hand, when:

* it lies outside the config folder (a link to somewhere else, such as a file
  an update manager owns);
* it or its folder may not be written, it belongs to another user, or it has
  a second name (hard link);
* the setting is set in more than one place (two included files, an included
  file and printer.cfg, a wildcard include that matches several files): it
  does not pick;
* a heading is not spelled exactly like the section Klipper uses;
* Kalico fills the file in from include variables, or the file is reached
  through a `**` pattern that Klipper and Kalico read differently;
* the file has a carriage return that is not part of a line end (Klipper
  takes that for a new line), or cannot be read the way Klipper reads it;
* no copy can be kept (MotionCal/backups cannot be written).

MotionCal does not sit in front of Klipper's SAVE_CONFIG. A save the user
types (after a PID tune, a bed mesh and so on) is Klipper's own in every
case; and after a MotionCal save that failed, nothing of MotionCal's is left
in Klipper's list of unsaved values.

## Commands and options

* `MOTIONCAL_SAVE_PENDING [INCLUDES=1|<fingerprint>]`. Without `INCLUDES` a
  save that would change an included file is refused before anything is
  changed, and the message shows the change (file, line, old and new text).
  `INCLUDES=1` then allows the plan as it is at that moment (console). The
  dashboard sends the 12-character fingerprint of the lines its dialog
  showed; the save works out its own plan again and refuses when the
  fingerprint differs.
* Every MotionCal command with `SAVE=1` (`MOTIONCAL_DRIVER_APPLY`,
  `MOTIONCAL_LIMITS_APPLY`, `MOTIONCAL_SHAPER_APPLY`,
  `MOTIONCAL_EXTRUDER_APPLY`, `MOTIONCAL_STEALTH_APPLY`,
  `MOTIONCAL_HOMING_APPLY`, `MOTIONCAL_DRIVER_SET`, `MOTIONCAL_DRIVER_MOTOR`)
  takes `INCLUDES=` the same way. `QUEUE=1` never needs it.
* `MOTIONCAL_INCLUDES_SEEN` (web: `includes_seen`): ends the note about a
  line MotionCal wrote and that has left its file.
* Status for the page: `printer.motioncal.includes` = `{any, edits, digest,
  blocked, no, last, gone}` (see `IncludeSaver.status`).
* Files: `MotionCal/cfg_includes.json` (what the last save did to included
  files, written before the files are changed; the lines MotionCal wrote),
  copies in `MotionCal/backups/<file name>.<date-time>`.

## How it works (for the next person)

* One door for every save. The save code no longer calls Klipper's
  `configfile.set` and `SAVE_CONFIG` itself. It "sets" its values on
  `ml.inc.cfg` (in the other modules: `incsave.stage(ml)`), which only
  writes them down, and calls `ml.inc.commit(gcmd)` (`incsave.commit(ml,
  gcmd)`). `commit` decides per option:
  * an included file sets it: written into that file, never handed to
    Klipper;
  * an included file sets it to this very value already: nothing to do, and
    not handed to Klipper either;
  * otherwise: `configfile.set` and Klipper's `SAVE_CONFIG`, as before.
  A new option for a section that lives entirely in an included file (e.g.
  `driver_TOFF` for `[tmc2209 extruder]`), and a whole new section
  (`[motioncal_driver extruder]`), are "otherwise": Klipper accepts them in
  its block.
* Order of a save: plan; refusals; consent; the whole config read with the
  firmware's reader; every new file text built and checked; copies of all
  files written and synced; the note of what is about to happen written and
  synced; the files replaced one by one (temporary file in the same folder,
  synced, renamed); the whole config read again and compared; only then
  `configfile.set` for the remaining options and `SAVE_CONFIG`. With nothing
  for Klipper to save and nothing of the user's waiting in Klipper,
  MotionCal asks for the restart the way SAVE_CONFIG does
  (`gcode.request_restart("restart")`); printer.cfg is then not touched.
* If Klipper's SAVE_CONFIG raises after included files were changed, the
  files are put back from the copies and MotionCal's own just-set options are
  taken out of Klipper's list again (`IncludeSaver._snapshot` /
  `_withdraw`: each option back to what Klipper held before, whether that was
  nothing, a value from the saved block, or the user's own unsaved value).
  The helper reaches into `configfile.autosave.fileconfig` and
  `status_save_pending`, which stock Klipper and Kalico hold in different
  places; a firmware built differently gets the sentence "MotionCal's values
  stay in Klipper's list of unsaved values until the next restart".
* `IncludeSaver.wrap` is still put around every MotionCal command, for one
  reason: it empties the list of staged values before and after the command,
  so a command that fails half-way leaves nothing behind for a later command
  to save. It also remembers the command's `INCLUDES=` / `SAVE=` for the
  checks that run before anything is set (`ml._in_includes`). There is no
  hook on SAVE_CONFIG any more (`hook()` is gone).
* `motioncal/cfgsave.py`, pure functions: `config_tree`, `include_plan`
  (edits with old and new line, refusals, options already at the value),
  `plan_digest`, `plan_text`, `include_apply`, `include_restore`,
  `read_merged` (MotionCal's own whole-config reader, used where the
  firmware's is not at hand: tests, the mock), `includes_note`,
  `includes_gone`.
* `ml._in_includes(files, section, options)` keeps its name and signature
  and returns only what blocks a save, so its existing callers are unchanged.
* What the waiting list shows is worked out per kind of change with the
  values written the way the save writes them (`IncludeSaver.wants`). The
  save goes by what the save code really stages. If the two ever differ, the
  fingerprint does not fit, the save is refused with nothing changed, and
  from then on the list shows the save's own plan (tested).
* The common save accepts any waiting item that carries
  `"want": {section: {option: value}}` and `"undo": [gcode lines]`.

## Edits to shared files (second design; all still in place from the first
are listed too)

* `klippy_extras/motioncal.py`
  * `__init__`: commands registered through `self.inc.wrap`; new command
    `MOTIONCAL_INCLUDES_SEEN`. No SAVE_CONFIG hook.
  * `_shaper_cfg_set`, `_driver_commit`, `cmd_MOTIONCAL_LIMITS_APPLY`,
    `cmd_MOTIONCAL_SAVE_PENDING`: `self.inc.cfg` instead of Klipper's
    configfile.
  * four places: `self.inc.commit(gcmd)` instead of running `SAVE_CONFIG`;
    their failure sentences begin "The save was refused:".
  * `cmd_MOTIONCAL_SHAPER_APPLY`: early refusal when an included file blocks.
  * `_in_includes` (delegates), property `inc`, `cfg_includes()`.
  * `cmd_MOTIONCAL_SAVE_PENDING`: `check_items(items, INCLUDES)` before
    anything is changed; a refusal there is written down as a failed save, so
    the dashboard's result box says why; `PENDING_KINDS`; generic `"want"`.
  * `cmd_MOTIONCAL_DISCARD_PENDING`: generic `"undo"`.
  * `_cfg_after_restart`: notes from `self.inc.after_restart()`; driver
    read-back only when a `driver_*` option was saved.
* `motioncal/exp_stealth.py` lines 1018-1019 and 1029-1030,
  `motioncal/exp_homing.py` lines 1498-1499, 1507 and 1516-1517,
  `motioncal/exp_extruder.py` lines 2729-2730 (in `apply`) and 2769-2770 (in
  `commit`): `incsave.stage(ml)` instead of looking up Klipper's configfile,
  `incsave.commit(ml, gcmd)` instead of running `SAVE_CONFIG`. Nothing else
  in those files. With an `ml` that has no `inc` (their unit tests' stand-ins)
  both fall back to exactly the old calls.
* `motioncal/driver_report.py`: not touched (`motor_commit(cfg, item)` is
  handed `self.inc.cfg` by the common save).
* `motioncal/webapi.py`: `save_pending` allows `INCLUDES`; command
  `includes_seen`; status key `includes`.
* `web/index.html`: CSS above `/* [css:incsave] */`, JS above
  `/* [js:incsave] */`; one-call hooks in `shSendPlan`, `cfgSend`,
  `saveAllPending`, `renderPending` and the limits dialog (unchanged from the
  first design).
* `test/web/mock_moonraker.py`: `cfg_includes` when `MOCK_INCLUDES` is set,
  `mock_incsave.save()` in the mock's SAVE_PENDING, `MOTIONCAL_INCLUDES_SEEN`.
* `test/web/run_all.py`: units `incsave_view`, `incsave_view@blocked`.
* `tests/test_driver_report.py`: two tests that asserted a refusal for ONE
  included file now set the option in two (still refused).

New files: `motioncal/incsave.py`, `tests/test_cfgsave_includes.py`,
`test/web/incsave_view.py`, `test/web/mock_incsave.py`.

## What was tested and how

* `python3 -m pytest -q tests/test_cfgsave_includes.py`: 114 passed, 1
  skipped (a really read-only file cannot be tested as root; the same refusal
  is tested with `os.access` replaced). Finding; every refusal (incl. hard
  link, lone CR, another user's file, no place for the copy, `**`, included
  file plus printer.cfg); byte-for-byte results (CRLF, tabs, trailing spaces,
  last line without a line end, file mode, link inside the config folder);
  saving again (same value: nothing; other value: own line replaced, one
  mark); ten copies kept; copies and the note on disk before any file
  changes; failures injected at the copy, the note, the write, the sync, the
  rename of the second file, after the write, and in the whole-config proof,
  each ending with every file as it was; 300 random configs against a
  second, separately written reader; the Klipper side with stand-ins built
  like stock Klipper and like Kalico (staging, routing, consent by `1` and by
  fingerprint, restart without SAVE_CONFIG, Klipper refusing, withdrawing,
  status, no file looked at while printing).
* The same file's `FirmwareFuzz` test judges each change with the firmware's
  own reader (skipped when no source tree is at hand; 120 trees by default).
  Run with 3,000 trees per firmware: stock 2,296 changes, Kalico 2,152
  changes, 0 wrong (nothing but the one option read differently, and it read
  as the new value), including files with stray carriage returns (refused).
  The reviewer's fuzzer, adapted to the new design
  (/tmp/build0401/incsave/rev/t/fuzz.py), 1,500 trees per firmware: stock
  1,094 changes, Kalico 1,028 changes; 0 wrong, 0 missed (an option the
  firmware sees in an included file that MotionCal did not find), 0 with a
  byte changed outside the planned lines, 0 crashes.
* Asked-for unit files together (`test_cfgsave_includes, test_cfgsave,
  test_shaper_save, test_driver_report, test_stealth, test_homing,
  test_extruder_tests`): 375 passed, 1 skipped.
* Browser: `python3 test/web/run_all.py --only
  incsave_view,exp_apply,shaper_save,stealth_view,homing_view,drivers_view,flows
  --jobs 1`: 11 of 11 pass; `incsave_view` also in the other two themes.
* Batch mode, real Klipper and real Kalico (firmware copies with test hooks
  in /tmp/build0401/incsave/rev/fw, configs and logs in .../rev/batch; old
  code = the reviewer's `sold`/`kold` trees):
  * `b`: three changes queued (max_accel in limits.cfg, X chopper in
    boards/xy.cfg with CRLF, extruder current/interpolate/TOFF in
    boards/nitehawk-36.cfg) plus a value of the user's own; one save: seven
    lines written into three files, the user's value into printer.cfg by
    Klipper; Klipper restarts; read-back "saved". Proof done "with the
    firmware's own reader" on both.
  * `d4`: only an included file changes: no SAVE_CONFIG, printer.cfg
    untouched, restart, new value loaded, read-back "saved".
  * `dd`: `[tmc2209 extruder]` lives entirely in the toolboard file without
    `driver_*`: current goes into the file, `driver_toff/hstrt/hend` into
    Klipper's block, `interpolate` (same value already) nowhere; after the
    restart the merged section reads 0.6 / 3 / 5 / 2 on both.
  * `p3` (finding 1, effect A): a save that fails at the copy step leaves
    Klipper's list with the user's value only; then Klipper's SAVE_CONFIG is
    made to fail after the included files were changed and three options
    set: files put back, the three options withdrawn (list = the user's value
    only), and the user's plain SAVE_CONFIG afterwards writes only their
    value. The reviewer's own p1/p2/d1 are now refused when the change is
    taken (no copy can be kept), before anything is set.
  * `d3` (effect B): failed save, "Put everything back", a later save of
    max_accel alone: only limits.cfg changes; no run_current, nothing in
    printer.cfg.
  * `c`: the file is replaced after the lines were shown; a save with the old
    fingerprint is refused, nothing changed, status shows the new lines and
    fingerprint.
  * `n`: after a save, the maker's file is copied back; three starts: Klipper
    uses 0.85, the note comes at the first start only.
  * `w`: the process is killed after the included files were changed and
    before Klipper wrote printer.cfg: the next start has no error, loads 0.6
    and 9000 from the files, and the record says which three options (the
    ones bound for printer.cfg) were not saved.
  * `x1`: with every included-file function of MotionCal made to raise, the
    user's SAVE_CONFIG works and MotionCal's own save is left to Klipper as
    before 0.40.1 (and its value withdrawn when Klipper refuses).
  * `r1`-`r7`, `u1`, `u1k`, old code against new on a config where no
    included file sets anything MotionCal saves: config folders and save
    records identical on stock and Kalico (17 pairs).

## What could NOT be tested

* A real printer, a real toolboard file from LDO, a real Moonraker, a real
  power loss.
* A file the Klipper user really may not write, and a file of another user
  (tests run as root; both refusals are tested with the system call replaced;
  the reviewer ran the first design's refusals as an unprivileged user).
* Klipper raising after it has already written printer.cfg: MotionCal would
  then put the included files back while Klipper's own part is saved. Read
  from the code only.
* A user macro around SAVE_CONFIG that passes `RESTART=0` on Kalico: Klipper
  then does not restart and the record waits for a restart, as before 0.40.1.
* The homing save in batch (the test printer homes on switches); it shares
  the code path of the others.
* Python 2 Klipper installs; Python before 3.11.

## For the lead

1. The command wrapper stays, without any hook: it only empties the list of
   staged values around each command (and remembers `INCLUDES=`). Without it
   a command that staged values and then failed before its save would leave
   them for the next command. If you would rather drop it, every save path
   must clear the list itself on every failure path.
2. `INCLUDES=1` on the console allows the plan as it is at that moment; only
   the page is tied to what was shown (fingerprint). The refusal that comes
   first prints the plan.
3. A refused `MOTIONCAL_SAVE_PENDING` is now written down as a failed save
   (the result box shows the reason instead of "waiting for the printer").
4. `tests/test_webapi.py::test_endpoints_registered` was failing before my
   change because of `extruder_info` (exttest's); not touched.
5. Messages in the four `motioncal.py` saves still say "saving ... with
   SAVE_CONFIG; Klipper restarts" although a save can now be included-file
   only; harmless, left as it was.

## The review's findings

1. Values left in Klipper's list after a failed save: fixed. Nothing is
   handed to Klipper before MotionCal's own steps have passed; on Klipper's
   refusal the values are withdrawn; staged values are emptied with every
   command; the backups folder is checked when the change is taken.
2. Lone CR: fixed. Lines are read the way Klipper reads them, and a file
   with such a CR is refused.
3. Power-loss window: fixed by the design (the option is never missing); the
   copies and the note are synced before any change.
4. Consent tied to what was shown: fixed (fingerprint from the page; plan
   printed on the console).
5. Undo reported at every start: fixed. The "saved value ignored" state no
   longer exists; a line that left its file is said once and can be
   dismissed on the printer.
6. Kalico `**`: fixed. Such files are seen; one that only Kalico reads is
   never changed and counts for "set more than once".
7. Proof: fixed. The whole config is read before and after with the
   firmware's own reader (in batch on both); the per-file configparser check
   stays as a first gate before anything is written.
8. Hard link: refused. Owner: a file MotionCal cannot keep the owner of is
   refused. Copies: the ten newest per file are kept, said in the help text.
   `status()`: files are read again only when their date or size changed,
   looked at once a second at most, never while a print runs. `_any()`:
   `autotune_tmc` added.
