# REPO: publishing on GitHub and updates through Moonraker (0.40.3)

The owner's instruction: "this build will be posted on github. I would like
motioncal to be able to be updated through moonraker. The github address is:
https://github.com/akilgore8484/MotionCal. That means we will need a readme,
installation instructions, and so forth for the repository."

## Change to the brief while building (README)

The owner's instruction, passed on by the lead: "the readme should include a
description of motioncal, what it does, how it works, what it's compatible
with, instructions for installation, instructions for using it and a link to
the website (motioncal.com) that we will be posting right afterwards."

So README.md has, in this order: what MotionCal is, what it does, how it
works, what it is compatible with, installation, using it; then updating,
uninstalling, credits, licence. The website IS linked (one line near the top
and again under "Using it"), described only as "the project's website"
because it is not public yet. Length about 250 to 400 lines; the detailed
steps stay in docs/install.md. This reverses the earlier line "do not link
motioncal.com".

## Checkpoints

* 1 (done): Moonraker research written down below.
* 2 (done): .gitignore, .gitattributes; install.sh (options in any order,
  --moonraker / --no-moonraker, the section, backup, uninstall removes its
  own block, install.json); motioncal/installrev.py + INSTALL_REV; hooks in
  klippy_extras/motioncal.py (_install_check, MOTIONCAL_STATUS) and
  motioncal/webapi.py (status log); tests/test_install_rev.py,
  tests/test_install_moonraker.py. Install tests in /tmp/fh403 run by hand
  (helpers in /tmp/build0403/repotools). Next: clean-tree proof in
  /tmp/build0403/repo_git, then the documents (README.md front page,
  docs/release-notes.md, docs/install.md, docs/commands.md,
  docs/publishing.md), then the sweep, then the whole unit suite once.
* 3 (done): the clone stayed clean through install.sh, a full Klipper batch
  run, the service and the unit suite (figures at the end). Documents
  written: README.md (new front page), docs/release-notes.md (the old
  README, moved), docs/install.md, docs/commands.md, docs/publishing.md.
  Next: fix the references the move broke, the privacy sweep, tests for the
  documents, the whole unit suite once, the final proof again, the closing
  section of these notes.
* 4 (done): references fixed, sweep done, document tests added, whole unit
  suite run once in the shared tree, proof repeated on the final tree,
  browser check of the Status card added and run. Everything below "What
  was built" is final.

## Part 1: what Moonraker does (primary sources)

Source read: https://github.com/Arksine/moonraker cloned to /tmp/up/moonraker,
commit 73e8d797 of 2026-12-02 (`git describe`: v0.11.0-11-g73e8d79). For one
question (older versions) the tag v0.8.0 was fetched too. File names below
are relative to that clone; `um/` means
`moonraker/components/update_manager/`. No code was copied from it.

### Options of `[update_manager <name>]` with `type: git_repo`

