# MotionCal phase correction profiles
#
# A motor profile holds, per direction ("pos"/"neg") and harmonic, a list of
# speed points [v_mm_s, re_rad, im_rad]. The correction in electrical radians
# is   sum_h re_h(|v|) cos(h th) + im_h(|v|) sin(h th),
# i.e. mag * sin(h th + pha) with re = mag sin(pha), im = mag cos(pha).
# Between points re and im are interpolated linearly (no phase unwrapping);
# outside the points the end values are held. To taper a harmonic to zero,
# the table carries an explicit zero point.
#
# "fingerprint" is the driver setup the table was measured at (the fields of
# engine.FINGERPRINT_FIELDS); the table is held back while the driver holds
# something else. From 0.40.3 meta["coolstep"] says what CoolStep was doing
# then: {"state", "why", "driver", "fields"} (coolstep.record). Tables of
# earlier versions have no such entry and are judged by coolstep.py's rule
# for them.
#
# This file may be distributed under the terms of the GNU GPLv3 license.

import json
import logging
import math
import os
import time

SCHEMA = 1
DIRS = ("neg", "pos")
DEFAULT_V_ON = (0.05, 3.0)         # mm/s; v_on1 is replaced by ramp_speed()
FADE = (1.10, 1.25)                # x highest table speed: fade out


def mag_pha_to_re_im(mag, pha):
    return mag * math.sin(pha), mag * math.cos(pha)


def re_im_to_mag_pha(re, im):
    return math.hypot(re, im), math.atan2(re, im)


class ProfileError(Exception):
    pass


