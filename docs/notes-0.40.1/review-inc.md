# Review: saving a setting that an included file sets (0.40.1, incsave)

Reviewer's scratch: `/tmp/build0401/review_inc/` (`batch/` = my own batch rig and logs, `t/` = file tests and fuzzers,
`fw/` = scratch copies of both firmware trees: `snew`/`knew` load the current repo, `sold`/`kold` load `repo.before`).
Nothing under `/home/claude/motionlab` or the author's rig was changed. Not run on a real printer.

Verdict: do not ship as it stands. Finding 1 is a regression that breaks a user's plain SAVE_CONFIG and can save a
change the user discarded. Finding 2 can silently change another option, though it needs an unusual file. The file
handling itself (backup, mark, atomic replace, restore) held up under everything I threw at it.

## Findings

### 1. BLOCKER: a failed MotionCal save leaves its values in Klipper's pending list

MotionCal hands its values to Klipper (`configfile.set`) before the included file is touched
(`klippy_extras/motioncal.py:1011-1058`, `exp_extruder.py:1930`, then `SAVE_CONFIG` at `motioncal.py:1069`).
If the included-file step or Klipper's save then fails, nothing withdraws those values. Before 0.40.1 an included-file
conflict was refused before anything was handed over.

Effect A, user's plain SAVE_CONFIG is refused until Klipper restarts (their unsaved PID/mesh/offset is lost):

    batch/p2.gcode: RV_SET stepper_z position_endstop (stands in for the user's own calibration)
                    MOTIONCAL_LIMITS_APPLY ACCEL=9000 QUEUE=1 ; MOTIONCAL_SAVE_PENDING INCLUDES=1 ; SAVE_CONFIG
    backups folder not creatable (I made MotionCal/backups a file)
    repo.before (p2sold.log): "max_accel (in limits.cfg) set in an included file ... nothing changed"
                              then the user's SAVE_CONFIG works: "SAVE_CONFIG to .../printer.cfg"
    now (p2snew.log):         "NOT saved ... No copy of limits.cfg could be made"
                              then the user's SAVE_CONFIG: "SAVE_CONFIG section 'printer' option 'max_accel'
                              conflicts with included value"

Same on Kalico and with the extruder (`batch/p1s.log`, `p1k.log`). Other triggers of the same state: Klipper refusing
after the include was changed and put back (`batch/g1.log`), a proof failure, a full disk.

Effect B, a discarded change is saved later (`batch/d1.gcode`, second half of `d1.log`): extruder current queued, save
fails, "Put everything back" answers "the printer is back to what it was; nothing was saved". A later save of
max_accel alone then writes `run_current = 0.6` into printer.cfg and comments out `run_current: 0.85` in
nitehawk-36.cfg. The page does list that line (key null), but the user had discarded the change.

Fix: do not hand anything to Klipper until MotionCal's own steps have passed (plan, copy, mark, proof and replace
first, `configfile.set` after), and on any failed save or a discard withdraw MotionCal's own options from Klipper's
auto-save state (it already has the snapshot in `IncludeSaver.snap`; needs a small helper per firmware, tested on
both). Also check that the backups folder can be written in `include_plan`, so this is refused before the dialog.

### 2. BLOCKER by the definition (unusual file needed): a lone CR makes MotionCal change a different option

Klipper opens config files in text mode (`klippy/configfile.py:144`, Kalico `:387`), so a CR without LF ends a line.
MotionCal reads bytes and only treats CRLF as a line end (`cfgsave.py:257-259`), and the proof step reads the same
way (`cfgsave.py:493-520`), so it cannot notice.

    t/cr: t.cfg = b"[s]\na: 1\nb: 2\r  3\nc: 4\n", save option b
    stock and Kalico reader, before: a='1', b='2\n3', c='4'
    after include_apply:             a='1\n\n3', c='4'      (a changed; nothing reported)

Fuzz against the firmware's own readers (`t/fuzz.py`): 16 such cases in 9,695 edits, all in files with a lone CR; 0
without one. A file that is CR-only throughout is simply not found (safe). Fix: split lines the way Python's text
mode does, or refuse any file with a CR not followed by LF.

### 3. SHOULD-FIX: the power-loss window is seconds, not milliseconds, and nothing recovers from it

The included file is fsynced (`cfgsave.py:578, 598`). Klipper's write of printer.cfg is not: no fsync in either
firmware's configfile.py (stock writes at `:392-396`, Kalico rewrites in place at `:778`). So the commented-out line
is on disk at once, the saved value only when the kernel flushes (5 to 30 s typically). A printer switched off right
after "Save and restart", with the Pi fed from the printer's supply, lands in that window.

    batch/w1 (include edited, printer.cfg old): "Option 'run_current' in section 'tmc2209 extruder' must be specified"
    MotionCal says nothing: its after-restart code only runs when Klipper gets ready; cfg_includes.json stays "saving".

Also: the note file is written after the include is changed (`incsave.py:295` then `:308`), not before as
incsave.md says, and the backup is not fsynced (`cfgsave.py:664`).

Recommended, not implemented:
- Now: write and fsync the backup and an intent record before the change; after Klipper's SAVE_CONFIG returns, fsync
  printer.cfg and its folder from MotionCal. That brings the window down to Klipper's own write.
- Recovery: at start (in `MotionCal.__init__`, and in the MotionCal service because Klipper may stop before reaching
  the section), if the record says "saving", the mark is in the file and the saved block lacks the option, put the
  copy back and say so.
- Worth weighing as the safer design: write the new value on the include's own line (old line kept as a marked
  comment above it) in the same atomic replace. Then the option is never missing, SAVE_CONFIG is not involved for it,
  finding 1 cannot happen for it, and a restored maker's file is an ordinary overwritten edit.

