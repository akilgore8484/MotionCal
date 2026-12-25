"""Saving driver and motion-limit settings, and switching TMC autotune off.

Like the input shaper save (shaper_save.py), every request is written down
before anything is sent, and its outcome is filled in from what the printer
reports: straight away for a change that lasts until the next restart, and
after the restart for a saved one. "Saved" always means "read back from the
printer", never "the command was sent".

Values are saved with Klipper's own SAVE_CONFIG: they go into the auto-save
block at the end of printer.cfg and Klipper comments out the old lines in
printer.cfg itself. SAVE_CONFIG cannot remove a section, so switching off
klipper_tmc_autotune for a motor is a file edit: the [autotune_tmc <motor>]
section is commented out (every line prefixed with OFF_MARK) in whichever
config file holds it, after a dated copy of that file is put in
MotionCal/backups/. Undo by deleting the marks or copying the backup back.

SAVE_CONFIG also refuses a value that an included file sets (0.40.1): such
a value is written where it lives, on its own line in that file, and is not
handed to SAVE_CONFIG at all; see "settings in included files" below.

Pure functions and small files; no Klipper imports.
"""
import configparser
import glob
import hashlib
import json
import os
import re
import shutil
import stat
import time

FILE = "cfg_last.json"
PENDING = "cfg_pending.json"
OFF_MARK = "#MotionCal-off# "
BACKUPS = "backups"

APPLYING, APPLIED, SAVING, SAVED, DIFFERS, FAILED = (
    "applying", "applied", "saving", "saved", "differs", "failed")

# chopper fields the driver test changes; config options are driver_<FIELD>
CHOPPER = ("toff", "hstrt", "hend")
# speed thresholds TMC autotune sets, which have no driver_<FIELD> option:
# register field -> (printer.cfg option, what it switches)
THRESHOLDS = (("tpwmthrs", "stealthchop_threshold", "StealthChop below this speed"),
              ("tcoolthrs", "coolstep_threshold", "CoolStep above this speed"),
              ("thigh", "high_velocity_threshold", "high-speed mode above this speed"))
_SECTION = re.compile(r"^\s*\[([^\]]+)\]")
_INCLUDE = re.compile(r"^\s*\[\s*include\s+([^\]]+?)\s*\]", re.I)


# ------------------------------------------------------------------ values
def check_chopper(toff, hstrt, hend):
    """Raise ValueError unless the TMC chopper encodings are legal."""
    if not 1 <= toff <= 15:
        raise ValueError("toff must be 1 to 15 (0 would switch the driver off)")
    if not 0 <= hstrt <= 7 or not 0 <= hend <= 15:
        raise ValueError("hstrt must be 0-7 and hend 0-15")
    if (hstrt + 1) + (hend - 3) > 16:
        raise ValueError("hstrt + hend too large (TMC limit)")


def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return v
    return int(f) if f == int(f) else f


def driver_fields(settings_section):
    """Config option -> field name for every driver_* option this driver
    reads (Klipper records the options it read, defaults included)."""
    return {opt: opt[len("driver_"):].lower()
            for opt in (settings_section or {}) if opt.startswith("driver_")}


def autotune_changes(settings_section, live):
    """What the printer's driver registers hold that the config does not
    say: on a printer with klipper_tmc_autotune, the values autotune set.
    live: field name -> value read from the driver.
    Returns [{"option", "field", "config", "live"}]."""
    out = []
    for opt, field in sorted(driver_fields(settings_section).items()):
        if field not in live:
            continue
        c, v = _num(settings_section.get(opt)), _num(live[field])
        if c != v:
            out.append({"option": opt, "field": field, "config": c, "live": v})
    return out


def driver_plan(settings_section, live, tuned, keep_autotune_values):
    """Options to save for one driver: the tuned chopper fields, plus (when
    autotune is being switched off) every other driver field autotune set,
    so switching it off changes nothing but the tuned fields."""
    # tuned holds the three chopper fields for a measured driver tune, and
    # whatever fields MOTIONCAL_DRIVER_SET proposes (driver_report.py)
    want = {}
    if keep_autotune_values:
        for ch in autotune_changes(settings_section, live):
            if ch["field"] == "toff" and not ch["live"]:
                # 0.44.0 (finding 28): toff 0 is a driver switched off (on a
                # driver without its own enable pin, a motor that is off), not
                # something autotune set; saved, the driver never switches on
                continue
            if ch["field"] not in tuned:
                want[ch["option"]] = ch["live"]
    for f in tuned:
        want["driver_" + f] = int(tuned[f])
    return want


# what Klipper writes to each threshold register when printer.cfg does not
# set its option: StealthChop never (tpwmthrs at its maximum), the others off
THRESHOLD_DEFAULT = {"tpwmthrs": 0xfffff, "tcoolthrs": 0, "thigh": 0}


def threshold_changes(settings_section, live):
    """Speed thresholds the driver holds now that differ from what Klipper
    will set from printer.cfg once autotune is off. Only thresholds whose
    option is not set in printer.cfg are judged (stealthchop_threshold: 0
    counts as not set): they go back to "off". An option the user did set
    is theirs and is left out, since its register value is not recomputed
    here. Returns [{"field", "option", "what", "live", "config"}]."""
    out = []
    for field, opt, what in THRESHOLDS:
        if field not in live:
            continue
        cfg = (settings_section or {}).get(opt)
        unset = cfg is None or (field == "tpwmthrs" and not float(cfg))
        if unset and int(live[field]) != THRESHOLD_DEFAULT[field]:
            out.append({"field": field, "option": opt, "what": what,
                        "live": int(live[field]), "config": cfg})
    return out


# ------------------------------------------------------------------ files
def config_files(main):
    """printer.cfg and every file it includes, in reading order."""
    out, seen = [], set()

    def walk(path):
        path = os.path.abspath(path)
        if path in seen or not os.path.isfile(path):
            return
        seen.add(path)
        out.append(path)
        try:
            with open(path) as f:
                lines = f.read().split("\n")
        except OSError:
            return
        for line in lines:
            m = _INCLUDE.match(line)
            if m:
                pat = os.path.join(os.path.dirname(path), m.group(1).strip())
                for p in sorted(glob.glob(pat)):
                    walk(p)
    walk(main)
    return out


def _norm(name):
    return " ".join(name.lower().split())


def find_section(files, section):
    """[(path, first_line, end_line)] for each live (not commented) copy of
    the section; end_line is exclusive. Stops at Klipper's auto-save block."""
    want = _norm(section)
    hits = []
    for path in files:
        try:
            with open(path) as f:
                lines = f.read().split("\n")
        except OSError:
            continue
        start = None
        for i, line in enumerate(lines):
            if line.startswith("#*#"):          # SAVE_CONFIG block
                break
            m = _SECTION.match(line)
            if m:
                if start is not None:
                    hits.append((path, start, i))
                    start = None
                if _norm(m.group(1)) == want:
                    start = i
        if start is not None:
            end = len(lines)
            for j in range(start + 1, len(lines)):
                if lines[j].startswith("#*#"):
                    end = j
                    break
            hits.append((path, start, end))
    return hits


