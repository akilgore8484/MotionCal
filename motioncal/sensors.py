"""Sensor check: is an accelerometer answering, and what can its data carry.

Judged from a short recording with the printer still. Two separate
questions are answered: is the sensor connected (`ok`), and is what it sends
complete (`lost`). No Klipper imports.
"""
import time
import weakref

import numpy as np

from . import memory
from .analysis import checks
from .analysis.orders import FMAX_FRACTION

MIN_SAMPLES = 100
MIN_DURATION = 0.6      # of the time asked for; less = the recording was cut
GAP_FACTOR = checks.GAP_FACTOR      # 1.5 sample periods: a sample is missing
SERIOUS_LOSS = checks.SERIOUS_LOSS  # more than 1 in 1000 missing: a fault
GRAVITY_FINE = 0.05     # within 5 % of 1 g: nothing to say
GRAVITY_BAD = 0.25      # beyond 25 %: the readings are wrong, not just offset


SAMPLES_AT_ONCE = 5000


def samples_array(raw):
    """Accelerometer samples (a list of (time, x, y, z, ...)) as an n x 4
    array. Built a few thousand at a time with a pause in between: turning
    400,000 samples into an array in one call holds Python's interpreter
    lock throughout (about 1.2 s on a Pi 4, seen in run 20261220-204400), so
    Klipper's main loop could not run even with this in a worker thread."""
    n = len(raw) if raw else 0
    out = np.empty((n, 4), dtype=float)
    for i in range(0, n, SAMPLES_AT_ONCE):
        part = raw[i:i + SAMPLES_AT_ONCE]
        out[i:i + len(part)] = [tuple(x)[:4] for x in part]
        time.sleep(0)               # let other threads have the interpreter
    return out


# -- recordings kept small (0.42.2) -------------------------------------------
# Klipper's accelerometer client keeps every sample as a tuple of four Python
# numbers: two sensors over a 131 s sweep came to 180 MB, more than a 1 GB
# board can spare. MotionCal has its own clients keep each batch as an array
# instead (28 MB, the same numbers). Packing one batch of 320 samples takes
# under 0.1 ms on Klipper's main loop, some ten times a second.
_started = weakref.WeakSet()    # MotionCal's own clients, until end_clients
_held = []                      # the same, for clients a weak set cannot hold
_done = weakref.WeakSet()       # clients finished by finish_client


def _packed(msg):
    """The batch message with its samples as an n x 4 array. The message
    itself is not changed: other clients of the sensor (the live view) are
    handed the same one. Anything that is not a batch of four numbers per
    sample comes back as it is."""
    try:
        data = msg["data"]
        if isinstance(data, (list, tuple)) and len(data):
            a = np.array(data, dtype=float)
            if a.ndim == 2 and a.shape[1] == 4:
                return dict(msg, data=a)
    except Exception:
        pass
    return msg


class PackedBatches(list):
    """The list a client collects its batches in; packs each as it comes."""

    def append(self, msg):
        list.append(self, _packed(msg))

    # Klipper's clients add one batch at a time. The Beacon's adds a list of
    # them (0.42.3): until then its recordings stayed unpacked.
    def extend(self, msgs):
        for m in msgs:
            self.append(m)

    def __iadd__(self, msgs):
        self.extend(msgs)
        return self

    def insert(self, i, msg):
        list.insert(self, i, _packed(msg))

    def let_go(self):
        """Drop the samples once they are read. The first and the last of
        each batch stay, and the driver's counters: `counted` needs them."""
        for i, m in enumerate(self):
            d = m.get("data") if isinstance(m, dict) else None
            if isinstance(d, np.ndarray) and len(d) > 2:
                self[i] = dict(m, data=d[[0, -1]])


def _track(client):
    try:
        _started.add(client)
    except TypeError:               # an object a weak reference cannot hold
        _held.append(client)


def start_client(obj):
    """Start a recording of accelerometer `obj` for a test. A client that
    collects its batches some other way (another plugin's sensor, an older
    Klipper) is left as it is. 0.44.1: the client is tracked as soon as it
    exists, before anything else can fail, so end_clients finishes it
    whatever happens next."""
    client = obj.start_internal_client()
    _track(client)
    try:
        msgs = getattr(client, "msgs", None)
        if type(msgs) is list:
            packed = PackedBatches()
            for m in msgs:
                packed.append(m)
            client.msgs = packed
    except Exception:
        pass                    # it records all the same
    return client


