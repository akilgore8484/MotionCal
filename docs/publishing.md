# Publishing a MotionCal release

For the person who publishes MotionCal on GitHub. Users do not need this
page.

The repository: https://github.com/akilgore8484/MotionCal (branch `main`).

## What users receive, and when

Users who installed with git have this line in their `moonraker.conf`:
`channel: dev`. With it, Moonraker offers **whatever is on the `main`
branch** as an update, the moment it is there. Three rules follow:

1. **Only a finished, tested version goes onto `main`.** There is no
   separate "release" step afterwards: the push is the release.
2. **A release goes up in one push.** If the files arrive in several pushes,
   a user who presses Update in between gets half a version.
3. **Do not edit code on the github.com website.** Each edit there is a
   commit on `main`, and so an update for every user (and a restart of
   Klipper on their printer when they take it). A typing fix in `README.md`
   is harmless, but it too shows up as an update.

The version number Moonraker shows comes from **git tags**. A tag is a name
attached to one commit. Moonraker reads tags of the form `v` + the version:
`v0.44.0`. Every release gets exactly one such tag. Without tags Moonraker
still updates but shows an invented version (`v0.0.0-...`), and Moonraker's
documentation warns that a web interface may then switch its update button
off.

(Users with Moonraker 0.9.0 or newer may have changed their line to
`channel: stable`. They are offered only tagged commits. One more reason to
tag every release.)

Moonraker runs nothing from the repository after an update. It fetches the
files and restarts the MotionCal service and Klipper. `install.sh` does not
run again by itself; see "When the installer changes" below.

## One-time setup on your PC (Windows)

1. Install **Git for Windows** from https://git-scm.com. The defaults of its
   installer are fine.
2. Open **PowerShell** and tell git who you are. The name and address are
   stored in every commit and are public:

   ```
   git config --global user.name "<the name to show>"
   git config --global user.email "<address>"
   ```

   If you do not want your real e-mail address to be public, GitHub gives
   you one for this purpose: on github.com open Settings → Emails, tick
   **Keep my email addresses private**, and use the address ending in
   `@users.noreply.github.com` that is shown there.
3. Get a working copy of the repository. PowerShell:

   ```
   cd $HOME\Documents
   git clone https://github.com/akilgore8484/MotionCal.git
   ```

   This makes the folder `Documents\MotionCal`. It contains a hidden folder
   `.git`: that is the repository's history. **Never delete or replace
   `.git`.** Everything else in the folder is one version of the files.

The first time you push (below), a browser window opens and asks you to sign
in to GitHub. Sign in there yourself.

## Publishing a version

The build you publish is the folder that was tested on a printer (the
content of the build's zip file).

**1. Put the new files into the working copy.**

In File Explorer open `Documents\MotionCal`. Delete everything in it
**except the `.git` folder** (switch on "Hidden items" in File Explorer's
View menu to see it). Then copy the content of the new build's `MotionCal` folder into it, so
that `README.md`, `install.sh` and the folders `motioncal`, `web`, `docs`
and so on lie directly in `Documents\MotionCal`.

Deleting first matters: a file that the new version no longer has would
otherwise stay in the repository for ever.

**2. Look at what changed.** PowerShell:

```
cd $HOME\Documents\MotionCal
git add -A
git update-index --chmod=+x install.sh test/klipper/phase_sim/run.sh
git status
```

`git status` lists the new, changed and deleted files in green. Read the
list. Nothing should be in it that is not part of MotionCal: no personal
files, no `__pycache__` folders (the file `.gitignore` keeps those out).

The second line marks the two shell scripts as programs. Windows does not
keep that mark, so it is set here. Check it:

```
git ls-files -s install.sh
```

The line must start with `100755`. If it starts with `100644`, users get
"Permission denied" when they run the installer; repeat the
`git update-index` line.

**3. Record the version and name it.** Use the real version number, the same
as in `motioncal/__init__.py`:

```
git commit -m "MotionCal 0.44.0"
git tag v0.44.0
```

**4. Publish, in one go:**

```
git push origin main v0.44.0
```

That sends the commit and its tag together.

**5. Check.**

* On https://github.com/akilgore8484/MotionCal the files and the new README
  are shown, and "Tags" lists `v0.44.0`.
* On a printer with a git install: in Mainsail, Machine page, Update Manager,
  press the refresh button. **motioncal** shows the new version as
  available. Update it there and check that MotionCal starts
  (`MOTIONCAL_STATUS` in the console).

## Rules that keep users' updates working

* **Never change history that is already on GitHub.** No `git push --force`,
  no `git commit --amend` or `git rebase` on commits that were pushed. If a
  published version has a fault, publish a new version that fixes it.
* **Never move or delete a tag that was pushed.** A wrong tag stays; the fix
  gets the next version number.
* **Do not rename the repository, the branch `main`, or your GitHub user
  name.** The address is written into every user's `moonraker.conf`.
* **Version numbers only go up**, in the form `v0.44.0`: `v`, then numbers
  separated by dots.
* **Nothing the running program writes may land in the repository's
  folder.** MotionCal keeps its data in `~/printer_data/config/MotionCal`
  for that reason. If a tracked file changes on a user's printer, Moonraker
  calls the folder "dirty" and refuses to update it. A new feature that
  writes a file must write it to the data folder, or the file's name must be
  added to `.gitignore`.
* **Shell scripts and Python files keep Unix line endings.** The file
  `.gitattributes` takes care of that; leave it in the repository.

## When the installer changes

After an update through Moonraker, `install.sh` has not run on the user's
printer. If a new version needs it to run again (a changed service file, a
new link into Klipper, anything `install.sh` sets up), raise the number in
this line of `motioncal/__init__.py` by one:

```
INSTALL_REV = 1
```

MotionCal then tells every user after the update, in the console and on the
Status card: "MotionCal was updated and needs one more step: run
~/MotionCal/install.sh once." The message goes away once they have run it.
Do not raise the number without need: everyone gets the message.

## Trying a build before it is published

A build cannot be tried from GitHub without publishing it to everyone. Keep
one printer on a zip install for that: install the build there from its zip
file ([install.md](install.md#installing-from-a-zip-file)), test it, and
publish it only then.

## Before the first publication: a checklist

* The repository on GitHub holds one commit so far, with `LICENSE` and a
  two-line `README.md`. Step 1 above replaces that README with MotionCal's;
  the `LICENSE` file is the same GPLv3 text MotionCal ships.
* Your own printers have zip installs. After publishing, move each to git
  once ([install.md](install.md#moving-a-zip-install-to-git)), and answer
  `y` when the installer asks about `moonraker.conf`.
* Read the published pages once as a stranger would: `README.md`,
  `docs/install.md`. Nothing in the repository should name a person, a home
  network address or a device serial number.
