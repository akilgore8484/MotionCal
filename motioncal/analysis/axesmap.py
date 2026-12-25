"""Axes map and capture health, Wobblescope standard (docs/behaviour-spec.md,
B5 and B6).

Axes map: one move along printer X, one along Y, one along Z, each with a
rest before and after. The samples arrive already transformed by the
configured axes_map, so what is found is relative to it, and the suggestion
is composed with the current map.

* The resting reading is measured before and after the move separately and
  removed as a straight line across the move (the toolhead settles at a
  slightly different tilt).
* The acceleration is integrated to velocity; each measured axis' peak is
  capped at what the move could reach (1.5x its commanded peak speed), so a
  segment without motion counts for no more than that.
* Each printer axis maps to the measured axis with the largest peak velocity,
  signed by its direction. Confidence = 1 - second / first, averaged over the
  axes that were measured (not the computed one).
* A move counts as seen (0.41.0) only when its strongest reading is at least
  half the commanded speed (SEEN_SHARE) and at least three times what that
  measured axis' resting noise adds up to over a move that long (SEEN_NOISE;
  `noise_speed`); both are MotionCal's own choice. Until 0.40.3 a tenth of
  the commanded speed was enough, and integrated noise alone reads more than
  that: a sensor that moved with X only, or not at all, could get a map.
* Neither X nor Y seen: "no motion seen". Only one of them: "unable to
  determine". Both without a map, with `reason` and `advice` in plain words.
  Where the noise sets the limit (it is above half the commanded speed) the
  advice is to move faster, because a real move could be missed there.
* Two printer axes on the same measured axis: "unable to determine", no
  suggestion. A Z move that was not seen or is much weaker than the X/Y moves (bed moves in Z) takes Z from gravity when X and Y
  agree with it. A mirror image (determinant -1) is reported, with the same
  map, as a wiring/mounting warning.
* Noise verdict: resting noise RMS against the test acceleration, Fine up to
  30 %, High up to 60 %, Too high above.
* Mounting tilt (`tilt`, 0.41.0, information only: it never changes the map).
  For X and Y the direction of the move as the chip sees it is the mean
  acceleration while the move speeds up minus the mean while it brakes; a
  constant offset and the resting tilt cancel in that difference. The way
  back, when the recording holds it, gives a second reading. The tilt of an
  axis is the angle between that direction and the chip axis the map gives
  it; Z's is worked out from X and Y (the normal of their plane), because the
  Z move is too short and too slow to read. Gravity is not used: a chip's
  resting reading carries an offset of its own that looks like tilt (on the
  first printer measured gravity read 5.4 degrees off Z where the X and Y
  moves put Z 2.1 degrees off). The spread between the readings and the
  resting noise give `noise_deg`. That figure cannot see a toolhead that
  rocks or twists while it speeds up and brakes: such motion along the other
  axes is the same out and back and reads as tilt. In test recordings with
  a quarter of the ringing showing on the other axes a square mount read
  2.0, 2.0 and 2.4 degrees (X, Y, Z; ringing at 45 Hz, the worst of 30 to
  120 Hz; single recordings up to 2.8), with noise_deg at 0.6. So the
  stated uncertainty is never below TILT_FLOOR_DEG, 2.5 degrees (MotionCal's
  own choice: it covers the averages of that case, not every single
  recording; a toolhead that rocks twice as much reads 4 to 5 degrees on a
  square mount, which no figure here can know). A note
  is added when the tilt reads more than its uncertainty above the angle
  that puts 10 % of one axis' motion on another (5.7 degrees; MotionCal's
  own choice).

Capture health per recording: sample rate and gaps, gravity within 20 % of
9.81 m/s^2 at rest, magnitude stability (0.5 s means vary < 1 % of their mean,
healthy chips stay under 0.25 %), saturation.
"""

import math

import numpy as np

G = 9806.65
AX = "xyz"
SEEN_SHARE = 0.5             # of the commanded speed: the move was seen
SEEN_NOISE = 3.              # times what the resting noise adds up to
REST = 0.3                   # s of rest read before and after a move
USUAL_SPEED = 60.            # the test's own AXES_SPEED and AXES_ACCEL when
USUAL_ACCEL = 1500.          # none is given (klippy_extras/motioncal.py)
TILT_SHARE = 0.10            # of one axis' motion on another: worth a note
TILT_FLOOR_DEG = 2.5         # the stated uncertainty is never below this
TILT_SEARCH = 0.03           # s: how far sample times may be off the plan
TILT_MIN_SAMPLES = 20        # per ramp
FULL_SCALE = 16 * G          # ADXL345 / LIS2DW at their widest range