def finish_client(client):
    """Stop one of MotionCal's clients recording and let go of what it
    holds. Only once: a client already finished here is left alone."""
    try:
        if client in _done:
            return
    except TypeError:               # (an object that cannot be hashed)
        pass
    try:
        client.is_finished = True
    except Exception:
        pass
    try:
        msgs = getattr(client, "msgs", None)
        if isinstance(msgs, list):
            del msgs[:]
        elif msgs is not None and hasattr(msgs, "clear"):
            msgs.clear()
    except Exception:
        pass
    try:
        _done.add(client)
    except TypeError:
        pass
    try:
        _started.discard(client)
    except TypeError:
        pass
    if any(c is client for c in _held):
        _held[:] = [c for c in _held if c is not client]


def start_clients(chips):
    """start_client for every (name, chip): [(name, client)]. When a later
    chip fails to start, the clients already started are finished, each
    once, before the error goes on."""
    out = []
    try:
        for n, o in chips:
            out.append((n, start_client(o)))
    except BaseException:
        for _, c in out:
            finish_client(c)
        raise
    return out


def end_clients():
    """After a test, however it ended: no client of MotionCal goes on
    recording. One left open by a Stop in the middle of a recording took
    every batch for another 1000 s (Klipper's own limit)."""
    for client in list(_started) + list(_held):
        finish_client(client)
    _started.clear()
    del _held[:]


def take_samples(client):
    """`read_samples` for the one time a test reads its recording: what the
    client held is dropped afterwards. In a worker thread (offload)."""
    out = read_samples(client)
    msgs = getattr(client, "msgs", None)
    if isinstance(msgs, PackedBatches):
        msgs.let_go()
        if len(out) > 50000:        # 1.6 MB and more: worth handing back
            memory.give_back()
    return out


def read_samples(client):
    """A finished recording as an n x 4 array (time, x, y, z).

    0.42.0: read batch by batch from what the client collected. Asking the
    client for its samples (get_samples) makes one small object of every
    sample first, several hundred thousand of them: slow in itself, and it
    sets off Python's memory clean-up, which stops every thread, Klipper's
    main loop included. The same samples as get_samples: those between the
    client's start and end of the recording. A client that keeps its batches
    in another way is asked for its samples as before.
    Call it in a worker thread (offload): it takes a while."""
    msgs = getattr(client, "msgs", None)
    t0 = getattr(client, "request_start_time", None)
    t1 = getattr(client, "request_end_time", None)
    if not isinstance(msgs, list) or not msgs or t0 is None or t1 is None:
        return samples_array(client.get_samples())
    parts = []
    try:
        for i, m in enumerate(list(msgs)):
            data = m["data"]
            if len(data):
                a = data if isinstance(data, np.ndarray) else \
                    np.array([x[:4] for x in data], dtype=float)
                late = np.flatnonzero(a[:, 0] > t1)
                if len(late):
                    a = a[:late[0]]
                keep = a[:, 0] >= t0
                parts.append(a if keep.all() else a[keep])
            if i % 20 == 19:
                time.sleep(0)       # let other threads have the interpreter
    except (KeyError, TypeError, ValueError, IndexError):
        return samples_array(client.get_samples())
    return np.concatenate(parts) if parts else np.zeros((0, 4))


def counters(client):
    """(errors, overflows) the chip's driver counted during a recording, from
    the batches Klipper's accelerometer client collected; None where the
    driver does not report them. Timestamps cannot show a dropped sample
    reliably (Klipper spaces the samples of a batch evenly), these can."""
    out = []
    msgs = getattr(client, "msgs", None)
    for key in ("errors", "overflows"):
        vals = []
        for m in msgs or []:
            v = m.get(key) if isinstance(m, dict) else None
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                vals.append(v)
        # counted up over the recording by some drivers, per batch by others:
        # the largest value is the total in the first case and a floor in the
        # second, and in both it is zero only when nothing was lost
        out.append(int(max(vals)) if vals else None)
    return tuple(out)


