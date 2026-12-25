#!/bin/bash
# MotionCal installer.
#   ./install.sh            install into ~/klipper (or ~/kalico)
#   ./install.sh PATH       install into the Klipper/Kalico checkout at PATH
#   ./install.sh --uninstall [PATH]
#   ./install.sh --no-service [PATH]   skip the MotionCal service
#   ./install.sh --moonraker           add the update section to moonraker.conf
#                                      without asking
#   ./install.sh --no-moonraker        do not ask about moonraker.conf and do
#                                      not change it
# The options can be combined and given in any order.
#
# Links MotionCal's two Klipper modules into klippy/extras and installs the
# MotionCal service (a system service beside Klipper: dashboard data, live
# view; it asks for your password once, for sudo). It does not edit
# printer.cfg and does not restart Klipper.
#
# Updates through Moonraker (the Update button in Mainsail/Fluidd) need a
# folder that was made with "git clone", and one section in moonraker.conf.
# The installer offers to add that section; it changes moonraker.conf only
# when you say yes (or with --moonraker), after a dated backup, and removes
# only its own block again with --uninstall. A folder that was unzipped
# cannot be updated by Moonraker; the installer says how to switch.
#
# The installer writes nothing into its own folder that git tracks, so a git
# clone stays clean for Moonraker.
set -e
SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MODULES="motioncal.py motioncal_driver.py"
REPO_URL="https://github.com/akilgore8484/MotionCal.git"

usage() {
    sed -n '2,12p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
}

UNINSTALL=0
NO_SERVICE=0
MOONRAKER=ask           # ask | yes | no
KLIPPER=""
while [ $# -gt 0 ]; do
    case "$1" in
        --uninstall) UNINSTALL=1 ;;
        --no-service) NO_SERVICE=1 ;;
        --moonraker) MOONRAKER=yes ;;
        --no-moonraker) MOONRAKER=no ;;
        -h|--help) usage; exit 0 ;;
        -*) echo "Unknown option: $1" >&2; usage >&2; exit 1 ;;
        *) KLIPPER="$1" ;;
    esac
    shift
done
# 0.44.0: as root (sudo) the service would run as root, pointed at root's home
# folder, where the dashboard never looks. (The installer's own tests, which
# set MOTIONCAL_UNIT, may run as root.)
if [ "$(id -u)" = "0" ] && [ -z "$MOTIONCAL_UNIT" ]; then
    echo "Run install.sh without sudo, as the user Klipper runs as (usually your normal user): ./install.sh" >&2
    echo "It asks for your password itself where it needs it (for the MotionCal service)." >&2
    exit 1
fi
# MOTIONCAL_UNIT is for the installer's own tests (a unit file path that
# needs no root). Leave it unset on a printer.
UNIT="${MOTIONCAL_UNIT:-/etc/systemd/system/motioncal.service}"
CFG="$HOME/printer_data/config"
ASVC="$HOME/printer_data/moonraker.asvc"

# -- updates through Moonraker --------------------------------------------
# Was this folder made with "git clone"? (Moonraker asks the same question:
# is there a .git in it.)
IS_GIT=0
if [ -e "$SRC/.git" ]; then IS_GIT=1; fi
MOON_CONF="$CFG/moonraker.conf"
MOON_BEGIN="# MotionCal: updates through Moonraker (this block was added by install.sh)"
MOON_END="# MotionCal: end of the block added by install.sh"
MOON_RESTART="Restart Moonraker for this to take effect (Mainsail/Fluidd: power menu, Services, Moonraker; or: sudo systemctl restart moonraker)."

