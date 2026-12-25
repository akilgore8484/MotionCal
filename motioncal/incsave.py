"""Saving a setting that an included file already sets (0.40.1).

Klipper's SAVE_CONFIG refuses to save an option when a file pulled in with
[include ...] also sets it, and at start-up the included file wins over the
saved block without a word. A toolboard file such as nitehawk-36.cfg sets
run_current and stealthchop_threshold of the extruder driver, so for the
extruder that is the normal case.

What MotionCal does instead (the file work is in cfgsave.py, pure functions):

* Every value MotionCal saves goes through one door. The save code "sets"
  values on IncludeSaver.cfg, which only writes them down; nothing reaches
  Klipper yet. IncludeSaver.commit() then decides per option:
    - an included file sets it: the new value is written on that option's
      own line in that file (old line kept above as a marked comment), and
      the option is NOT handed to Klipper's SAVE_CONFIG at all;
    - no included file sets it: Klipper's configfile.set and SAVE_CONFIG, as
      before 0.40.1.
* Order of a save: plan; consent (INCLUDES=); copies of the files and the
  note of what is about to happen, both on the disk; the included files;
  only then Klipper's set and SAVE_CONFIG (which restarts Klipper). With
  nothing for Klipper to save, MotionCal asks for the restart itself.
* If Klipper refuses its save after an included file was changed, the files
  are put back from the copies and MotionCal's own values are taken out of
  Klipper's list of unsaved values again, so a SAVE_CONFIG the user types
  afterwards saves what it would have saved without MotionCal.
* A file is only changed when the user has seen exactly these changes: the
  dashboard sends INCLUDES=<fingerprint of the lines it showed>, and the
  save refuses when its own fresh plan has another fingerprint. On the
  console the first try prints the plan, INCLUDES=1 then allows it.

MotionCal does not sit in front of Klipper's SAVE_CONFIG command: a save the
user types is Klipper's own in every case.

How this was checked while it was written: against Klipper's and Kalico's
source, and in their batch mode.

This file may be distributed under the terms of the GNU GPLv3 license.
"""
import logging
import os
import sys
import time

from . import cfgsave


def _first(word_of):
    return (word_of.split() or [""])[0].lower()


# -- the catch-all (0.44.0, findings 2 and 3) ------------------------------------
# Klipper takes any exception out of a G-code command or an API endpoint that is
# not its own command error as fatal: "Internal error on command" and a shutdown.
# Every MotionCal command passes through IncludeSaver.wrap and every motioncal/
# endpoint through webapi's registration, and both turn such an exception into a
# command error with this text. Settings a test changed are put back in its own
# `finally` blocks before the exception gets here.
def _command_error_class(printer):
    cls = getattr(printer, "command_error", None)
    if isinstance(cls, type) and issubclass(cls, BaseException):
        return cls
    try:
        import gcode as _kgcode         # klippy's own module, when it runs
        return _kgcode.CommandError
    except Exception:
        return None


def is_command_error(exc, printer, extra=None):
    """True for Klipper's command error (gcmd.error, web_request.error and
    printer.command_error are all of that class)."""
    for cls in (_command_error_class(printer), extra):
        if isinstance(cls, type) and isinstance(exc, cls):
            return True
    return False


def internal_error_text(where, exc):
    text = str(exc).strip() or type(exc).__name__
    return ("MotionCal: internal error in %s: %s (details in klippy.log)"
            % (where, text.splitlines()[0][:300]))


def single_prefix(text):
    """ "MotionCal: MotionCal could not ..." -> "MotionCal could not ..." (a
    sentence that names MotionCal itself got the prefix again; 0.44.1, R5-4)."""
    text = str(text)
    while text.startswith("MotionCal: MotionCal"):
        text = text[len("MotionCal: "):]
    return text.replace(": MotionCal: ", ": ")


def _in_print_check(gcmd):
    """True for MOTIONCAL_STEP_CHECK IN_PRINT=1 (R5-2)."""
    try:
        if str(gcmd.get_command()).upper() != "MOTIONCAL_STEP_CHECK":
            return False
        params = gcmd.get_command_parameters() or {}
    except Exception:
        return False
    v = next((v for k, v in params.items() if str(k).upper() == "IN_PRINT"), "0")
    return str(v).strip().lower() not in ("0", "", "false", "no")


def known_error_text(exc):
    """A MotionCal error class that slipped out (the text is meant for the
    user): "MotionCal: <text>"."""
    text = str(exc).strip()
    return text if text.startswith("MotionCal") else "MotionCal: " + text