def judge(t, xyz, seconds, errors=None, overflows=None):
    """-> dict for one sensor. `ok`: it answered with data that can be used.
    `lost`: evidence that samples went missing (None when there is none)."""
    t = np.asarray(t, float).ravel()
    xyz = np.asarray(xyz, float)
    n = len(t)
    if n < MIN_SAMPLES:
        return {"ok": False, "samples": int(n),
                "error": "it is configured but sent %d samples in %.1f s: check "
                         "its cable and power" % (n, seconds)}
    bad_t = int(np.count_nonzero(~np.isfinite(t)))
    bad_v = int(np.count_nonzero(~np.isfinite(xyz).all(axis=1)))
    if bad_t or bad_v:
        return {"ok": False, "samples": int(n),
                "error": "%d of %d readings are not numbers: the data is "
                         "corrupted" % (max(bad_t, bad_v), n)}
    dt = np.diff(t)
    back = int(np.count_nonzero(dt <= 0.))
    if back:
        return {"ok": False, "samples": int(n),
                "error": "its time stamps repeat or run backwards (%d times): "
                         "the data cannot be placed in time" % back}
    span = float(t[-1] - t[0])
    if span < MIN_DURATION * seconds:
        return {"ok": False, "samples": int(n), "duration_s": span,
                "error": "it recorded %.2f s of the %.1f s asked for: the "
                         "connection drops out" % (span, seconds)}
    st = checks.stationary(t, xyz)
    rate = st["rate"]
    period = float(np.median(dt))
    missing = int(np.sum(np.round(dt[dt > GAP_FACTOR * period] / period) - 1))
    lost = {}
    if missing:
        lost["missing"] = missing
    if errors:
        lost["errors"] = int(errors)
    if overflows:
        lost["overflows"] = int(overflows)
    # A sample dropped now and then is worth stating and does not disturb a
    # measurement (seen on real probes: about 1 in 30000). The chip's own
    # counters, or more than 1 in 1000 missing, mean the link is failing.
    serious = bool(errors or overflows
                   or missing > SERIOUS_LOSS * (n + missing))
    g = st["gravity"]
    off = g / checks.GRAVITY - 1.0
    out = {"ok": True, "samples": st["samples"], "rate": rate,
           "duration_s": span, "usable_hz": FMAX_FRACTION * rate,
           "max_gap_ms": st["max_gap_ms"], "lost": lost or None,
           "gaps": serious, "lost_minor": bool(lost) and not serious,
           "counters": errors is not None or overflows is not None,
           "noise_rms": st["noise_rms"], "gravity": g,
           "gravity_off": float(off),
           "gravity_state": ("ok" if abs(off) <= GRAVITY_FINE else
                             "off" if abs(off) <= GRAVITY_BAD else "bad"),
           "gravity_ok": bool(abs(off) <= GRAVITY_BAD),
           "vertical_axis": st["vertical_axis"]}
    if float(np.max(np.ptp(xyz, axis=0))) < 1e-6:
        out.update(ok=False, error="it answers, but every reading is the same "
                                   "value: the chip is not measuring")
    return out


def lost_text(lost):
    parts = []
    if lost.get("missing"):
        parts.append("about %d sample%s missing by the time stamps"
                     % (lost["missing"], "" if lost["missing"] == 1 else "s"))
    if lost.get("overflows"):
        parts.append("%d buffer overflows" % lost["overflows"])
    if lost.get("errors"):
        parts.append("%d read errors" % lost["errors"])
    return ", ".join(parts)


