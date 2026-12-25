# Test-only: a probe that reads its distance to the bed, on a Z axis with play
#
# This file may be distributed under the terms of the GNU GPLv3 license.
"""A stand-in probe for dry runs of MOTIONCAL_TEST_Z_BACKLASH in Klipper's and
Kalico's batch mode (no printer): [mc_zprobe] with `play:` (mm) and `noise:`.

It registers as the printer's "probe" and answers the way an eddy current
probe does: on Klipper through start_probe_session() (METHOD=scan reads where
Z stands, anything else comes down to `descend_z` first), on Kalico through
run_probe() and mcu_probe.begin_collect_distance(). The Z axis with play is
simulated from the Z moves the toolhead is given: the real height follows
the commanded one only after the play is taken up."""
import random

from . import manual_probe


class EddyStandInSamples:
    def __init__(self, probe, begin):
        self.probe, self.begin = probe, begin

    def finish(self, before_time):
        out, t = [], self.begin
        while t < before_time:
            out.append((t, self.probe.dist()))
            t += 0.0025
        return out

    def sample_rate(self):
        return 400.


class EddyStandInEndstop:
    def __init__(self, probe):
        self.probe = probe

    def begin_collect_distance(self):
        th = self.probe.printer.lookup_object("toolhead")
        return EddyStandInSamples(self.probe, th.get_last_move_time())


class EddyStandIn:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.play = config.getfloat("play", 0.03, minval=0.)
        self.noise = config.getfloat("noise", 0.0005, minval=0.)
        self.descend_z = config.getfloat("descend_z", 2.0, above=0.)
        self.speed = config.getfloat("speed", 5.0, above=0.)
        self.lift_speed = config.getfloat("lift_speed", 10.0, above=0.)
        self.x_offset = config.getfloat("x_offset", 0.)
        self.y_offset = config.getfloat("y_offset", 25.)
        self.rng = random.Random(1)
        self.real = None
        self.results = []
        self.scan = False
        self.probe_name = "mc_zprobe"
        self.is_default_probe = True
        self.asked = []
        if hasattr(manual_probe, "ProbeResult"):
            self.start_probe_session = self._start_probe_session
        else:
            self.mcu_probe = EddyStandInEndstop(self)
        self.printer.add_object("probe", self)
        self.printer.register_event_handler("klippy:connect", self._connect)

    def _connect(self):
        th = self.printer.lookup_object("toolhead")
        inner = th.manual_move

        def manual_move(coord, speed):
            inner(coord, speed)
            self._follow(th.get_position()[2])
        th.manual_move = manual_move

    def _follow(self, z):
        if self.real is None:
            self.real = z + self.play / 2.
        self.real = min(max(self.real, z - self.play / 2.), z + self.play / 2.)

    def dist(self):
        th = self.printer.lookup_object("toolhead")
        self._follow(th.get_position()[2])
        return self.real + self.rng.gauss(0., self.noise)

    def _descend(self):
        th = self.printer.lookup_object("toolhead")
        if th.get_position()[2] > self.descend_z:
            th.manual_move([None, None, self.descend_z], self.speed)
        th.wait_moves()

    # both
    def get_offsets(self, gcmd=None):
        return self.x_offset, self.y_offset, 0.

    def get_lift_speed(self, gcmd=None):
        return self.lift_speed

    def get_status(self, eventtime):
        return {"name": "mc_zprobe", "asked": list(self.asked)}

    # Klipper
    def get_probe_params(self, gcmd=None):
        return {"probe_speed": self.speed, "lift_speed": self.lift_speed,
                "samples": 1, "sample_retract_dist": 2.}

    def _start_probe_session(self, gcmd):
        self.scan = gcmd.get("METHOD", "automatic").lower() == "scan"
        self.asked.append("scan" if self.scan else "descend")
        self.results = []
        return self

    def pull_probed_results(self):
        res, self.results = self.results, []
        return res

    def end_probe_session(self):
        pass

    def run_probe(self, gcmd):
        th = self.printer.lookup_object("toolhead")
        if hasattr(manual_probe, "ProbeResult"):
            if not self.scan:
                self._descend()
            pos = th.get_position()
            self.results.append(manual_probe.ProbeResult(
                pos[0] + self.x_offset, pos[1] + self.y_offset,
                pos[2] - self.dist(), pos[0], pos[1], pos[2]))
            return None
        # Kalico: comes down, gives the position
        self.asked.append("descend")
        self._descend()
        pos = th.get_position()
        return [pos[0], pos[1], pos[2] + self.descend_z - self.dist()]


def load_config(config):
    return EddyStandIn(config)
