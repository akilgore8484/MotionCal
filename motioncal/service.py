"""MotionCal service: the part of MotionCal that runs beside Klipper, in its
own process (0.30.0).

Klipper's Python side runs on one main loop. Work done in Klipper's process
can hold that loop (Python lets one thread run at a time), and a hold of about
half a second while the printer moves ends in "Timer too close". The service
does the work that is not needed to move the printer, on its own core:

* the dashboard's data: the run list, a run's data, comparisons, trends
* the live view: spectrum, peak hold and spectrogram from a live sensor stream
* the drawing of a test's frequency profile while the test runs
* belt pluck: the note of a plucked belt from the live stream

Klipper keeps the tests, the sensor capture, phase correction and driver
settings, and hands sensor batches to the service through its API socket
(the motioncal/stream endpoint), which is what Klipper does for any client
of its sensor data.

The service never moves the printer. Run:
  python3 -m motioncal.service [--data DIR] [--port 7150] [--bind 0.0.0.0]

This file may be distributed under the terms of the GNU GPLv3 license.
"""
import argparse
import collections
import errno
import hmac
import json
import logging
import math
import os
import re
import secrets
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import __version__, memory, rundata, trends


class _NumPy:
    """NumPy, loaded the first time something uses it (0.42.2): the live
    view, the drawing of a running test and the belt pluck. The service runs
    all day and mostly hands out saved runs, which needs none of it. Python
    itself makes a second thread wait while the first one loads it."""

    def __getattr__(self, name):
        import numpy
        return getattr(numpy, name)


np = _NumPy()

DEFAULT_DATA = "~/printer_data/config/MotionCal"
DEFAULT_PORT = 7150              # 7140 is Wobblescope's
PORT_TRIES = 10                  # busy port: try the next ones
PORT_FILE = rundata.PORT_FILE     # tells the dashboard which port
INFO_FILE = "service.json"       # written by the Klipper part at start
# 0.44.0 (0.43.1 review, findings 46-50): a key made at every start and
# written into the port file, which the dashboard reads through Moonraker
# (behind Moonraker's own access rules). Every request that changes
# something, and every request of the print-file endpoints, must carry it.
TOKEN_HEADER = "X-MotionCal-Token"
MAX_BODY = 1000000
IDLE_TIMEOUT = 30                # seconds a connection may stay silent
BAD_TOKEN = {"error": "MotionCal service: this request needs the dashboard's "
                      "key; reload the page", "token": "bad"}


def _chips(body):
    """The "chips" list of a request body (0.44.0: anything else is a bad
    request, not an error inside the service)."""
    ch = body.get("chips", [])
    if not isinstance(ch, list):
        raise ValueError("chips must be a list of sensor names")
    return ch


def same_host(origin, host):
    """The Origin when its host name is the host name of the request's Host
    header (any port), else None."""
    if not origin or not host:
        return None
    try:
        o = urlparse(origin).hostname
        h = urlparse("//" + host).hostname
    except ValueError:
        return None
    return origin if o and h and o.lower() == h.lower() else None