# -- lost samples in a sweep recording (0.41.0) ------------------------------------
# A sweep is judged by the same rule as the still check above (more than 1
# sample in 1000 missing is serious), with two differences that the numbers
# call for (development notes 0.41.0, GAPS):
#   * what is missing is also counted against the recording's own clock,
#     because a chip whose buffer ran over leaves no step in the time stamps;
#   * the driver's counters do not make a sweep serious by themselves. In a
#     still check of 1.5 s any count means a failing link. In a sweep of two
#     minutes a read error is one sample of 400 000 (it shows as a step and
#     is counted with the others), and "overflows" is the board's count of
#     *possible* overflows (the chip's buffer was nearly full when read),
#     which says nothing about how many samples went; the count against the
#     clock does. The counters are kept in the facts and named in the text.
SOLID_SHARE = 0.5       # of a stretch missing: nothing usable was recorded there
BAND_MIN_S = 0.25       # shortest stretch named as a band of the sweep; about
#                         half of one window of the spectrum (MotionCal's own
#                         choice: shorter ones are still partly covered)
CARE = ("samples were lost in this recording; read the result with care, "
        "check the sensor's cable and the host's load")
# Many buffer overflows counted by the driver: a caution, never a reason to
# record again (review of 0.41.0, development notes 0.41.0, GAPS2). A chip buffer
# that runs over again and again leaves nothing in the time stamps (they
# follow the samples that did arrive), so the driver's count is then the
# only witness. The count is of *possible* overflows and does not say how
# many samples went. The rule is MotionCal's own choice, not measured on a
# real overflowing sensor: each count is taken as 16 samples (on a stand-in
# board driven through the firmware's own time-stamping code, a board that
# did not read the chip for 20, 25 or 30 ms cost 16.5, 24.5 and 32.5
# samples per count; one that stalled for 12 or 15 ms every 100 ms cost 4
# to 9 per count, with 2540 counts), and the caution is given when that is
# more than 1 sample in 1000 of the recording: 27 counts or more in a
# 131 s sweep at 3200 samples a second. What the rule cannot do: on the
# same stand-in a single 20 ms overrun (2 counts, 33 samples) that fell on
# a resonance moved that peak by 1.6 Hz, and a count of 2 says nothing.
OVERFLOW_SAMPLES = 16
# Worked out for the ADXL345. A LIS2DW counts reads that find its overrun
# flag set, an MPU9250 or ICM20948 one at most per status query.
OVERFLOW_ONE = 2        # what one overrun counts (the chip's buffer read at
#                         32 and then at 31 of 32): never a caution alone


def many_overflows(overflows, samples):
    """True when the driver's overflow count for a recording of `samples`
    is large enough for the caution (see OVERFLOW_SAMPLES)."""
    try:
        n = int(overflows or 0)
    except (TypeError, ValueError):
        return False
    return bool(n > OVERFLOW_ONE
                and n * OVERFLOW_SAMPLES > SERIOUS_LOSS * samples)


def counted(client, t0=None, t1=None):
    """(errors, overflows) the driver counted while this recording ran
    (between sample times t0 and t1 when given); None where the driver does
    not report them. Some drivers count up from the start of measuring,
    which can be before this recording; others report each batch's own
    count. A counter that never falls is taken as the first kind and its
    rise is used, otherwise the batches are added up."""
    out = []
    msgs = getattr(client, "msgs", None) or []
    for key in ("errors", "overflows"):
        before, vals = None, []
        for m in msgs:
            if not isinstance(m, dict):
                continue
            v = m.get(key)
            if not isinstance(v, (int, float)) or isinstance(v, bool):
                continue
            data = m.get("data")
            has = len(data) > 0 if isinstance(data, np.ndarray) else data
            try:
                if t1 is not None and has and data[0][0] > t1:
                    continue
                if t0 is not None and has and data[-1][0] < t0:
                    before = v          # the count just before the recording
                    continue
            except (TypeError, IndexError):
                pass
            vals.append(v)
        if not vals:
            out.append(None)
            continue
        seq = ([before] if before is not None else []) + vals
        if all(b >= a for a, b in zip(seq, seq[1:])):
            # counted up: only the rise belongs to this recording
            out.append(int(vals[-1] - seq[0]))
        else:
            out.append(int(sum(vals)))
    return tuple(out)