def _may_write(path, config_dir=None):
    """The real file behind path, after the checks of the included-file
    writer; ValueError with the reason otherwise."""
    real = os.path.realpath(path)
    shown = os.path.basename(path)
    if config_dir and not _inside(real, config_dir):
        raise ValueError("%s is a link to a file outside the config folder (%s); "
                         "MotionCal does not change files there" % (shown, real))
    st = os.stat(real)
    if not stat.S_ISREG(st.st_mode):
        raise ValueError("%s is not an ordinary file" % shown)
    if st.st_nlink > 1:
        raise ValueError("%s has a second name (a hard link), which would keep "
                         "the old text" % shown)
    if not os.access(real, os.W_OK) or not os.access(os.path.dirname(real),
                                                     os.W_OK | os.X_OK):
        raise ValueError("MotionCal is not allowed to write %s (it or its "
                         "folder is read-only)" % shown)
    if hasattr(os, "geteuid") and os.geteuid() != 0 and st.st_uid != os.geteuid():
        raise ValueError("%s belongs to another user" % shown)
    return real


# Copies made by the MotionCal command now running (a switch-off of autotune,
# the SAVE_CONFIG block): never pruned while that command may still need them
# to put files back (R5 1). incsave empties this when the command ends.
PROTECTED = set()