class MotorProfile:
    def __init__(self, stepper, harmonics, period_mm, series, gain=None,
                 fingerprint=None, source=None, created=None, meta=None):
        self.stepper = stepper
        self.harmonics = sorted(int(h) for h in harmonics)
        self.period_mm = float(period_mm)
        # series[dir][h] = [[v, re, im], ...] ascending v
        self.series_ = {d: {int(h): [list(map(float, p)) for p in pts]
                            for h, pts in series.get(d, {}).items()}
                        for d in DIRS}
        self.fingerprint = fingerprint
        self.source = source
        self.created = created or time.strftime("%Y-%m-%d %H:%M:%S")
        self.meta = meta or {}
        self.gain = tuple(gain) if gain else self.default_gain()
        self.validate()

    def series(self, d, h):
        return self.series_.get(d, {}).get(int(h), [])

    def top_speed(self):
        vs = [p[0] for d in DIRS for pts in self.series_[d].values()
              for p in pts]
        return max(vs) if vs else 0.

    def default_gain(self):
        top = self.top_speed()
        if top <= 0.:
            return DEFAULT_V_ON + (0., 0.)
        return DEFAULT_V_ON + (FADE[0] * top, FADE[1] * top)

    def point_count(self):
        return sum(len(pts) for d in DIRS for pts in self.series_[d].values())

    def validate(self):
        if self.period_mm <= 0.:
            raise ProfileError("period must be positive")
        g = self.gain
        if len(g) != 4 or not (0. < g[0] <= g[1]) or \
                (g[3] > g[2] and g[2] < g[1]):
            raise ProfileError("invalid gain ramp %s" % (g,))
        for d in DIRS:
            for h, pts in self.series_[d].items():
                if h not in self.harmonics:
                    raise ProfileError("H%d table without harmonic" % h)
                last = -1.
                for p in pts:
                    if len(p) != 3 or not all(math.isfinite(x) for x in p):
                        raise ProfileError("H%d %s: bad point %s" % (h, d, p))
                    if p[0] <= last or p[0] < 0.:
                        raise ProfileError("H%d %s: speeds must ascend"
                                           % (h, d))
                    last = p[0]

    def value(self, d, h, v):
        """Interpolated (re, im) in rad, as the C helper computes it."""
        pts = self.series(d, h)
        if not pts:
            return 0., 0.
        if v <= pts[0][0]:
            return pts[0][1], pts[0][2]
        if v >= pts[-1][0]:
            return pts[-1][1], pts[-1][2]
        for a, b in zip(pts, pts[1:]):
            if a[0] <= v <= b[0]:
                u = (v - a[0]) / (b[0] - a[0])
                return a[1] + u * (b[1] - a[1]), a[2] + u * (b[2] - a[2])
        return 0., 0.

    def low_speed_amplitude(self):
        """(A_rad, slope_per_rad) the shift can reach near standstill:
        sum over harmonics of |c| at the lowest point, worst direction."""
        best = (0., 0.)
        for d in DIRS:
            a = k = 0.
            for h in self.harmonics:
                pts = self.series(d, h)
                if pts:
                    m = math.hypot(pts[0][1], pts[0][2])
                    a += m
                    k += h * m
            if a > best[0]:
                best = (a, k)
        return best

    def ramp_speed(self, motor_accel):
        """v_on1 (mm/s): full correction from this speed on.

        Sized so the corrected position never runs backwards when the motor
        starts from rest at up to motor_accel (see mc_phase.c), but never
        above the lowest calibrated speed: inside the calibrated range the
        table is applied in full. With a large table and a hard start from
        rest that can leave a single microstep back-and-forth."""
        if self.meta.get("ramp_speed"):
            return float(self.meta["ramp_speed"])
        vs = [p[0] for d in DIRS for pts in self.series_[d].values()
              for p in pts if p[1] or p[2]]
        cap = min(vs) if vs else None
        a_rad, k_rad = self.low_speed_amplitude()
        amp_mm = a_rad * self.period_mm / (2. * math.pi)
        slope = min(k_rad, 0.5)     # d(shift)/dx = sum h * |c_h| (rad->rad)
        if amp_mm <= 0.:
            return DEFAULT_V_ON[1]
        v1 = max(DEFAULT_V_ON[1], DEFAULT_V_ON[0] + math.sqrt(
            2. * amp_mm * motor_accel / (1. - slope)))
        if cap is not None and self.source != "manual constant":
            v1 = max(DEFAULT_V_ON[1], min(v1, cap))
        return v1

    def to_dict(self):
        return {"schema": SCHEMA, "stepper": self.stepper,
                "harmonics": self.harmonics, "period_mm": self.period_mm,
                "gain": list(self.gain), "fingerprint": self.fingerprint,
                "source": self.source, "created": self.created,
                "meta": self.meta,
                "series": {d: {str(h): pts for h, pts in
                               sorted(self.series_[d].items())}
                           for d in DIRS}}

    @classmethod
    def from_dict(cls, d):
        if d.get("schema") != SCHEMA:
            raise ProfileError("unknown profile schema %r" % d.get("schema"))
        return cls(d["stepper"], d["harmonics"], d["period_mm"],
                   d["series"], gain=d.get("gain"),
                   fingerprint=d.get("fingerprint"), source=d.get("source"),
                   created=d.get("created"), meta=d.get("meta"))

    @classmethod
    def constant(cls, stepper, period_mm, terms, fingerprint=None,
                 meta=None):
        """terms: {(dir or 'both', h): (mag_rad, pha_rad)} - test profile."""
        harm = sorted({h for (_, h) in terms})
        series = {d: {} for d in DIRS}
        for (d, h), (mag, pha) in terms.items():
            re, im = mag_pha_to_re_im(mag, pha)
            for dd in (DIRS if d == "both" else (d,)):
                series[dd][h] = [[10., re, im]]
        p = cls(stepper, harm, period_mm, series, fingerprint=fingerprint,
                source="manual constant", gain=DEFAULT_V_ON + (0., 0.),
                meta=meta)
        return p


