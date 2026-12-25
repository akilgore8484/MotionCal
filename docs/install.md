# Installing, updating and removing MotionCal

One step at a time. Each step says where it is typed:

* **SSH window**: a text window connected to the printer's computer (step 1
  shows how to open one).
* **Browser**: Mainsail or Fluidd, the web interface of your printer.
* **Console**: the command line inside Mainsail or Fluidd, where G-code is
  typed.

Contents: [What you need](#what-you-need) ·
[Installing](#installing) ·
[Updates through Moonraker](#updates-through-moonraker) ·
[Updating by hand](#updating-by-hand) ·
[Installing from a zip file](#installing-from-a-zip-file) ·
[Moving a zip install to git](#moving-a-zip-install-to-git) ·
[Uninstalling](#uninstalling) ·
[The installer's options](#the-installers-options) ·
[The MotionCal service](#the-motioncal-service) ·
[If something goes wrong](#if-something-goes-wrong)

## What you need

* A printer running Klipper (v0.14 or newer) or Kalico (2026.11 or newer),
  with Moonraker and Mainsail or Fluidd.
* For the computer Klipper runs on, a Raspberry Pi 4 with 2 GB of memory or
  more is recommended. A Pi 3B or 3B+ (1 GB) may work, with little to
  spare. The Pi Zero models, the Zero 2 W included, are not supported.
* An accelerometer that already works in Klipper (the one you use for input
  shaping).
* The printer's network address. It is what you type into the browser to
  open Mainsail or Fluidd, for example `voron.local` or a number such as
  `10.0.0.25`. These pages write it as `<printer address>`.
* The user name and password of the printer's computer. On many
  installations the user is `pi`. These pages write `pi`; use your own if it
  differs.
* `git` and `gcc` on the printer's computer. Both are normally there already,
  because Klipper itself was installed with git and compiles with gcc.

Do the installation while the printer is idle.

## Installing

### 1. Open an SSH window

**Windows 10 or 11, PowerShell.** Open the Start menu, type `PowerShell` and
press Enter. In the blue or black window type:

```
ssh pi@<printer address>
```

The first time it asks whether you trust this computer: type `yes` and press
Enter. Then type the password and press Enter. Nothing appears on the screen
while you type a password; that is normal.

If PowerShell answers that it does not know `ssh`, use PuTTY instead.

**Windows, PuTTY.** Start PuTTY. Type the printer's address into **Host Name
(or IP address)**, leave **Port** at 22 and **Connection type** at SSH, and
click **Open**. Accept the security question the first time. At `login as:`
type `pi` and Enter, then the password and Enter.

**macOS or Linux.** Open the Terminal program and type the same `ssh` line
as above.

You are connected when the line ends in something like `pi@voron:~ $`.
Everything below marked "SSH window" is typed there, one line at a time, each
followed by Enter. A right click usually pastes into such a window (in
PuTTY it always does).

### 2. Get MotionCal

SSH window:

```
cd ~
git clone https://github.com/akilgore8484/MotionCal.git
```

This makes the folder `MotionCal` in your home folder and takes a few
seconds. It ends with lines such as "Receiving objects: 100%".

* "git: command not found": type `sudo apt install git`, then repeat the
  step.
* "destination path 'MotionCal' already exists": you have an older
  installation from a zip file. Go to
  [Moving a zip install to git](#moving-a-zip-install-to-git).

### 3. Run the installer

SSH window:

```
~/MotionCal/install.sh
```

What it does, in this order:

1. Checks that Klipper (in `~/klipper` or `~/kalico`), gcc and numpy are
   there.
2. Links MotionCal's two Klipper modules into `klippy/extras`.
3. Installs the MotionCal service. For this it asks for your password once
   (`[sudo] password for pi:`).
4. Asks whether to add the update section to `moonraker.conf`:

   ```
   Add it now? A dated backup of moonraker.conf is made first. [y/N]
   ```

   Type `y` and Enter to let Moonraker update MotionCal from now on (see
   [Updates through Moonraker](#updates-through-moonraker)). Just Enter means
   no; you can add it later.
5. Prints what to do next.

It does not edit `printer.cfg` and does not restart Klipper.

If the answer is "Permission denied", start it this way instead:

```
bash ~/MotionCal/install.sh
```

Do not use `chmod` on the file. That changes a file inside the folder, and
Moonraker does not update a folder whose files were changed.

### 4. Add MotionCal to printer.cfg

Browser: open `printer.cfg` in the list of configuration files (in Mainsail
on the **Machine** page). Add this line on a line of its own:

```
[motioncal]
```

Put it above the block at the end of the file that starts with
`#*# <---------------------- SAVE_CONFIG ---------------------->`, if your
file has one. Klipper keeps that block for itself.

Nothing more is needed to start. Every option is described in
[config/motioncal.cfg](../config/motioncal.cfg).

Two things to remove if they are there:

* A `[phase_correction]` section (the klipper-phase-correction plugin). Two
  step-timing corrections cannot run together, and MotionCal's stays off
  while that section is configured.
* A different, earlier plugin that was also called MotionCal (versions up
  to 0.19). Uninstall it first: its `[motioncal]` section and this one cannot
  both exist.

Wobblescope and TMC Autotune can stay installed.

### 5. Restart Klipper and check

Browser: save the file and restart Klipper (**Save & Restart**, or the power
menu → Klipper → restart). The first start takes a little longer:
MotionCal compiles a small helper for your Klipper version, once.

Console:

```
MOTIONCAL_STATUS
```

It lists the kinematics, each motor with its driver, the accelerometers, and
anything that is missing. Then:

```
MOTIONCAL_PHASE
```

It should answer without an error.

### 6. Open the dashboard

Browser: in Mainsail a new entry **MotionCal** is in the side menu (reload
the page if it is not there yet). In Fluidd, or directly, open
`http://<printer address>/motioncal/`.

The page copies itself into the Mainsail and Fluidd folders at every Klipper
start, so it comes back after a Mainsail or Fluidd update. `dashboard: False`
in `[motioncal]` switches that off.

## Updates through Moonraker

Moonraker's update manager is what shows the **Update** buttons for Klipper,
Moonraker and Mainsail. It can update MotionCal too, when two things hold:

* MotionCal was installed with `git clone` (steps 2 and 3 above). A folder
  unpacked from a zip file cannot be updated by Moonraker.
* `moonraker.conf` has this section:

  ```
  [update_manager motioncal]
  type: git_repo
  channel: dev
  path: ~/MotionCal
  origin: https://github.com/akilgore8484/MotionCal.git
  primary_branch: main
  managed_services: motioncal klipper
  ```

### Adding the section

The easy way, SSH window:

```
~/MotionCal/install.sh --moonraker
```

It copies `moonraker.conf` to
`moonraker.conf.before-motioncal-<date>-<time>` first and then adds the
section at the end. It adds nothing if the section is already there.

By hand, Browser: open `moonraker.conf` in the list of configuration files,
paste the section at the end, save.

Either way, restart Moonraker afterwards (power menu → Moonraker → restart,
or SSH window: `sudo systemctl restart moonraker`).

### What the lines mean

| Line | Meaning |
| --- | --- |
| `[update_manager motioncal]` | The name must be `motioncal`, written like the service, because Moonraker restarts the service of that name. |
| `type: git_repo` | Update with git. |
| `channel: dev` | Offer the newest published state. This value works with every Moonraker version. With Moonraker 0.9.0 (July 2024) or newer you may write `channel: stable` instead, to be offered only versions that carry a version tag. |
| `path: ~/MotionCal` | Where the folder is. |
| `origin: ...` | Where the folder was cloned from. |
| `primary_branch: main` | The branch releases are published on. Moonraker assumes `master` when the line is missing. |
| `managed_services: motioncal klipper` | What Moonraker restarts after an update: the MotionCal service, then Klipper. If you installed with `--no-service`, write `managed_services: klipper`. |

Moonraker only restarts a service that is listed in
`~/printer_data/moonraker.asvc`. The installer adds the line `motioncal`
there when it installs the service. If Moonraker shows the warning that it
"is not permitted to restart service 'motioncal'", add `motioncal` as a line
of its own at the end of that file and restart Moonraker; until then
Moonraker restarts nothing after a MotionCal update, not even Klipper.

### Updating

Browser: in Mainsail, open the **Machine** page and look at the panel
**Update Manager**; Fluidd has the same list in its update manager.
**motioncal** is listed with its version. When a newer one is published, an
update button appears beside it (use the refresh button of the list to look
for new versions now).

An update does three things: it fetches the new files with git, restarts
the MotionCal service, and restarts Klipper. It does not run the installer,
does not change `printer.cfg`, and does not touch your data. Moonraker
refuses to update while a print is running.

### When MotionCal asks for install.sh

Some new versions change what the installer sets up (the service, or the
links into Klipper). After such an update MotionCal says, in the console
when Klipper starts and as the last line of the Status card on the
dashboard:

```
MotionCal was updated and needs one more step: run ~/MotionCal/install.sh once.
```

SSH window:

```
~/MotionCal/install.sh
```

then restart Klipper. The message is gone at the next start.

### If Moonraker will not update

Moonraker only updates a folder that is exactly as published. If it shows
MotionCal as "dirty" or "invalid", a file inside `~/MotionCal` was changed,
or the folder is not a git clone.

SSH window, to see what differs:

```
git -C ~/MotionCal status
```

To put every changed file back as published (this discards your changes to
files in that folder; your data is elsewhere and is not touched):

```
git -C ~/MotionCal checkout -- .
```

The web interface may offer a recovery for such an entry instead (it is
Moonraker's own). Its soft form puts the files back as published, like the
command above. Its hard form deletes the folder and clones it again; that is
safe for MotionCal's data, which is not in that folder, but anything else
you put into `~/MotionCal` is lost.

Keep your own files out of `~/MotionCal`.

## Updating by hand

For a git install without the Moonraker section. SSH window:

```
cd ~/MotionCal
git pull
~/MotionCal/install.sh
```

then restart Klipper.

## Installing from a zip file

Use this only when git is not an option. Moonraker cannot update such an
installation.

1. Get the zip file onto the printer's computer, into the home folder
   (for example by dragging it into the file list of an SFTP program such
   as WinSCP, or from PowerShell on your PC:
   `scp MotionCal.zip pi@<printer address>:~`).
2. SSH window:

   ```
   cd ~
   unzip MotionCal.zip
   ```

   Use the real file name. The folder must end up as `~/MotionCal`. A zip
   downloaded from the repository page (Code → Download ZIP) unpacks to
   `MotionCal-main`; rename it: `mv ~/MotionCal-main ~/MotionCal`.
3. SSH window:

   ```
   bash ~/MotionCal/install.sh
   ```

4. Continue with step 4 of [Installing](#installing).

**Updating a zip install.** SSH window, with the printer idle:

```
cd ~
mv MotionCal MotionCal-old
unzip MotionCal.zip
bash ~/MotionCal/install.sh
```

(rename the unpacked folder to `MotionCal` first if it has another name),
then restart Klipper. When the new version works, delete the old folder:
`rm -r ~/MotionCal-old`. Your data in `~/printer_data/config/MotionCal` is
not in either folder and stays.

## Moving a zip install to git

Do this once, and Moonraker can update MotionCal from then on. The new folder
takes the place of the old one under the same name, so the links in Klipper,
the service and your `printer.cfg` stay valid. Your measurements, reports,
phase tables and settings are in `~/printer_data/config/MotionCal` and are
not touched.

SSH window, with the printer idle (not printing, no test running):

```
cd ~
mv MotionCal MotionCal-zip
git clone https://github.com/akilgore8484/MotionCal.git
~/MotionCal/install.sh
```

Answer `y` when the installer asks about `moonraker.conf`. Then restart
Klipper, and restart Moonraker.

Check in the console with `MOTIONCAL_STATUS`, and that **motioncal** appears
in the update list. Then delete the old folder:

```
rm -r ~/MotionCal-zip
```

## Two printers on one computer

Each printer keeps its MotionCal data beside its own printer.cfg (for
example `~/printer_2_data/config/MotionCal`); there is nothing to set. A
printer that already used `~/printer_data/config/MotionCal` with its own
data keeps using that folder, and MotionCal says once in the console how to
give it its own (`data_dir:` in `[motioncal]`).

The installer and the MotionCal service set up the first printer
(`~/printer_data`). For a second printer the dashboard works without the
service; live view and the drawing of running tests need it. To point the
service at the second printer instead, edit
`/etc/systemd/system/motioncal.service` so that it says
`--data ~/printer_2_data/config/MotionCal` (written out in full, with your
home folder), then run:

```
sudo systemctl daemon-reload && sudo systemctl restart motioncal
```

## Uninstalling

SSH window:

```
~/MotionCal/install.sh --uninstall
```

It removes:

* the two links in Klipper's `klippy/extras`;
* the MotionCal service (it asks for your password);
* the block it added to `moonraker.conf`, after a dated backup. A section
  you wrote yourself is left alone, and the installer says so; delete it by
  hand (the lines from `[update_manager motioncal]` up to the next
  `[section]`).

Then, Browser:

1. Remove `[motioncal]` from `printer.cfg`, and every
   `[motioncal_driver ...]` section if the Drivers tab wrote any. Klipper
   does not start with a section whose plugin is gone.
2. Restart Klipper, and restart Moonraker.

What stays, until you delete it yourself:

* your measurements, reports and backups in
  `~/printer_data/config/MotionCal`;
* the folder `~/MotionCal` (SSH window: `rm -rf ~/MotionCal`);
* the dashboard page in `~/mainsail/motioncal` and `~/fluidd/motioncal`,
  and the MotionCal entry in Mainsail's side menu. The entry is in the file
  `.theme/navi.json` among the configuration files; the file as it was
  before MotionCal is kept beside it as `navi.json.before-motioncal`;
* settings MotionCal saved into your configuration at your request (an
  input shaper, driver values, a homing sensitivity). They are ordinary
  Klipper settings and keep working without MotionCal. A phase correction
  does not: it needs MotionCal and is gone with it.

## The installer's options

```
~/MotionCal/install.sh [options] [path of the Klipper folder]
```

| Option | What it does |
| --- | --- |
| (none) | Install into `~/klipper` or `~/kalico`, whichever exists. |
| a path | Install into the Klipper or Kalico folder at that path. |
| `--no-service` | Do not install the MotionCal service. The dashboard works without it, minus the live view and the drawing of running tests. |
| `--moonraker` | Add the update section to `moonraker.conf` without asking. |
| `--no-moonraker` | Do not ask about `moonraker.conf` and do not change it. With `--uninstall`: leave the block in place. |
| `--uninstall` | Remove MotionCal (see above). |
| `--help` | Show the options. |

The options can be combined, in any order.

The installer changes `moonraker.conf` in two cases only: when you answer `y`
to its question or give `--moonraker`, and when `--uninstall` removes the
block it added. Each time it first makes a copy named
`moonraker.conf.before-motioncal-<date>-<time>` beside the file. When it is
not run from a terminal (from a script, for example) it does not ask and does
not change the file; it prints the section instead.

Running the installer again is always safe. It is needed after an update by
hand, after moving the folder, and when MotionCal asks for it.

## The MotionCal service

The installer sets up a system service named `motioncal` beside Klipper. It
gives the dashboard its run list and run data, the live view and the drawing
of running tests, so that none of that work can hold up Klipper. It reads
MotionCal's data and the live sensor stream and cannot move the printer.

* SSH window, to see whether it runs: `sudo systemctl status motioncal`. Its
  messages: `sudo journalctl -u motioncal`.
* It uses port 7150. If another program already uses that port it takes the
  next free one (up to 7159) and notes it in
  `~/printer_data/config/MotionCal/service_port.json`, where the dashboard
  looks it up.
* It listens on all network interfaces, like Moonraker's web interface. To
  keep it to the printer's computer itself, add `--bind 127.0.0.1` to the
  `ExecStart` line of `/etc/systemd/system/motioncal.service`; the dashboard
  then needs a reverse proxy to reach it. Running the installer again writes
  that file anew, so the change has to be made again afterwards.
* A page opened over HTTPS cannot reach the service over plain HTTP. Open
  the dashboard over HTTP, or put the service behind the same proxy and tell
  the page where it is, in the browser's developer console:
  `localStorage.setItem("motioncal.service", "https://.../")`.
* Mainsail and Fluidd can restart it from their services menu, because the
  installer adds it to Moonraker's allowed services
  (`~/printer_data/moonraker.asvc`).

## If something goes wrong

| What you see | What to do |
| --- | --- |
| "Klipper not found. Run: ./install.sh /path/to/klipper" | Klipper is not in `~/klipper` or `~/kalico`. Give its folder: `~/MotionCal/install.sh /home/pi/my-klipper`. |
| "gcc is missing" | SSH window: `sudo apt install gcc`, then run the installer again. |
| "numpy is missing in ..." | SSH window: the line the installer prints (`~/klippy-env/bin/pip install numpy`), then the installer again. |
| "MotionCal service: installed but not running" | SSH window: `sudo journalctl -u motioncal` shows why. |
| "MotionCal service: systemd is not running here, not installed" | The computer has no systemd. MotionCal works without the service, minus the live view and the test drawing. |
| Klipper does not start: "Section 'motioncal' is not a valid config section" | The installer has not run, or Klipper is in another folder than the one it linked into. Run the installer again (with the path, if needed). |
| Klipper does not start and names the section `[motionlab]` | You had MotionLab, MotionCal's name up to version 0.6.20. The installer prints the one line that renames the section; run it and restart Klipper. Your data is taken along at that start. |
| The dashboard says "MotionCal is not loaded in Klipper" | `[motioncal]` is missing from `printer.cfg`, or Klipper was not restarted. |
| The dashboard's service pill says the service is not reachable | See [The MotionCal service](#the-motioncal-service). |
| Moonraker: "Failed to load extension motioncal: Invalid path ..." | The `path:` line in `moonraker.conf` does not point at the folder. |
| Moonraker shows MotionCal as dirty or invalid | See [If Moonraker will not update](#if-moonraker-will-not-update). |
| "MotionCal was updated and needs one more step ..." | See [When MotionCal asks for install.sh](#when-motioncal-asks-for-installsh). |
