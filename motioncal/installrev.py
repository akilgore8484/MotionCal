# MotionCal: has install.sh been run for this version of the code?
#
# An update through Moonraker's update manager pulls the new files and
# restarts the MotionCal service and Klipper. It does not run install.sh. A
# version that changes what install.sh sets up (the service unit, the links
# into Klipper) raises motioncal.INSTALL_REV by one; install.sh writes the
# revision it has set up into the data folder (install.json); and this module
# compares the two at Klipper start.
#
# An installation made by 0.40.2 or earlier has no install.json. It counts as
# revision 1, which is what those installers set up, so nobody is asked to
# run install.sh without a reason. The first version that needs install.sh
# again sets INSTALL_REV to 2, and then everyone without a record of 2 is
# told, which is right: none of them has run the new install.sh.
#
# No Klipper imports.
#
# This file may be distributed under the terms of the GNU GPLv3 license.

import json
import os

from motioncal import INSTALL_REV

FILE = "install.json"
# install.sh always writes into this folder (it is also the folder the
# service is started with); a data_dir set in printer.cfg is looked at first
DEFAULT_DATA_DIR = "~/printer_data/config/MotionCal"
# where install.sh puts the record when it cannot use the data folder: there
# is no ~/printer_data/config, or MotionLab's data is still to be renamed at
# the next Klipper start (which only happens while no MotionCal folder exists)
FALLBACK_DIR = "~/.config/motioncal"
# what an installation without a record counts as
BASELINE = 1
MESSAGE = ("MotionCal was updated and needs one more step: run "
           "%s once.")
DEFAULT_SCRIPT = "~/MotionCal/install.sh"


def message(folder=None):
    """The sentence shown to the user. folder is where MotionCal's files
    are; the home folder is written as ~."""
    script = DEFAULT_SCRIPT
    if folder:
        script = os.path.join(os.path.abspath(folder), "install.sh")
        home = os.path.expanduser("~").rstrip("/")
        if home and (script + "/").startswith(home + "/"):
            script = "~" + script[len(home):]
    return MESSAGE % script


def read(path):
    """The revision recorded in one file, or None (no file, or a file that
    does not hold a whole number of 1 or more)."""
    try:
        with open(os.path.expanduser(path)) as f:
            rev = json.load(f).get("install_rev")
    except (OSError, ValueError, AttributeError):
        return None
    if isinstance(rev, bool) or not isinstance(rev, int) or rev < 1:
        return None
    return rev


def recorded(data_dir=None):
    """The highest revision install.sh has recorded: in the data folder in
    use, in the default data folder, or in FALLBACK_DIR. BASELINE when there
    is no record at all."""
    places = [os.path.join(d, FILE)
              for d in (data_dir, DEFAULT_DATA_DIR, FALLBACK_DIR) if d]
    seen = [rev for rev in map(read, places) if rev is not None]
    return max(seen) if seen else BASELINE


def notice(data_dir=None, required=None, folder=None):
    """The sentence when install.sh has to be run again, else None."""
    required = INSTALL_REV if required is None else required
    return message(folder) if recorded(data_dir) < required else None


def with_notice(lines, pinned):
    """The dashboard's log lines ([time, text] pairs) with the notice kept as
    the last line, so that later lines cannot push it out of the Status
    card. pinned is None or a [time, text] pair."""
    if not pinned:
        return lines
    when, text = pinned
    if lines and lines[-1][1] == text:
        return lines
    if lines:
        when = max(when, lines[-1][0])
    return lines + [[when, text]]