def sweep_loss(t, window=None, fmin=None, hz_per_sec=None, fmax=None,
               errors=None, overflows=None):
    """What one sweep recording lost, from its time stamps; None when
    nothing is missing. Cheap (some tens of ms for 400 000 samples) and free of
    Klipper, so the test can ask right after recording, in a worker thread,
    and the analysis asks the same of any stored recording.

    t: sample times. window: [start, end] of the sweep in the same clock
    (recordings from 0.23.0 on); only that part is judged. fmin,
    hz_per_sec, fmax: the sweep, to name the frequencies that were being
    excited while samples went missing.

    Result (all plain numbers):
      samples   recorded inside the sweep
      lost      samples missing (steps in the time stamps, a late start or
                early end, and what the count against the clock adds)
      lost_s, lost_pct   the same as time and as a share of the sweep;
                lost_pct is also how far every frequency would read low if
                the gap were not taken out of the rate
      steps, longest_ms   how many steps, and the longest
      hidden    samples lost without a step (the chip's buffer ran over)
      serious   more than 1 in 1000 lost
      gaps      [{from_s, to_s, samples, solid, from_hz, to_hz}] counted
                from the start of the sweep: steps less than a second apart
                taken together, the largest dozen; solid: more than half of
                the stretch is missing; the frequencies only when the sweep
                is known
      more      stretches not listed
      slow      [{from_s, to_s, from_hz, to_hz}] where a hidden loss sits
      errors, overflows   the driver's counters, when it counted any
      many_overflows   True (else absent) when the overflow count is large
                enough for a caution (`many_overflows`); it does not make
                the loss serious
      text      the same in a sentence
    """
    t = np.asarray(t, float).ravel()
    start, tm = None, None
    if window and len(t):
        start = float(window[0])
        keep = (t >= start) & (t <= float(window[1]))
        if keep.sum() >= 1000:
            t = t[keep]
        else:
            # Under 1000 samples inside the sweep. Either the sensor
            # stopped (or started) there, and then nearly all of the sweep
            # is missing; or this recording cannot be judged by its window
            # (a slow sensor's short sweep, another clock) and is judged
            # whole, as before the sweep's start was stored.
            tm = _hardly_recorded(t, keep, window)
            if tm is None:
                start = None
            else:
                t = t[keep] if keep.any() else np.array([start, start])
    if tm is None:
        tm = checks.timing(t)
    if tm is None:
        return None
    period = tm["period_s"]
    t0 = start if start is not None else float(t[0])
    stretches = [[a + float(t[0]) - t0, b + float(t[0]) - t0, k]
                 for a, b, k in tm["stretches"]]
    n_lost, hidden = checks.lost(tm)
    if start is not None:
        # the recording should cover the whole sweep
        head = float(t[0]) - start
        tail = float(window[1]) - float(t[-1])
        if head > 2. * period:
            k = int(round(head / period))
            stretches.insert(0, [0., head, k])
            n_lost += k
        if tail > 2. * period:
            k = int(round(tail / period))
            stretches.append([float(t[-1]) - start,
                              float(window[1]) - start, k])
            n_lost += k
    errors = int(errors) if errors else 0
    overflows = int(overflows) if overflows else 0
    if not n_lost and not errors and not overflows:
        return None

    def hz(s):
        if start is None or not fmin or not hz_per_sec:
            return None
        f = float(fmin) + float(hz_per_sec) * s
        return round(min(f, float(fmax)) if fmax else f, 1)

    gaps = []
    for a, b, k in stretches:
        g = {"from_s": round(a, 3), "to_s": round(b, 3), "samples": int(k),
             "solid": bool(k * period >= SOLID_SHARE * (b - a))}
        if hz(a) is not None:
            g.update(from_hz=hz(a), to_hz=hz(b))
        gaps.append(g)
    slow = []
    for a, b in tm["slow"] if hidden else []:
        a, b = a + float(t[0]) - t0, b + float(t[0]) - t0
        g = {"from_s": round(a, 2), "to_s": round(b, 2)}
        if hz(a) is not None:
            g.update(from_hz=hz(a), to_hz=hz(b))
        slow.append(g)
    total = tm["samples"] + n_lost
    out = {"samples": tm["samples"], "lost": int(n_lost),
           "lost_s": round(n_lost * period, 4),
           "lost_pct": round(100. * n_lost / total, 3),
           "steps": tm["steps"],
           "longest_ms": round(1000. * max([tm["longest_s"]] + [
               g["to_s"] - g["from_s"] for g in gaps if g["solid"]]), 2),
           "hidden": int(hidden),
           "serious": bool(n_lost > SERIOUS_LOSS * total),
           "rate": round(tm["rate"], 3), "gaps": gaps,
           "more": int(tm.get("stretches_more") or 0), "slow": slow}
    if errors:
        out["errors"] = errors
    if overflows:
        out["overflows"] = overflows
        if many_overflows(overflows, total):
            out["many_overflows"] = True
    out["text"] = loss_text(out)
    return out