def _known(exc):
    return type(exc).__name__ in ("MotionCalError", "ExpError", "StealthError",
                                  "MechError", "HomingError", "ExtruderError",
                                  "PhaseError", "TowerError", "IncludeError",
                                  "KinematicsError", "MotorError", "RunError",
                                  "ProfileError")


# names whose values are words, not numbers
_WORD_PARAMS = ("TAG", "RUN", "CHIP", "PHASE_CHIP", "STEPPER", "MOTOR",
                "BEFORE", "AFTER", "INCLUDES", "AXIS", "SKIP", "MODE")


def non_finite_param(gcmd):
    """(NAME, value) of the first parameter that is "nan", "inf" or a number
    too large to be finite, or None. Klipper's own get_float takes "nan" as a
    number and its minval/maxval checks let it through (finding 2)."""
    import math
    import re
    try:
        params = gcmd.get_command_parameters()
    except Exception:
        return None
    for name, value in sorted((params or {}).items()):
        if str(name).upper() in _WORD_PARAMS:
            continue
        for tok in re.split(r"[,/:]", str(value)):
            tok = tok.strip()
            if not tok:
                continue
            try:
                v = float(tok)
            except ValueError:
                continue
            if not math.isfinite(v):
                return str(name).upper(), str(value)
    return None


def wrap_endpoint(printer, name, func):
    """A motioncal/ API endpoint handler with the catch-all around it: an
    exception that is not a command error becomes web_request.error."""
    def run(web_request):
        try:
            return func(web_request)
        except Exception as e:
            err = getattr(web_request, "error", None)
            if is_command_error(e, printer, err):
                raise
            if _known(e):
                text = known_error_text(e)
            else:
                logging.exception("MotionCal: internal error in %s", name)
                text = internal_error_text(name, e)
            if err is None:
                raise
            raise err(text)
    run.__doc__ = getattr(func, "__doc__", None)
    run.__name__ = getattr(func, "__name__", "endpoint")
    return run


def stage(ml):
    """Where save code puts its values (section, option, value): MotionCal's
    own list when ml has one, else Klipper's configfile as before."""
    inc = getattr(ml, "inc", None)
    return inc.cfg if isinstance(inc, IncludeSaver) else ml.printer.lookup_object("configfile")


def commit(ml, gcmd):
    """Save what was staged (see IncludeSaver.commit); without MotionCal's
    list, Klipper's SAVE_CONFIG as before."""
    inc = getattr(ml, "inc", None)
    if isinstance(inc, IncludeSaver):
        return inc.commit(gcmd)
    return ml.gcode.run_script_from_command("SAVE_CONFIG")


class _Stage:
    """Looks like Klipper's configfile to the save code."""

    def __init__(self, saver):
        self._saver = saver

    def set(self, section, option, value):
        self._saver.put(section, option, value)