# ----------------------------------------------------------- Klipper socket
class KlippyConnection:
    """One connection to Klipper's API socket. Messages are JSON objects
    ending in 0x03. Responses to requests come back by id; subscriptions
    (status, sensor stream) come back under the key given in the request's
    response_template."""

    def __init__(self, path, on_message, name="klippy"):
        self.path = path
        self.on_message = on_message
        self.sock = None
        self.lock = threading.Lock()
        self.next_id = 1
        self.waiting = {}
        self.closed = threading.Event()
        self.name = name

    def connect(self, timeout=5.0):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(timeout)
        s.connect(self.path)
        s.settimeout(None)
        self.sock = s
        threading.Thread(target=self._reader, name=self.name, daemon=True).start()

    def close(self):
        self.closed.set()
        try:
            if self.sock:
                self.sock.shutdown(socket.SHUT_RDWR)
                self.sock.close()
        except OSError:
            pass

    def request(self, method, params=None, timeout=10.0):
        with self.lock:
            rid = self.next_id
            self.next_id += 1
            ev = threading.Event()
            self.waiting[rid] = [ev, None]
            data = json.dumps({"id": rid, "method": method,
                               "params": params or {}}).encode() + b"\x03"
            self.sock.sendall(data)
        if not ev.wait(timeout):
            self.waiting.pop(rid, None)
            raise TimeoutError("%s: no answer from Klipper" % method)
        res = self.waiting.pop(rid, [None, None])[1]
        if res is None:
            raise ConnectionError("%s: Klipper closed the connection" % method)
        if "error" in res:
            err = res["error"]
            raise RuntimeError(err.get("message", str(err))
                               if isinstance(err, dict) else str(err))
        return res.get("result")

    def _reader(self):
        buf = b""
        try:
            while not self.closed.is_set():
                chunk = self.sock.recv(65536)
                if not chunk:
                    break
                buf += chunk
                while b"\x03" in buf:
                    raw, buf = buf.split(b"\x03", 1)
                    try:
                        msg = json.loads(raw)
                    except ValueError:
                        continue
                    rid = msg.get("id")
                    if rid is not None and rid in self.waiting:
                        self.waiting[rid][1] = msg
                        self.waiting[rid][0].set()
                    else:
                        try:
                            self.on_message(msg)
                        except Exception:
                            logging.exception("motioncal service: message")
        except OSError:
            pass
        finally:
            self.closed.set()
            for ev, _ in list(self.waiting.values()):
                ev.set()
            # 0.44.0: the socket goes with the reader (finding 46)
            try:
                self.sock.close()
            except OSError:
                pass


# ----------------------------------------------------------- sensor stream
class Stream:
    """Samples of some accelerometers, kept for the last `keep` seconds per
    chip as arrays (time, x, y, z). With `spectra`, a RunningSpectrum per
    chip, no samples are kept at all: they go into the spectra."""

    def __init__(self, path, chips, keep=12.0, spectra=None):
        self.chips = list(chips)
        self.keep = keep
        self.buf = {c: collections.deque() for c in self.chips}
        self.count = {c: 0 for c in self.chips}
        self.lock = threading.Lock()
        self.conn = KlippyConnection(path, self._on, name="motioncal-stream")
        self.started = time.time()
        self.error = None
        self.first_time = {}
        self.spectra = spectra

    def start(self):
        np.ndarray              # load NumPy before the first samples come
        self.conn.connect()
        try:
            self.conn.request("motioncal/stream", {
                "chips": ",".join(self.chips),
                "response_template": {"key": "motioncal_stream"}})
        except BaseException:
            # 0.44.0: a refused start must not leave the connection to
            # Klipper open (finding 46)
            self.conn.close()
            raise

    def stop(self):
        self.conn.close()
        # the analysis starts as soon as a sweep ends: give the memory back
        # now (0.42.2)
        with self.lock:
            for q in self.buf.values():
                q.clear()
        memory.give_back()

    @property
    def alive(self):
        return not self.conn.closed.is_set()

    def _on(self, msg):
        if msg.get("key") != "motioncal_stream":
            return
        data = (msg.get("params") or {}).get("data") or {}
        with self.lock:
            for chip, rows in data.items():
                if chip not in self.buf or not rows:
                    continue
                a = np.asarray(rows, dtype=float)[:, :4]
                self.first_time.setdefault(chip, float(a[0, 0]))
                self.count[chip] += len(a)
                if self.spectra is not None:
                    self.spectra[chip].add(a)
                    continue
                self.buf[chip].append(a)
                last = a[-1, 0]
                q = self.buf[chip]
                while q and q[0][-1, 0] < last - self.keep:
                    q.popleft()

    def window(self, chip, seconds=None, since=None):
        with self.lock:
            parts = list(self.buf.get(chip, ()))
        if not parts:
            return np.zeros((0, 4))
        a = np.concatenate(parts)
        if since is not None:
            a = a[a[:, 0] >= since]
        if seconds is not None and len(a):
            a = a[a[:, 0] >= a[-1, 0] - seconds]
        return a


