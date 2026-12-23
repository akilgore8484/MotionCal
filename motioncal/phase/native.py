# MotionCal: build and load the phase-correction C helper
#
# The helper is compiled against the chelper headers of the Klipper/Kalico
# that is running, so its view of struct stepper_kinematics always matches
# the firmware's. The build is cached by a hash of the source, the headers
# and the flags.
#
# This file may be distributed under the terms of the GNU GPLv3 license.

import hashlib
import logging
import os
import re
import subprocess

SOURCE = os.path.join(os.path.dirname(os.path.dirname(
    os.path.realpath(__file__))), "native", "mc_phase.c")
# Klipper headers the helper is compiled against. A change in any of them
# gives a new build (their contents are part of the cache name).
HEADERS = ("compiler.h", "list.h", "trapq.h", "itersolve.h")
FLAGS = ["-Wall", "-O2", "-shared", "-fPIC", "-std=gnu99"]

CDEF = """
void *mc_phase_alloc(void);
void mc_phase_free(void *sk);
void mc_phase_limits(int *max_harm, int *max_pts, int *max_order,
                     double *vel_window, int *sk_size);
int mc_phase_sync(void *sk);
void mc_phase_attach(void *sk, void *inner);
void mc_phase_detach(void *sk);
void mc_phase_writeback(void *sk);
void mc_phase_set_mute(void *sk, int mute);
void mc_phase_set_reference(void *sk, double origin, double period,
                            double turn0);
void mc_phase_set_gain(void *sk, double v_on0, double v_on1,
                       double v_off0, double v_off1);
int mc_phase_set_harmonics(void *sk, int nharm, int *harm);
int mc_phase_set_series(void *sk, int dir, int slot, int n,
                        double *v, double *re, double *im);
double mc_phase_eval(void *sk, double x, double v);
void mc_phase_peek(void *inner, double *commanded_pos, double *pre_active,
                   double *post_active, double *step_dist);
"""


class NativeError(Exception):
    pass


def chelper_dir():
    """Folder of the running Klipper's C helper sources."""
    import chelper
    here = os.path.realpath(chelper.__file__)
    return os.path.split(here)[0]


def _has_sc(header_text):
    """True if struct stepper_kinematics carries an 'sc' member (Kalico)."""
    m = re.search(r"struct\s+stepper_kinematics\s*\{(.*?)\};", header_text,
                  re.S)
    return bool(m and re.search(r"struct\s+stepcompress\s*\*\s*sc\s*;",
                                m.group(1)))


def build(cache_dir, include_dir=None):
    include_dir = include_dir or chelper_dir()
    texts = []
    by_name = {}
    for name in HEADERS:
        path = os.path.join(include_dir, name)
        if not os.path.exists(path):
            raise NativeError("Klipper header %s not found in %s"
                              % (name, include_dir))
        with open(path, "rb") as f:
            by_name[name] = f.read()
            texts.append(by_name[name])
    with open(SOURCE, "rb") as f:
        src = f.read()
    flags = list(FLAGS)
    if _has_sc(by_name["itersolve.h"].decode("utf-8", "replace")):
        flags.append("-DMC_HAS_SC")
    digest = hashlib.sha256(src + b"".join(texts)
                            + " ".join(flags).encode()).hexdigest()[:16]
    os.makedirs(cache_dir, exist_ok=True)
    out = os.path.join(cache_dir, "mc_phase-%s.so" % digest)
    if os.path.exists(out):
        return out
    tmp = out + ".tmp"
    cmd = ["gcc"] + flags + ["-I", include_dir, "-o", tmp, SOURCE, "-lm"]
    logging.info("motioncal: building %s", " ".join(cmd))
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.SubprocessError) as e:
        raise NativeError("could not run gcc: %s" % (e,))
    if res.returncode:
        raise NativeError("phase helper build failed:\n%s" % res.stderr[-2000:])
    os.replace(tmp, out)
    for name in os.listdir(cache_dir):        # drop older builds
        if name.startswith("mc_phase-") and name.endswith(".so") \
                and os.path.join(cache_dir, name) != out:
            try:
                os.remove(os.path.join(cache_dir, name))
            except OSError:
                pass
    return out


class Native:
    """The loaded helper plus pointer conversion from Klipper's cffi."""

    def __init__(self, cache_dir, include_dir=None, main_ffi=None,
                 main_lib=None):
        import cffi
        self.path = build(cache_dir, include_dir)
        self.ffi = cffi.FFI()
        self.ffi.cdef(CDEF)
        self.lib = self.ffi.dlopen(self.path)
        if main_ffi is None:
            import chelper
            main_ffi, main_lib = chelper.get_ffi()
        self.main_ffi, self.main_lib = main_ffi, main_lib
        mh = self.ffi.new("int *")
        mp = self.ffi.new("int *")
        mo = self.ffi.new("int *")
        vw = self.ffi.new("double *")
        sz = self.ffi.new("int *")
        self.lib.mc_phase_limits(mh, mp, mo, vw, sz)
        self.max_harm, self.max_pts, self.max_order = mh[0], mp[0], mo[0]
        self.vel_window, self.sk_size = vw[0], sz[0]

    # pointers -----------------------------------------------------------
    def to_local(self, main_ptr):
        addr = int(self.main_ffi.cast("uintptr_t", main_ptr))
        return self.ffi.cast("void *", addr)

    def to_main(self, local_ptr):
        addr = int(self.ffi.cast("uintptr_t", local_ptr))
        return self.main_ffi.cast("struct stepper_kinematics *", addr)

    def alloc(self):
        raw = self.lib.mc_phase_alloc()
        if raw == self.ffi.NULL:
            raise NativeError("out of memory")
        return self.ffi.gc(raw, self.lib.mc_phase_free)

    def check_layout(self, inner_main):
        """Compare our view of an inner sk with the firmware's accessors."""
        inner = self.to_local(inner_main)
        vals = [self.ffi.new("double *") for _ in range(4)]
        self.lib.mc_phase_peek(inner, *vals)
        cp, pre, post = (v[0] for v in vals[:3])
        f = self.main_lib
        ok = (cp == f.itersolve_get_commanded_pos(inner_main)
              and pre == f.itersolve_get_gen_steps_pre_active(inner_main)
              and post == f.itersolve_get_gen_steps_post_active(inner_main))
        if not ok:
            raise NativeError("stepper_kinematics layout differs from the "
                              "running firmware; phase correction disabled")