def _hardly_recorded(t, keep, window):
    """A recording with under 1000 samples inside its sweep: when that is
    less than half of what the sweep should hold at the recording's own
    rate, the sensor stopped sending soon after the sweep began (or began
    only near its end). Returns the facts `sweep_loss` goes on with, in the
    shape of `checks.timing`; None when the recording does not lie at the
    window at all (another clock) or holds what it should (a slow sensor's
    short sweep), and is to be judged whole.

    Found by the review of 0.41.0: a sensor that stopped between about 0.06
    and 0.31 s into a sweep left over 1000 samples in all (the 0.25 s
    recorded before the sweep) and under 1000 inside it, and was judged by
    the quiet lead-in alone: "nothing lost"."""
    tm = checks.timing(t)
    if tm is None:
        return None
    w0, w1 = float(window[0]), float(window[1])
    period = tm["period_s"]
    expected = (w1 - w0) / period
    inside = int(keep.sum())
    # the same clock: the recording starts before the sweep ends and ends
    # no more than a few seconds before the sweep starts
    if not (float(t[0]) <= w1 and float(t[-1]) >= w0 - 5.):
        return None
    if expected < 200. or inside >= 0.5 * expected:
        return None
    return {"samples": inside, "span_s": 0., "period_s": period,
            "rate": 1. / period, "steps": 0, "missing": 0, "short": None,
            "typical_rate": None, "gaps": [], "longest_s": 0.,
            "stretches": [], "slow": []}


def _span(g):
    if g.get("from_hz") is not None:
        if round(g["to_hz"]) - round(g["from_hz"]) < 1:
            return "at about %.0f Hz" % g["from_hz"]
        return "between about %.0f and %.0f Hz" % (g["from_hz"], g["to_hz"])
    return "from %.1f to %.1f s into the recording" % (g["from_s"], g["to_s"])


def _n(k):
    """12 345 samples: about 12 300."""
    k = int(k)
    if k < 1000:
        return "%d" % k
    digits = len(str(k)) - 3
    return "about %d" % (round(k, -digits))


def loss_text(loss):
    """What a sweep recording lost, in one plain sentence (no full stop)."""
    if not loss:
        return ""
    k = loss.get("lost") or 0
    parts = []
    if k:
        pct, sec = loss["lost_pct"], loss["lost_s"]
        parts.append("%s sample%s missing, %s or %s of the sweep" % (
            _n(k), " is" if k == 1 else "s are",
            "%.1f s" % sec if sec >= 0.95 else
            "%.0f ms" % (1000. * sec) if sec >= 0.0095 else
            "%.1f ms" % (1000. * sec),
            "%.1f %%" % pct if pct >= 0.095 else "less than 0.1 %"))
        solid = _bands(loss, hz=False)
        if solid:
            parts.append("nothing was recorded " + ", ".join(
                _span(g) for g in solid[:3]) + (
                    " and in %d more stretches" % (len(solid) - 3)
                    if len(solid) > 3 else ""))
        rest = (loss.get("steps") or 0) - len(solid)
        if rest > 0 and solid:
            parts.append("%d short gap%s elsewhere" % (rest, "" if rest == 1
                                                       else "s"))
        elif rest > 1:
            parts.append("in %d places over the sweep, the longest %.0f ms"
                         % (rest, loss.get("longest_ms") or 0.))
        if loss.get("hidden"):
            where = loss.get("slow") or []
            parts.append("%s left no gap in the time stamps (the sensor's "
                         "own buffer ran over%s)" % (
                             _n(loss["hidden"]) + " of them"
                             if loss["hidden"] < k else "they",
                             ", " + _span(where[0]) if where else ""))
    cnt = []
    if loss.get("overflows"):
        cnt.append("%d possible buffer overflow%s" % (
            loss["overflows"], "" if loss["overflows"] == 1 else "s"))
    if loss.get("errors"):
        cnt.append("%d read error%s" % (loss["errors"],
                                        "" if loss["errors"] == 1 else "s"))
    if cnt:
        parts.append("the sensor's driver counted " + " and ".join(cnt))
    return "; ".join(parts)