def rate(a):
    if len(a) < 10:
        return 0.0
    return (len(a) - 1) / max(a[-1, 0] - a[0, 0], 1e-9)


def spectrum(a, nper=1024, axis="total", direction=None):
    """Welch power spectral density of acceleration (mm/s^2)^2/Hz, Hann
    windows overlapping by half. axis: x, y, z, total or a direction vector."""
    fs = rate(a)
    if fs <= 0 or len(a) < nper:
        return None, None
    xyz = a[:, 1:4] - a[:, 1:4].mean(axis=0)
    if direction is not None:
        sig = [xyz @ np.asarray(direction, dtype=float)]
    elif axis in ("x", "y", "z"):
        sig = [xyz[:, "xyz".index(axis)]]
    else:
        sig = [xyz[:, 0], xyz[:, 1], xyz[:, 2]]
    w = np.hanning(nper)
    scale = 1.0 / (fs * np.sum(w * w))
    step = nper // 2
    P = np.zeros(nper // 2 + 1)
    n = 0
    for s in sig:
        for i in range(0, len(s) - nper + 1, step):
            F = np.fft.rfft(s[i:i + nper] * w)
            P += np.abs(F) ** 2
            n += 1 if s is sig[0] else 0
    P *= scale / max(n, 1)
    P[1:-1] *= 2
    f = np.fft.rfftfreq(nper, 1 / fs)
    return f, P


class RunningSpectrum:
    """What `spectrum` says of everything added so far, without keeping the
    samples (0.42.4). A sweep's drawing held up to 28 MB with two sensors and
    went through all of it again every 2 seconds.

    The same windows and the same figures: `spectrum` takes the mean of the
    whole recording off first, which is only known at the end. A constant m
    in a window adds m times the window's own transform W, so the sums of F
    and |F|^2 are kept and the mean is taken off in the result:
    |F - m W|^2 = |F|^2 - 2 m Re(F conj W) + m^2 |W|^2."""

    def __init__(self, nper=2048, direction=None):
        self.nper = nper
        self.dirs = np.eye(3) if direction is None else \
            np.asarray(direction, dtype=float).reshape(1, 3)
        self.win = np.hanning(nper)
        self.W = np.fft.rfft(self.win)
        k = (len(self.dirs), nper // 2 + 1)
        self.power, self.sum = np.zeros(k), np.zeros(k, dtype=complex)
        self.n = self.count = 0
        self.total = np.zeros(3)
        self.base = None        # taken off at once: keeps the sums small
        self.first = self.last = None
        self.tail = np.zeros((0, 3))

    def add(self, a):
        """a: samples (time, x, y, z) in the order they were taken."""
        if not len(a):
            return
        if self.base is None:
            self.base = a[:, 1:4].mean(axis=0)
            self.first = float(a[0, 0])
        x = a[:, 1:4] - self.base
        self.last = float(a[-1, 0])
        self.count += len(a)
        self.total += x.sum(axis=0)
        x = np.concatenate([self.tail, x])
        i, step = 0, self.nper // 2
        while len(x) - i >= self.nper:
            F = np.fft.rfft((x[i:i + self.nper] @ self.dirs.T).T * self.win)
            self.power += np.abs(F) ** 2
            self.sum += F
            self.n += 1
            i += step
        self.tail = x[i:].copy()

    @property
    def seconds(self):
        return self.last - self.first if self.count else 0.0

    def result(self):
        """(frequencies, power spectral density), or (None, None)."""
        if self.count < 10 or not self.n or self.seconds <= 0:
            return None, None
        fs = (self.count - 1) / max(self.seconds, 1e-9)
        m = (self.dirs @ (self.total / self.count))[:, None]
        P = (self.power - 2 * m * np.real(self.sum * np.conj(self.W))
             + self.n * m * m * np.abs(self.W) ** 2).sum(axis=0)
        P = np.maximum(P, 0.) / (fs * np.sum(self.win ** 2) * self.n)
        P[1:-1] *= 2
        return np.fft.rfftfreq(self.nper, 1 / fs), P


def top_peaks(f, P, fmin=5.0, fmax=None, n=3, sep_hz=8.0, rel=0.1):
    m = (f >= fmin) & (f <= (fmax or f[-1]))
    idx = np.where(m)[0]
    if len(idx) < 3:
        return []
    p = P[idx]
    floor = rel * float(p.max())
    cand = [i for i in range(1, len(p) - 1)
            if p[i] >= p[i - 1] and p[i] >= p[i + 1] and p[i] >= floor]
    cand.sort(key=lambda i: -p[i])
    out = []
    for i in cand:
        fi = float(f[idx[i]])
        if all(abs(fi - o[0]) > sep_hz for o in out):
            out.append((fi, float(p[i])))
        if len(out) >= n:
            break
    return out


class LiveView:
    AVERAGE = {"fast": 0.5, "balanced": 1.5, "smooth": 4.0}

    def __init__(self, svc):
        self.svc = svc
        self.stream = None
        self.peak = {}
        self.spec_cols = {}
        self.col_t = {}
        self.lock = threading.Lock()
        self.last_ask = 0.0

    def start(self, chips):
        with self.lock:
            self.stop_locked()
            st = Stream(self.svc.socket_path(), chips)
            st.start()
            self.stream = st
            self.peak = {}
            self.spec_cols = {c: collections.deque(maxlen=240) for c in chips}
            self.col_t = {c: None for c in chips}
            self.last_ask = time.time()

    def stop_locked(self):
        if self.stream is not None:
            self.stream.stop()
            self.stream = None

    def stop(self):
        with self.lock:
            self.stop_locked()

    def reset_peak(self):
        with self.lock:
            self.peak = {}

    def snapshot(self, axis="total", average="balanced", fmax=200.0):
        """Everything the page draws: per chip the spectrum, the peak hold,
        the rate and the spectrogram columns (last 60 s, 4 per second).
        0.44.0: one at a time; two open pages share the peak hold and the
        spectrogram columns."""
        with self.lock:
            return self._snapshot(axis, average, fmax)

    def _snapshot(self, axis, average, fmax):
        self.last_ask = time.time()
        st = self.stream
        if st is None or not st.alive:
            return {"running": False}
        secs = self.AVERAGE.get(average, 1.5)
        out = {"running": True, "chips": {}}
        for chip in st.chips:
            a = st.window(chip, seconds=max(secs, 1.0))
            fs = rate(a)
            f, P = spectrum(a[a[:, 0] >= a[-1, 0] - secs] if len(a) else a,
                            axis=axis) if len(a) else (None, None)
            entry = {"rate": round(fs, 1), "samples": st.count[chip]}
            if f is not None:
                m = f <= fmax
                key = (chip, axis)
                pk = self.peak.get(key)
                if pk is None or len(pk) != int(m.sum()):
                    pk = P[m].copy()
                else:
                    pk = np.maximum(pk, P[m])
                self.peak[key] = pk
                entry.update({"f": np.round(f[m], 2).tolist(),
                              "p": P[m].tolist(), "peak": pk.tolist(),
                              "peaks": top_peaks(f[m], P[m])})
            self._columns(chip, axis, fmax)
            entry["spectrogram"] = {"t": [c[0] for c in self.spec_cols[chip]],
                                    "p": [c[1] for c in self.spec_cols[chip]],
                                    "f_max": fmax}
            out["chips"][chip] = entry
        return out

    def _columns(self, chip, axis, fmax, step=0.25, nper=512):
        st = self.stream
        a = st.window(chip, seconds=12.0)
        if len(a) < nper:
            return
        last = self.col_t.get(chip)
        t_end = a[-1, 0]
        t0 = t_end - 10.0 if last is None else last + step
        t = t0
        while t + step <= t_end:
            seg = a[(a[:, 0] > t + step - nper / max(rate(a), 1)) & (a[:, 0] <= t + step)]
            if len(seg) >= nper // 2:
                f, P = spectrum(seg, nper=min(nper, len(seg) // 2 * 2), axis=axis)
                if f is not None:
                    bins = np.linspace(0, fmax, 101)
                    col = np.interp(bins, f, P)
                    self.spec_cols[chip].append((round(t + step - st.first_time.get(chip, 0), 2),
                                                 [float(v) for v in np.log10(col + 1e-3)]))
            t += step
            self.col_t[chip] = t


class Progress:
    """Draws a running test's frequency profile from the live stream: the
    spectrum of everything recorded since the test's recording began, along
    the test's direction."""

    def __init__(self, svc):
        self.svc = svc
        self.stream = None
        self.rec = None
        self.lock = threading.Lock()

    def update(self, rec):
        """rec: the Klipper part's 'recording' status (None between
        recordings)."""
        with self.lock:
            key = None if not rec else (rec.get("id"), tuple(rec.get("chips") or ()))
            cur = None if not self.rec else (self.rec.get("id"),
                                             tuple(self.rec.get("chips") or ()))
            if key == cur:
                return
            if self.stream is not None:
                self.stream.stop()
                self.stream = None
            self.rec = rec
            if rec and rec.get("chips"):
                try:
                    st = Stream(self.svc.socket_path(), rec["chips"], spectra={
                        c: RunningSpectrum(2048, rec.get("direction"))
                        for c in rec["chips"]})
                    st.start()
                    self.stream = st
                except Exception as e:
                    logging.warning("motioncal service: progress stream: %s", e)

    def snapshot(self):
        rec, st = self.rec, self.stream
        if not rec or st is None:
            return {"recording": None}
        out = {"recording": rec, "chips": {}}
        fmax = float(rec.get("fmax") or 135.0) + 10
        for chip in st.chips:
            with st.lock:
                f, P = st.spectra[chip].result()
                span = st.spectra[chip].seconds
            if f is None:
                continue
            m = (f >= 2) & (f <= fmax)
            # where the sweep is now, from the time since it started
            f_now = None
            if rec.get("hz_per_sec"):
                f_now = min(float(rec.get("fmin", 5)) + span * float(rec["hz_per_sec"]),
                            float(rec.get("fmax", 135)))
            out["chips"][chip] = {"f": np.round(f[m], 2).tolist(), "p": P[m].tolist(),
                                  "f_now": f_now, "seconds": round(span, 1)}
        return out


def pluck(stream, seconds=3.0, fmin=40.0, fmax=400.0):
    """Note of a plucked belt: the strongest peak in the last few seconds on
    each axis. Along the belt the toolhead feels the belt's tension, which
    swings at twice the note; across the belt it feels the note itself. So
    when one axis peaks at about twice another's, the lower one is the note."""
    out = {}
    for chip in stream.chips:
        a = stream.window(chip, seconds=seconds)
        if len(a) < 2048:
            continue
        axes = {}
        for ax in "xyz":
            f, P = spectrum(a, nper=4096 if len(a) >= 4096 else 2048, axis=ax)
            pk = top_peaks(f, P, fmin, fmax, n=2, sep_hz=4.0)
            m = (f >= fmin) & (f <= fmax)
            floor = float(np.median(P[m])) if m.any() else 0.0
            if pk:
                axes[ax] = {"freq": pk[0][0], "level": pk[0][1] / max(floor, 1e-12)}
        if not axes:
            continue
        clear = {k: v for k, v in axes.items() if v["level"] > 8}
        note = None
        if clear:
            best = max(clear.items(), key=lambda kv: kv[1]["level"])
            note = best[1]["freq"]
            for k, v in clear.items():
                if abs(note / max(v["freq"], 1e-9) - 2.0) < 0.06:
                    note = v["freq"]             # the stronger one was 2x the note
        out[chip] = {"axes": axes, "note": note,
                     "clear": bool(clear)}
    return out


# ----------------------------------------------------------- the service
class Service:
    def __init__(self, data_dir, port=None, bind="0.0.0.0", port_fallback=None):
        self.data_dir = os.path.expanduser(data_dir)
        # no port given: the default, moving up past ports other programs use;
        # a port given on the command line is used as is
        self.port_fallback = (port is None) if port_fallback is None else port_fallback
        self.port = DEFAULT_PORT if port is None else port
        self.bind = bind
        self.info = {}
        self.store = rundata.RunStore(self.data_dir, None)
        self.status = {}
        self.status_conn = None
        self.live = LiveView(self)
        self.progress = Progress(self)
        self.pluck_stream = None
        self.lock = threading.Lock()
        self.trend_cache = trends.TrendCache()
        self.started = time.time()
        self.token = secrets.token_hex(16)

    def token_ok(self, given):
        return bool(given) and hmac.compare_digest(str(given), self.token)

    # -- what the Klipper part tells us at its start
    def read_info(self):
        try:
            with open(os.path.join(self.data_dir, INFO_FILE)) as f:
                info = json.load(f)
        except (OSError, ValueError):
            return False
        if info != self.info:
            self.info = info
            self.store = rundata.RunStore(self.data_dir, info.get("config_dir"))
        return True

    def socket_path(self):
        p = self.info.get("apifile")
        if not p:
            raise RuntimeError("Klipper's API socket is not known yet (start "
                               "Klipper with MotionCal 0.30.0 or newer)")
        return p

    # -- status subscription: tells when a test records (progress drawing)
    def watch(self):
        while True:
            try:
                if not self.read_info() or not self.info.get("apifile"):
                    time.sleep(2.0)
                    continue
                conn = KlippyConnection(self.socket_path(), self._on_status,
                                        name="motioncal-status")
                conn.connect()
                try:
                    res = conn.request("objects/subscribe", {
                        "objects": {"motioncal": ["busy", "task", "stage",
                                                  "progress", "recording"]},
                        "response_template": {"key": "motioncal_status"}})
                except BaseException:
                    conn.close()            # 0.44.0 (finding 46)
                    raise
                st = ((res or {}).get("status") or {}).get("motioncal") or {}
                self._apply_status(st)
                self.status_conn = conn
                conn.closed.wait()
            except Exception as e:
                logging.info("motioncal service: Klipper not reachable (%s)", e)
            self.status = {}
            self.progress.update(None)
            time.sleep(2.0)

    def _on_status(self, msg):
        if msg.get("key") != "motioncal_status":
            return
        st = ((msg.get("params") or {}).get("status") or {}).get("motioncal")
        if st:
            self._apply_status(st)

    def _apply_status(self, st):
        self.status.update(st)
        self.progress.update(self.status.get("recording"))

    # -- housekeeping: a live view nobody looks at stops after 30 s
    def janitor(self):
        while True:
            time.sleep(5.0)
            if self.live.stream is not None and time.time() - self.live.last_ask > 30:
                self.live.stop()
            ps = self.pluck_stream
            if ps is not None and time.time() - ps.started > 60:
                ps.stop()
                self.pluck_stream = None

    # -- HTTP
    def handle(self, method, path, query, body):
        if path == "/api/health":
            return {"service": "motioncal", "version": __version__,
                    "klipper": bool(self.status_conn and not self.status_conn.closed.is_set()),
                    "uptime": round(time.time() - self.started, 1),
                    "status": {k: self.status.get(k) for k in ("busy", "task", "stage")},
                    "data_dir": self.data_dir}
        if path == "/api/runs":
            return self.store.list()
        if path == "/api/run":
            rid = (query.get("run") or [""])[0]
            if not rundata.is_run_id(rid):
                raise ValueError("bad run id")
            out = self.store.read(rid)
            if out is None:
                raise KeyError("run %s not found" % rid)
            return out
        if path == "/api/compare" and method == "POST":
            b, a = body.get("before", ""), body.get("after", "")
            if not (rundata.is_run_id(b) and rundata.is_run_id(a)):
                raise ValueError("bad run id")
            return self.store.compare(b, a)
        if path == "/api/trends":
            return self.trend_cache.get(self.store)
        if path == "/api/progress":
            return self.progress.snapshot()
        if path == "/api/live/start" and method == "POST":
            chips = [c for c in _chips(body) if isinstance(c, str)][:4]
            if not chips:
                raise ValueError("no sensor chosen")
            self.live.start(chips)
            return {"running": True, "chips": chips}
        if path == "/api/live/stop" and method == "POST":
            self.live.stop()
            return {"running": False}
        if path == "/api/live/reset_peak" and method == "POST":
            self.live.reset_peak()
            return {"ok": True}
        if path == "/api/live":
            q = lambda k, d: (query.get(k) or [d])[0]
            axis = q("axis", "total")
            if axis not in ("x", "y", "z", "total"):
                raise ValueError("axis must be x, y, z or total")
            try:
                fmax = float(q("fmax", "200"))
            except ValueError:
                fmax = float("nan")
            if not fmax > 0.:
                raise ValueError("fmax must be a number above 0")
            return rundata.plain(self.live.snapshot(
                axis, q("average", "balanced"), min(fmax, 1500.0)))
        if path == "/api/pluck/start" and method == "POST":
            chips = [c for c in _chips(body) if isinstance(c, str)][:2]
            if not chips:
                raise ValueError("no sensor chosen")
            if self.pluck_stream is not None:
                self.pluck_stream.stop()
                self.pluck_stream = None
            st = Stream(self.socket_path(), chips, keep=8.0)
            st.start()
            self.pluck_stream = st
            return {"listening": chips}
        if path == "/api/pluck":
            st = self.pluck_stream
            if st is None:
                return {"listening": False}
            return {"listening": True, "seconds": round(time.time() - st.started, 1),
                    "result": pluck(st)}
        if path.startswith("/api/tower/"):
            # the shaper comparison tower: slicing and writing the print file
            from . import tower_print
            return tower_print.service_handle(self, method, path, query, body)
        raise KeyError("no such endpoint: %s" % path)

    def serve(self):
        svc = self

        class Handler(BaseHTTPRequestHandler):
            server_version = "MotionCal/" + __version__
            # 0.44.0: a silent connection is dropped (finding 50)
            timeout = IDLE_TIMEOUT

            def log_message(self, fmt, *args):
                logging.debug("motioncal service: " + fmt, *args)

            def _send(self, code, obj):
                data = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self._cors()
                self.send_header("Access-Control-Allow-Headers",
                                 "Content-Type, " + TOKEN_HEADER)
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _cors(self):
                """Which pages may read the answer: 0.44.0, only a page served
                from this same machine (the Origin's host name is the one the
                request was sent to), on every endpoint (finding 49)."""
                origin = same_host(self.headers.get("Origin"),
                                   self.headers.get("Host"))
                if origin:
                    self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Vary", "Origin")

            def do_OPTIONS(self):
                self.send_response(204)
                self._cors()
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                self.send_header("Access-Control-Allow-Headers",
                                 "Content-Type, " + TOKEN_HEADER)
                # every page request carries the key, so each is asked
                # about first: let the browser keep the answer 10 minutes
                self.send_header("Access-Control-Max-Age", "600")
                self.send_header("Content-Length", "0")
                self.end_headers()

            def _do(self, method):
                u = urlparse(self.path)
                body = {}
                # 0.44.0: the key on every POST and on the print-file
                # endpoints (findings 47, 49)
                if (method == "POST" or u.path.startswith("/api/tower/")) \
                        and not svc.token_ok(self.headers.get(TOKEN_HEADER)):
                    if method == "POST":
                        self.close_connection = True    # the body is not read
                    return self._send(403, BAD_TOKEN)
                if u.path.startswith("/api/tower/"):
                    # the shaper tower's endpoints write a print file: JSON only
                    # (a browser then asks first), and no page of another site
                    from . import tower_print
                    if self.headers.get("Origin") and not tower_print.allowed_origin(
                            self.headers.get("Origin"), self.headers.get("Host")):
                        return self._send(403, {"error": "only the MotionCal "
                                                "dashboard of this printer may use this"})
                    if method == "POST" and not tower_print.is_json(
                            self.headers.get("Content-Type")):
                        return self._send(415, {"error": "send JSON "
                                                "(Content-Type: application/json)"})
                if method == "POST":
                    # 0.44.0: a length that is no whole number, negative or
                    # too large is refused before anything is read (finding 48)
                    raw = str(self.headers.get("Content-Length") or "0")
                    if not re.fullmatch(r"\d{1,7}", raw):
                        self.close_connection = True
                        if re.fullmatch(r"-?\d+", raw):   # negative or too long
                            return self._send(413, {"error": "request too large"})
                        return self._send(400, {"error": "bad Content-Length"})
                    n = int(raw)
                    if n < 0 or n > MAX_BODY:
                        self.close_connection = True
                        return self._send(413, {"error": "request too large"})
                    try:
                        body = json.loads(self.rfile.read(n) or b"{}")
                    except ValueError:
                        return self._send(400, {"error": "bad JSON"})
                    if not isinstance(body, dict):
                        return self._send(400, {"error": "send a JSON object"})
                try:
                    self._send(200, svc.handle(method, u.path, parse_qs(u.query), body))
                except KeyError as e:
                    self._send(404, {"error": str(e).strip("'")})
                except ValueError as e:
                    self._send(400, {"error": str(e)})
                except Exception as e:
                    logging.exception("motioncal service: %s", u.path)
                    self._send(500, {"error": str(e) or type(e).__name__})

            def do_GET(self):
                self._do("GET")

            def do_POST(self):
                self._do("POST")

        first, last_err = self.port, None
        for port in range(first, first + (PORT_TRIES if self.port_fallback else 1)):
            try:
                httpd = ThreadingHTTPServer((self.bind, port), Handler)
            except OSError as e:
                if e.errno != errno.EADDRINUSE:
                    raise
                logging.warning("motioncal service: port %d is used by another "
                                "program, trying the next", port)
                last_err = e
                continue
            httpd.daemon_threads = True
            self.port = port
            self.write_port_file()
            return httpd
        raise OSError(last_err.errno, "ports %d-%d are all in use by other programs; "
                      "start with --port N" % (first, port)) from last_err

    def write_port_file(self):
        """The dashboard reads this (through Moonraker) to find the service."""
        path = os.path.join(self.data_dir, PORT_FILE)
        try:
            os.makedirs(self.data_dir, exist_ok=True)
            tmp = path + ".tmp"
            with open(tmp, "w") as f:
                json.dump({"port": self.port, "version": __version__,
                           "pid": os.getpid(), "started": time.time(),
                           "token": self.token}, f)
            os.replace(tmp, path)
        except OSError:
            logging.exception("motioncal service: writing %s failed", path)

    def run(self):
        threading.Thread(target=self.watch, name="motioncal-watch", daemon=True).start()
        threading.Thread(target=self.janitor, name="motioncal-janitor", daemon=True).start()
        httpd = self.serve()
        logging.info("motioncal service %s on %s:%d, data %s", __version__,
                     self.bind, self.port, self.data_dir)
        httpd.serve_forever()


def main(argv=None):
    ap = argparse.ArgumentParser(description="MotionCal service")
    ap.add_argument("--data", default=DEFAULT_DATA, help="MotionCal data folder")
    ap.add_argument("--port", type=int, default=None,
                    help="port (default %d, or the next free one)" % DEFAULT_PORT)
    ap.add_argument("--bind", default="0.0.0.0",
                    help="address to listen on (127.0.0.1: this computer only)")
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if a.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    try:
        os.nice(5)
    except OSError:
        pass
    Service(a.data, a.port, a.bind).run()


if __name__ == "__main__":
    main()