class ProfileStore:
    """One JSON file per motor; the previous one is kept as .prev.json.

    The file a motor's correction is loaded from always holds a complete
    profile: a new one is written beside it, forced to disk and read back
    before it takes the old one's place in a single rename. A power cut or a
    full disk at any point leaves the old profile or the new one, never
    neither and never half of one."""

    def __init__(self, root):
        self.root = root
        self.notes = {}          # stepper -> sentence about a recovery at load

    def path(self, stepper, prev=False):
        return os.path.join(self.root, "phase-%s%s.json"
                            % (stepper, ".prev" if prev else ""))

    # -- file handling ---------------------------------------------------------
    @staticmethod
    def _read(path):
        with open(path) as f:
            return MotorProfile.from_dict(json.load(f))

    def _sync_dir(self):
        try:
            fd = os.open(self.root, os.O_RDONLY)
        except OSError:
            return
        try:
            os.fsync(fd)
        except OSError:
            pass
        finally:
            os.close(fd)

    def _stage(self, text, dest):
        """Write `text` to dest.tmp, force it to disk and check that it reads
        back as a profile. Returns the tmp path; dest is not touched."""
        tmp = dest + ".tmp"
        with open(tmp, "w") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        self._read(tmp)
        return tmp

    def _recover(self, stepper):
        """Finish or discard what an interrupted save or restore left.

        Both routines stage the new current file and the new previous file,
        then put the current one in place, then the previous one. So:
        a staged current file means the change never took effect (drop
        everything staged); a staged previous file alone means the current
        file was replaced and the profile it held is waiting to be filed."""
        cur_tmp = self.path(stepper) + ".tmp"
        prev = self.path(stepper, prev=True)
        prev_tmp = prev + ".tmp"
        if os.path.exists(cur_tmp):
            os.remove(cur_tmp)
            if os.path.exists(prev_tmp):
                os.remove(prev_tmp)
        elif os.path.exists(prev_tmp):
            try:
                self._read(prev_tmp)
                os.replace(prev_tmp, prev)
            except Exception:
                os.remove(prev_tmp)
        undo = self.path(stepper) + ".undo"     # left by builds before 0.6.20
        if os.path.exists(undo):
            if not os.path.exists(self.path(stepper)):
                os.replace(undo, self.path(stepper))
            else:
                os.remove(undo)

    # -- reading ---------------------------------------------------------------
    def load(self, stepper, prev=False):
        """The stored profile, or None when there is none or it cannot be
        read (a damaged file must not take the other motor down with it)."""
        p = self.path(stepper, prev)
        if not os.path.exists(p):
            return None
        try:
            return self._read(p)
        except Exception as e:
            logging.warning("motioncal: phase table %s cannot be read: %s", p, e)
            return None

    def load_active(self, stepper):
        """The profile to run with: the current one, or the previous one when
        the current file is missing or damaged while a previous one exists.
        What happened is kept in self.notes[stepper]."""
        self.notes.pop(stepper, None)
        if not os.path.isdir(self.root):
            return None
        try:
            self._recover(stepper)
        except OSError as e:
            logging.warning("motioncal: phase table clean-up failed: %s", e)
        cur = self.path(stepper)
        damaged = False
        if os.path.exists(cur):
            try:
                return self._read(cur)
            except Exception as e:
                damaged = True
                logging.warning("motioncal: phase table %s cannot be read: %s",
                                cur, e)
        if not damaged and os.path.exists(self.cleared_path(stepper)):
            # 0.44.0: the table was cleared by the user (moved aside); the
            # previous one must not take its place by itself
            return None
        prev = self.load(stepper, prev=True)
        if prev is None:
            if damaged:
                self.notes[stepper] = ("%s: the stored phase table is damaged "
                                       "and there is no previous one; calibrate "
                                       "again" % stepper)
            return None
        self.notes[stepper] = (
            "%s: the stored phase table was %s; the previous one (%s) is in "
            "use. Run a phase calibration to replace it"
            % (stepper, "damaged" if damaged else "missing", prev.source))
        return prev

    # -- writing ---------------------------------------------------------------
    def save(self, profile):
        os.makedirs(self.root, exist_ok=True)
        self._recover(profile.stepper)
        p = self.path(profile.stepper)
        tmp = self._stage(json.dumps(profile.to_dict(), indent=1), p)
        # keep the profile being replaced as "previous", unless it is
        # unreadable (then the previous one on disk is the better fallback)
        old = None
        if os.path.exists(p):
            try:
                self._read(p)
                with open(p) as f:
                    old = f.read()
            except Exception:
                old = None
        prev = self.path(profile.stepper, prev=True)
        new_prev = self._stage(old, prev) if old is not None else None
        os.replace(tmp, p)                      # the change takes effect here
        if new_prev is not None:
            os.replace(new_prev, prev)
        self._sync_dir()
        self.notes.pop(profile.stepper, None)

    # -- kept off (0.44.0) -------------------------------------------------------
    # Off and Clear are remembered per motor by a small marker file, so that a
    # table the user switched off does not come back on at the next start.
    def off_path(self, stepper):
        return os.path.join(self.root, "off-%s" % stepper)

    def cleared_path(self, stepper):
        return os.path.join(self.root, "phase-%s.cleared.json" % stepper)

    def is_off(self, stepper):
        return os.path.exists(self.off_path(stepper))

    def mark_off(self, stepper, why="off"):
        """Write the marker (raises OSError when it cannot be written)."""
        os.makedirs(self.root, exist_ok=True)
        p = self.off_path(stepper)
        with open(p + ".tmp", "w") as f:
            f.write("%s: phase correction %s by the user; it stays off after a "
                    "restart until ON or a new calibration\n" % (stepper, why))
            f.flush()
            os.fsync(f.fileno())
        os.replace(p + ".tmp", p)
        self._sync_dir()

    def clear_off(self, stepper):
        """Remove the marker; True when there was one."""
        p = self.off_path(stepper)
        if not os.path.exists(p):
            return False
        os.remove(p)
        self._sync_dir()
        return True

    def move_aside(self, stepper):
        """ACTION=CLEAR: the table file is renamed to .cleared.json (not
        deleted), so that nothing loads it at the next start. Returns the new
        path, or None when there was no table file."""
        cur = self.path(stepper)
        if not os.path.exists(cur):
            return None
        dest = self.cleared_path(stepper)
        if os.path.exists(dest):
            # an earlier cleared table is kept under its own name (R1)
            stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(os.path.getmtime(dest)))
            older = os.path.join(self.root, "phase-%s.cleared-%s.json" % (stepper, stamp))
            n = 1
            while os.path.exists(older):
                older = os.path.join(self.root, "phase-%s.cleared-%s-%d.json"
                                     % (stepper, stamp, n))
                n += 1
            os.replace(dest, older)
        os.replace(cur, dest)
        self._sync_dir()
        return dest

    def restore_previous(self, stepper):
        """Swap current and previous. The current file is replaced in one
        rename; the profile it held is staged first, so an interruption
        cannot lose either."""
        cur, prev = self.path(stepper), self.path(stepper, prev=True)
        if not os.path.exists(prev):
            return False
        self._recover(stepper)
        with open(prev) as f:
            back = f.read()
        new_cur = self._stage(back, cur)        # raises if .prev is damaged
        keep = None
        if os.path.exists(cur):
            try:
                self._read(cur)
                with open(cur) as f:
                    keep = f.read()
            except Exception:
                keep = None                     # damaged: nothing worth keeping
        # a failure here stops the restore with nothing changed
        new_prev = self._stage(keep, prev) if keep is not None else None
        os.replace(new_cur, cur)
        if new_prev is not None:
            os.replace(new_prev, prev)
        self._sync_dir()
        self.notes.pop(stepper, None)
        return True
