"""Memory on a small computer (0.42.2): how much is free, how much a test
needs, and freed memory handed back to the system. No Klipper imports.

A Raspberry Pi with 1 GB runs Klipper, Moonraker, a web page server and often
a webcam stream. When memory runs out the system ends the largest program,
which during a test can be Klipper.
"""

MEMINFO = "/proc/meminfo"

# What a test takes, in MB. Recording: the packed samples of one sensor and
# the array made of them, 31 MB for a sweep of 131 s at 3300 samples a second.
# The analysis runs after the recording is stored, in a process of its own.
RECORD_MB_S = 31. / 131.
RECORD_MAX_S = 1000.        # Klipper's client stops collecting there
SPARE_MB = 10.              # Klipper itself goes on needing a little
WARN_MB = 60.               # this much above the need: a warning only
# kind of test: (seconds of the longest recording, None = one sweep;
#                MB for the analysis)
TESTS = {
    "shaper": (None, 110.), "belts": (None, 110.), "bedmap": (None, 110.),
    "vibrations": (90., 50.), "motors": (60., 40.), "phase": (120., 40.),
    "accel": (10., 30.), "axes": (10., 30.), "ringing": (20., 40.),
    "tune": (60., 30.), "extruder": (20., 30.), "exttune": (20., 30.),
}


def give_back():
    """Hand memory that Python has freed back to the system. The C library
    keeps it otherwise, and the analysis or another program cannot have it.
    Takes 1 to 3 ms; call it in a worker thread. Does nothing where the C
    library has no such call (musl, other systems)."""
    try:
        import ctypes
        trim = ctypes.CDLL(None).malloc_trim
        trim.argtypes, trim.restype = [ctypes.c_size_t], ctypes.c_int
        trim(0)
    except Exception:
        pass


def available_mb(path=None):
    """Memory that programs can still get, in MB; None when the system does
    not say (then nothing is checked)."""
    try:
        with open(path or MEMINFO) as f:
            for line in f:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) / 1024.
    except (OSError, ValueError, IndexError):
        pass
    return None


def need_mb(test, sensors, sweep_s=130.):
    """Free memory a test should find at its start; 0 for one that records
    nothing."""
    kind = TESTS.get("shaper" if test.startswith("shaper_") else test)
    if kind is None:
        return 0.
    seconds = min(sweep_s if kind[0] is None else kind[0], RECORD_MAX_S)
    return RECORD_MB_S * seconds * max(sensors, 1) + kind[1] + SPARE_MB


def verdict(free, need, sensors=1):
    """("ok", None), ("warn", sentence) or ("short", sentence)."""
    if free is None or not need or free >= need + WARN_MB:
        return "ok", None
    helps = "close the webcam stream and other programs%s, or restart the Pi" \
        % (", measure with one sensor (CHIP=)" if sensors > 1 else "")
    numbers = "%d MB is free and this test needs about %d MB" % (free, need)
    if free >= need:
        return "warn", ("free memory is getting short: %s. The test goes on. "
                        "If it does not finish: %s" % (numbers, helps))
    return "short", ("not enough free memory: %s. Nothing was moved. Running "
                     "out of memory in the middle of a test would stop "
                     "Klipper. What helps: %s; then start the test again"
                     % (numbers, helps))