moon_has_section() {
    # in moonraker.conf itself or in a .conf file beside it that it includes
    grep -qsE '^\[update_manager[[:space:]]+motioncal\]' "$CFG"/*.conf
}

moon_origin() {
    # The address this clone was made from. Moonraker compares it with the
    # section's "origin" line, so the two must agree. An address that holds a
    # login is never copied into moonraker.conf.
    local o=""
    if command -v git >/dev/null 2>&1; then
        o="$(git -C "$SRC" remote get-url origin 2>/dev/null || true)"
    fi
    case "$o" in
        "") echo "$REPO_URL" ;;
        *://*@*) echo "$REPO_URL" ;;
        *) echo "$o" ;;
    esac
}

moon_services() {
    # Moonraker restarts the MotionCal service only when it is listed in
    # moonraker.asvc; naming a service that is not listed there makes
    # Moonraker restart nothing at all, not even Klipper.
    if [ -f "$UNIT" ] && [ -f "$ASVC" ] && grep -qx "motioncal" "$ASVC"; then
        echo "motioncal klipper"
    else
        echo "klipper"
    fi
}

moon_section() {
    local path="$SRC"
    if [ "$SRC" = "$HOME/MotionCal" ]; then path="~/MotionCal"; fi
    cat <<SECTION
[update_manager motioncal]
type: git_repo
channel: dev
path: $path
origin: $(moon_origin)
primary_branch: main
managed_services: $(moon_services)
SECTION
}

moon_backup() {
    MOON_BACKUP="$MOON_CONF.before-motioncal-$(date +%Y%m%d-%H%M%S)"
    cp -p "$MOON_CONF" "$MOON_BACKUP"
}

moon_add() {
    [ -w "$MOON_CONF" ] || return 1
    moon_backup || return 1
    {
        # a file whose last line has no line end gets one first
        if [ -s "$MOON_CONF" ] && [ -n "$(tail -c1 "$MOON_CONF")" ]; then echo; fi
        echo
        echo "$MOON_BEGIN"
        echo "# Added on $(date +%Y-%m-%d). \"install.sh --uninstall\" removes this block."
        moon_section
        echo "$MOON_END"
    } >> "$MOON_CONF"
}

moon_remove() {
    # --uninstall: take out exactly the block moon_add wrote, nothing else
    [ -f "$MOON_CONF" ] || return 0
    if grep -qxF "$MOON_BEGIN" "$MOON_CONF" && grep -qxF "$MOON_END" "$MOON_CONF"; then
        if [ "$MOONRAKER" = no ]; then
            echo "moonraker.conf still has the [update_manager motioncal] block (--no-moonraker: not changed). Remove the lines from \"$MOON_BEGIN\" to \"$MOON_END\" by hand, then restart Moonraker."
            return 0
        fi
        moon_backup
        awk -v b="$MOON_BEGIN" -v e="$MOON_END" '
            function flush() { while (pend > 0) { print ""; pend-- } }
            $0 == b && !skip { if (pend > 0) pend--; flush(); skip = 1; next }
            skip && $0 == e { skip = 0; next }
            skip { next }
            /^$/ { pend++; next }
            { flush(); print }
            END { flush() }' "$MOON_BACKUP" > "$MOON_CONF.motioncal-tmp"
        cat "$MOON_CONF.motioncal-tmp" > "$MOON_CONF"
        rm -f "$MOON_CONF.motioncal-tmp"
        echo "removed the [update_manager motioncal] block from $MOON_CONF"
        echo "  (backup: $MOON_BACKUP). $MOON_RESTART"
    elif moon_has_section; then
        echo "A file in $CFG has an [update_manager motioncal] section that this installer did not add. Remove it by hand (the lines from [update_manager motioncal] up to the next [section]), then restart Moonraker."
    fi
}

MOON_NOTE=""
moonraker_step() {
    local answer="" shown
    if [ $IS_GIT = 0 ]; then
        MOON_NOTE="Updates through Moonraker: not possible for this folder. It was not made with
\"git clone\" (it has no .git folder; it came from a zip file), and Moonraker
can only update a git clone. To switch, with the printer idle:
    cd ~ && mv \"$SRC\" \"$SRC-zip\"
    git clone $REPO_URL \"$SRC\"
    \"$SRC/install.sh\"
then restart Klipper. Your data in ~/printer_data/config/MotionCal is not
touched. Until then, update by unzipping a new version and running
install.sh again."
        return 0
    fi
    shown="$(moon_section | sed 's/^/    /')"
    if [ ! -f "$MOON_CONF" ]; then
        MOON_NOTE="Updates through Moonraker: $MOON_CONF was not found, so nothing was
added. If your Moonraker configuration is somewhere else, add this section to
it and restart Moonraker:
$shown"
        return 0
    fi
    if moon_has_section; then
        MOON_NOTE="Updates through Moonraker: [update_manager motioncal] is already in your Moonraker configuration; left as it is."
        return 0
    fi
    if [ "$MOONRAKER" = ask ]; then
        if [ -t 0 ]; then
            echo
            echo "Moonraker can update MotionCal (the Update button in Mainsail/Fluidd)."
            echo "For that, this section has to be in $MOON_CONF:"
            echo
            echo "$shown"
            echo
            printf 'Add it now? A dated backup of moonraker.conf is made first. [y/N] '
            read -r answer || answer=""
        else
            MOON_NOTE="Updates through Moonraker: not set up (the installer was not run from a
terminal, so it did not ask and did not change moonraker.conf). To set it
up, run \"$SRC/install.sh\" --moonraker, or add this section to
$MOON_CONF yourself and restart Moonraker:
$shown"
            return 0
        fi
    fi
    case "$MOONRAKER:$answer" in
        yes:*|ask:y|ask:Y|ask:yes|ask:Yes|ask:YES)
            if moon_add 2>/dev/null; then
                MOON_NOTE="Updates through Moonraker: added [update_manager motioncal] to
$MOON_CONF
(backup: $MOON_BACKUP).
$MOON_RESTART"
            else
                MOON_NOTE="Updates through Moonraker: $MOON_CONF could not be
written, so nothing was added. Add this section to it yourself and restart
Moonraker:
$shown"
            fi
            ;;
        *)
            MOON_NOTE="Updates through Moonraker: moonraker.conf was not changed. To set it up
later, run \"$SRC/install.sh\" --moonraker, or add this section to
$MOON_CONF yourself and restart Moonraker:
$shown"
            ;;
    esac
    return 0
}

# What "git status" would show Moonraker: a changed file stops its updates.
git_state_note() {
    local changed
    [ $IS_GIT = 1 ] || return 0
    command -v git >/dev/null 2>&1 || return 0
    changed="$(git -C "$SRC" status --porcelain 2>/dev/null | head -5 || true)"
    if [ -n "$changed" ]; then
        MOON_NOTE="$MOON_NOTE
Note: files in $SRC differ from the published version:
$changed
Moonraker does not update a folder with changed files. To put one back:
    git -C \"$SRC\" checkout -- <file>"
    fi
    return 0
}

# -- the install revision ---------------------------------------------------
# After an update through Moonraker this script has not run. The code holds
# the revision of the installation it needs (INSTALL_REV in
# motioncal/__init__.py); here the revision that was set up is written down,
# and MotionCal compares the two at Klipper start (motioncal/installrev.py).
record_install() {
    local dir="$CFG/MotionCal" file method=zip
    if [ $IS_GIT = 1 ]; then method=git; fi
    file="$dir/install.json"
    if [ ! -d "$dir" ]; then
        if [ ! -d "$CFG" ] || [ -d "$CFG/MotionLab" ]; then
            # no usual config folder, or MotionLab's data is still to be
            # renamed at the next Klipper start (which only happens while no
            # MotionCal folder exists): keep the record in the home folder
            dir="$HOME/.config/motioncal"
            file="$dir/install.json"
        fi
        mkdir -p "$dir"
    fi
    "$PY" - "$SRC" "$file" "$method" <<'RECORD' || echo "The install revision could not be written to $file." >&2
import json, os, re, sys, time
src, path, method = sys.argv[1:4]
with open(os.path.join(src, "motioncal", "__init__.py")) as f:
    text = f.read()
rev = re.search(r"^INSTALL_REV = (\d+)\s*$", text, re.M)
ver = re.search(r'^__version__ = "([^"]+)"', text, re.M)
if rev is None:
    sys.exit("INSTALL_REV not found in motioncal/__init__.py")
rec = {"install_rev": int(rev.group(1)), "version": ver.group(1) if ver else None,
       "method": method, "folder": src,
       "time": time.strftime("%Y-%m-%d %H:%M:%S")}
tmp = path + ".tmp"
with open(tmp, "w") as f:
    json.dump(rec, f, indent=1)
    f.write("\n")
os.replace(tmp, path)
RECORD
    return 0
}

if [ -z "$KLIPPER" ]; then
    for d in "$HOME/klipper" "$HOME/kalico"; do
        if [ -d "$d/klippy/extras" ]; then KLIPPER="$d"; break; fi
    done
fi
if [ -z "$KLIPPER" ] || [ ! -d "$KLIPPER/klippy/extras" ]; then
    echo "Klipper not found. Run: ./install.sh /path/to/klipper" >&2
    exit 1
fi
EXTRAS="$KLIPPER/klippy/extras"
EXCLUDE="$KLIPPER/.git/info/exclude"

if [ $UNINSTALL = 1 ]; then
    for m in $MODULES; do
        if [ -L "$EXTRAS/$m" ]; then rm "$EXTRAS/$m"; echo "removed $EXTRAS/$m"; fi
    done
    if [ -f "$UNIT" ]; then
        sudo systemctl disable --now motioncal || true
        sudo rm -f "$UNIT"; sudo systemctl daemon-reload || true
        echo "removed the MotionCal service"
    fi
    moon_remove
    echo "Remove the [motioncal] section from printer.cfg, and any [motioncal_driver ...]"
    echo "sections MotionCal saved in its SAVE_CONFIG block at the end, then restart Klipper."
    echo "Your measurement data stays in ~/printer_data/config/MotionCal."
    exit 0
fi

# The phase-correction helper is compiled on the printer at Klipper start
if ! command -v gcc >/dev/null 2>&1; then
    echo "gcc is missing (Klipper needs it too). Install it with:" >&2
    echo "  sudo apt install gcc" >&2
    exit 1
fi

# Klipper's Python must have numpy (Klipper needs it for input shaping too)
PY="$HOME/klippy-env/bin/python"
[ -x "$PY" ] || PY="$(command -v python3)"
if ! "$PY" -c "import numpy" 2>/dev/null; then
    echo "numpy is missing in $PY. Install it with:" >&2
    if [ "$PY" = "$HOME/klippy-env/bin/python" ]; then
        echo "  $HOME/klippy-env/bin/pip install numpy" >&2
    else
        echo "  $PY -m pip install numpy   (or: sudo apt install python3-numpy)" >&2
    fi
    exit 1
fi
if ! "$PY" -c "import sys; sys.exit(sys.version_info < (3, 7))"; then
    echo "MotionCal needs Python 3.7 or newer for Klipper ($PY)." >&2
    exit 1
fi

# Up to 0.6.20 this plugin was called MotionLab. Take its links out (links
# only: a real file of that name is somebody else's and stays).
WAS_MOTIONLAB=0
for m in motionlab.py motionlab_driver.py; do
    if [ -L "$EXTRAS/$m" ]; then
        rm "$EXTRAS/$m"; echo "removed the old link $EXTRAS/$m"; WAS_MOTIONLAB=1
        if [ -f "$EXCLUDE" ]; then
            grep -vx "klippy/extras/$m" "$EXCLUDE" > "$EXCLUDE.tmp" || true
            mv "$EXCLUDE.tmp" "$EXCLUDE"
        fi
    fi
done

for m in $MODULES; do
    ln -sf "$SRC/klippy_extras/$m" "$EXTRAS/$m"
    echo "linked $EXTRAS/$m"
    # keep Moonraker's update manager from reporting Klipper as dirty
    if [ -f "$EXCLUDE" ] && ! grep -qx "klippy/extras/$m" "$EXCLUDE"; then
        echo "klippy/extras/$m" >> "$EXCLUDE"
    fi
done


# The MotionCal service (0.30.0): the dashboard's data, the live view and the
# drawing of running tests, in its own process beside Klipper, so that none of
# that work can hold up Klipper's main loop.
SERVICE_NOTE=""
install_service() {
    if [ $NO_SERVICE = 1 ]; then
        SERVICE_NOTE="MotionCal service: skipped (--no-service). The dashboard works without it, minus live view and test drawing."
        return
    fi
    if ! command -v systemctl >/dev/null 2>&1 || [ ! -d /run/systemd/system ]; then
        SERVICE_NOTE="MotionCal service: systemd is not running here, not installed. The dashboard works without it, minus live view and test drawing."
        return
    fi
    echo "Installing the MotionCal service (sudo may ask for your password)"
    sudo tee "$UNIT" >/dev/null <<UNITFILE
[Unit]
Description=MotionCal service (dashboard data, live view)
After=network.target klipper.service

[Service]
Type=simple
User=$(id -un)
WorkingDirectory=$SRC
ExecStart=$PY -m motioncal.service --data $HOME/printer_data/config/MotionCal
Restart=always
RestartSec=5
Nice=5

[Install]
WantedBy=multi-user.target
UNITFILE
    sudo systemctl daemon-reload
    sudo systemctl enable motioncal >/dev/null 2>&1
    # let Moonraker (and so Mainsail/Fluidd) restart it like Klipper
    ASVC="$HOME/printer_data/moonraker.asvc"
    if [ -f "$ASVC" ] && ! grep -qx "motioncal" "$ASVC"; then
        # a last line without its line end would become "crowsnestmotioncal"
        if [ -s "$ASVC" ] && [ -n "$(tail -c 1 "$ASVC")" ]; then
            echo >> "$ASVC"
        fi
        echo "motioncal" >> "$ASVC"
    fi
    if [ -d "$CFG/MotionLab" ] && [ ! -e "$CFG/MotionCal" ]; then
        # 0.44.0: the service would make the MotionCal folder now, and
        # MotionLab's data is only taken over while there is none
        sudo systemctl stop motioncal >/dev/null 2>&1 || true
        SERVICE_NOTE="MotionCal service: installed, not started yet, so that MotionCal can first take over MotionLab's data at the next Klipper start. After that restart, start it: sudo systemctl start motioncal (or Mainsail/Fluidd: power menu, Services, motioncal)."
        return
    fi
    rm -f "$HOME/printer_data/config/MotionCal/service_port.json"
    sudo systemctl restart motioncal
    # give it a moment: a service that fails at start still shows "active"
    # for its first second
    PORTFILE="$HOME/printer_data/config/MotionCal/service_port.json"
    PORT=""
    for _ in 1 2 3 4 5 6; do
        sleep 1
        if systemctl is-active --quiet motioncal && [ -f "$PORTFILE" ]; then
            PORT=$("$PY" -c "import json,sys; print(int(json.load(open(sys.argv[1]))['port']))" "$PORTFILE" 2>/dev/null)
        fi
        [ -n "$PORT" ] && break
    done
    if [ -n "$PORT" ] && systemctl is-active --quiet motioncal; then
        SERVICE_NOTE="MotionCal service: running (port $PORT)."
    else
        SERVICE_NOTE="MotionCal service: installed but not running; see: sudo journalctl -u motioncal"
    fi
}
install_service

record_install
moonraker_step
git_state_note

OLD_SECTION=""
if [ -d "$CFG" ]; then
    OLD_SECTION="$(grep -lE '^\[motionlab\]' "$CFG"/*.cfg 2>/dev/null | head -1)"
fi
if [ $WAS_MOTIONLAB = 1 ] || [ -n "$OLD_SECTION" ]; then
    cat <<MSG

MotionCal installed over MotionLab (the same plugin under its new name).
MSG
    if [ -n "$OLD_SECTION" ]; then
        cat <<MSG
  1. $OLD_SECTION still has a [motionlab] section. Klipper will not start
     with it. Rename it (a backup is kept beside the file):
       sed -i.before-motioncal 's/^\[motionlab\]/[motioncal]/' "$OLD_SECTION"
MSG
    else
        echo "  1. printer.cfg: the section is already [motioncal]."
    fi
    cat <<MSG
  2. Restart the Klipper service. At that start MotionCal renames
     $CFG/MotionLab to MotionCal (run history, phase tables and settings
     come along), moves the dashboard to /motioncal/ and updates the
     Mainsail menu entry.
  3. Commands are now MOTIONCAL_... (MOTIONCAL_STATUS, and so on).
$SERVICE_NOTE

$MOON_NOTE
MSG
    exit 0
fi

cat <<MSG

MotionCal installed. Next:
  1. Add to printer.cfg (see config/motioncal.cfg for the options):
       [motioncal]
  2. Restart the Klipper service (Mainsail/Fluidd power menu, or
     sudo systemctl restart klipper). Do the same after every update you
     make by hand; after an update through Moonraker, Moonraker restarts
     Klipper itself.
  3. In the console: MOTIONCAL_STATUS
$SERVICE_NOTE

$MOON_NOTE
MSG
