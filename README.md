# MotionCal

Motion calibration for 3D printers that run Klipper or Kalico, in one plugin
with its own dashboard.

Website: https://motioncal.com

Contents: [What MotionCal is](#what-motioncal-is) ·
[What it does](#what-it-does) · [How it works](#how-it-works) ·
[What it is compatible with](#what-it-is-compatible-with) ·
[Installation](#installation) · [Using it](#using-it) ·
[Updating](#updating) · [Uninstalling](#uninstalling) ·
[Documentation](#documentation) · [Support MotionCal](#support-motioncal) ·
[Credits](#credits) · [License](#license)

## What MotionCal is

MotionCal is a plugin for Klipper and Kalico. It measures how a printer's
motion system behaves, with the accelerometer the printer already uses for
input shaping, and turns the measurements into settings and reports: a
correction for the motors' step-timing error (phase correction), the input
shaper, a comparison of the two belts of a CoreXY printer, a map of the
speeds at which the printer vibrates, the TMC driver settings and the
sensitivity for sensorless homing. The tests are started from a dashboard in
the browser or from the Klipper console. Every test keeps its raw data and
writes a report that is compared with the previous run of the same test.

It moves the printer by itself. Read [Safety](#safety) before the first run.

## What it does

The dashboard has these tabs:

| Tab | What it is for |
| --- | --- |
| Overview | The printer's status, the camera, the buttons that start the tests, and the latest results. **Everything** runs the whole set in one go. |
| Phase correction | Calibrates and verifies a step-timing correction for each X/Y motor, and switches it on and off. The correction is stored per motor and applied at every Klipper start. |
| Input shaper | Runs the resonance test, shows the spectrum and a short list of recommended shapers (the fit itself is the installed Klipper's own), and saves the one you choose. It shakes in Sweep mode, which moves the toolhead slowly so that an axis that sticks cannot hide its resonance; Pulse is there for troubleshooting. When a Pulse test barely moved an axis, MotionCal says so instead of recommending a shaper. Tips read the result together with the belt test and the last run. It can also write a print file of the standard ringing tower from Klipper's documentation whose bands each use a different shaper, to compare them on a real print. |
| Belts | CoreXY only. Sweeps both belt paths and compares their responses: a rating from how alike the curves are, the frequency gap within each pair of peaks, any lasting level difference and peaks on one belt only, with the number of resonances and run-to-run agreement shown beside it. |
| Vibrations | Measures vibration across speeds and directions: speeds to avoid, quiet speed ranges, motor resonance. |
| Live view | A live spectrum and spectrogram from the accelerometer, shaking at one chosen frequency to find rattles, and the note of a plucked belt. |
| History | Every stored run with its report, and a comparison of any two runs. |
| Drivers | For each motor with a TMC driver: what the chip can do, what it is set to now (read from the chip), where that goes against Trinamic's documents, and what MotionCal would set for the motor you name. |
| Sensorless homing | Finds the stall sensitivity for an axis that already homes without a switch, by repeated short homing moves, and shows the range of values that work. You choose where the other axis stands meanwhile. |
| Mechanics | Four checks of the mechanics themselves: a rail drag map (how hard the motors work along each axis, read from the Trinamic drivers), a lost-steps check (homes again and compares, also from a print's end G-code), skew and size from one printed square that you measure with calipers, and Z backlash (with a probe that reads a distance, such as a Beacon or Cartographer). |
| Experimental | Further tests, each with its own explanation: a ringing check with real stops, the shaper test at several points of the bed, measured driver (chopper) tuning, a speed and acceleration limit test, StealthChop self-tuning, and two extruder tests (vibration against flow, driver tuning) that run without filament. |

Smaller tests on the Overview: a sensor check (is each accelerometer
answering, and how fast), the axes map (is the sensor's `axes_map` right) and
a motor survey (each motor's own vibration across speeds).

Every card and option on the dashboard has an info icon with an explanation
in plain words.

## How it works

* **A Klipper module** (`klippy_extras/motioncal.py`, linked into Klipper's
  `klippy/extras` by the installer) reads the printer's configuration, runs
  the test moves, records the accelerometer, and holds the commands
  (`MOTIONCAL_...`). Phase correction adds a small C helper that changes when
  steps happen, never how many. That helper is compiled on the printer at
  Klipper start, against the installed Klipper's own headers, and kept in
  the data folder.
* **Analysis runs outside Klipper's main loop.** Klipper does everything on
  one loop, and work that holds it for about half a second while the
  toolhead moves ends in "Timer too close". So the analysis of a run is done
  in a separate process, and slow file work in worker threads.
* **The MotionCal service** (`motioncal`, a system service beside Klipper,
  port 7150 or the next free one up to 7159) gives the dashboard its run
  list, run data, comparisons, the live view and the drawing of a running
  test. It reads MotionCal's data and the live sensor stream; it cannot move
  the printer. Without it the dashboard still works, minus the live view and
  the test drawing.
* **The dashboard is one HTML file** that loads nothing from outside. At
  every Klipper start MotionCal copies it into the Mainsail and Fluidd
  folders (`~/mainsail/motioncal/`, `~/fluidd/motioncal/`) and adds a
  **MotionCal** entry to Mainsail's side menu. The page talks to Klipper
  through Moonraker.
* **Where results are kept.** Runs, reports, shareable zips, phase tables and
  backups are in `~/printer_data/config/MotionCal`, outside MotionCal's own
  folder, so an update or a reinstall does not touch them. Mainsail and
  Fluidd show that folder under their configuration files.
* **Nothing is written to your configuration until you say so.** A test
  only measures. A result that changes a setting is applied only when you
  press its **Use…** button: it is then in use at once and placed on a
  waiting list, and one **Save** writes the list with Klipper's own
  `SAVE_CONFIG` and restarts Klipper. A setting that lives in an included file is written there only
  after you have seen the exact lines, and after a dated backup. The
  installer does not edit `printer.cfg`. One result is not a line in the
  configuration at all: a phase calibration stores its correction table in
  the data folder, and that table is applied at every Klipper start until
  you switch it off on the Phase correction tab.

## What it is compatible with

* **Firmware:** stock Klipper v0.14 or newer, and Kalico 2026.11 or newer.
  Phase correction needs the step generation those versions have.
* **Host computer:** the computer Klipper runs on. A Raspberry Pi 4 with
  2 GB of memory or more is recommended. A Pi 3B or 3B+ (1 GB) may work, with
  little to spare. The Pi Zero models, the Zero 2 W included, are not
  supported. The timings quoted in the release notes were taken on a
  Raspberry Pi 4.
* **Web interface:** Moonraker, with Mainsail or Fluidd. The dashboard page
  is served from their folder. Without them the console commands still work.
* **Accelerometer:** needed for every measurement. MotionCal uses any
  accelerometer Klipper has loaded: `adxl345`, `lis2dw`, `lis3dh`, `mpu9250`,
  `mpu6050`, `icm20948`, `bmi160`, and the accelerometers of Beacon and
  Cartographer probes.
* **Kinematics:** CoreXY (and Kalico's `limited_corexy`), Cartesian printers
  and bed-slingers. The belt test is for CoreXY only. Delta printers and
  others without separate X and Y axes are refused with a message.
* **Drivers:** the input shaper, belt and vibration tests need no particular
  driver. Phase correction, the Drivers tab and the driver tests need
  Trinamic TMC drivers (the Drivers tab knows the TMC2130, TMC2208/2224/2225,
  TMC2209/2226, TMC2240, TMC2660, TMC5160/2160 and TMC5262, and shows per
  chip what it cannot do). Sensorless homing tuning needs an axis that
  already homes on a TMC driver's virtual endstop: TMC2209 (SGTHRS), TMC5160,
  TMC2130 or TMC2240 (SGT). Developed on printers with TMC2209, TMC2240
  and TMC5160 drivers; the other chips are supported from their datasheets.
* **Other plugins:** `[phase_correction]` (klipper-phase-correction) must be
  removed, because two step-timing corrections cannot run together.
  Wobblescope and TMC Autotune can stay installed.

## Installation

The short form. [docs/install.md](docs/install.md) has the same steps one at
a time, for someone who has not used SSH before, including Windows.

1. **Log in to the printer's computer over SSH** (for example
   `ssh pi@<printer address>`).

2. **Get MotionCal and run its installer:**

   ```
   cd ~
   git clone https://github.com/akilgore8484/MotionCal.git
   ~/MotionCal/install.sh
   ```

   The installer links two modules into Klipper, installs the `motioncal`
   service (it asks for your password once, for `sudo`), and offers to add
   the update section to `moonraker.conf` (step 5). It does not edit
   `printer.cfg` and does not restart Klipper.

3. **Add the section to `printer.cfg`** (in Mainsail or Fluidd, under the
   configuration files):

   ```
   [motioncal]
   ```

   The defaults are fine to start with. All options are described in
   [config/motioncal.cfg](config/motioncal.cfg). If `printer.cfg` has a
   `[phase_correction]` section, remove it.

4. **Restart Klipper** (the power menu of Mainsail or Fluidd, or
   `sudo systemctl restart klipper`). In the console, `MOTIONCAL_STATUS`
   lists what MotionCal found.

5. **Updates through Moonraker.** Say yes when the installer asks, or add
   this to `moonraker.conf` yourself, then restart Moonraker:

   ```
   [update_manager motioncal]
   type: git_repo
   channel: dev
   path: ~/MotionCal
   origin: https://github.com/akilgore8484/MotionCal.git
   primary_branch: main
   managed_services: motioncal klipper
   ```

   (If you installed with `--no-service`, the last line is
   `managed_services: klipper`. The installer writes the right one.)

## Using it

### Opening the dashboard

In Mainsail, click **MotionCal** in the side menu. In Fluidd, or directly,
open `http://<printer address>/motioncal/`. If Moonraker asks for an API key,
the page asks for it once and keeps it in that browser.

### Safety

* **The tests move the printer by themselves**, some of them fast. Clear the
  bed and stay at the printer while a test runs.
* **The EMERGENCY STOP button** at the top of the dashboard is Klipper's
  emergency stop (M112): it stops all motors and heaters at once. **Stop
  after this pass** on the Status card ends a test in an orderly way.
* Every moving test asks for confirmation first, refuses during a print and
  before homing, stays inside the axis limits with a margin, and never
  exceeds `max_velocity`. Settings a test changes for its own run (input
  shaping, velocity limits, driver settings) are put back when it ends,
  also when it stops with an error.
* Sensorless homing tuning and the acceleration limit test push the printer
  to its mechanical limits on purpose. Read their explanations on the page
  before you start them.

### A first calibration

Phase correction comes first: it smooths out the motors, so every test after
it measures the printer the way it will print.

1. On the **Overview**, press **Home**, then **Sensor check**. Every
   accelerometer should answer.
2. **Axes map.** If it says the sensor's `axes_map` is wrong, correct that
   line in `printer.cfg` first.
3. Set the drivers the way you print (the **Drivers** tab shows how they are
   set). A phase correction is tied to the driver setup it was calibrated
   with and is held back when that setup changes.
4. **Phase: calibrate**, then **Phase: verify**. The verification runs the
   correction off and on in random order and reports the change.
5. **Input shaper.** Choose from the recommended rows and save. Optionally
   print the shaper tower to compare the candidates on a print.
6. **Belts** (CoreXY).
7. **Vibrations**, for the speeds to avoid.

**Everything** on the Overview runs the measurements of steps 2 and 4 to 7
in one go. Choosing and saving a shaper is still yours to do.

Each result has a report (HTML) and a zip with the raw data, listed on the
**History** tab and stored in `~/printer_data/config/MotionCal/reports`.

### From the console

Every test is also a command, for example `MOTIONCAL_TEST_SHAPER AXIS=X
CONFIRM=1`. Moving commands need `CONFIRM=1`. The full list is in
[docs/commands.md](docs/commands.md).

More about each test, with the reasons behind its rules, is in
[docs/release-notes.md](docs/release-notes.md) and on the project's website,
https://motioncal.com.

## Updating

**An install made with git** (the steps above), with the section in
`moonraker.conf`: MotionCal appears in the update list of your web interface
(in Mainsail: the **Machine** page, panel **Update Manager**; Fluidd has the
same list in its update manager). **Update** there fetches the new version
and restarts the MotionCal service and Klipper. Moonraker refuses to update
while a print is running.

After some updates MotionCal needs its installer run once more (when the
service or the links into Klipper changed). It then says, in the console at
start and on the Status card of the dashboard:

> MotionCal was updated and needs one more step: run ~/MotionCal/install.sh once.

Do that over SSH, then restart Klipper.

Do not change files inside `~/MotionCal`: Moonraker does not update a folder
whose files differ from the published ones. Your data and settings are not in
that folder.

Without Moonraker's update section, update by hand:

```
cd ~/MotionCal && git pull
~/MotionCal/install.sh
```

then restart Klipper.

**An install made from a zip file** cannot be updated by Moonraker. Either
unzip the new version over the old folder and run `install.sh` again, or move
to git once; [docs/install.md](docs/install.md#moving-a-zip-install-to-git)
has the steps. Your data stays where it is.

## Uninstalling

```
~/MotionCal/install.sh --uninstall
```

removes the links from Klipper, the service, and the block the installer
added to `moonraker.conf` (after a dated backup). Then remove `[motioncal]`
(and any `[motioncal_driver ...]` sections) from `printer.cfg`, restart
Klipper and Moonraker, and delete the folder `~/MotionCal` if you no longer
want it. Your measurements stay in `~/printer_data/config/MotionCal` until
you delete that folder yourself. Details:
[docs/install.md](docs/install.md#uninstalling).

## Documentation

* [docs/install.md](docs/install.md): installing, updating, moving from a
  zip install, uninstalling, and what to do when something goes wrong.
* [docs/commands.md](docs/commands.md): every console command.
* [config/motioncal.cfg](config/motioncal.cfg): every option of
  `[motioncal]`.
* [docs/release-notes.md](docs/release-notes.md): what each version changed,
  how each test works, what was tested and what was not.
* [NOTICE.md](NOTICE.md): where the ideas came from, what MotionCal uses at
  run time, and how the "no copied code" statement can be checked.
* The project's website: https://motioncal.com

## Support MotionCal

**MotionCal is open source and free to use. No donation is necessary or
expected.**

I developed MotionCal to help the 3D printing community achieve better print
quality and take some of the guesswork out of printer calibration.

If you find MotionCal useful and genuinely want to support its continued
development, your contribution is greatly appreciated. It helps offset the
cost of hardware, filament, testing, and the time invested in development.

☕ [Buy Me a Coffee](https://ko-fi.com/motioncal) ·
🧵 [Buy Me a Roll of Filament](https://ko-fi.com/motioncal) ·
❤️ GitHub Sponsors (coming soon)

There are plenty of other ways to support MotionCal, including reporting
bugs, sharing results, suggesting improvements, or simply giving the
repository a star.

Above all, I hope MotionCal helps you get better prints. That's why I built
it.

### Supporters

Supporters who agree to be listed are named here and on
[motioncal.com](https://motioncal.com/support.html). Thank you.

## Credits

MotionCal was inspired by
[Wobblescope](https://github.com/mjonuschat/wobblescope) and
[Klipper-Phase-Correction](https://github.com/tetsu97/klipper-phase-correction),
and by Shake&Tune. It runs on its own code and contains no code from them.
[NOTICE.md](NOTICE.md) says what was learned from each project and how the
claim can be checked.

At run time MotionCal uses the installed Klipper or Kalico (its input shaper
calculation and its headers) and NumPy from Klipper's Python environment.

## License

GNU General Public License, version 3. See [LICENSE](LICENSE).