def _bands(loss, hz=True):
    """The stretches of a loss in which nothing usable was recorded and
    which are long enough to name (with hz: only those whose frequencies
    are known)."""
    return [g for g in (loss or {}).get("gaps") or []
            if g.get("solid") and g["to_s"] - g["from_s"] >= BAND_MIN_S
            and (not hz or g.get("from_hz") is not None)]


def better(first, second):
    """Which of two recordings of the same sweep to keep: 1 or 2. The first
    when it lost nothing serious; otherwise the one that lost less (the
    second when they are level: it is the newer one)."""
    if not first or not first.get("serious"):
        return 1
    if not second:
        return 2
    return 2 if second.get("lost", 0) <= first.get("lost", 0) else 1


def _cap(text):
    return text[:1].upper() + text[1:]


def capture_note(cap, label=None):
    """The plain line for the page, the report and the summary about how a
    sweep was recorded; None when there is nothing to say (recorded once,
    nothing serious lost).

    cap: {"repeated": the sweep was recorded twice in the run,
          "kept": 1 or 2, which recording is the one stored and analysed,
          "other": what the recording that was not kept lost (`sweep_loss`),
          "lost": what the kept recording lost, or None,
          "not_repeated": why a serious loss was not followed by a second
                          recording (a sentence), when that happened,
          "with": [sensors] whose first recording lost samples, in the
                  capture of a sensor whose own first recording was fine
                  and whose second is used all the same, so that every
                  sensor is analysed from the same sweep}
    label: said in front ("belt A, run 2") where a result has several
    recordings."""
    if not cap:
        return None
    lost = cap.get("lost")
    bad = bool(lost and lost.get("serious"))
    who = "%s: " % label if label else ""
    other = cap.get("other")
    if cap.get("repeated") and not bad and cap.get("with"):
        # this sensor's first recording was fine; another sensor's was not
        return _cap("%sthis sweep was recorded twice because the first "
                    "recording of %s lost samples. The second recording is "
                    "complete for every sensor and is the one used for all "
                    "of them, so the sensors are analysed from the same "
                    "sweep" % (who, " and ".join(
                        str(c) for c in cap["with"])))
    if cap.get("repeated") and not bad:
        return _cap("%sthe first recording of this sweep lost samples (%s), "
                    "so MotionCal recorded the sweep once more. The second "
                    "recording is complete and is the one used" % (
                        who,
                        _short(other) or "how many is not known"))
    if cap.get("repeated"):
        return _cap("%sthis sweep was recorded twice and both recordings "
                    "lost samples. The %s is used, which lost less: %s. The "
                    "other one: %s. %s%s" % (
                        who,
                        "second" if cap.get("kept") == 2 else "first",
                        loss_text(lost), loss_text(other) or "not known",
                        _cap(CARE), _unmeasured(lost)))
    if bad:
        why = cap.get("not_repeated")
        return _cap("%s%s: %s%s. %s" % (
            who, CARE if who else _cap(CARE),
            loss_text(lost), _unmeasured(lost), _cap(why) if why else
            "This sweep was not recorded a second time (MotionCal does "
            "that by itself from 0.41.0 on); run the test again"))
    return None


def _short(loss):
    """A loss in a few words, for inside a sentence."""
    if not loss or not loss.get("lost"):
        return ""
    s = "%.1f %% of it" % loss["lost_pct"] if loss["lost_pct"] >= 0.095 \
        else "%s samples" % _n(loss["lost"])
    solid = _bands(loss, hz=False)
    if solid:
        s += ": nothing was recorded " + ", ".join(_span(g) for g in solid[:2])
        if len(solid) > 2:
            s += " and in %d more stretches" % (len(solid) - 2)
    elif (loss.get("steps") or 0) > 1:
        s += ", in %d places" % loss["steps"]
    return s


