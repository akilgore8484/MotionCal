"""Saved runs, read from the data folder: the run list, one run's data, a
comparison of two runs. Plain functions with no Klipper object, so that both
the Klipper part (as a fallback) and the MotionCal service can use them.

This file may be distributed under the terms of the GNU GPLv3 license.
"""
import json
import logging
import os
import re
import sys
import threading

# runs.py (and with it NumPy, 17 MB) is only loaded for a comparison: the
# service lists and hands out runs all day without either (0.42.2). The two
# small things needed here are the same as in runs.py; a test compares them.

PORT_FILE = "service_port.json"   # where the MotionCal service notes its port
RUN_ID = re.compile(r"^\d{8}-\d{6}(-\d{1,3})?\Z")     # \Z: no newline (0.44.0)


def is_run_id(text):
    return bool(text) and bool(RUN_ID.match(str(text)))


def read_json(path):
    with open(path) as f:
        return json.load(f)


def plain(o):
    """Plain JSON types only (numpy scalars and arrays converted)."""
    if isinstance(o, dict):
        return {str(k): plain(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [plain(v) for v in o]
    if isinstance(o, bool) or o is None or isinstance(o, str):
        return o
    if isinstance(o, int):
        return int(o)
    if isinstance(o, float):
        return float(o) if o == o and abs(o) != float("inf") else None
    # where NumPy is not loaded, nothing can be one of its values
    np = sys.modules.get("numpy")
    if np is not None:
        if isinstance(o, getattr(np, "ndarray", ())):
            return plain(o.tolist())
        if isinstance(o, getattr(np, "generic", ())):
            return plain(o.item())
    return str(o)


def fresh_results(meta, results, rating=True):
    """Stored results as the page should see them now. A sensorless homing
    result worked out by an earlier version is worked out again from the
    run's meta (exp_homing.refresh; pure, a few dozen trial moves), so that
    the page and History show today's wording without MOTIONCAL_ANALYZE
    having to be typed for every old run. Nothing is written to the run
    folder; when it cannot be done the stored results are returned as they
    are."""
    try:
        if isinstance(meta, dict) and meta.get("homing") \
                and isinstance(results, dict):
            from . import exp_homing
            return exp_homing.refresh(meta, results) or results
    except Exception:
        logging.exception("motioncal: stored homing result left as it is")
    # 0.44.0: a belt result of an earlier version gets the new rating from
    # its stored curves (in memory; the file stays as it is)
    try:
        if rating and isinstance(results, dict) and results.get("belts"):
            from .analysis import belts
            belts.add_stored_ratings(results)
    except Exception:
        logging.exception("motioncal: stored belt result left without rating")
    return results


def maps_bytes(results):
    """About how many bytes of a results file its sweep maps take (0.41.0;
    0 without any). Counted as compact JSON, a little under what the file
    holds, so `RunStore.size(..., maps=False)` errs on the large side."""
    maps = results.get("sweep_maps") if isinstance(results, dict) else None
    if not maps:
        return 0
    try:
        return len(json.dumps(maps, separators=(",", ":")))
    except (TypeError, ValueError):
        return 0


class RunStore:
    """data_dir: MotionCal's data folder; config_dir: the folder Moonraker
    serves as "config" (for the file links the page uses)."""

    def __init__(self, data_dir, config_dir=None):
        self.data_dir = data_dir
        self.config_dir = config_dir
        self._cache = {}          # run id -> (file stamps, list entry)
        # run id -> (stamp of results.json, bytes its sweep maps take)
        self._maps = {}
        self._lock = threading.Lock()

    @property
    def root(self):
        return os.path.join(self.data_dir, "runs")

    @property
    def reports(self):
        return os.path.join(self.data_dir, "reports")

    def url(self, path):
        """Moonraker file URL for a file under the config folder."""
        root = self.config_dir
        if not root or not path:
            return None
        rel = os.path.relpath(os.path.abspath(path), root)
        if rel.startswith(".."):
            return None
        return "/server/files/config/" + rel.replace(os.sep, "/")

    def _entry(self, rid):
        d = os.path.join(self.root, rid)

        def stamp(path):
            try:
                st = os.stat(path)
                return (st.st_mtime_ns, st.st_size)
            except OSError:
                return None
        rep = os.path.join(self.reports, "MotionCal-%s.html" % rid)
        z = os.path.join(self.reports, "MotionCal-%s.zip" % rid)
        sig = tuple(stamp(p) for p in (
            os.path.join(d, "meta.json"), os.path.join(d, "phase.json"),
            os.path.join(d, "results.json"), rep, z))
        hit = self._cache.get(rid)
        if hit is not None and hit[0] == sig:
            return hit[1]
        if sig[0] is None:
            return None
        try:
            meta = read_json(os.path.join(d, "meta.json"))
        except Exception:
            return None
        if not isinstance(meta, dict):
            return None
        kind = "measurement"
        summary = []
        if sig[1] is not None:
            first = str((meta.get("tests") or [""])[0])
            kind = "phase " + first.split("_", 1)[1] if "_" in first \
                else "phase"
        elif sig[2] is not None:
            try:
                res = read_json(os.path.join(d, "results.json"))
                self._maps[rid] = (sig[2], maps_bytes(res))
                summary = fresh_results(meta, res, rating=False).get(
                    "summary") or []
            except Exception:
                pass
        entry = {"id": rid, "created": meta.get("created"),
                 "tests": meta.get("tests"), "done": meta.get("done"),
                 "errors": meta.get("errors"), "kind": kind,
                 "warnings": (meta.get("warnings") or [])[:20],
                 "summary": summary[:12],
                 "temps": meta.get("temps"),
                 "tag": meta.get("tag"),
                 "report": self.url(rep) if sig[3] is not None else None,
                 "zip": self.url(z) if sig[4] is not None else None,
                 # where the page can fetch the run's data itself, through
                 # Moonraker's file server
                 "files": {n: (self.url(os.path.join(d, n + ".json"))
                               if sig[k] is not None else None)
                           for k, n in ((0, "meta"), (1, "phase"),
                                        (2, "results"))}}
        self._cache[rid] = (sig, entry)
        return entry

    def list(self):
        with self._lock:
            try:
                ids = sorted(os.listdir(self.root), reverse=True)[:200]
            except OSError:
                ids = []
            out = []
            for rid in ids:
                try:
                    entry = self._entry(rid)
                except Exception:       # one odd folder must not hide the rest
                    logging.exception("motioncal: run %s could not be listed",
                                      rid)
                    entry = None
                if entry is not None:
                    out.append(entry)
            for rid in [r for r in self._cache if r not in ids]:
                del self._cache[rid]
                self._maps.pop(rid, None)
            cmp_ = []
            try:
                for n in sorted(os.listdir(self.reports), reverse=True):
                    if n.startswith("MotionCal-compare-") and n.endswith(".html"):
                        cmp_.append({"name": n, "url": self.url(
                            os.path.join(self.reports, n))})
            except OSError:
                pass
            return {"runs": out, "comparisons": cmp_[:50]}

    def size(self, rid, maps=True):
        """Bytes of the run's files (their sizes on disk, nothing is read).
        maps=False: less what the sweep maps take in results.json, as far as
        the last run list found it out (`_entry`) and the file has not
        changed since; where that is not known, everything is counted."""
        d = os.path.join(self.root, rid)
        n = 0
        for name in ("meta", "results", "phase"):
            try:
                n += os.path.getsize(os.path.join(d, name + ".json"))
            except OSError:
                pass
        hit = None if maps else self._maps.get(rid)
        if hit is not None:
            try:
                st = os.stat(os.path.join(d, "results.json"))
                if hit[0] == (st.st_mtime_ns, st.st_size):
                    n -= hit[1]
            except OSError:
                pass
        return n

    def read(self, rid, maps=True):
        """One run's data for the page. maps=False leaves the sweep maps out
        (0.41.0: pictures of about 13 kB per recorded sweep, which the page
        can do without) and says so in results["sweep_maps_left_out"]."""
        d = os.path.join(self.root, rid)
        out = {"id": rid}
        for name in ("meta", "results", "phase"):
            p = os.path.join(d, name + ".json")
            if os.path.exists(p):
                try:
                    v = read_json(p)
                except Exception as e:
                    out[name + "_error"] = str(e)
                    continue
                if isinstance(v, dict):
                    out[name] = v
                else:
                    # 0.44.0 (J.md 8): valid JSON of the wrong shape
                    out[name + "_error"] = "%s.json is not what MotionCal " \
                        "writes (no object)" % name
        if "meta" not in out:
            return None
        if "results" in out:        # before the driver snapshot is dropped
            out["results"] = fresh_results(out["meta"], out["results"])
            if not maps and isinstance(out["results"], dict) \
                    and out["results"].get("sweep_maps"):
                out["results"] = dict(out["results"], sweep_maps=None,
                                      sweep_maps_left_out=True)
        out["meta"].pop("discovery", None)
        out["meta"].pop("drivers", None)
        return plain(out)

    def compare(self, before, after):
        for r in (before, after):
            if not os.path.exists(os.path.join(self.root, r, "results.json")):
                raise ValueError("run %s has no measurement results (phase runs "
                                 "are compared in their own reports)" % r)
        from . import runs
        path = runs.compare_runs(os.path.join(self.root, before),
                                 os.path.join(self.root, after), self.reports)
        return {"url": self.url(path), "path": path}