| option | what it does | source |
|---|---|---|
| section name | The name after `update_manager`. When the extension is a service, it must be the systemd service's name, same letter case. | docs/configuration.md 2196-2199, 2326-2334; um/base_deploy.py 42-48 |
| `type: git_repo` | Chooses the git updater (GitDeploy). Must be given. | docs/configuration.md 2200-2204; um/update_manager.py 55-66, 127-134 |
| `channel` | `dev` (the default for git_repo), `beta` or `stable`. dev: the newest commit of the tracked branch on the remote. stable: the newest tag on that branch that is a final release (no a/b/rc part); beta: also pre-release tags except alpha. With stable or beta and no usable tag, nothing is ever offered. | docs/configuration.md 2205-2207, 2020-2026; um/common.py 82-91; um/git_deploy.py 571-608 |
| `channel: stable` on old Moonraker | Moonraker 0.9.0 (2024-07-25) added stable for git_repo. In Moonraker 0.8.0 the allowed channels for git_repo are only dev and beta, and any other value raises a config error for the section. | docs/changelog.md 205, 219; v0.8.0 um/app_deploy.py 34-42, 74-77 |
| `path` | Folder of the clone. `~` is expanded. Must exist, or the section fails to load (shown as a Moonraker warning; the other updaters still load). | docs/configuration.md 2211-2215; um/app_deploy.py 75-83, 189-206; um/update_manager.py 127-139 |
| `origin` | The full URL of the `origin` remote. Must be given. Compared without regard to letter case and with `.git` added to both sides when missing, so the form with and without `.git` both match. A different URL is reported as the anomaly "Unofficial remote url" but (in the present code) does not block updates. | docs/configuration.md 2216-2220; um/git_deploy.py 39, 225-227, 734-743 |
| `primary_branch` | The release branch. Default `master`, so `main` must be written. A clone on another branch or remote is reported as an anomaly; present code does not block updates for it. Moonraker 0.8.0 did block (an "invalid" repo) for a wrong URL or branch. | docs/configuration.md 2221-2224; um/git_deploy.py 41, 729-733; v0.8.0 um/git_deploy.py 707-722; docs/changelog.md 276-277 |
| `managed_services` | Services restarted after an update. Only three values are accepted: the section's own name, `klipper`, `moonraker`. Restart order is fixed: own name, then klipper, then moonraker. | docs/configuration.md 2277-2296; um/app_deploy.py 151-187, 249-269 |
| moonraker.asvc | If the section's own name is listed in `managed_services` (or left to the default) but is not in `<data folder>/moonraker.asvc`, Moonraker shows a warning and clears the WHOLE list: then nothing is restarted, not even Klipper. `klipper` and `moonraker` themselves are always allowed. | um/app_deploy.py 159-172; moonraker/components/machine.py 187-203, 246-251; docs/configuration.md 244-264 |
| `is_system_service` | Only sets the default of `managed_services` (True: the section's name; False: none). Ignored when `managed_services` is written. To be deprecated. | docs/configuration.md 2265-2276; um/app_deploy.py 152-158 |
| `virtualenv` + `requirements` | Only for an extension with its own Python environment: pip installs what is new in the requirements file after a pull. MotionCal runs in Klipper's environment and needs nothing beyond numpy, which Klipper already needs: not used. | docs/configuration.md 2225-2242; um/app_deploy.py 85-134, 436-458 |
| `system_dependencies` | A JSON file of OS packages; packages new after a pull are installed. Not used. | docs/configuration.md 2243-2247; um/app_deploy.py 143-149, 271-284 |
| `install_script` | Deprecated. Moonraker does NOT run the script. It reads the file and looks for lines `PKGLIST="..."` to learn OS package names; it also refuses the section when the file does not exist. Not used. | docs/configuration.md 2248-2262; um/app_deploy.py 135-141, 285-307 |
| `info_tags` | Free text tags passed to the front ends unchanged. Not used. | docs/configuration.md 2300-2308; um/app_deploy.py 72, 321-329 |
| `refresh_interval`, `pinned_commit`, `report_anomalies`, `enable_node_updates` | Not needed here. | docs/configuration.md 2208-2210, 2263-2264, 2309-2322 |

### What stops an update

`update()` refuses when the repo is "not valid" or "dirty"
(um/git_deploy.py 86-95).

* Dirty: `git describe --always --tags --long --dirty --abbrev=8` ends in
  `-dirty` (um/git_deploy.py 367-370, 1075-1076; the version pattern in
  moonraker/utils/versions.py 45-61). git says dirty when a TRACKED file
  differs from the commit: changed content, and on Linux also a changed
  file mode (a `chmod +x` on a file committed without the executable bit).
* Untracked files do not make a repo dirty. Moonraker lists untracked files
  only when they end in `.py`, `.c` or `.cpp` and reports them as an anomaly
  ("Repo has untracked source files"), and the status field `pristine`
  becomes false; the update is still allowed (um/git_deploy.py 203, 434-447,
  744-747, 1040-1063). It reads them from `git status --porcelain -b`
  (um/git_deploy.py 415), which leaves out everything .gitignore covers.
* Not valid (um/git_deploy.py 1087-1105): no `.git` folder at the path;
  a corrupt repo; no branch, no tracking remote or no upstream commit found;
  the branch has diverged from the remote; dirty; or a detached HEAD
  (allowed only when Moonraker runs with its debug option).
* A shallow clone is only noted in the log (um/git_deploy.py 468, 705).
* Updates are refused while Klipper is printing
  (um/update_manager.py 303-305).

### The version shown in Mainsail/Fluidd

Moonraker reports `version` and `remote_version` (um/git_deploy.py
1052-1053). Both come from `git describe --tags --long`: the nearest tag,
the number of commits since it, a hash (um/git_deploy.py 367-370, 580-589).
The tag must look like `v0.40.3` (docs/configuration.md 2183-2190: "semantic
version format, vX.Y.Z"; the pattern in moonraker/utils/versions.py 45-61
makes the `v` optional and accepts two or more number parts). Lightweight and
annotated tags both count. The short form sent to the page is
`<tag>-<commits since>` (moonraker/utils/versions.py 98-101). With no tag
at all, the dev channel still updates, with an invented version
`v0.0.0-<commit count>` (um/git_deploy.py 610-642; versions.py 395-420); the
documentation warns that front ends may switch their update button off when
no version is reported (docs/configuration.md 2187-2190).

### What happens on "Update"

um/git_deploy.py 86-106, 163-187, 796-819:

1. wait for a running refresh; refuse when not valid or dirty; stop when
   already current;
2. `git fetch origin --prune --progress`;
3. detached HEAD: `git checkout -q origin/main`; diverged: `git reset --hard
   origin/main`; otherwise `git pull --progress` (dev) or `git pull
   --progress origin <commit of the tag>` (stable, beta);
4. dependencies: nothing for MotionCal (none configured);
5. the repo state is read again;
6. `restart_service()`: `systemctl restart` for each managed service, own
   name first, then Klipper (um/app_deploy.py 249-269;
   moonraker/components/machine.py 320-324, 998-1002). In a "full update"
   Klipper's restart is put off until the end.

Nothing from the repository is executed by Moonraker. So install.sh does not
run again after an update.

"Recover" in the front ends: the soft form runs `git checkout -- .`, `git
checkout main`, `git reset --hard`; the hard form clones the repo afresh
beside the folder, DELETES the folder and moves the new clone in
(um/git_deploy.py 108-137, 926-967). Anything kept inside ~/MotionCal that
is not in the repository would be lost by a hard recovery; MotionCal keeps
its data in ~/printer_data/config/MotionCal, outside.

### A folder installed from the zip (no .git)

`_detect_git_dir` finds no `.git` (um/git_deploy.py 450-470): the warning "No
git repo detected at configured path", "Repo validation check failed, updates
disabled" (um/git_deploy.py 67-84, 401-408, 719-720, 775-778). The entry
shows as invalid and cannot update. The hard recovery cannot help either: it
needs the remote URL it read from the repo earlier, and there was none
(um/git_deploy.py 933-936). So install.sh must not add the section for a zip
install.

### Convention in other add-ons

klipper_tmc_autotune's README (lines 26-36) gives a block for moonraker.conf
with `type: git_repo`, `channel: dev`, `path`, `origin`, `managed_services:
klipper`, `primary_branch: main`, `install_script: install.sh`, and says
"add the following to your moonraker.conf". Wobblescope's README tells the
user to delete the `[update_manager wobblescope]` section on uninstall and
restart Moonraker (lines 56-57).

### The section for MotionCal (MotionCal's own choices marked)

```
[update_manager motioncal]
type: git_repo
channel: dev
path: ~/MotionCal
origin: https://github.com/akilgore8484/MotionCal.git
primary_branch: main
managed_services: motioncal klipper
```

* Name `motioncal`: the systemd service is `motioncal` (install.sh), and the
  name must match it for the service to be restartable.
* `channel: dev` (MotionCal's own choice): it is the value every Moonraker
  version accepts; `stable` is refused by Moonraker older than 0.9.0. The
  price: every push to `main` is an update for the users, so a release must
  go up in one push (docs/publishing.md says how). A user with Moonraker
  0.9.0 or newer may change the line to `channel: stable` to be offered only
  tagged releases.
* `managed_services: motioncal klipper`: the service must restart to run the
  new code, and Klipper must restart to load the new modules (they are links
  into this folder). install.sh already adds `motioncal` to moonraker.asvc.
  For an install without the service (`--no-service`, or no systemd) the
  line is `managed_services: klipper`: naming a service that is not in
  moonraker.asvc would switch off Klipper's restart too (see the table).
* No `install_script`, `virtualenv`, `requirements`, `system_dependencies`,
  `info_tags`: see the table.


## Part 2 and 3: what was built

### Decisions (each one mine unless it says otherwise)

* **`channel: dev`** in the section install.sh writes. Reason above. The
  documents name `stable` as an option for Moonraker 0.9.0 or newer.
* **`managed_services`** is written from what is really there: `motioncal
  klipper` when the unit file exists and `motioncal` is in moonraker.asvc,
  `klipper` otherwise.
* **`origin`** is the clone's own `git remote get-url origin` (Moonraker
  compares the two), the official address when there is none, and always the
  official address when the clone's address holds a login.
* **`path`** is `~/MotionCal` for the usual folder, else the real path.
* **Uninstall removes exactly the block install.sh added** (between its two
  marker lines), after a dated backup, and restores the file byte for byte
  (apart from a final line end that was missing before). A section written
  by hand is left and reported. `--uninstall --no-moonraker` leaves the
  block and says how to remove it.
* **The backup** is `moonraker.conf.before-motioncal-<YYYYMMDD-HHMMSS>` beside
  the file.
* **Asking**: only when stdin is a terminal. Not a terminal: nothing is
  changed, the section is printed.
* **The install record** is `install.json` in
  `~/printer_data/config/MotionCal` (`install_rev`, `version`, `method` git
  or zip, `folder`, `time`). Where that folder may not be created (no
  `~/printer_data/config`, or MotionLab's data folder still waits to be
  renamed at the next Klipper start, which only happens while no MotionCal
  folder exists) it goes to `~/.config/motioncal/install.json`. The check
  reads the data folder in use, the default data folder and that fallback,
  and takes the highest.
* **No record counts as revision 1** (`installrev.BASELINE`), and
  `INSTALL_REV` is 1 in 0.40.3, so an installation of 0.40.2 or earlier is
  told nothing. The first version that changes what install.sh sets up sets
  `INSTALL_REV = 2`; then everyone whose record is missing or 1 is told,
  which is right, because none of them has run the new install.sh.
* **How the sentence reaches the page**: no change to web/index.html. The
  Klipper module sets `install_notice` at klippy:ready, says the sentence in
  the console (`respond_info`) and in `MOTIONCAL_STATUS`; `webapi.get_status`
  appends it as the last entry of `log` on every answer (so later lines
  cannot push it out) and also gives it as `install_notice`. The Status card
  already draws the last 40 log lines.
* **No config snippet file** was added: the section is in README.md, in
  docs/install.md and printed by install.sh, and a unit test keeps the three
  alike.
* **release-notes.md** is the old README with a new title and four lines of
  introduction, one added pointer under "## Install" (three lines), and the
  sweep's replacements. The 0.40.3 section and its TESTED_PLACEHOLDER are
  untouched (now at about line 136 of docs/release-notes.md).
* **docs/commands.md** is a full command list written from the `help_...`
  texts in the code and the option lists of the old README; a unit test
  fails when a command is missing from it or listed without existing.

### Facts in the documents that did not come from the code or the old README

* "A Raspberry Pi 3B or newer is the intended minimum": the owner's stated
  requirement for the public pages (from the lead's brief; the same line is
  in the assistant's stored notes about the project). No run on a 3B is
  recorded in this tree; the README says so and names the Pi 4 of the
  release notes.
* The README says "Moonraker, with Mainsail or Fluidd" is needed for the
  dashboard, not optional as the brief had it: the page is copied only into
  a web root that has an index.html (`webapi.install`), and the service does
  not serve it. Console commands work without.
* Mainsail: "Machine" page, panel "Update Manager": Mainsail's own
  documentation (docs.mainsail.xyz/setup/updates/update-manager). Fluidd:
  its documentation only says "update manager"; where it sits in Fluidd's
  interface was not confirmed, and the documents do not say.
* PuTTY's field names and Windows' built-in `ssh`: general knowledge, not
  checked on a Windows machine here.

### Files

New: `.gitattributes`, `motioncal/installrev.py`, `docs/install.md`,
`docs/commands.md`, `docs/publishing.md`, `docs/release-notes.md` (the old
README), `tests/test_install_rev.py`, `tests/test_install_moonraker.py`,
`test/web/install_notice.py`.

Rewritten: `README.md` (front page), `.gitignore`.

install.sh: option parsing (`--moonraker`, `--no-moonraker`, `--help`, any
order, unknown option refused); `moon_has_section`, `moon_origin`,
`moon_services`, `moon_section`, `moon_backup`, `moon_add`, `moon_remove`,
`moonraker_step`, `git_state_note`, `record_install`; `MOTIONCAL_UNIT` (for
tests only); `daemon-reload || true` at uninstall; the closing messages.
Everything it did before is unchanged (tests/test_migrate.py still passes).

Small edits elsewhere (Edit tool):

* `motioncal/__init__.py`: `INSTALL_REV = 1`.
* `klippy_extras/motioncal.py`: `_handle_ready` calls `_install_check()`
  (new method); `cmd_MOTIONCAL_STATUS` adds the sentence; one comment (sweep).
* `motioncal/webapi.py`: import `installrev`; `log` and `install_notice` in
  `get_status`.
* `test/web/mock_moonraker.py`: `MOCK_INSTALL_NOTICE=1` sets the notice
  (three lines).
* `web/index.html`: ONE edit, a help text: "(written out in the README)" ->
  "(written out in the release notes, docs/release-notes.md)". Nothing for
  the install notice.
* References to the README that the move broke: NOTICE.md (1),
  docs/behaviour-spec.md (1), test/web/belts_view.py (1).

### The sweep

* The owner's first name: 23 places in 17 files, now "the owner" / "the
  owner's" (code comments 4, tests and fixtures 3, documents 16). Two of
  them were copyright lines (NOTICE.md and motioncal/native/mc_phase.c):
  they now read "Copyright (C) 2026 MotionCal contributors". **The owner
  should decide what name, if any, stands there.**
* Home network addresses: 12 (on 6 lines) in tests/test_tower_print.py (the test of who
  may call the tower endpoints), now the documentation range 192.0.2.x.
* A device path with a serial-like number: 1 (tests/test_link_guard.py).
* "SecKit" as the name of the owner's printer in prose: 12 in
  docs/release-notes.md, 8 in docs/motors-sources.md and earlier notes, 1 in
  a fixture's note, 4 in code comments, now "a CoreXY printer with Kalico" /
  "the Kalico printer". Left as they are: identifiers and data labels in
  tests (`tests/data/belt_expected.json`, the keys of
  `tests/data/belt_spectra.npz`, `SecKitLike`, fixture file names) and a
  dozen comments in test files.
* Found and NOT changed: `/home/claude/...` in 9 test files and some notes.
  It is the build machine's path, used as the default place of the Klipper
  checkout the tests need; changing it makes those tests skip unless
  environment variables are set. Not the owner's data. For the lead to
  decide.
* Not found anywhere: e-mail addresses, MAC addresses, API keys, host names
  of real machines, `usb-Beacon_...` paths.
* web/index.html holds none of the above.
* A unit test (`Documents.test_nothing_private_in_the_tree`) fails when a
  192.168.x.x address or a serial-numbered USB path comes back.
* Tests changed by the sweep: tests/test_tower_print.py (addresses only),
  tests/test_link_guard.py (one path, one comment),
  test/web/fixtures/exttest_0402_seckit.json (its "note" text),
  test/web/label_sweep.py and test/web/belts_view.py (docstrings).

### Tests and their results

* `python3 -m pytest tests/test_install_rev.py -q`: 27 passed.
* `python3 -m pytest tests/test_install_moonraker.py -q`: 34 passed (28 run
  install.sh in a pretend home or check the repository files, 6 check the
  documents).
* `python3 test/web/install_notice.py`: 16 checks, all ok (the Status card
  in the three themes, with and without the notice). It starts its own mock
  printer and is not in test/web/run_all.py.
* The whole unit suite, once, in the shared tree: 1204 passed, 4 skipped, 15
  subtests passed (142 s). Later, inside the test clone for the clean-tree
  proof: 1221 passed, 3 skipped (other helpers had added tests meanwhile).
* install.sh by hand in /tmp/fh403 (helpers in /tmp/build0403/repotools):
  fresh git install not from a terminal (nothing changed, section printed);
  `--moonraker` (block added, backup equals the original); a second run
  (not added twice); `--uninstall` (file identical to the original);
  `--uninstall --no-moonraker`; a hand-written section (untouched, said so);
  a file without a final line end; interactive `y`, Enter and
  `--no-moonraker` through a pseudo terminal (`script`); zip install; zip
  install moved to a git clone in the same path (links resolve, data kept,
  record says git); moonraker.conf absent; service present and allowed /
  present and not allowed; MotionLab data waiting; another folder; a clone
  address with a login; a changed tracked file (pointed out); unknown
  option, `--help`, no Klipper. `bash -n install.sh` passes. shellcheck is
  not installed here.

### Proof that a git install stays clean

A throwaway repository made from a copy of the tree
(/tmp/build0403/repo_git, 233 tracked files at the full proof and 234 at the last check, tagged v0.40.3), cloned into
the pretend home. `git status --porcelain --untracked-files=all` was empty
after each of: the clone; `install.sh --moonraker`; install.sh again;
`install.sh --no-service --no-moonraker`; a complete Klipper batch run with
the modules linked from the clone (test/klipper/full_run.gcode on stock
Klipper's own code: collect, phase calibration with the C helper compiled
into the data folder, verification, vibrations, compare; exit 0); the
service started the way the unit starts it; the whole unit suite run inside
the clone; `install.sh --uninstall`. `git describe --always --tags --long
--dirty` (what Moonraker reads) stayed `v0.40.3-0-g...` without `-dirty`.
What appeared inside the folder: `__pycache__` folders and `.pytest_cache`,
all ignored. `git ls-files --eol`: every text file LF, the .npz binary;
install.sh and test/klipper/phase_sim/run.sh are 100755 in that repository.

An update was rehearsed with a local stand-in for GitHub and the git
commands Moonraker runs: a later commit with `INSTALL_REV = 2` and tag
v0.40.4 was pushed to the stand-in; `git fetch origin --prune`, describe
(local v0.40.3-0, remote v0.40.4-0, 1 behind), `git pull`; the tree stayed
clean; Klipper started in batch mode then logged and said the sentence, and
`MOTIONCAL_STATUS` carried it; after install.sh the record was 2 and the
sentence was gone.

### What could not be verified here

Nothing here can run Moonraker. A test on a real printer must check:

1. Moonraker loads the section without a warning, and MotionCal appears in
   the update list with a version (needs the repository published with the
   tag `v0.40.3`).
2. After a second published commit: the list offers it, Update pulls it,
   the MotionCal service and then Klipper restart, and the dashboard and the
   service run the new code.
3. No warning that Moonraker may not restart `motioncal`.
4. The folder is still not "dirty" after ordinary use (tests, reports, a
   print, a Klipper restart, a Mainsail update): `git -C ~/MotionCal status
   --porcelain` prints nothing.
5. Moving a real zip install to git: links, service, data and phase tables
   all as before.
6. install.sh is executable in a clone made from what was published from
   Windows (`git ls-files -s install.sh` starts with 100755).
7. The y/N question in a real SSH session (PuTTY, PowerShell).
8. The sentence in a real Mainsail or Fluidd console at Klipper start (in
   batch mode it was seen in Klipper's log and in MOTIONCAL_STATUS).
9. The systemd parts of install.sh (unchanged from 0.40.2, but not run
   here), and a moonraker.conf that cannot be written (the tests run as
   root, for which every file is writable).
10. A Moonraker older than 0.9.0 with this section (only its source was
    read, for the channel rule).
11. How GitHub draws README.md and whether its links between sections work
    (checked here by GitHub's heading rule, not on GitHub).
12. `git clone` of the real address: until the owner publishes, that
    repository holds only LICENSE and a two-line README, so the README's
    install steps work only after publication.

A side effect on the build machine: an old `/etc/systemd/system/
motioncal.service` left there by an earlier build's test was removed by my
first `--uninstall` test (before the tests were pointed at a unit path
inside the pretend home). No systemd runs on that machine.