def _unmeasured(lost):
    """A sentence on what the loss means for the peaks of the result.

    With a band named: a resonance in it is missing or misread, and a peak
    listed beside it may be the gap's own edge (review of 0.41.0: 2 s lost
    at 58 to 60 Hz left a listed peak at 56.99 Hz, at 64 to 66 Hz one at
    67.78 Hz, on a test signal whose resonance sits at 61.6 Hz). Without a
    band (many short gaps, a loss that left no step, a recording that does
    not carry the sweep's start) the same is said in general: there 20 gaps
    of 0.2 s moved a 118.6 Hz peak to 117.1 Hz and left a small extra peak
    at 7.7 Hz."""
    solid = _bands(lost)
    if not solid:
        if not lost or not lost.get("lost"):
            return ""
        return (". Where samples are missing a peak can read lower or at "
                "another frequency, and a small extra peak can be the edge "
                "of a gap")
    return (". A resonance %s would be missing from this result or read "
            "wrongly, and a peak listed next to %s may be the edge of the "
            "gap, not a resonance" % (
                ", or ".join(_span(g) for g in solid[:3]),
                "that band" if len(solid) == 1 else "one of those bands"))


def overflow_text(loss):
    """The caution about many buffer overflows counted by the driver, as a
    sentence without its advice; "" when the count is small or absent."""
    if not loss or not loss.get("many_overflows"):
        return ""
    return ("the sensor's driver counted %d buffer overflows during this "
            "sweep; samples may be missing that the time stamps cannot "
            "show, and frequencies may read low" % loss["overflows"])


OVERFLOW_CHECK = ("check the sensor's wiring and the host's load, and run "
                  "the Sensor check")


def overflow_note(cap, label=None):
    """The caution line for the page, the report and the summary when the
    driver counted many buffer overflows in the recording that is used;
    None otherwise. A line of its own beside `capture_note`: it is given
    whether or not the time stamps show a loss. It carries the words "read
    the result with care", by which page and report colour a line as a
    warning."""
    text = overflow_text((cap or {}).get("lost"))
    if not text:
        return None
    return _cap("%s%s. That is a reason to read the result with care: %s" % (
        "%s: " % label if label else "", text, OVERFLOW_CHECK))


def gravity_text(r):
    """None when gravity reads as it should."""
    if r.get("gravity_state") in (None, "ok"):
        return None
    pct = "%.0f %% %s" % (abs(100. * r["gravity_off"]),
                          "high" if r["gravity_off"] > 0 else "low")
    if r["gravity_state"] == "off":
        return ("gravity reads %.0f mm/s^2, %s. A constant error of this size "
                "does not change frequencies or before/after comparisons; "
                "absolute amplitudes can be off by up to as much"
                % (r["gravity"], pct))
    return ("gravity reads %.0f mm/s^2, %s: the readings are wrong. Check the "
            "sensor's range setting and that it is the chip Klipper is "
            "configured for" % (r["gravity"], pct))


def sentence(r):
    if not r.get("ok"):
        return "sensor %s: NOT WORKING: %s" % (r["chip"], r.get("error") or "no data")
    s = ("sensor %s: connected, %.0f samples/s; that sampling allows up to "
         "about %.0f Hz" % (r["chip"], r["rate"], r["usable_hz"]))
    if r.get("lost") and r.get("gaps"):
        s += "; DATA LOST (%s)" % lost_text(r["lost"])
    elif r.get("lost"):
        s += ("; %s in %.1f s, too few to affect a measurement"
              % (lost_text(r["lost"]), r["duration_s"]))
    g = gravity_text(r)
    if g:
        s += "; " + g
    return s


def harmonic_speeds(usable_hz, period_mm, harmonics=(1, 2, 4)):
    """Motor speed (mm/s) up to which each motor harmonic stays inside the
    band the sampling allows: harmonic h at speed v sits at h * v / period."""
    if not usable_hz or not period_mm:
        return {}
    return {int(h): usable_hz * period_mm / h for h in harmonics}