### 4. SHOULD-FIX: consent is not tied to the lines that were shown

`INCLUDES=1` allows whatever the plan is at save time (`incsave.py:280-296`).

    batch/c1: status shows  `max_accel: 10000` on line 3 of limits.cfg
              file replaced, then MOTIONCAL_SAVE_PENDING INCLUDES=1
              commented out: `max_accel: 12345` on line 5 (never shown)

The dialog can stay open any length of time, and the status behind it is cached (2 s, new wildcard matches 30 s).
With unchanged files I found no unshown line: `wants()` matches what each kind commits (driver, extruder, limits,
shaper, stealth, motor, homing all compared in the code). Fix: the page sends a digest of the lines it showed, the
save refuses when the fresh plan differs.

### 5. SHOULD-FIX: the documented undo is reported as a fault at every start

Deleting the marks (the undo the page and README give) leaves the saved value in printer.cfg's block, so
`includes_ignored` (`cfgsave.py:777-815`) fires each start.

    batch/n1, three starts in a row: 4 "sets ... again ... ignores the saved value 0.6" notes each time, 3 in status

It ends only when some later SAVE_CONFIG rewrites the block. The dashboard box is dismissed per browser only. Fix:
say in the sentence that this is expected after an undo, and let "OK" drop the entry on the printer.

### 6. NOTE: Kalico `**` includes are not followed

Kalico globs recursively (`configfile.py:469`); `config_tree` does not (`cfgsave.py:358`). Files reached only
that way are invisible, so "set more than once" is missed. `batch/g1.log`: line in limits.cfg commented out, Kalico
refuses because of deep/also.cfg, limits.cfg put back, folder identical. Safe, but it also triggers finding 1.

### 7. NOTE: the configparser proof adds little

In 12,114 fuzzed single edits it never once refused, and it passed all 17 wrong ones (16 above plus 1 in the
Python 3.11 run). It shares the reader's assumptions. A real proof is available: after the replace, read the config with the firmware's own reader
(in process) and compare with the reading before; put the copy back on any other difference.

### 8. NOTE: smaller file points (`t/adv1.py`, `t/perm.py`)

- A hard-linked file: the other name keeps the old text (replace makes a new file).
- A file owned by someone else but writable becomes the Klipper user's (mode is kept).
- Copies in MotionCal/backups are never pruned.
- `status()` runs inside Klipper's status answer and re-reads every config file each 30 s, also while printing:
  7 ms for 32 files / 9,840 lines here (`t/perf.py`), several times that on a Pi.
- From the code, not run: `_any()` (`incsave.py:370`) leaves out `autotune_tmc` sections, which the homing save also
  writes (`exp_homing.py:1437`); with only that section in an include the page saves directly and gets "add
  INCLUDES=1", which it cannot send.

## Checked and found correct

- Plain user SAVE_CONFIG with MotionCal idle: byte-identical config folders and identical messages, old against new,
  on stock and Kalico: plain, user `[gcode_macro SAVE_CONFIG] rename_existing` before and after MotionCal's section,
  Kalico `RESTART=0`, Kalico `autosave_includes`, a conflicting user value (Klipper's own refusal). 9 pairs
  (`batch/u1_*`, `u1k_*`).
- With every included-file function made to raise (`batch/x1*`), the user's save and MotionCal's own save still
  work on both; the log says "leaving the save to Klipper".
- "Inside a MotionCal command" cannot stick: depth is 0 after refused and failed commands (RV_DUMP in p1/p2/d1);
  it is reset in `finally`, and every G-code entry point holds Klipper's G-code lock.
- A user's own pending values are not taken for MotionCal's (mine stays empty for them; `u1`, `b` runs).
- MotionCal's save with included lines: works on both, both macro orders, and with `autosave_includes`.
- Reader against the firmware's own reader: 0 wrong edits without a lone CR (stock 4,903 + 2,419 under Python 3.11,
  Kalico 4,792 single edits; 4,554 saves of 2 to 5 options at once). On Kalico the only other disagreements were
  the `**` cases of finding 6 (57 not found, 4 still set after the edit).
- Bytes: only the planned lines change, each by the mark (every fuzz edit checked). CRLF, tabs, no final newline,
  UTF-8, 200,000-character line, values over several lines with blank and comment lines, prefix names, case.
- Refused as claimed: same option twice, two files, file included twice, heading spelled differently, link or path
  outside the folder, and for real as an unprivileged user: read-only file, read-only folder, another user's file.
- 80 injected failures at open/replace/copy/fsync/chmod/chown/makedirs/stat: every file back, no temp file left;
  a failing restore is reported truthfully. Existing backups are never overwritten (same-second save gets "-2").
- A stale plan against a changed file is caught by the proof (line inserted) or applies correctly (other line edited).
- Consent on the page: one call site sends `INCLUDES`, only after the dialog's button; errors fall back to not sending.
- No included-file conflict: old against new identical files, messages and records for driver, limits, shaper,
  stealth, motor and the common save, both firmwares (`batch/r1`-`r7`). Unit tests: 226 passed, 1 skipped.
- Test changes: the two in `tests/test_driver_report.py` (one include became two) are justified: the old behaviour
  was removed on purpose and each still tests a refusal.

## Could not check

- A real printer, real power loss, a real Moonraker; Python 2 Klipper; Python 3.7 to 3.10.
- The homing save in batch (the test printer homes on switches); `test/web/incsave_view.py` (not run, it may write
  into the repo).
- Klipper failing after it has written printer.cfg (restart request raising): MotionCal would then put the include
  back while the value is saved, and drop its own record of it. Read from the code only.
- A MotionCal save through a user macro that passes `RESTART=0` on Kalico.