def _dated_backup(path, real, backup_dir, raw=None):
    """A dated copy of real in backup_dir, written and checked on the disk
    (_copy); a copy that could not be written whole is deleted (R5 6)."""
    os.makedirs(backup_dir, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    backup = os.path.join(backup_dir, "%s.%s" % (os.path.basename(path), stamp))
    n = 2
    while os.path.exists(backup):
        backup = os.path.join(backup_dir, "%s.%s-%d" % (os.path.basename(path), stamp, n))
        n += 1
    if raw is None:
        raw = _read_raw(real)
    try:
        _copy(real, raw, backup)
    except OSError:
        try:
            os.remove(backup)
        except OSError:
            pass
        raise
    PROTECTED.add(backup)
    return backup


AUTOSAVE_MARK = "#*# <---------------------- SAVE_CONFIG ---------------------->"


def drop_autosave_block(main, sections, backup_dir, config_dir=None, reader=None):
    """Take Klipper's SAVE_CONFIG block out of printer.cfg when it holds
    nothing but `sections` (0.44.0, R2 1: Klipper's own SAVE_CONFIG writes
    nothing once its list is empty, so an [autotune_tmc ...] left there by an
    earlier homing save would stay and stop the next start). Guards as for
    the included files: a dated backup, the write through the real file
    name, a read-back that must show the same printer.cfg without the block
    (with the firmware's own reader where given), and the backup put back
    on any failure. Returns the backup path; raises ValueError."""
    real = _may_write(main, config_dir)
    raw = _read_raw(real)
    data = raw.decode("utf-8", "surrogateescape")
    lines = data.split("\n")
    at = [i for i, ln in enumerate(lines) if ln.rstrip("\r") == AUTOSAVE_MARK]
    if len(at) != 1:
        raise ValueError("printer.cfg has %s SAVE_CONFIG block" % (
            "no" if not at else "more than one"))
    block = lines[at[0]:]
    if any(ln.strip() and not ln.startswith("#*#") for ln in block):
        raise ValueError("the SAVE_CONFIG block at the end of printer.cfg has "
                         "lines Klipper did not write, so MotionCal leaves it alone")
    held = set(_norm(s) for s in autosave_options(real))
    want = set(_norm(s) for s in sections)
    if not held or not held <= want:
        extra = sorted(held - want)
        raise ValueError(
            "the SAVE_CONFIG block at the end of printer.cfg also holds %s, which "
            "MotionCal does not take out; Klipper's SAVE_CONFIG keeps it, so "
            "nothing was changed" % ", ".join("[%s]" % s for s in extra))
    regular = "\n".join(lines[:at[0]])
    nl = "\r\n" if "\r\n" in regular else "\n"
    new = regular.rstrip() + nl
    # read the way Klipper does: through the name it was started with, so an
    # include is found from that file's folder, also when it is a link (R5 3)
    before = reader(main) if reader else read_merged(main)
    try:
        backup = _dated_backup(main, real, backup_dir, raw)
    except OSError:
        raise ValueError("no copy of printer.cfg could be kept (the storage may be "
                         "full), so MotionCal did not change it")
    replaced = False
    try:
        _replace(real, new.encode("utf-8", "surrogateescape"))
        replaced = True
        with open(real, encoding="utf-8", errors="surrogateescape", newline="") as f:
            got = f.read()
        if got != new or any(ln.startswith("#*#") for ln in got.split("\n")):
            raise ValueError("printer.cfg did not read back as written")
        after = reader(main) if reader else read_merged(main)
        if after != before:
            raise ValueError("printer.cfg read differently after the change")
    except Exception as e:
        why = str(e) if isinstance(e, ValueError) else (
            "the storage may be full or not writable")
        if not replaced:
            raise ValueError("the SAVE_CONFIG block could not be taken out (%s); "
                             "printer.cfg was not changed" % why)
        try:
            _replace(real, raw)
        except Exception:
            raise ValueError("the SAVE_CONFIG block could not be taken out (%s), "
                             "and printer.cfg could not be put back: copy %s over "
                             "it before restarting Klipper" % (why, backup))
        raise ValueError("the SAVE_CONFIG block could not be taken out (%s); "
                         "printer.cfg was put back" % why)
    return backup


def comment_out(path, first, end, backup_dir, config_dir=None):
    """Comment out lines [first, end) of path (trailing blank lines stay as
    they are), after a dated backup. Returns the backup path."""
    return comment_out_ranges(path, [(first, end)], backup_dir, config_dir)


def comment_out_ranges(path, ranges, backup_dir, config_dir=None):
    """Comment out each [first, end) of path in one write, after one dated
    backup; returns the backup path. 0.44.0 (F7): the file is changed
    through its real name, so a link stays a link; line ends (CRLF) stay as
    they are; and the checks of the included-file writer apply: a file
    outside the config folder (with config_dir), not an ordinary file, one
    with a second name, one MotionCal may not write or one of another user
    is refused with ValueError."""
    real = _may_write(path, config_dir)
    backup = _dated_backup(path, real, backup_dir)
    with open(real, encoding="utf-8", errors="surrogateescape", newline="") as f:
        lines = f.read().split("\n")
    for first, end in ranges:
        last = min(end, len(lines))
        while last > first + 1 and not lines[last - 1].strip():
            last -= 1
        for i in range(first, last):
            if lines[i].strip() and not lines[i].startswith(OFF_MARK):
                lines[i] = OFF_MARK + lines[i]
    _replace(real, "\n".join(lines).encode("utf-8", "surrogateescape"))
    return backup


# ------------------------------------------------- settings in included files
# Klipper's SAVE_CONFIG refuses to save an option that an included file also
# sets, and at start-up an included file wins over the saved block. So a
# value that lives in an included file (a toolboard file such as
# nitehawk-36.cfg, typically) is changed where it lives: on its own line in
# that file. The old line stays directly above as a comment with MOVED_MARK,
# the new line follows in the file's own style, and that option is never
# handed to Klipper's SAVE_CONFIG. The option is therefore never missing,
# whatever happens between the two writes of a save.
#
# include_plan() finds the line and says whether MotionCal may touch the
# file; include_apply() makes a copy of each file first, writes the change
# through a temporary file, and reads the whole config before and after
# (with the firmware's own reader when the caller passes it) to prove that
# only the intended options changed; include_restore() puts the copies back.
#
# The reading below follows Klipper's own (klippy/configfile.py): files are
# read as text (CR, LF and CRLF all end a line), everything from the first
# '#' of a line is dropped, an [include ...] header in the first column ends
# the text read so far, and the rest is read by Python's configparser (';'
# comments, values continued on deeper-indented lines).
MOVED_MARK = "#MotionCal-moved %s# "
MOVED_RE = re.compile(r"^#MotionCal-moved \d{4}-\d{2}-\d{2}# ")
INCLUDES = "cfg_includes.json"
KEEP_COPIES = 10                    # copies kept per file in MotionCal/backups
_SECT = configparser.RawConfigParser.SECTCRE
_OPT = configparser.RawConfigParser.OPTCRE
_NONSPACE = re.compile(r"\S")
_LONE_CR = re.compile(br"\r(?!\n)")
_KEYSEP = re.compile(r"^(\s*)(.*?)(\s*[:=][ \t]*)")


class IncludeError(Exception):
    """A sentence for the user. restored: True when every file MotionCal
    had already changed in this save is back as it was (also True when none
    was changed), False when one could not be put back."""

    def __init__(self, message, restored=True):
        Exception.__init__(self, message)
        self.restored = restored


def _read_raw(path):
    with open(path, "rb") as f:
        return f.read()


def _text_lines(raw):
    """The lines as Klipper gets them: it opens config files as text, so a
    CR, an LF and a CRLF each end a line."""
    text = raw.decode("utf-8", "surrogateescape")
    return text.replace("\r\n", "\n").replace("\r", "\n").split("\n")


def _comment_start(line):
    """Where configparser cuts a line for a ';' comment (None: nowhere).
    '#' needs no handling: Klipper has removed it before."""
    if line.strip().startswith(";"):
        return 0
    i = line.find(";")
    while i >= 0:
        if i == 0 or line[i - 1].isspace():
            return i
        i = line.find(";", i + 1)
    return None


def _bare(line):
    """A line without its comment, as configparser takes it."""
    line = line.split("#", 1)[0]
    cut = _comment_start(line)
    return (line if cut is None else line[:cut]).strip()


def scan_lines(lines):
    """One config file's text -> (entries, includes, problem).
    entries: {"section", "option", "line", "lines", "value", "own"} for
    every option that is in force (line numbers count from 0; "lines" has
    the option line and the lines its value continues on; "own" is True for
    a line MotionCal wrote itself: the old line stands directly above it as
    a marked comment).
    includes: (line, spec, has_variables) for each [include ...].
    problem: a sentence when the text cannot be read the way Klipper would."""
    entries, includes, problem = [], [], None
    sect = opt = None
    indent = 0
    inc_open = False                # just after an [include] header
    for i, raw in enumerate(lines):
        line = raw.split("#", 1)[0]
        mo = _SECT.match(line)
        header = mo and mo.group("header")
        if inc_open and not header:
            # Kalico: "name: value" lines under an [include] header are
            # variables for that include, not options
            if line.strip():
                includes[-1] = includes[-1][:2] + (True,)
            continue
        inc_open = False
        if header and header.startswith("include "):
            includes.append((i, header[8:].strip(), False))
            sect = opt = None
            indent = 0
            inc_open = True
            continue
        cut = _comment_start(line)
        value = (line if cut is None else line[:cut]).strip()
        if not value:
            continue
        m = _NONSPACE.search(line)
        cur = m.start() if m else 0
        if sect is not None and opt is not None and cur > indent:
            opt["lines"].append(i)
            continue
        indent = cur
        mo = _SECT.match(value)
        if mo:
            sect, opt = mo.group("header"), None
            continue
        mo = _OPT.match(value)
        if sect is None or not mo or not mo.group("option").strip():
            problem = problem or ("line %d (%s) is not something Klipper can read"
                                  % (i + 1, value[:40]))
            opt = None
            continue
        name = mo.group("option").rstrip().lower()
        opt = {"section": sect, "option": name, "line": i, "lines": [i],
               "value": (mo.group("value") or "").strip(), "own": False}
        # MotionCal's own line: a marked old line of the same option stands
        # above it, with nothing in force in between (blank and comment
        # lines may: an old value of several lines can contain them)
        j = i - 1
        while j >= 0 and (MOVED_RE.match(lines[j]) or not _bare(lines[j])):
            if MOVED_RE.match(lines[j]):
                mo2 = _OPT.match(_bare(MOVED_RE.sub("", lines[j], 1)))
                if mo2 and mo2.group("option").rstrip().lower() == name:
                    opt["own"] = True
                    break
            j -= 1
        entries.append(opt)
    return entries, includes, problem


def _glob(pat):
    """(files Klipper reads for an include, files only Kalico reads): Kalico
    lets ** reach any depth, Klipper treats ** like *."""
    plain = sorted(glob.glob(pat))
    if "**" not in pat:
        return plain, []
    deep = sorted(glob.glob(pat, recursive=True))
    return plain, [p for p in deep if p not in plain]


def config_tree(main):
    """printer.cfg and every file it includes, in reading order:
    [{"path", "main", "entries", "problem", "templated", "unsure",
    "pattern", "dirs"}]. path is the name Klipper opens (it may be a link).
    templated: Kalico fills the file in from include variables, so the text
    on disk is not what Klipper reads. unsure: reached through a ** pattern
    in a way Klipper and Kalico read differently. dirs: folders a wildcard
    include looks into (a new file there can join the config)."""
    out, stack = [], []

    def walk(path, depth, templated, pattern, unsure):
        path = os.path.abspath(path)
        if path in stack or not os.path.isfile(path):
            return
        node = {"path": path, "main": depth == 0, "entries": [], "problem": None,
                "templated": templated, "pattern": pattern, "unsure": unsure,
                "depth": depth, "dirs": []}
        out.append(node)
        try:
            raw = _read_raw(path)
        except OSError as e:
            node["problem"] = "could not be read (%s)" % e
            return
        lines = _text_lines(raw)
        if depth == 0:
            for i, line in enumerate(lines):
                if line.startswith("#*# <-"):       # the SAVE_CONFIG block
                    lines = lines[:i]
                    break
        node["entries"], includes, node["problem"] = scan_lines(lines)
        if _LONE_CR.search(raw):
            node["problem"] = ("it has a carriage return that is not part of a "
                               "line end, which Klipper takes for a new line")
        stack.append(path)
        for _, spec, has_vars in includes:
            pat = os.path.join(os.path.dirname(path), spec)
            magic = glob.has_magic(pat)
            if magic:
                d = os.path.dirname(pat)
                while glob.has_magic(d):
                    d = os.path.dirname(d)
                node["dirs"].append(d)
            plain, deep = _glob(pat)
            for p in plain:
                walk(p, depth + 1, templated or has_vars, pat if magic else pattern,
                     unsure)
            for p in deep:
                walk(p, depth + 1, templated or has_vars, pat, True)
        stack.pop()
    walk(main, 0, False, None, False)
    return out


def read_merged(main):
    """{section: {option: value}} of printer.cfg (without its SAVE_CONFIG
    block) and its included files, merged in reading order the way Klipper
    does it. The stand-in for the firmware's own reader where that is not at
    hand; raises ValueError when the config cannot be read."""
    cp = configparser.RawConfigParser(strict=False,
                                      inline_comment_prefixes=(";", "#"))

    def flush(buf, name):
        if buf:
            try:
                cp.read_string("\n".join(buf), name)
            except configparser.Error as e:
                raise ValueError(str(e).split("\n")[0])
            del buf[:]

    def parse(path, visited):
        try:
            lines = _text_lines(_read_raw(path))
        except OSError as e:
            raise ValueError("%s could not be read (%s)" % (path, e))
        if path == main:
            for i, line in enumerate(lines):
                if line.startswith("#*# <-"):
                    lines = lines[:i]
                    break
        if path in visited:
            raise ValueError("%s includes itself" % path)
        visited.add(path)
        buf, skip = [], False
        for raw_line in lines:
            line = raw_line.split("#", 1)[0]
            mo = _SECT.match(line)
            header = mo and mo.group("header")
            if skip and not header:
                continue            # Kalico's include variables
            skip = False
            if header and header.startswith("include "):
                flush(buf, path)
                pat = os.path.join(os.path.dirname(path), header[8:].strip())
                for p in sorted(glob.glob(pat)):
                    parse(os.path.abspath(p), visited)
                skip = True
            else:
                buf.append(line)
        flush(buf, path)
        visited.remove(path)
    main = os.path.abspath(main)
    parse(main, set())
    return {s: dict(cp.items(s)) for s in cp.sections()}


def _inside(path, folder):
    path, folder = os.path.realpath(path), os.path.realpath(folder)
    return path == folder or path.startswith(folder.rstrip(os.sep) + os.sep)


def _shown(path, config_dir):
    try:
        rel = os.path.relpath(path, config_dir)
    except ValueError:
        return path
    return path if rel.startswith("..") else rel


def _line_text(path, line):
    """The line as it stands in the file, without its comment."""
    try:
        return _bare(_text_lines(_read_raw(path))[line])[:120]
    except (OSError, IndexError):
        return ""


def _where(hit, config_dir):
    return "line %d of %s" % (hit["line"] + 1, _shown(hit["path"], config_dir))


def _same(a, b):
    """Whether two config values mean the same to Klipper."""
    a, b = str(a).strip(), str(b).strip()
    if a == b:
        return True
    try:
        return float(a) == float(b)
    except ValueError:
        return a.lower() == b.lower() and a.lower() in ("true", "false")


def _can_copy(backup_dir):
    """"" when a copy can be put into backup_dir, else the reason."""
    d = backup_dir
    if os.path.lexists(d) and not os.path.isdir(d):
        return "%s is not a folder" % d
    while d and not os.path.isdir(d):
        parent = os.path.dirname(d)
        if parent == d:
            break
        d = parent
        if os.path.lexists(d) and not os.path.isdir(d):
            return "%s is not a folder" % d
    if not os.access(d, os.W_OK | os.X_OK):
        return "%s cannot be written" % d
    return ""


def _new_line(old_line, value):
    """The option's line with a new value, in the old line's own style:
    same indent, same spelling of the name, same separator and spacing."""
    m = _KEYSEP.match(old_line.split("#", 1)[0])
    if not m or not m.group(2):
        return None
    sep = m.group(3)
    return m.group(1) + m.group(2) + sep + str(value)


def include_plan(main, want, tree=None, backup_dir=None):
    """What saving `want` needs done to included files. want is {section:
    {option: value}}; a list of option names (or a value of None) asks only
    where the options are and whether MotionCal may change them.
    Returns {"edits": [...], "refused": [...], "kept": [...]}.
    edit: {"section", "option", "value", "file" (the real file), "shown",
    "line" (from 1), "last", "idx" (lines from 0), "text" (the line now),
    "new" (the line afterwards), "own" (True: MotionCal's own earlier line
    is replaced, the original old line above it stays as it is)}.
    refused: {"section", "option", "why", "short", "where": [{"shown",
    "line", "text"}]}: an included file sets the option and MotionCal will
    not change that file; why is a full sentence that names the line to edit
    by hand.
    kept: (section, option) an included file sets to this very value
    already: nothing to write, and nothing to hand to Klipper.
    An option that no included file sets is in none of the three: Klipper's
    SAVE_CONFIG takes care of it, as before."""
    edits, refused, kept = [], [], []
    if not main:
        return {"edits": edits, "refused": refused, "kept": kept}
    config_dir = os.path.dirname(os.path.abspath(main))
    tree = config_tree(main) if tree is None else tree
    copy_why = _can_copy(backup_dir) if backup_dir else ""
    for section in sorted(want or {}):
        opts = want[section] or ()
        for option in sorted(opts):
            value = opts[option] if isinstance(opts, dict) else None
            opt = str(option).lower()
            hits, near, in_main = [], [], []
            for node in tree:
                for e in node["entries"]:
                    if e["option"] != opt:
                        continue
                    if e["section"] == section:
                        (in_main if node["main"] else hits).append(
                            dict(e, path=node["path"], node=node))
                    elif not node["main"] and _norm(e["section"]) == _norm(section):
                        near.append(dict(e, path=node["path"], node=node))
            if not hits and not near:
                continue
            where = [{"shown": _shown(h["path"], config_dir), "line": h["line"] + 1,
                      "text": _line_text(h["path"], h["line"])}
                     for h in hits + near + in_main]

            def no(why, short=None):
                at = " and ".join("line %d of %s" % (w["line"], w["shown"])
                                  for w in where)
                refused.append({"section": section, "option": opt, "why": why,
                                "where": where,
                                "short": "%s%s" % (at, (", " + short) if short else "")})
            if near:
                h = near[0]
                no("%s is set on %s under the heading [%s], which is not spelled "
                   "exactly like [%s]. MotionCal does not guess which one Klipper "
                   "means: correct the heading or change that line by hand."
                   % (opt, _where(h, config_dir), h["section"], section),
                   "under a heading spelled differently")
                continue
            if len(hits) + len(in_main) > 1:
                no("%s of [%s] is set in more than one place (%s). MotionCal does "
                   "not pick one: remove all but one."
                   % (opt, section, "; ".join(_where(h, config_dir)
                                              for h in hits + in_main)),
                   "set more than once")
                continue
            h = hits[0]
            node, path, at = h["node"], h["path"], _where(h, config_dir)
            real = os.path.realpath(path)
            old = _line_text(path, h["line"])
            by_hand = "Change `%s` on %s by hand." % (old, at)
            if value is not None and ("\n" in str(value) or "\r" in str(value)):
                no("the new value of %s of [%s] has more than one line, which "
                   "MotionCal does not write into an included file. %s"
                   % (opt, section, by_hand), "a value of several lines")
                continue
            try:
                st = os.stat(real)
            except OSError:
                st = None
            if node["templated"]:
                no("%s of [%s] is set on %s, a file that Kalico fills in from include "
                   "variables, so MotionCal does not change it. %s" % (opt, section, at, by_hand),
                   "a file Kalico fills in from variables")
            elif node["unsure"]:
                no("%s of [%s] is set on %s, which is included through a ** pattern "
                   "that Klipper and Kalico read differently, so MotionCal does not "
                   "change it. %s" % (opt, section, at, by_hand),
                   "included through a ** pattern")
            elif node["problem"]:
                no("%s of [%s] is set on %s, but MotionCal cannot read that file "
                   "safely: %s. %s" % (opt, section, at, node["problem"], by_hand),
                   "a file MotionCal cannot read safely")
            elif not _inside(real, config_dir):
                no("%s of [%s] is set on %s, which is a link to a file outside the "
                   "config folder (%s). MotionCal does not change files there. %s"
                   % (opt, section, at, real, by_hand),
                   "a link to a file outside the config folder")
            elif st is None or not stat.S_ISREG(st.st_mode):
                no("%s of [%s] is set on %s, which is not an ordinary file. %s"
                   % (opt, section, at, by_hand), "not an ordinary file")
            elif st.st_nlink > 1:
                no("%s of [%s] is set on %s, a file that has a second name (a hard "
                   "link): the other name would keep the old text. %s"
                   % (opt, section, at, by_hand), "a file with a second name")
            elif not os.access(real, os.W_OK) or not os.access(os.path.dirname(real),
                                                               os.W_OK | os.X_OK):
                no("%s of [%s] is set on %s, and MotionCal is not allowed to write "
                   "that file (it or its folder is read-only). %s" % (opt, section, at, by_hand),
                   "a file MotionCal may not write")
            elif hasattr(os, "geteuid") and os.geteuid() != 0 and st.st_uid != os.geteuid():
                no("%s of [%s] is set on %s, a file that belongs to another user; "
                   "changed by MotionCal it would become Klipper's own. %s"
                   % (opt, section, at, by_hand), "a file of another user")
            elif copy_why:
                no("%s of [%s] is set on %s, but no copy of that file could be kept "
                   "(%s), so MotionCal does not change it. %s"
                   % (opt, section, at, copy_why, by_hand), "no copy can be kept")
            elif value is not None and len(h["lines"]) == 1 and _same(h["value"], value):
                kept.append((section, opt))
            else:
                new = None
                if value is not None:
                    try:
                        raw_line = _read_raw(real).split(b"\n")[h["line"]]
                        new = _new_line(raw_line.rstrip(b"\r").decode(
                            "utf-8", "surrogateescape"), value)
                    except (OSError, IndexError):
                        new = None
                    if new is None:
                        no("%s of [%s] is set on %s in a form MotionCal does not "
                           "rewrite. %s" % (opt, section, at, by_hand),
                           "a line MotionCal does not rewrite")
                        continue
                edits.append({"section": section, "option": opt,
                              "value": None if value is None else str(value),
                              "file": real, "shown": _shown(path, config_dir),
                              "line": h["line"] + 1, "last": h["lines"][-1] + 1,
                              "idx": list(h["lines"]), "text": old,
                              "new": "" if new is None else new.strip(),
                              "own": bool(h["own"]) and len(h["lines"]) == 1})
    return {"edits": edits, "refused": refused, "kept": kept}


def plan_digest(edits):
    """A short fingerprint of exactly these changes (file, line, the line
    now, the line afterwards): what the user was shown is what may be done."""
    rows = sorted("%s|%d|%d|%s|%s" % (e["shown"], e["line"], e["last"], e["text"],
                                      e["new"]) for e in edits)
    return hashlib.sha1("\n".join(rows).encode("utf-8", "surrogateescape")).hexdigest()[:12]


def edit_text(e):
    """line 24 of boards/nitehawk-36.cfg: `run_current: 0.85` becomes `run_current: 0.6`"""
    more = "" if e.get("last", e["line"]) == e["line"] else " to %d" % e["last"]
    if not e.get("new"):
        return "`%s` on line %d%s of %s" % (e["text"], e["line"], more, e["shown"])
    return "line %d%s of %s: `%s` becomes `%s`" % (e["line"], more, e["shown"],
                                                   e["text"], e["new"])


def plan_text(edits, backups="MotionCal/backups"):
    """The sentence shown before a save, one per file."""
    by = {}
    for e in edits:
        by.setdefault(e["shown"], []).append(e)
    out = []
    for shown in sorted(by):
        es = by[shown]
        out.append("MotionCal changes %s in %s: %s; the old line is kept above %s as "
                   "a comment and a copy of the file goes to %s."
                   % ("this line" if len(es) == 1 else "these lines", shown,
                      "; ".join("`%s` becomes `%s`" % (e["text"], e["new"]) for e in es),
                      "it" if len(es) == 1 else "each", backups))
    return out


def _parsed(raw):
    """One file as Klipper would read it, for comparing before and after:
    one {section: {option: value}} per stretch of text between includes.
    Raises ValueError when configparser cannot read it."""
    parts, buf, skip = [], [], False
    for raw_line in _text_lines(raw):
        line = raw_line.split("#", 1)[0]
        mo = _SECT.match(line)
        header = mo and mo.group("header")
        if skip and not header:
            continue                # Kalico's include variables
        skip = False
        if header and header.startswith("include "):
            parts.append(buf)
            buf, skip = [], True
            continue
        buf.append(line)
    parts.append(buf)
    out = []
    for buf in parts:
        cp = configparser.RawConfigParser(strict=False,
                                          inline_comment_prefixes=(";", "#"))
        try:
            cp.read_string("\n".join(buf))
        except configparser.Error as e:
            raise ValueError(str(e).split("\n")[0])
        out.append({s: dict(cp.items(s)) for s in cp.sections()})
    return out


def _built(raw, edits, mark):
    """raw with the edits made: the old line(s) of each option get the mark
    in front and the new line follows them (for MotionCal's own earlier
    line: that line alone is replaced). Every other byte stays as it is."""
    lines = raw.split(b"\n")
    crlf = b"\r\n" in raw
    for e in sorted(edits, key=lambda x: -x["idx"][0]):
        first, last = e["idx"][0], e["idx"][-1]
        if last >= len(lines) or e.get("value") is None:
            raise ValueError("the file is not as it was read")
        body = lines[first][:-1] if lines[first].endswith(b"\r") else lines[first]
        new = _new_line(body.decode("utf-8", "surrogateescape"), e["value"])
        if new is None:
            raise ValueError("line %d cannot be rewritten" % (first + 1))
        new = new.encode("utf-8", "surrogateescape")
        if e.get("own"):
            lines[first] = new + (b"\r" if lines[first].endswith(b"\r") else b"")
            continue
        for i in e["idx"]:
            lines[i] = mark.encode("ascii") + lines[i]
        if last == len(lines) - 1:
            # the file ends without a line end: the old line gets one, the
            # new line is the last now and has none either
            if crlf:
                lines[last] += b"\r"
            lines.append(new)
        else:
            lines.insert(last + 1, new + (b"\r" if lines[last].endswith(b"\r") else b""))
    return b"\n".join(lines)


def _proved(raw, new, edits):
    """True when `new` reads like `raw` with only the edits' options
    changed, each to its new value (a first check, file by file, before
    anything is written; the whole config is compared afterwards)."""
    try:
        before, after = _parsed(raw), _parsed(new)
    except ValueError:
        return False
    to = dict(((e["section"], e["option"]), str(e["value"]).strip()) for e in edits)
    seen = set()
    if len(before) != len(after):
        return False
    for b, a in zip(before, after):
        want = {}
        for sec, opts in b.items():
            want[sec] = {}
            for o, v in opts.items():
                if (sec, o) in to:
                    seen.add((sec, o))
                    want[sec][o] = to[(sec, o)]
                else:
                    want[sec][o] = v
        if want != a:
            return False
    return seen == set(to)


def _backup_name(backup_dir, path, stamp):
    backup = os.path.join(backup_dir, "%s.%s" % (os.path.basename(path), stamp))
    n = 2
    while os.path.exists(backup):
        backup = os.path.join(backup_dir, "%s.%s-%d"
                              % (os.path.basename(path), stamp, n))
        n += 1
    return backup


def _sync_dir(folder):
    try:
        fd = os.open(folder, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass


def _replace(path, data):
    """Write data over path through a hidden temporary file in the same
    folder (a wildcard include never picks that up), keeping the file's
    permissions and, where allowed, its owner."""
    folder = os.path.dirname(path)
    tmp = os.path.join(folder, ".motioncal-%s.tmp" % os.path.basename(path))
    try:
        with open(tmp, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        try:
            st = os.stat(path)
            shutil.copymode(path, tmp)
            try:
                os.chown(tmp, st.st_uid, st.st_gid)
            except (OSError, AttributeError):
                pass
        except OSError:
            pass
        os.replace(tmp, path)
    except Exception:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
    _sync_dir(folder)


def _copy(path, raw, backup):
    """A copy that is on the disk before anything else happens."""
    with open(backup, "wb") as f:
        f.write(raw)
        f.flush()
        os.fsync(f.fileno())
    if _read_raw(backup) != raw:
        raise OSError("the copy differs from the file")


def _prune(backup_dir, names, keep_these, keep=KEEP_COPIES):
    """Keep the newest `keep` copies of each file name; never one of this
    save. Returns the number removed."""
    gone = 0
    try:
        have = os.listdir(backup_dir)
    except OSError:
        return 0
    def when(n):
        # by the date in the name: a copy keeps the file's own (older) date
        # on the disk, so the disk date does not tell when it was made (R5 1)
        # (within one second, where a freed name can be used again, the disk
        # date decides: copies are written fresh, so it is the newer one)
        m = re.search(r"\.(\d{8}-\d{6})(?:-(\d+))?$", n)
        try:
            mt = os.stat(os.path.join(backup_dir, n)).st_mtime_ns
        except OSError:
            mt = 0
        return (m.group(1), mt, int(m.group(2) or 1), n) if m else ("", mt, 0, n)
    for name in names:
        mine = sorted((n for n in have if re.match(
            re.escape(name) + r"\.\d{8}-\d{6}(-\d+)?$", n)), key=when)
        for n in mine[:-keep] if len(mine) > keep else []:
            p = os.path.join(backup_dir, n)
            if p in keep_these or p in PROTECTED:
                continue
            try:
                os.remove(p)
                gone += 1
            except OSError:
                pass
    return gone


def include_restore(done):
    """Put files back from the copies made by include_apply. Returns a
    sentence per file that could NOT be put back."""
    bad = []
    for d in reversed(done or []):
        try:
            data = _read_raw(d["backup"])
            if _read_raw(d["file"]) != data:
                _replace(d["file"], data)
            if _read_raw(d["file"]) != data:
                raise OSError("the file differs from the copy after writing")
        except Exception as e:
            bad.append("%s could not be put back (%s): copy %s over it by hand"
                       % (d["shown"], e, d["backup"]))
    return bad


def _unintended(before, after, edits):
    """Sentences for everything that reads differently after the change
    than it should: [] when only the edits' options changed, each to its
    new value."""
    want = {s: dict(o) for s, o in before.items()}
    for e in edits:
        want.setdefault(e["section"], {})[e["option"]] = str(e["value"]).strip()
    out = []
    for sec in sorted(set(want) | set(after)):
        w, a = want.get(sec), after.get(sec)
        if w is None or a is None:
            out.append("[%s] %s" % (sec, "appeared" if w is None else "is gone"))
            continue
        for o in sorted(set(w) | set(a)):
            x, y = w.get(o), a.get(o)
            if (x if x is None else str(x).strip()) != (y if y is None else str(y).strip()):
                out.append("[%s] %s reads %r, not %r" % (sec, o, y, x))
    return out


def include_apply(main, want, backup_dir, date=None, tree=None, reader=None,
                  intent=None):
    """Write, into included files, the new values of the options of `want`
    that an included file sets. Nothing is changed when any option is
    refused. Order: plan; read the whole config (reader(main), by default
    read_merged); build every new file text and check it; copy every file
    (on the disk before anything else); intent(entries) so the caller can
    write its note down first; then replace file by file; read the whole
    config again and compare.
    Returns [{"file", "shown", "backup", "mark", "edits": [...]}], one per
    file changed. Raises IncludeError; by then every file is as it was
    (error.restored False names the file that is not)."""
    plan = include_plan(main, want, tree, backup_dir)
    if plan["refused"]:
        raise IncludeError(" ".join(r["why"] for r in plan["refused"]))
    if not plan["edits"]:
        return []
    if any(e["value"] is None for e in plan["edits"]):
        raise IncludeError("No value was given for %s." % ", ".join(
            e["option"] for e in plan["edits"] if e["value"] is None))
    reader = reader or read_merged
    mark = MOVED_MARK % (date or time.strftime("%Y-%m-%d"))
    stamp = time.strftime("%Y%m%d-%H%M%S")
    by_file = {}
    for e in plan["edits"]:
        by_file.setdefault(e["file"], []).append(e)
    done = []

    def fail(message):
        bad = include_restore(done)
        if done and not bad:
            message += " Every included file is back as it was."
        elif not done:
            message += " No file was changed."
        return IncludeError(message + "".join(" " + b + "." for b in bad), not bad)

    try:
        before = reader(main)
    except Exception as e:
        raise fail("The config could not be read before the change (%s)." % e)
    # 1. every new text, checked, before anything is written
    ready = []
    for real in sorted(by_file):
        edits = by_file[real]
        shown = edits[0]["shown"]
        try:
            raw = _read_raw(real)
            if _LONE_CR.search(raw):
                raise ValueError("it has a carriage return that is not part of a line end")
            new = _built(raw, edits, mark)
        except (OSError, ValueError) as e:
            raise fail("%s could not be prepared (%s)." % (shown, e))
        if not _proved(raw, new, edits):
            raise fail("MotionCal could not prove that changing %s changes nothing "
                       "else in the file, so it left the file alone. Change that "
                       "line by hand." % " and ".join(edit_text(e) for e in edits))
        ready.append({"file": real, "shown": shown, "mark": mark, "edits": edits,
                      "raw": raw, "new": new})
    # 2. the copies, on the disk
    try:
        os.makedirs(backup_dir, exist_ok=True)
        for r in ready:
            r["backup"] = _backup_name(backup_dir, r["file"], stamp)
            _copy(r["file"], r["raw"], r["backup"])
        _sync_dir(backup_dir)
    except Exception as e:
        raise fail("No copy of %s could be made in %s (%s), so nothing was "
                   "changed." % (r["shown"] if ready else "the file", backup_dir, e))
    entries = [{k: r[k] for k in ("file", "shown", "backup", "mark", "edits")}
               for r in ready]
    # 3. the caller's note of what is about to happen
    if intent is not None:
        try:
            intent(entries)
        except Exception as e:
            raise fail("MotionCal could not write down what it was about to do "
                       "(%s), so nothing was changed." % e)
    # 4. the files
    for r, entry in zip(ready, entries):
        try:
            _replace(r["file"], r["new"])
            done.append(entry)
            if _read_raw(r["file"]) != r["new"]:
                raise OSError("the file differs from what was written")
        except Exception as e:
            if entry not in done:
                # the write may have gone through even though it reported
                # an error: check, and put the copy back if the file changed
                try:
                    changed = _read_raw(r["file"]) != r["raw"]
                except OSError:
                    changed = True
                if changed:
                    done.append(entry)
            raise fail("%s could not be written (%s)." % (r["shown"], e))
    # 5. the proof: the whole config, read again
    try:
        wrong = _unintended(before, reader(main), plan["edits"])
    except Exception as e:
        wrong = ["the config could not be read after the change (%s)" % e]
    if wrong:
        raise fail("After the change the config did not read as intended (%s), so "
                   "MotionCal undid it." % "; ".join(wrong[:4]))
    _prune(backup_dir, set(os.path.basename(r["file"]) for r in ready),
           set(r["backup"] for r in ready))
    return done


def done_text(done):
    """Sentences for the result of a save: what was changed and how to undo."""
    out = []
    for d in done or []:
        out.append("%s changed: %s (the old line is kept above each as a comment; "
                   "copy of the file: %s). To undo, delete the new line and the mark "
                   "\"%s\" in front of the old one, or copy the file back."
                   % (d["shown"],
                      "; ".join("line %d, `%s` became `%s`" % (e["line"], e["text"], e["new"])
                                for e in d["edits"]),
                      d["backup"], d["mark"].strip()))
    return out


def autosave_options(main):
    """{section: {option: value}} of the SAVE_CONFIG block of printer.cfg."""
    try:
        lines = _text_lines(_read_raw(main))
    except OSError:
        return {}
    for i, line in enumerate(lines):
        if line.startswith("#*# <-"):
            body = [l[4:] for l in lines[i + 1:] if l.startswith("#*#")]
            while body and not body[0].startswith("["):
                body.pop(0)         # the rest of Klipper's header
            cp = configparser.RawConfigParser(strict=False,
                                              inline_comment_prefixes=(";", "#"))
            try:
                cp.read_string("\n".join(body))
            except configparser.Error:
                return {}
            return {s: dict(cp.items(s)) for s in cp.sections()}
    return {}


def includes_path(data_dir):
    return os.path.join(data_dir, INCLUDES)


def includes_load(data_dir):
    """{"last": the included-file changes of the latest save or None,
    "changed": the lines MotionCal wrote and that are, as far as it knows,
    still in the files (newest last)}."""
    try:
        with open(includes_path(data_dir)) as f:
            d = json.load(f)
        if isinstance(d, dict):
            return {"last": d.get("last"), "changed": list(d.get("changed") or [])}
    except (OSError, ValueError):
        pass
    return {"last": None, "changed": []}


def includes_store(data_dir, rec):
    os.makedirs(data_dir, exist_ok=True)
    tmp = includes_path(data_dir) + ".tmp"
    with open(tmp, "w") as f:
        json.dump(rec, f, indent=1, sort_keys=True)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, includes_path(data_dir))
    _sync_dir(data_dir)
    return rec


def includes_note(data_dir, done, state, req="", message=""):
    """Write down what a save does to included files. state: "saving" (called
    BEFORE the files are changed, with the entries include_apply hands to
    its intent callback), then "saved" after the restart, or "restored" /
    "left" when the save failed and the copies were (not) put back."""
    rec = includes_load(data_dir)
    files = [{"shown": d["shown"], "file": d["file"], "backup": d["backup"],
              "mark": d["mark"].strip(),
              "lines": [{"line": e["line"], "last": e["last"], "text": e["text"],
                         "new": e["new"], "value": e["value"],
                         "section": e["section"], "option": e["option"]}
                        for e in d["edits"]]} for d in done or []]
    rec["last"] = {"time": time.time(), "state": state, "req": req or "",
                   "files": files, "message": message}
    keys = set((f["file"], l["section"], l["option"]) for f in files for l in f["lines"])
    rec["changed"] = [m for m in rec["changed"]
                      if (m["file"], m["section"], m["option"]) not in keys]
    if state == "saving":
        for f in files:
            for l in f["lines"]:
                rec["changed"].append({"time": time.time(), "shown": f["shown"],
                                       "file": f["file"], "section": l["section"],
                                       "option": l["option"], "value": l["value"],
                                       "new": l["new"], "backup": f["backup"]})
        rec["changed"] = rec["changed"][-60:]
    return includes_store(data_dir, rec)


def includes_gone(main, changed, tree=None):
    """Lines MotionCal wrote that are no longer in their file (the file was
    replaced by a fresh copy, or the lines were edited by hand).
    Returns ([sentences: what the setting is now], entries still there).
    An entry is reported once: it is not among those returned."""
    if not main or not changed:
        return [], list(changed or [])
    config_dir = os.path.dirname(os.path.abspath(main))
    tree = config_tree(main) if tree is None else tree
    out, keep = [], []
    for m in changed:
        own = now = None
        for node in tree:
            for e in node["entries"]:
                if e["section"] == m["section"] and e["option"] == m["option"]:
                    now = (node["path"], e["line"] + 1, e["value"])
                    if e["own"] and os.path.realpath(node["path"]) == m["file"]:
                        own = e
        if own is not None and _same(own["value"], m.get("value", "")):
            keep.append(m)
            continue
        if own is not None:
            continue                # changed by hand on MotionCal's line: theirs now
        if now is None:
            out.append("%s no longer sets %s of [%s], which MotionCal had written "
                       "there (`%s`). Nothing sets it now."
                       % (m["shown"], m["option"], m["section"], m.get("new", "")))
        elif _same(now[2], m.get("value", "")):
            continue                # same value, written by someone else
        else:
            out.append("%s no longer has the line MotionCal wrote (`%s`): %s of [%s] "
                       "is %s now (line %d of %s), and Klipper uses that. If the file "
                       "was replaced by a fresh copy and you want the earlier value "
                       "back, save the setting again from MotionCal."
                       % (m["shown"], m.get("new", ""), m["option"], m["section"],
                          now[2], now[1], _shown(now[0], config_dir)))
    return out, keep


# ------------------------------------------------------------------ records
def path(data_dir):
    return os.path.join(data_dir, FILE)


def load(data_dir):
    try:
        with open(path(data_dir)) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def store(data_dir, rec):
    os.makedirs(data_dir, exist_ok=True)
    tmp = path(data_dir) + ".tmp"
    with open(tmp, "w") as f:
        json.dump(rec, f, indent=1, sort_keys=True)
    os.replace(tmp, path(data_dir))
    return rec


def begin(data_dir, kind, req, want, save, title, notes=()):
    """want: {section: {option: value}}"""
    return store(data_dir, {"kind": kind, "req": req or "", "want": want,
                            "save": bool(save), "title": title,
                            "notes": list(notes), "state": APPLYING,
                            "time": time.time(), "problems": [], "message": ""})


def finish(data_dir, rec, state, problems=(), message="", **extra):
    rec = dict(rec, state=state, problems=list(problems), message=message,
               done=time.time(), **extra)
    return store(data_dir, rec)


def _bool(v):
    """True/False for anything Klipper reads as yes or no, else None."""
    if isinstance(v, bool):
        return v
    t = str(v).strip().lower()
    if t in ("1", "1.0", "yes", "true", "on"):
        return True
    if t in ("0", "0.0", "no", "false", "off"):
        return False
    return None


def differences(want, have):
    """Sentences for every wanted option the printer does not hold.
    have: {section: {option: value}} as read back."""
    out = []
    for sec in sorted(want):
        got = (have or {}).get(sec) or {}
        for opt in sorted(want[sec]):
            w, g = _num(want[sec][opt]), _num(got.get(opt))
            if isinstance(want[sec][opt], bool) or isinstance(got.get(opt), bool):
                # a yes/no option: Klipper reports True/False whatever was written
                same = _bool(want[sec][opt]) == _bool(got.get(opt)) is not None
            elif isinstance(w, (int, float)) and isinstance(g, (int, float)):
                same = abs(w - g) <= 1e-6 * max(1., abs(w))
            else:
                same = str(w).strip().lower() == str(g).strip().lower()
            if not same:
                out.append("[%s] %s: asked for %s, the printer has %s"
                           % (sec, opt, w, "nothing" if g is None else g))
    return out


def text(want):
    return "; ".join("[%s] %s" % (sec, ", ".join(
        "%s: %s" % (o, want[sec][o]) for o in sorted(want[sec])))
        for sec in sorted(want))


# ------------------------------------------------------------------ queue
# Changes that are in use now (set live) and wait for one common save:
# [{"key", "kind", "title", ...}]. A later change with the same key replaces
# the earlier one. The file is only valid for the Klipper session that wrote
# it: live settings do not survive a restart.
def pending_path(data_dir):
    return os.path.join(data_dir, PENDING)


def pending_load(data_dir):
    try:
        with open(pending_path(data_dir)) as f:
            d = json.load(f)
        return d if isinstance(d, list) else []
    except (OSError, ValueError):
        return []


def pending_store(data_dir, items):
    if not items:
        pending_clear(data_dir)
        return []
    os.makedirs(data_dir, exist_ok=True)
    tmp = pending_path(data_dir) + ".tmp"
    with open(tmp, "w") as f:
        json.dump(items, f, indent=1, sort_keys=True)
    os.replace(tmp, pending_path(data_dir))
    return items


def pending_merge(old, item):
    """One waiting item from two of the same key (0.44.0, finding 26): the
    changed fields of both are kept (the newer value of a field wins), and of
    'before' the oldest value of each field wins, so that saving saves both
    changes and discarding goes back to what was there before the first."""
    item = dict(item)
    asked = set(item.get("tuned") or {}) if isinstance(item.get("tuned"), dict) else set()
    for k in ("tuned", "values"):
        if isinstance(old.get(k), dict) and isinstance(item.get(k), dict):
            merged = dict(old[k])
            merged.update(item[k])
            item[k] = merged
    if "before" in old:
        if isinstance(old.get("before"), dict) and isinstance(item.get("before"), dict):
            b = dict(item["before"])
            # an earlier value that could not be read stays unknown (None), so
            # a discard says it cannot put that field back (R2 8)
            b.update(old["before"])
            item["before"] = b
        else:
            item["before"] = old["before"]
    if old.get("autotune_off") and "autotune_off" in item:
        item["autotune_off"] = True
    if item.get("kind") == "driver" and isinstance(item.get("tuned"), dict) \
            and set(item["tuned"]) != asked:
        item["title"] = "%s: driver settings (%s)%s" % (
            item.get("stepper"), ", ".join("%s %s" % (f, v) for f, v in
                                           item["tuned"].items()),
            "; TMC autotune off" if item.get("autotune_off") else "")
    return item


def pending_add(data_dir, item):
    """Add by key; a second item of the same key is merged into the first
    (pending_merge)."""
    items = pending_load(data_dir)
    old = [i for i in items if i.get("key") == item["key"]]
    if old:
        item = pending_merge(old[0], item)
    items = [i for i in items if i.get("key") != item["key"]] + [dict(item, time=time.time())]
    return pending_store(data_dir, items)


def pending_clear(data_dir):
    try:
        os.remove(pending_path(data_dir))
    except OSError:
        pass