def _baseline(t, a, t0, t1, rest=REST):
    before = (t >= t0 - rest) & (t < t0)
    after = (t > t1) & (t <= t1 + rest)
    if before.sum() < 5:
        b0 = a[after].mean(axis=0) if after.sum() >= 5 else a.mean(axis=0)
    else:
        b0 = a[before].mean(axis=0)
    b1 = a[after].mean(axis=0) if after.sum() >= 5 else b0
    sel = (t >= t0) & (t <= t1)
    u = (t[sel] - t0) / max(t1 - t0, 1e-9)
    return sel, b0 + np.outer(u, b1 - b0)


def move_signature(t, xyz, t0, t1, peak_speed):
    """Peak velocity (mm/s) per measured axis during [t0, t1], signed."""
    t = np.asarray(t, float)
    a = np.asarray(xyz, float)
    sel, base = _baseline(t, a, t0, t1)
    if sel.sum() < 5:
        return None
    acc = a[sel] - base
    dt = np.diff(t[sel], prepend=t[sel][0])
    vel = np.cumsum(acc * dt[:, None], axis=0)
    cap = 1.5 * peak_speed
    out = []
    for i in range(3):
        k = int(np.argmax(np.abs(vel[:, i])))
        v = float(vel[k, i])
        out.append(max(-cap, min(cap, v)))
    return out


def noise_speed(noise, dur, dt):
    """The speed (mm/s, one standard deviation) that resting noise alone adds
    up to over a move of `dur` seconds. noise: RMS of one measured axis,
    mm/s^2; dt: seconds between samples. Two parts: the noise during the
    move, and the noise in the two rest readings `_baseline` takes away."""
    return noise * math.sqrt(max(dt, 0.) * (dur + dur * dur / (2. * REST)))


def _names(axes):
    return " and ".join(a.upper() for a in axes)


def _too_slow(moves, test_accel):
    v = max(moves[ax][2] for ax in "xy" if ax in moves)
    low_v, low_a = v < USUAL_SPEED, bool(test_accel) and \
        test_accel < USUAL_ACCEL
    return ("The %g mm/s move is too slow to be told from this sensor's own "
            "noise. Raise the test's speed (AXES_SPEED%s) and, with it, its "
            "acceleration (AXES_ACCEL, now %g mm/s²%s), then run the test "
            "again." % (v, ", usually %g" % USUAL_SPEED if low_v else "",
                        test_accel or 0.,
                        ", usually %g" % USUAL_ACCEL if low_a else ""))


def _not_seen(moves, seen, peaks, bars, noisy, test_accel):
    """(result, reason, advice) when X and Y were not both seen."""
    asked = [ax for ax in "xy" if ax in moves]
    reads = " and ".join("%.0f mm/s in the %s move (it counts as seen from "
                         "%.0f)" % (peaks.get(ax, 0.), ax.upper(),
                                    bars.get(ax, 0.)) for ax in asked)
    reads = "The strongest reading was %s." % reads if asked else ""
    if not seen:
        advice = _too_slow(moves, test_accel) if noisy else (
            "The sensor did not see the toolhead move. Check that it is "
            "mounted on the part that moves, that this is the right sensor, "
            "and that the toolhead really moved during the test.")
        return ("no motion seen", "neither the X nor the Y move was seen",
                "%s %s" % (advice, reads))
    missed = [ax for ax in asked if ax not in seen]
    reason = "only the %s move was seen, not the %s move" % (
        _names(seen), _names(missed) or "other")
    advice = _too_slow(moves, test_accel) if noisy else (
        "A sensor that moves with one axis only cannot give the map for "
        "both: for example one on the bed, or one on the toolhead of a "
        "printer whose bed makes the Y moves. The axes_map in printer.cfg "
        "was not checked.")
    return "unable to determine", reason, "%s %s" % (advice, reads)


