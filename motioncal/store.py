"""Profile store: sessions (raw data + results) and switchable profiles."""

import json
import os
import sqlite3
import time

import numpy as np

SETTINGS = ("input_shaper_x", "input_shaper_y", "damping", "limits",
            "driver_baseline", "phase_correction")

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY, kind TEXT NOT NULL, created REAL NOT NULL,
    fingerprint TEXT, tags TEXT, raw_path TEXT, results TEXT);
CREATE TABLE IF NOT EXISTS profiles (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, created REAL NOT NULL,
    values_json TEXT NOT NULL, switches TEXT NOT NULL, fingerprint TEXT,
    active INTEGER NOT NULL DEFAULT 0, locked INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT);
"""


def _jsonable(obj):
    if isinstance(obj, np.ndarray):
        return None            # arrays go to the raw file, not the database
    if isinstance(obj, (np.floating, np.integer)):
        return obj.item()
    raise TypeError(type(obj))


class Store:
    def __init__(self, data_dir):
        self.dir = os.path.expanduser(data_dir)
        os.makedirs(os.path.join(self.dir, "raw"), exist_ok=True)
        self.db = sqlite3.connect(os.path.join(self.dir, "motioncal.db"))
        self.db.executescript(SCHEMA)

    # -- state --------------------------------------------------------------
    def get_state(self, key, default=None):
        row = self.db.execute("SELECT value FROM state WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def set_state(self, key, value):
        self.db.execute("INSERT OR REPLACE INTO state VALUES (?, ?)",
                        (key, json.dumps(value, default=_jsonable)))
        self.db.commit()

    # -- sessions -------------------------------------------------------------
    def add_session(self, kind, results, raw=None, fingerprint=None, tags=None):
        raw_path = None
        cur = self.db.execute(
            "INSERT INTO sessions (kind, created, fingerprint, tags, results) "
            "VALUES (?, ?, ?, ?, ?)",
            (kind, time.time(), json.dumps(fingerprint),
             json.dumps(tags or {}), json.dumps(results, default=_jsonable)))
        sid = cur.lastrowid
        if raw is not None:
            raw_path = os.path.join(self.dir, "raw", "session_%06d.npz" % sid)
            np.savez_compressed(raw_path, **raw)
            self.db.execute("UPDATE sessions SET raw_path=? WHERE id=?", (raw_path, sid))
        self.db.commit()
        return sid

    def get_session(self, sid):
        row = self.db.execute("SELECT id, kind, created, fingerprint, tags, raw_path, "
                              "results FROM sessions WHERE id=?", (sid,)).fetchone()
        if not row:
            return None
        return {"id": row[0], "kind": row[1], "created": row[2],
                "fingerprint": json.loads(row[3]), "tags": json.loads(row[4]),
                "raw_path": row[5], "results": json.loads(row[6])}

    # -- profiles ---------------------------------------------------------------
    def create_profile(self, name, values, fingerprint=None):
        switches = {k: (k in values) for k in SETTINGS}
        self.db.execute(
            "INSERT INTO profiles (name, created, values_json, switches, fingerprint) "
            "VALUES (?, ?, ?, ?, ?)",
            (name, time.time(), json.dumps(values), json.dumps(switches),
             json.dumps(fingerprint)))
        self.db.commit()
        return self.get_profile(name)

    def get_profile(self, name):
        row = self.db.execute("SELECT name, created, values_json, switches, "
                              "fingerprint, active FROM profiles WHERE name=?",
                              (name,)).fetchone()
        if not row:
            return None
        return {"name": row[0], "created": row[1], "values": json.loads(row[2]),
                "switches": json.loads(row[3]), "fingerprint": json.loads(row[4]),
                "active": bool(row[5])}

    def list_profiles(self):
        return [r[0] for r in self.db.execute("SELECT name FROM profiles ORDER BY created")]

    def activate(self, name):
        if not self.get_profile(name):
            raise KeyError(name)
        self.db.execute("UPDATE profiles SET active = (name = ?)", (name,))
        self.db.commit()

    def active_profile(self):
        row = self.db.execute("SELECT name FROM profiles WHERE active=1").fetchone()
        return self.get_profile(row[0]) if row else None

    def set_switch(self, name, setting, on):
        """Values stay read-only; only switches change. Driver baseline off
        forces phase correction off; phase correction can't go on without it."""
        prof = self.get_profile(name)
        if setting not in prof["switches"]:
            raise KeyError(setting)
        sw = prof["switches"]
        if on and setting not in prof["values"]:
            raise ValueError("Profile %r has no value for %s" % (name, setting))
        sw[setting] = bool(on)
        if setting == "driver_baseline" and not on:
            sw["phase_correction"] = False
        if setting == "phase_correction" and on and not sw.get("driver_baseline"):
            raise ValueError("Phase correction needs the driver baseline switched on")
        self.db.execute("UPDATE profiles SET switches=? WHERE name=?",
                        (json.dumps(sw), name))
        self.db.commit()
        return sw