class IncludeSaver:
    def __init__(self, ml):
        self.ml = ml
        self.cfg = _Stage(self)
        self.staged = {}            # (section, option) -> value, in order
        self.depth = 0              # inside this many MotionCal commands
        self.allow = None           # INCLUDES= of the running command
        self.direct = False         # ... and whether it came with SAVE=1
        self._tree = self._tree_sig = None
        self._looked = 0.
        self.check_every = 1.       # seconds between looks at the files' dates
        self._status = None
        self._asked = None          # the plan of the last refused save
        self.gone = []              # lines of MotionCal's that left a file
        # sections to take out of Klipper's SAVE_CONFIG block at the save
        # (0.44.0, finding 5: an [autotune_tmc ...] being switched off)
        self.removals = []

    # -- wiring ----------------------------------------------------------------
    LONG_COMMAND = 1.       # s: a command this long can have a console command wait behind it

    def _arm_window(self, gcmd, started):
        """0.44.1 (R5-3): after any MotionCal command that held Klipper for a
        second or more, a console command that waited behind it is refused
        like one that waited behind a test (exp_stealth.refuse_if_busy)."""
        try:
            if time.monotonic() - started < self.LONG_COMMAND:
                return
            web = getattr(self.ml, "web", None)
            if web is None:
                return
            try:
                name = gcmd.get_command()
            except Exception:
                name = "a MotionCal command"
            web.last_long = {"task": name, "finished": time.time()}
        except Exception:
            logging.exception("MotionCal: noting a long command failed")

    def wrap(self, func):
        """A MotionCal command handler around which the list of staged values
        is emptied: a command that fails half-way leaves nothing behind that
        a later command would save."""
        def run(gcmd):
            outer = self.depth == 0
            if outer:
                self.staged = {}
                self.removals = []
                self.allow = self._param(gcmd, "INCLUDES")
                self.direct = self._param(gcmd, "SAVE") == "1"
            self.depth += 1
            started = time.monotonic()
            try:
                if outer and not _in_print_check(gcmd):
                    # (0.44.1, R5-2: MOTIONCAL_STEP_CHECK IN_PRINT=1 checks
                    # these itself and answers with a message: an error from a
                    # line of the print file would end the print)
                    bad = non_finite_param(gcmd)
                    if bad is not None and getattr(gcmd, "error", None):
                        raise gcmd.error("MotionCal: %s=%s is not a usable "
                                         "number" % bad)
                return func(gcmd)
            except Exception as e:
                printer = getattr(self.ml, "printer", None)
                err = getattr(gcmd, "error", None)
                if is_command_error(e, printer, err):
                    text = single_prefix(str(e))
                    if err is not None and text != str(e):
                        raise err(text)
                    raise
                try:
                    name = gcmd.get_command()
                except Exception:
                    name = getattr(func, "__name__", "a MotionCal command")
                    name = name[4:] if name.startswith("cmd_") else name
                if _known(e):
                    logging.info("MotionCal: %s refused: %s", name, e)
                    text = known_error_text(e)
                else:
                    logging.exception("MotionCal: internal error in %s", name)
                    text = internal_error_text(name, e)
                if err is None:
                    raise
                raise err(text)
            finally:
                self.depth -= 1
                if outer:
                    self._arm_window(gcmd, started)
                if outer:
                    self.staged = {}
                    self.removals = []
                    self.allow, self.direct = None, False
                    cfgsave.PROTECTED.clear()
        run.__doc__ = getattr(func, "__doc__", None)
        return run

    @staticmethod
    def _param(gcmd, name):
        try:
            v = gcmd.get(name, None)
        except Exception:
            return None
        return None if v is None else str(v).strip()

    def put(self, section, option, value):
        self.staged[(section, str(option).lower())] = str(value)

    def remove(self, section):
        """Take [section] out of Klipper's SAVE_CONFIG block at this save
        (configfile.remove_section, just before SAVE_CONFIG). Values staged
        for that section are then not saved. Put back if the save fails."""
        if section.lower() not in [r.lower() for r in self.removals]:
            self.removals.append(section)

    def _remove_sections(self, sections):
        """configfile.remove_section for each; returns what is needed to put
        Klipper's list back (or None where this firmware has no such call)."""
        cfg = self.ml.printer.lookup_object("configfile")
        if not sections or not hasattr(cfg, "remove_section"):
            return None
        fc, holder = self._autosave()
        undo = None
        if fc is not None:
            undo = {"flag": bool(getattr(holder, "save_config_pending", False)),
                    "pending": dict(holder.status_save_pending), "sections": {}}
            for sec in sections:
                if fc.has_section(sec):
                    undo["sections"][sec] = [(o, fc.get(sec, o, raw=True))
                                             for o in fc.options(sec)]
        for sec in sections:
            cfg.remove_section(sec)
            logging.info("MotionCal: [%s] taken out of Klipper's list for SAVE_CONFIG", sec)
        return undo

    def _klipper_removing(self):
        """Sections Klipper itself takes out at its next SAVE_CONFIG (removed
        this session, e.g. BED_MESH_PROFILE REMOVE): going away anyway (R5 7)."""
        fc, holder = self._autosave()
        if fc is None:
            return []
        return [s for s, v in holder.status_save_pending.items() if v is None]

    def _block_left(self, removals):
        """True when Klipper's list of saved sections is empty after the
        removals while printer.cfg's SAVE_CONFIG block still holds one of
        them: Klipper's SAVE_CONFIG would write nothing then."""
        fc, _ = self._autosave()
        if fc is None or fc.sections():
            return False
        held = set(" ".join(s.lower().split())
                   for s in cfgsave.autosave_options(self.main()))
        return any(" ".join(r.lower().split()) in held for r in removals)

    def _unremove(self, undo):
        fc, holder = self._autosave()
        if fc is None or not undo:
            return
        try:
            for sec, items in undo["sections"].items():
                if not fc.has_section(sec):
                    fc.add_section(sec)
                for o, v in items:
                    fc.set(sec, o, v)
            holder.status_save_pending = undo["pending"]
            holder.save_config_pending = undo["flag"]
        except Exception:
            logging.exception("MotionCal: putting back a removed section failed")

    # -- the config files --------------------------------------------------------
    def main(self):
        return self.ml.printer.get_start_args().get("config_file")

    def backups(self):
        return os.path.join(self.ml.data_dir, cfgsave.BACKUPS)

    def _sig(self, tree):
        sig = []
        for node in tree:
            for p in [node["path"]] + node["dirs"]:
                try:
                    st = os.stat(p)
                    sig.append((p, st.st_mtime_ns, st.st_size))
                except OSError:
                    sig.append((p, None, None))
        return tuple(sig)

    def _printing(self):
        try:
            ps = self.ml.printer.lookup_object("print_stats", None)
            if ps is None:
                return False
            state = getattr(ps, "state", None)
            if state is None:
                state = ps.get_status(self.ml.reactor.monotonic()).get("state")
            return state == "printing"
        except Exception:
            return False

    def tree(self, fresh=False):
        """The parsed config files. They are read again only when the date
        or size of one of them (or of a folder a wildcard include looks
        into) has changed; that is looked at once a second at most and not
        at all while a print runs. fresh=True reads them now (a save)."""
        main = self.main()
        if not main:
            return []
        now = time.monotonic()
        if not fresh and self._tree is not None:
            if now - self._looked < self.check_every or self._printing():
                return self._tree
        self._looked = now
        if fresh or self._tree is None or self._sig(self._tree) != self._tree_sig:
            self._tree = cfgsave.config_tree(main)
            self._tree_sig = self._sig(self._tree)
            self._status = None
        return self._tree

    def plan(self, want, fresh=False):
        """cfgsave.include_plan; never raises."""
        try:
            return cfgsave.include_plan(self.main(), want, self.tree(fresh),
                                        self.backups())
        except Exception:
            logging.exception("MotionCal: reading the included files failed")
            return {"edits": [], "refused": [], "kept": []}

    # -- questions the save code asks --------------------------------------------
    def in_includes(self, section, options):
        """For the existing checks before a change is taken: the options of
        a section that an included file sets AND that MotionCal will not
        change there, each with the place and the reason. Empty when saving
        can go ahead.

        During a command that saves at once (SAVE=1) without INCLUDES=, the
        options MotionCal would change in an included file are listed too,
        with what to add: a file is only changed when the user allowed it."""
        plan = self.plan({section: list(options)})
        out = ["%s (%s)" % (r["option"], r["short"]) for r in plan["refused"]]
        if plan["edits"] and self.depth and self.direct and not self.allow:
            out += ["%s (line %d of %s; MotionCal can write the new value there: "
                    "add INCLUDES=1 to allow it, a copy of the file is kept)"
                    % (e["option"], e["line"], e["shown"]) for e in plan["edits"]]
        return out

    def wants(self, item):
        """{section: {option: value}} one waiting change will save, with the
        values written the way the save writes them: for showing, before the
        save, the lines it changes. The save itself goes by what the save
        code really stages; when the two differ, the save refuses and the
        list shows the save's own plan from then on."""
        ml, kind = self.ml, item.get("kind")
        out = {}

        def add(section, opts):
            sec = out.setdefault(section, {})
            for o, v in (opts or {}).items():
                sec[str(o).lower()] = str(v)
        try:
            if isinstance(item.get("want"), dict) and kind != "extruder":
                for sec, opts in item["want"].items():
                    add(sec, opts)
            if kind == "limits":
                add("printer", {"max_accel": int(item["accel"])})
            elif kind == "shaper":
                a = str(item.get("axis", "")).lower()
                t, f, d = (list(item.get("pick") or []) + [None] * 3)[:3]
                opts = {"shaper_type_" + a: t, "shaper_freq_" + a: "%.1f" % float(f)}
                have = (ml.settings or {}).get("input_shaper", {})
                smooth = getattr(ml, "_shaper_types", lambda: ((), ()))()[1]
                if t in smooth or ("smoother_freq_" + a) in have:
                    opts["smoother_freq_" + a] = "%.1f" % float(f)
                # (0.44.0: no damping in the row means Klipper's default 0.1)
                opts["damping_ratio_" + a] = "%.3f" % (0.1 if d is None else float(d))
                add("input_shaper", opts)
            elif kind == "motor":
                add(item["section"], item.get("options"))
            elif kind == "driver":
                section, fields = ml._driver_of(item["stepper"])
                sec = ml._settings_now().get(section.lower()) or {}
                add(section, cfgsave.driver_plan(
                    sec, ml._live_driver(fields, sec), item.get("tuned") or {},
                    bool(item.get("autotune_off"))))
            elif kind == "stealth":
                section, _ = ml._driver_of(item["stepper"])
                add(section, {"driver_" + f: int(v)
                              for f, v in (item.get("values") or {}).items()})
            elif kind == "extruder":
                section, vals = item["section"], item.get("values") or {}
                if item.get("autotune_off"):
                    # switching TMC autotune off keeps the other fields it set
                    obj = ml.printer.lookup_object(section)
                    sec = ml._settings_now().get(section.lower()) or {}
                    tuned = {f: vals[f] for f in ("toff", "hstrt", "hend", "tbl")
                             if f in vals}
                    add(section, cfgsave.driver_plan(
                        sec, ml._live_driver(obj.fields, sec), tuned, True))
                for sec, opts in (item.get("want") or {}).items():
                    add(sec, opts)
        except Exception as e:
            logging.info("MotionCal: what %s will save is not known beforehand (%s)",
                         item.get("key"), e)
        return out

    def _consent(self, edits, given):
        """None when `given` (INCLUDES=) allows exactly these edits, else the
        sentence to refuse with."""
        digest = cfgsave.plan_digest(edits)
        if given == "1" or given == digest:
            return None
        lines = " ".join(cfgsave.plan_text(edits, self.backups()))
        self._asked = {"edits": edits, "digest": digest, "time": time.monotonic()}
        self._status = None
        if given:
            return ("the lines to change in included files are not the ones that "
                    "were shown, so nothing was changed. Now: %s Look at the list "
                    "again and save once more" % lines)
        return ("this setting lives in an included file, where Klipper's SAVE_CONFIG "
                "cannot save it. %s Nothing was changed yet: run the command again "
                "with INCLUDES=1 to allow exactly that, or change the line yourself"
                % lines)

    def check_items(self, items, given):
        """Before the common save: raises ValueError (nothing has been
        changed yet) when an included file sets one of the values and
        MotionCal may not or will not change it. Returns the edits."""
        want = {}
        for i in items:
            for sec, opts in self.wants(i).items():
                want.setdefault(sec, {}).update(opts)
        plan = self.plan(want, fresh=True)
        if plan["refused"]:
            raise ValueError(" ".join(r["why"] for r in plan["refused"]).rstrip("."))
        if plan["edits"]:
            why = self._consent(plan["edits"], given)
            if why:
                raise ValueError(why)
        return plan["edits"]

    # -- Klipper's list of unsaved values ------------------------------------------
    def _autosave(self):
        """(configparser with the values SAVE_CONFIG will write, object that
        holds status_save_pending / save_config_pending) of this firmware,
        or (None, None) when it is built differently."""
        try:
            cfg = self.ml.printer.lookup_object("configfile")
        except Exception:
            return None, None
        auto = getattr(cfg, "autosave", None)
        fc = getattr(auto, "fileconfig", None)
        holder = cfg if hasattr(cfg, "status_save_pending") else auto
        if (fc is None or not hasattr(fc, "remove_option")
                or not isinstance(getattr(holder, "status_save_pending", None), dict)):
            return None, None
        return fc, holder

    def _snapshot(self, keys):
        """What Klipper holds for these options before MotionCal sets them."""
        fc, holder = self._autosave()
        if fc is None:
            return None
        snap = {"flag": bool(getattr(holder, "save_config_pending", False)), "keys": {}}
        for sec, opt in keys:
            pend = holder.status_save_pending.get(sec)
            snap["keys"][(sec, opt)] = {
                "section": fc.has_section(sec),
                "value": fc.get(sec, opt) if fc.has_option(sec, opt) else None,
                "pend_section": sec in holder.status_save_pending,
                "pend_none": sec in holder.status_save_pending and pend is None,
                "pend": (pend or {}).get(opt)}
        return snap

    def _withdraw(self, snap):
        """Take MotionCal's own just-set values out of Klipper's list again
        (each option back to what Klipper held before). False when this
        firmware's list could not be reached."""
        fc, holder = self._autosave()
        if fc is None or snap is None:
            return False
        try:
            pending = dict(holder.status_save_pending)
            for (sec, opt), was in snap["keys"].items():
                if was["value"] is None:
                    if fc.has_section(sec):
                        fc.remove_option(sec, opt)
                        if not was["section"] and not fc.options(sec):
                            fc.remove_section(sec)
                else:
                    fc.set(sec, opt, was["value"])
                if not was["pend_section"]:
                    if isinstance(pending.get(sec), dict):
                        p = dict(pending[sec])
                        p.pop(opt, None)
                        if p:
                            pending[sec] = p
                        else:
                            pending.pop(sec, None)
                elif not was["pend_none"] and isinstance(pending.get(sec), dict):
                    p = dict(pending[sec])
                    if was["pend"] is None:
                        p.pop(opt, None)
                    else:
                        p[opt] = was["pend"]
                    pending[sec] = p
            holder.status_save_pending = pending
            holder.save_config_pending = snap["flag"]
            return True
        except Exception:
            logging.exception("MotionCal: taking its values out of Klipper's list failed")
            return False

    def _klipper_pending(self):
        try:
            cfg = self.ml.printer.lookup_object("configfile")
            return bool(cfg.get_status(None).get("save_config_pending"))
        except Exception:
            return True

    # -- the firmware's own reader, for the proof --------------------------------
    def _reader(self):
        """A function main -> {section: {option: value}} that reads the
        config with this firmware's own code, or None (then cfgsave's own
        reader is used)."""
        try:
            cfg = self.ml.printer.lookup_object("configfile")
        except Exception:
            return None
        if hasattr(cfg, "_build_config_wrapper") and hasattr(cfg, "_find_autosave_data"):
            def read(main):         # Kalico, and Klipper before 0.13
                data = cfg._read_config_file(main)
                regular, _ = cfg._find_autosave_data(data)
                fc = cfg._build_config_wrapper(regular, main).fileconfig
                return {s: dict(fc.items(s, raw=True)) for s in fc.sections()}
        else:
            mod = sys.modules.get(type(cfg).__module__)
            rdr_cls = getattr(mod, "ConfigFileReader", None)
            auto = getattr(cfg, "autosave", None)
            if rdr_cls is None or not hasattr(auto, "_find_autosave_data"):
                return None

            def read(main):         # Klipper
                rdr = rdr_cls()
                data = rdr.read_config_file(main)
                regular, _ = auto._find_autosave_data(data)
                fc = rdr.build_fileconfig_with_includes(regular, main)
                return {s: dict(fc.items(s, raw=True)) for s in fc.sections()}
        try:
            read(self.main())
        except Exception:
            logging.exception("MotionCal: the firmware's config reader is not usable "
                              "here; using MotionCal's own")
            return None
        return read

    # -- the save ----------------------------------------------------------------
    def commit(self, gcmd):
        """Save everything staged since the command began. Raises gcmd.error
        with a sentence; by then every included file is as it was and
        nothing of MotionCal's is left in Klipper's list of unsaved values."""
        ml = self.ml
        staged, self.staged = dict(self.staged), {}
        removals, self.removals = list(self.removals), []
        gone = set(r.lower() for r in removals)
        for k in [k for k in staged if k[0].lower() in gone]:
            # e.g. a homing value for an [autotune_tmc ...] switched off in the
            # same save: that section must not come back with only this option
            logging.info("MotionCal: [%s] %s not saved: the section is being "
                         "switched off", k[0], k[1])
            del staged[k]
        want = {}
        for (sec, opt), val in staged.items():
            want.setdefault(sec, {})[opt] = val
        given = self._param(gcmd, "INCLUDES")
        try:
            plan = cfgsave.include_plan(self.main(), want, self.tree(True),
                                        self.backups())
        except Exception:
            # as before 0.40.1: everything to Klipper, which refuses by itself
            # what an included file sets
            logging.exception("MotionCal: reading the included files failed; "
                              "leaving the save to Klipper")
            plan = {"edits": [], "refused": [], "kept": []}
        if plan["refused"]:
            raise gcmd.error(" ".join(r["why"] for r in plan["refused"]).rstrip("."))
        done, req = [], ""
        if plan["edits"]:
            why = self._consent(plan["edits"], given)
            if why:
                raise gcmd.error(why)
            for line in cfgsave.plan_text(plan["edits"], self.backups()):
                ml._msg(gcmd, line)
            try:
                rec = cfgsave.load(ml.data_dir)
                if rec and rec.get("state") == cfgsave.SAVING:
                    req = rec.get("req") or ""
            except Exception:
                rec = None
            only = {}
            for e in plan["edits"]:
                only.setdefault(e["section"], {})[e["option"]] = e["value"]
            reader = self._reader()
            logging.info("MotionCal: the config is read before and after the change "
                         "with %s reader", "the firmware's own" if reader else "MotionCal's")
            try:
                done = cfgsave.include_apply(
                    self.main(), only, self.backups(), tree=self.tree(True),
                    reader=reader,
                    intent=lambda entries: cfgsave.includes_note(
                        ml.data_dir, entries, "saving", req))
            except cfgsave.IncludeError as e:
                self._tree = self._status = None
                try:
                    cfgsave.includes_note(ml.data_dir, [], "restored" if e.restored
                                          else "left", req, str(e))
                except Exception:
                    logging.exception("MotionCal: noting the failed change failed")
                raise gcmd.error(str(e).rstrip("."))
            self._tree = self._status = self._asked = None
            try:
                if rec and rec.get("state") == cfgsave.SAVING:
                    cfgsave.store(ml.data_dir, dict(
                        rec, notes=list(rec.get("notes") or []) + cfgsave.done_text(done),
                        include_backups=[d["backup"] for d in done]))
                    ml._cfg_cache = None
            except Exception:
                logging.exception("MotionCal: noting the included-file change failed")
        in_files = set((e["section"], e["option"]) for e in plan["edits"])
        in_files.update(plan["kept"])
        rest = [(k, v) for k, v in staged.items() if k not in in_files]
        snap = self._snapshot([k for k, _ in rest])
        undo = dropped = None
        try:
            cfg = ml.printer.lookup_object("configfile")
            undo = self._remove_sections(removals)
            for (sec, opt), val in rest:
                cfg.set(sec, opt, val)
            if not rest and removals and self._block_left(removals):
                # 0.44.0 (R2 1): Klipper's list is empty now, and its
                # SAVE_CONFIG then writes nothing, so the removed section
                # would stay in the block: MotionCal takes the block out
                # itself (it holds nothing else), then restarts
                dropped = cfgsave.drop_autosave_block(
                    self.main(), list(removals) + self._klipper_removing(),
                    self.backups(), os.path.dirname(os.path.abspath(self.main())),
                    self._reader())
                ml._msg(gcmd, "%s taken out of the SAVE_CONFIG block at the end of "
                        "%s by MotionCal itself: the block held nothing else, and "
                        "Klipper's SAVE_CONFIG writes nothing then. A copy of the "
                        "file is in %s. Klipper restarts" % (
                            ", ".join("[%s]" % r for r in removals),
                            os.path.basename(self.main()), dropped))
                if hasattr(ml.gcode, "request_restart"):
                    ml.gcode.request_restart("restart")
                else:
                    ml.gcode.run_script_from_command("RESTART")
            elif rest or self._klipper_pending():
                ml.gcode.run_script_from_command("SAVE_CONFIG")
            else:
                # everything went into included files: restart as SAVE_CONFIG does
                logging.info("MotionCal: nothing for SAVE_CONFIG to write; restarting")
                if hasattr(ml.gcode, "request_restart"):
                    ml.gcode.request_restart("restart")
                else:
                    ml.gcode.run_script_from_command("RESTART")
        except Exception as e:
            out = self._withdraw(snap) if rest else True
            self._unremove(undo)
            if dropped:
                try:
                    import shutil
                    shutil.copy2(dropped, os.path.realpath(self.main()))
                except OSError:
                    logging.exception("MotionCal: putting printer.cfg back failed")
            bad = cfgsave.include_restore(done)
            try:
                if done:
                    cfgsave.includes_note(ml.data_dir, done,
                                          "left" if bad else "restored", req, str(e))
            except Exception:
                logging.exception("MotionCal: noting the restore failed")
            self._tree = self._status = None
            tail = []
            if done:
                tail.append(("%s put back as it was" % ", ".join(d["shown"] for d in done))
                            if not bad else "; ".join(bad))
            if rest and not out:
                tail.append("MotionCal's values stay in Klipper's list of unsaved "
                            "values until the next restart")
            raise gcmd.error(". ".join([str(e).rstrip(". ")] + tail))
        for line in cfgsave.done_text(done):
            ml._msg(gcmd, line)

    # -- after the restart -------------------------------------------------------
    def after_restart(self):
        """Close the note of a save that changed an included file, and look
        whether the lines MotionCal wrote are still in their files. Returns
        sentences for the dashboard's notes; each is said once."""
        ml, out = self.ml, []
        try:
            rec = cfgsave.includes_load(ml.data_dir)
            was = repr(rec)
            last = rec.get("last")
            if last and last.get("state") == "saving":
                last["state"] = "saved"
                last["done"] = time.time()
                for f in last.get("files") or []:
                    out.append("The last save changed %s: %s. The old line is kept "
                               "above each as a comment; a copy of the file is in %s."
                               % (f["shown"], "; ".join(
                                   "line %d, `%s` became `%s`" % (l["line"], l["text"], l["new"])
                                   for l in f["lines"]), f["backup"]))
            self.gone, rec["changed"] = cfgsave.includes_gone(
                self.main(), rec.get("changed") or [], self.tree(True))
            if repr(rec) != was:
                cfgsave.includes_store(ml.data_dir, rec)
            out += self.gone
        except Exception:
            logging.exception("MotionCal: checking the included files after the "
                              "restart failed")
        for s in out:
            logging.info("MotionCal: %s", s)
        return out

    def seen(self):
        """The user has read the notes about lines that left a file."""
        self.gone = []
        self._status = None

    # -- for the dashboard -------------------------------------------------------
    def _any(self, tree):
        """True when an included file sets anything in a section MotionCal
        saves into: the page then puts a change on the waiting list first,
        so the lines it changes are shown before a save."""
        for node in tree:
            if node["main"]:
                continue
            for e in node["entries"]:
                w = _first(e["section"])
                if (w.startswith(("tmc", "stepper", "extruder", "motioncal_driver",
                                  "autotune_tmc"))
                        or w in ("printer", "input_shaper")):
                    return True
        return False

    # settings a dialog saves without asking the printer first: the page
    # greys their save button out when MotionCal will not touch the file
    WELL_KNOWN = {"printer": ["max_accel"],
                  "input_shaper": ["shaper_type_x", "shaper_freq_x", "damping_ratio_x",
                                   "shaper_type_y", "shaper_freq_y", "damping_ratio_y"]}

    def status(self):
        """{"any", "edits": [{"key", "shown", "line", "last", "text", "new",
        "section", "option"}], "digest", "blocked": [{"key", "why"}], "no":
        {"section/option": why}, "last", "gone"}. Cached: worked out again
        when the waiting list or a config file changed, never while a print
        runs."""
        now = time.monotonic()
        ml = self.ml
        try:
            tree = self.tree()
        except Exception:
            logging.exception("MotionCal: reading the config files failed")
            return {"any": False, "edits": [], "blocked": [], "no": {}, "digest": "",
                    "last": None, "gone": []}
        try:                        # a change put on the list shows at once
            ps = os.stat(cfgsave.pending_path(ml.data_dir))
            psig = (ps.st_mtime_ns, ps.st_size)
        except OSError:
            psig = None
        c = self._status
        if c is not None and c[2] == psig:
            return c[1]
        edits, blocked, plain = [], [], []
        try:
            items = cfgsave.pending_load(ml.data_dir)
            want, owner = {}, {}
            for i in items:
                for sec, opts in self.wants(i).items():
                    want.setdefault(sec, {}).update(opts)
                    for o in opts:
                        owner[(sec, o)] = i.get("key")
            plan = self.plan(want)
            asked = self._asked
            if asked is not None and items and now - asked["time"] < 600.:
                # a save was refused because its own plan was not the one
                # shown: show the save's plan from now on
                if cfgsave.plan_digest(asked["edits"]) != cfgsave.plan_digest(plan["edits"]):
                    plan = dict(plan, edits=asked["edits"])
            elif not items:
                self._asked = None
            for e in plan["edits"]:
                plain.append(e)
                edits.append({"key": owner.get((e["section"], e["option"])),
                              "shown": e["shown"], "line": e["line"], "last": e["last"],
                              "text": e["text"], "new": e["new"],
                              "section": e["section"], "option": e["option"]})
            for r in plan["refused"]:
                blocked.append({"key": owner.get((r["section"], r["option"])),
                                "why": r["why"]})
            rec = cfgsave.includes_load(ml.data_dir)
            no = {}
            for r in self.plan(self.WELL_KNOWN)["refused"]:
                no["%s/%s" % (r["section"], r["option"])] = r["why"]
            st = {"any": self._any(tree), "edits": edits, "blocked": blocked, "no": no,
                  "digest": cfgsave.plan_digest(plain) if plain else "",
                  "last": rec.get("last"), "gone": list(self.gone)}
        except Exception:
            logging.exception("MotionCal: included-file status failed")
            st = {"any": False, "edits": [], "blocked": [], "no": {}, "digest": "",
                  "last": None, "gone": []}
        self._status = (now, st, psig)
        return st