def _ramps(t, a, start, dur, ramp):
    """(mean acceleration while speeding up - mean while braking) / 2 for a
    move that starts at `start`, and the samples in one ramp."""
    i0, i1 = np.searchsorted(t, [start, start + ramp])
    j0, j1 = np.searchsorted(t, [start + dur - ramp, start + dur])
    if i1 - i0 < TILT_MIN_SAMPLES or j1 - j0 < TILT_MIN_SAMPLES:
        return None, 0
    return (a[i0:i1].mean(axis=0) - a[j0:j1].mean(axis=0)) / 2., int(i1 - i0)


def move_direction(t, a, t0, t1, peak_speed, accel, until=None):
    """The acceleration vector of one move as the chip reads it (mm/s^2 per
    measured axis, pointing the way the move goes), from the move itself
    and, when it is in the recording, from the way back. Returns the list
    of readings [(vector, samples per ramp)], at most two."""
    dur = t1 - t0
    if not accel or dur <= 0:
        return []
    ramp = min(peak_speed / float(accel), dur / 2.)
    best = None
    for lag in np.arange(-TILT_SEARCH, TILT_SEARCH + 1e-9, 0.002):
        d, n = _ramps(t, a, t0 + lag, dur, ramp)
        if d is not None and (best is None or
                              np.linalg.norm(d) > np.linalg.norm(best[0])):
            best = (d, n)
    if best is None or np.linalg.norm(best[0]) < 0.3 * accel:
        return []           # no clear move: nothing to read a direction from
    out = [best]
    fwd = best[0]
    size = float(np.linalg.norm(fwd))
    # the way back: the same move mirrored, somewhere before the next one
    end = float(t[-1]) if until is None else min(float(until), float(t[-1]))
    back = None
    for start in np.arange(t1 + 0.1, end - dur, 0.002):
        d, n = _ramps(t, a, start, dur, ramp)
        if d is None:
            continue
        along = -float(d @ fwd) / size
        if back is None or along > back[0]:
            back = (along, -d, n)
    if back is not None and back[0] > 0.5 * size:
        out.append((back[1], back[2]))
    return out


def _angle(v, i):
    n = float(np.linalg.norm(v))
    return math.degrees(math.acos(min(1., abs(float(v[i])) / n))) if n else None


def tilt(t, xyz, moves, test_accel, found, noise_rms=None):
    """How far the chip sits tilted from the printer's axes, per axis, in
    degrees. `found` is the map: printer axis -> (measured axis, sign).
    Information only. Returns None when X and Y could not both be read."""
    t = np.asarray(t, float)
    a = np.asarray(xyz, float)
    starts = sorted(m[0] for m in moves.values())
    dirs, axes = {}, {}
    for ax in ("x", "y"):
        if ax not in moves or ax not in found:
            continue
        t0, t1, vpk, sgn = moves[ax]
        later = [s for s in starts if s > t0]
        reads = move_direction(t, a, t0, t1, vpk, test_accel,
                               until=later[0] if later else None)
        if not reads:
            continue
        units = [d / np.linalg.norm(d) for d, _ in reads]
        mean = np.mean(units, axis=0)
        i = AX.index(found[ax][0])
        deg = _angle(mean, i)
        spread = (math.degrees(math.acos(max(-1., min(1., float(
            units[0] @ units[1]))))) if len(units) > 1 else None)
        floor = None
        if noise_rms:
            # noise of one axis, averaged over the ramps that were used
            per = noise_rms / math.sqrt(3.) / math.sqrt(
                2. * sum(n for _, n in reads))
            floor = math.degrees(math.sqrt(2.) * per / float(np.mean(
                [np.linalg.norm(d) for d, _ in reads])))
        seen = max([x for x in (floor, spread / 2. if spread is not None
                                else None) if x is not None] or [0.])
        # what noise and the two readings show, and never less than what a
        # rocking toolhead can add unseen (module text)
        unc = max(seen, TILT_FLOOR_DEG)
        onto = {}
        for other in AX:
            if other != ax and other in found:
                onto[other] = abs(float(mean[AX.index(found[other][0])])) \
                    / float(np.linalg.norm(mean))
        dirs[ax] = mean * (sgn * found[ax][1])
        axes[ax] = {"deg": deg, "uncertainty_deg": unc, "noise_deg": seen,
                    "spread_deg": spread,
                    "readings": len(reads), "onto": onto, "computed": False}
    if "x" not in axes or "y" not in axes:
        return None
    if "z" in found:
        normal = np.cross(dirs["x"], dirs["y"])
        if np.linalg.norm(normal) > 0:
            axes["z"] = {"deg": _angle(normal, AX.index(found["z"][0])),
                         "uncertainty_deg": max(axes["x"]["uncertainty_deg"],
                                                axes["y"]["uncertainty_deg"]),
                         "spread_deg": None, "readings": 0, "onto": {},
                         "computed": True}
    limit = math.degrees(math.asin(TILT_SHARE))
    worst = max(axes, key=lambda k: axes[k]["deg"])
    share = max([v for k in ("x", "y") for v in axes[k]["onto"].values()]
                or [0.])
    sure = max(axes[k]["deg"] - axes[k]["uncertainty_deg"] for k in axes)
    out = {"axes": axes, "max_deg": axes[worst]["deg"], "worst_axis": worst,
           "share": share, "limit_deg": limit, "limit_share": TILT_SHARE,
           "floor_deg": TILT_FLOOR_DEG,
           # every reading within its uncertainty: square as far as known
           "square": bool(all(v["deg"] <= v["uncertainty_deg"]
                              for v in axes.values())),
           "matters": bool(sure > limit), "note": None}
    out["text"] = "tilt against the printer's axes: %s" % ", ".join(
        "%s %.1f°%s" % (k.upper(), axes[k]["deg"],
                        " (worked out from X and Y)" if axes[k]["computed"]
                        else " (± %.1f°)" % axes[k]["uncertainty_deg"])
        for k in AX if k in axes)
    if out["matters"]:
        out["note"] = (
            "the sensor reads as tilted about %.0f° from the printer's axes, "
            "so up to %.0f %% of the motion along one axis shows up on another. "
            "Results that add the three axes together (input shaper, the "
            "belt rating, the vibrations profile) do not change with a tilt. "
            "Readings along one direction (the motor vibration that phase "
            "correction measures, the belt figure along each diagonal) pick "
            "up that share of what happens in the other directions. Mount "
            "the sensor square to the axes if you can; the axes_map is not "
            "affected" % (out["max_deg"], 100. * share))
    return out


