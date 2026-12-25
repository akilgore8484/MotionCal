"""Carry an installation of MotionLab (the name up to 0.6.20) over to MotionCal.

Everything here runs at Klipper start, is safe to run every time, and does
nothing once the old name is gone. Nothing is deleted: folders and files are
renamed. No Klipper imports.
"""
import logging
import os

OLD = "MotionLab"
NEW = "MotionCal"
# files the service (service_port.json) and install.sh (install.json) may put
# into a new MotionCal folder before Klipper starts with it
SERVICE_ONLY = ("service_port.json", "service_port.json.tmp", "install.json",
                "install.json.tmp")


def data_dir(new_dir, explicit=False):
    """Before the data folder is first used: if it does not exist yet and the
    folder of the old name sits beside it, rename that one, so run history,
    phase tables and settings are all still there. A data_dir set in
    printer.cfg is left exactly as configured. Returns a sentence when
    something was moved, else None."""
    try:
        if explicit:
            return None
        parent, name = os.path.split(new_dir.rstrip("/"))
        if name != NEW:
            return None
        old = os.path.join(parent, OLD)
        if not os.path.isdir(old) or os.path.islink(old):
            return None
        if os.path.exists(new_dir):
            # 0.44.0: a folder the MotionCal service or the installer made
            # first, holding only their own small files, does not stop the
            # take-over; those files move into the folder being taken over
            if os.path.islink(new_dir) or not os.path.isdir(new_dir):
                return None
            have = os.listdir(new_dir)
            if any(n not in SERVICE_ONLY for n in have):
                return None
            for n in have:
                os.replace(os.path.join(new_dir, n), os.path.join(old, n))
            os.rmdir(new_dir)
        os.rename(old, new_dir)
        n = report_names(os.path.join(new_dir, "reports"))
        note = ("the data of %s (run history, phase tables, settings) is now "
                "in %s; %d report files renamed" % (OLD, new_dir, n))
        logging.info("motioncal: %s", note)
        return note
    except OSError as e:
        logging.warning("motioncal: could not take over %s's data: %s", OLD, e)
        return None


def report_names(reports):
    """MotionLab-<id>.html/.zip -> MotionCal-<id>.html/.zip (the dashboard
    looks reports up by name). Returns how many were renamed."""
    n = 0
    if not os.path.isdir(reports):
        return 0
    for f in sorted(os.listdir(reports)):
        if f.startswith(OLD + "-"):
            dest = os.path.join(reports, NEW + f[len(OLD):])
            if not os.path.exists(dest):
                os.rename(os.path.join(reports, f), dest)
                n += 1
    return n


def old_page(web_root, marker=b"MotionLab dashboard"):
    """Remove the old dashboard page from a web interface folder, but only a
    page that is the old dashboard and a folder that holds nothing else."""
    d = os.path.join(web_root, OLD.lower())
    page = os.path.join(d, "index.html")
    try:
        if os.path.islink(d) or not os.path.isfile(page):
            return False
        with open(page, "rb") as f:
            if marker not in f.read(400):
                return False
        if sorted(os.listdir(d)) != ["index.html"]:
            return False
        os.remove(page)
        os.rmdir(d)
        return True
    except OSError as e:
        logging.warning("motioncal: old dashboard page not removed: %s", e)
        return False


def nav_entries(items, nav, old_icons):
    """Turn MotionLab's entry in Mainsail's menu into MotionCal's. An entry is
    taken to be MotionLab's when it points at the old address; its position
    is kept, and a title or icon the user changed is kept too. Returns True
    when the list was changed."""
    changed = False
    old_href = "/%s/" % OLD.lower()
    for x in items:
        if not isinstance(x, dict) or x.get("href") != old_href:
            continue
        x["href"] = nav["href"]
        if x.get("title") in (OLD, None):
            x["title"] = nav["title"]
        if x.get("icon") in old_icons or "icon" not in x:
            x["icon"] = nav["icon"]
        changed = True
    return changed
