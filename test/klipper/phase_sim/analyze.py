import json, math, sys
import os
OUT = os.environ.get("MC_SIM_OUT", "/tmp/mlsim")
import numpy as np
def load(n):
    d = json.load(open(OUT + "/%s.json" % n))
    a = np.array(d["steps"]); return d, a[:, 0], a[:, 1], a[:, 2]
d0, t_off, p_off, s_off = load(sys.argv[2] if len(sys.argv) > 2 else "zero")
d1, t_on, p_on, s_on = load(sys.argv[1] if len(sys.argv) > 1 else "on")
dst, stock = None, None
def segs(t):
    cut = np.flatnonzero(np.diff(t) > 0.05) + 1
    return np.split(np.arange(len(t)), cut)
so, sn = segs(t_off), segs(t_on)
assert len(so) == len(sn), (len(so), len(sn))
keep_off, keep_on, extra = [], [], 0
for io, inn in zip(so, sn):
    mo = {}
    for i in io: mo[(p_off[i], s_off[i])] = i
    mn = {}
    for i in inn: mn[(p_on[i], s_on[i])] = i
    extra += abs(len(inn) - len(io))
    common = sorted(set(mo) & set(mn), key=lambda k: mo[k])
    keep_off += [mo[k] for k in common]; keep_on += [mn[k] for k in common]
print("segments %d, steps matched %d, extra steps in corrected run %d" % (len(so), len(keep_off), extra))
t_on_all = t_on
t_off, p_off, s_off = t_off[keep_off], p_off[keep_off], s_off[keep_off]
t_on, p_on, s_on = t_on[keep_on], p_on[keep_on], s_on[keep_on]
sd = d0["step_dist"]; origin = d0["origin"]; P = 128 * sd; turn0 = 100 / 1024.
terms = {1: (0.04, 0.5), 2: (0.03, 1.2), 4: (0.02, -0.7)}
A = sum(m for m, _ in terms.values()) * P / (2*math.pi); K = min(sum(h*m for h, (m, _) in terms.items()), .5)
V1 = max(3., .05 + math.sqrt(2*A*10000*math.sqrt(2)/(1-K))); print("ramp v_on1 = %.2f mm/s" % V1)
def shift(x, v):
    av = abs(v)
    if av <= 0.05: return 0.
    g = min((av - .05) / (V1 - .05), 1.)**2
    th = 2*math.pi*(((x - origin)/P + turn0) % 1.)
    return g * sum(m*math.sin(h*th + ph) for h, (m, ph) in terms.items()) * P/(2*math.pi)
# crossing position of each step (half step before the new position), commanded coords
cross = origin + (p_off - 0.5*s_off) * sd
# local velocity from the zero-run step times (central difference over +-8 steps)
n = len(t_off); v = np.zeros(n)
k = 8
v[k:-k] = (cross[2*k:] - cross[:-2*k]) / (t_off[2*k:] - t_off[:-2*k])
dt = t_on - t_off
exp = np.zeros(n)
for i in range(k, n-k):
    c = cross[i]; x = c
    for _ in range(6): x = c - shift(x, v[i])
    exp[i] = (x - c) / v[i] if abs(v[i]) > 1e-9 else 0.
# cruise segments: speed steady within 0.5 %
acc = np.zeros(n); acc[k:-k] = np.gradient(v[k:-k])
for target in (100., 400.):
    sel = (np.abs(np.abs(v) - target) < 0.005*target)
    sel[:k] = sel[-k:] = False
    r = (dt - exp)[sel]
    print("motor %3.0f mm/s: %6d cruise steps | expected shift/v rms %6.2f us, max %6.2f us | measured-expected rms %5.2f us, max %5.2f us | corr %.5f"
          % (target, sel.sum(), 1e6*np.sqrt(np.mean(exp[sel]**2)), 1e6*np.max(np.abs(exp[sel])),
             1e6*np.sqrt(np.mean(r**2)), 1e6*np.max(np.abs(r)), np.corrcoef(dt[sel], exp[sel])[0, 1]))
# timing sanity of the corrected stream: minimum step interval, monotonic
ints = np.diff(t_on_all)
print("corrected stream: min step interval %.3f us, any non-increasing: %s" % (1e6*ints.min(), bool((ints <= 0).any())))
# outside cruise (accel/decel, standstill): bounded difference
print("all steps: max |measured-expected| %.2f us" % (1e6*np.max(np.abs((dt-exp)[k:-k]))))
pe = (v*(dt-exp))[k:-k]; vv = np.abs(v[k:-k])
for lo, hi in ((0, 3), (3, 20), (20, 1e9)):
    m = (vv >= lo) & (vv < hi)
    if m.any():
        print("speed %4g-%-4g mm/s: %6d steps, position residual max %.2f um, rms %.2f um" % (lo, hi, m.sum(), 1e3*np.max(np.abs(pe[m])), 1e3*np.sqrt(np.mean(pe[m]**2))))