def analyze(t, xyz, moves, test_accel, current_map="x,y,z", bed_z=None):
    """moves: {"x"/"y"/"z": (t_start, t_end, peak_speed, sign)} forward moves.
    Returns the map found and a suggested axes_map (or the reason there is
    none)."""
    t = np.asarray(t, float)
    a = np.asarray(xyz, float)
    sig = {}
    for ax, (t0, t1, vpk, sgn) in moves.items():
        s = move_signature(t, a, t0, t1, vpk)
        if s is not None:
            sig[ax] = [sgn * v for v in s]
    # resting noise and gravity from the first rest
    first = min(m[0] for m in moves.values())
    rest = a[t < first]
    rest = rest if len(rest) > 20 else a[:max(20, len(a) // 20)]
    noise = float(np.sqrt(np.mean(np.sum((rest - rest.mean(axis=0)) ** 2,
                                         axis=1))))
    grav = rest.mean(axis=0)
    ratio = noise / test_accel if test_accel else None
    noise_verdict = ("Fine" if ratio is not None and ratio <= .30 else
                     "High" if ratio is not None and ratio <= .60 else
                     "Too high")
    out = {"signatures": sig, "noise_rms": noise, "noise_ratio": ratio,
           "noise_verdict": noise_verdict, "gravity": grav.tolist(),
           "warnings": []}
    peaks = {ax: max(abs(v) for v in s) for ax, s in sig.items()}
    # which moves were seen: the strongest reading against half the commanded
    # speed and against what the noise of that measured axis adds up to
    dt = float(np.median(np.diff(t))) if len(t) > 1 else 0.
    each = rest.std(axis=0)
    bars, noisy = {}, set()     # noisy: X/Y moves where the noise sets the bar
    for ax, s in sig.items():
        t0, t1, vpk, _ = moves[ax]
        i = int(np.argmax(np.abs(s)))
        half = SEEN_SHARE * vpk
        floor = SEEN_NOISE * noise_speed(float(each[i]), t1 - t0, dt)
        bars[ax] = max(half, floor)
        if ax != "z" and floor > half:
            noisy.add(ax)
    moved = {ax: p for ax, p in peaks.items() if p >= bars[ax]}
    out.update(seen=[ax for ax in AX if ax in moved], seen_from=bars)
    seen = [ax for ax in "xy" if ax in moved]
    if len(seen) < 2:
        result, reason, advice = _not_seen(moves, seen, peaks, bars,
                                           noisy - set(seen), test_accel)
        out.update(result=result, suggested=None, reason=reason,
                   advice=advice)
        return out
    found, conf = {}, {}
    for ax in ("x", "y", "z"):
        if ax not in moved:
            continue
        s = np.abs(sig[ax])
        order = np.argsort(s)[::-1]
        i = int(order[0])
        found[ax] = (AX[i], 1 if sig[ax][i] > 0 else -1)
        conf[ax] = float(1. - s[order[1]] / s[i]) if s[i] > 0 else 0.
    computed, by_gravity = [], False
    # Z on a bed-Z printer: much weaker than X/Y -> from gravity
    xy_peak = max(moved.get("x", 0.), moved.get("y", 0.))
    if ("z" not in found or bed_z or moved.get("z", 0.) < 0.2 * xy_peak) \
            and "x" in found and "y" in found:
        gi = int(np.argmax(np.abs(grav)))
        if abs(abs(grav[gi]) / G - 1.) < .2 and \
                AX[gi] not in (found["x"][0], found["y"][0]):
            found["z"] = (AX[gi], 1 if grav[gi] > 0 else -1)
            conf.pop("z", None)
            computed.append("z")
            by_gravity = True
    used = [f[0] for f in found.values()]
    if len(set(used)) < len(used):
        out.update(result="unable to determine", suggested=None,
                   found={k: "%s%s" % ("-" if v[1] < 0 else "", v[0])
                          for k, v in found.items()},
                   reason="two printer axes read on the same measured axis")
        if noisy:
            out["advice"] = _too_slow(moves, test_accel)
        return out
    if len(found) == 2:      # complete the third from the other two
        missing = next(x for x in AX if x not in found)
        free = next(x for x in AX if x not in used)
        sign = 1
        found[missing] = (free, sign)
        computed.append(missing)
    M = np.zeros((3, 3))
    for p_ax, (m_ax, sgn) in found.items():
        M[AX.index(p_ax), AX.index(m_ax)] = sgn
    # The readings have already been through the configured axes_map. When
    # that one is itself a mirror image, the readings are mirrored too, and
    # the map found must turn them back (0.42.0).
    det = float(np.linalg.det(M)) * _handed(current_map)
    if det < 0 and by_gravity:
        # 0.42.0: gravity says plainly which way is up. X and Y that do not
        # fit it mean that one of the two moves was read the wrong way
        # round; turning Z over to match, as until 0.41.0, gave a map that
        # looked fine and was wrong.
        out.update(result="unable to determine", suggested=None,
                   found={k: "%s%s" % ("-" if v[1] < 0 else "", v[0])
                          for k, v in found.items()},
                   reason="the X and Y moves do not fit the direction of "
                          "gravity",
                   advice="Together with gravity, the directions read for X "
                          "and Y describe a mirror image, which no way of "
                          "mounting the sensor gives. One of the moves was "
                          "probably read the wrong way round. %s" % (
                              _too_slow(moves, test_accel) if noisy or max(
                                  moves[ax][2] for ax in "xy") < USUAL_SPEED
                              or (test_accel and test_accel < USUAL_ACCEL)
                              else "Run the test again; if it says the same, "
                              "check that the toolhead really moves the way "
                              "the printer thinks (motor directions), and how "
                              "the sensor is mounted."))
        return out
    if det < 0 and computed:
        # a computed axis takes the sign that makes a proper rotation
        c = computed[0]
        m_ax, sgn = found[c]
        found[c] = (m_ax, -sgn)
        M[AX.index(c), AX.index(m_ax)] *= -1
        det = -det
    if det < 0:
        out["warnings"].append("the chip reads as a mirror image of itself; "
                               "check its wiring and how it is mounted")
    cur = [s.strip() for s in current_map.split(",")]

    def neg(term):
        return term[1:] if term.startswith("-") else "-" + term
    new = []
    for p_ax in AX:
        m_ax, sgn = found[p_ax]
        src = cur[AX.index(m_ax)]
        new.append(src if sgn > 0 else neg(src))
    measured_conf = [conf[a] for a in conf if a not in computed]
    mean_conf = float(np.mean(measured_conf)) if measured_conf else 0.
    if mean_conf < .5:
        out["warnings"].append("low detection confidence (%.0f %%)"
                               % (100 * mean_conf))
    identity = all(found[a] == (a, 1) for a in AX)
    out.update(result="ok", found={k: "%s%s" % ("-" if v[1] < 0 else "", v[0])
                                   for k, v in found.items()},
               computed=computed, confidence=conf, mean_confidence=mean_conf,
               current=current_map, suggested=",".join(new),
               change_needed=not identity)
    try:        # information only: a failure here must not lose the map
        out["tilt"] = tilt(t, a, moves, test_accel, found, noise)
    except Exception:
        out["tilt"] = None
    return out


def _handed(axes_map):
    """-1. when an axes_map is a mirror image, else 1."""
    m = np.zeros((3, 3))
    try:
        for i, term in enumerate(s.strip() for s in axes_map.split(",")):
            m[i, AX.index(term.lstrip("-"))] = -1. if term[0] == "-" else 1.
    except (AttributeError, ValueError, IndexError):
        return 1.
    return -1. if np.linalg.det(m) < -0.5 else 1.


CLIP_MIN = 2. * G      # no chip MotionCal supports clips below this


def flat_top(v):
    """0.44.0 (0.43.1 review, finding 21): samples of one axis that sit on a
    flat top, read from the data itself instead of a fixed 16 g (an ADXL345
    clips its X and Y at about 15.5 g, MPU chips at 8 g). A clipped reading
    repeats its largest (or smallest) value exactly, sample after sample; a
    real peak at these rates never does, and readings at rest stay far
    under CLIP_MIN. -> the number of such samples (0 when none)."""
    v = np.asarray(v, float)
    if len(v) < 3 or not np.all(np.isfinite(v)) or v.max() == v.min():
        return 0
    n = 0
    for ext in (v.max(), v.min()):
        if abs(ext) < CLIP_MIN:
            continue
        at = v == ext
        # three in a row: two equal samples can be a peak met symmetrically
        if int(at.sum()) >= 5 and bool(np.any(at[2:] & at[1:-1] & at[:-2])):
            n += int(at.sum())
    return n


def health(t, xyz, still=False):
    """Capture health of one recording. still: the toolhead did not move
    (gravity and stability are judged only then)."""
    t = np.asarray(t, float)
    a = np.asarray(xyz)
    out = {"notes": [], "degraded": False}
    if len(t) < 10:
        out.update(degraded=True, notes=["no samples"])
        return out
    dt = np.diff(t)
    med = float(np.median(dt))
    out["rate"] = 1. / med if med > 0 else None
    gaps = int(np.sum(dt > 2.5 * med))
    out["gaps"] = gaps
    out["max_gap_ms"] = float(dt.max() * 1000.)
    if gaps:
        out["notes"].append("%d gap(s) in the data, longest %.1f ms"
                            % (gaps, out["max_gap_ms"]))
    # one axis at a time (0.42.2, memory)
    sat = sum(flat_top(a[:, k]) for k in range(a.shape[1]))
    out["saturated"] = sat
    if sat:
        out["notes"].append("%d sample(s) at the chip's full scale (the "
                            "reading stays flat at its largest value)" % sat)
        out["degraded"] = True
    if still:
        mag = np.linalg.norm(np.asarray(a, float), axis=1)
        g = float(mag.mean())
        out["gravity"] = g
        if abs(g / G - 1.) > .2:
            out["notes"].append("gravity reads %.2f m/s^2 (expected 9.81 "
                                "within 20 %%)" % (g / 1000.))
            out["degraded"] = True
        n = int(round(0.5 / med)) if med > 0 else 0
        if n and len(mag) >= 2 * n:
            means = [mag[i:i + n].mean() for i in range(0, len(mag) - n + 1, n)]
            var = (max(means) - min(means)) / np.mean(means)
            out["stability_pct"] = float(100. * var)
            if var > .01:
                out["notes"].append("reading rises and falls by %.2f %% of "
                                    "its mean (healthy < 0.25 %%): unstable "
                                    "supply, wiring or chip" % (100. * var))
                out["degraded"] = True
    return out
