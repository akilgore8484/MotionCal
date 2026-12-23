# Test-only Klipper extra: dump a stepper's generated steps to JSON.
#   MC_STEPTRACE STEPPER= FILE=
# This file may be distributed under the terms of the GNU GPLv3 license.
import json

try:                      # Klipper's webhooks use msgspec when installed; it
    import msgspec        # rejects numpy scalars that json.dumps accepts
    _encode = msgspec.json.encode
except ImportError:
    _encode = json.dumps


class StepTrace:
    def __init__(self, config):
        self.printer = config.get_printer()
        gc = self.printer.lookup_object("gcode")
        gc.register_command("MC_STEPTRACE", self.cmd)
        gc.register_command("MC_JSONCHECK", self.cmd_json)
        gc.register_command("MC_WEBTEST", self.cmd_web)
        self.json_bad = []
        self.json_checks = 0
        self.printer.register_event_handler("klippy:ready", self._start)

    def _start(self):
        r = self.printer.get_reactor()
        r.register_timer(self._poll, r.NOW)
        # batch mode rarely yields to timers mid-command, so also check
        # every value handed to the toolhead as it arrives
        th = self.printer.lookup_object("toolhead")
        tester = self
        for name in ("move", "manual_move", "set_max_velocities",
                     "set_position"):
            orig = getattr(th, name)

            def wrapped(*args, _orig=orig, _name=name, **kw):
                try:
                    _encode([list(a) if isinstance(a, (list, tuple)) else a
                             for a in args])
                except Exception as e:
                    msg = "toolhead.%s: %s" % (_name, e)
                    if msg not in tester.json_bad:
                        tester.json_bad.append(msg)
                return _orig(*args, **kw)
            setattr(th, name, wrapped)

    def _poll(self, eventtime):
        """Like Moonraker's status subscription: encode every status often."""
        for name, obj in self.printer.lookup_objects():
            if hasattr(obj, "get_status"):
                try:
                    _encode(obj.get_status(eventtime))
                except Exception as e:
                    msg = "%s: %s" % (name, e)
                    if msg not in self.json_bad:
                        self.json_bad.append(msg)
        self.json_checks += 1
        return eventtime + 0.05

    def cmd_web(self, gcmd):
        _web_calls(self.printer, gcmd)

    def cmd_json(self, gcmd):
        """Every object's status must be plain JSON, as Moonraker gets it
        (a numpy scalar there shuts a real printer down)."""
        now = self.printer.get_reactor().monotonic()
        bad = list(self.json_bad)
        for name, obj in self.printer.lookup_objects():
            if hasattr(obj, "get_status"):
                try:
                    _encode(obj.get_status(now))
                except Exception as e:
                    bad.append("%s: %s" % (name, e))
        if bad:
            raise gcmd.error("MC_JSONCHECK failed: " + "; ".join(bad))
        gcmd.respond_info("MC_JSONCHECK ok (%d polls)" % self.json_checks)

    def cmd(self, gcmd):
        th = self.printer.lookup_object("toolhead")
        th.wait_moves()
        th.flush_step_generation()
        name = gcmd.get("STEPPER")
        kin = th.get_kinematics()
        st = [s for s in kin.get_steppers() if s.get_name() == name][0]
        data, count = st.dump_steps(400000, 0, 1 << 63)
        recs = sorted((data[i] for i in range(count)),
                      key=lambda r: r.first_clock)
        mcu = st.get_mcu()
        import logging
        logging.info("MC_STEPTRACE %d records, %d steps; first %s", len(recs),
                     sum(abs(r.step_count) for r in recs),
                     [(r.first_clock, r.step_count, r.interval, r.add)
                      for r in recs[:5]])
        steps = []
        for r in recs:
            if not r.step_count or abs(r.step_count) > 70000:
                continue
            n, sgn = (r.step_count, 1) if r.step_count > 0 \
                else (-r.step_count, -1)
            pos = r.start_position
            if hasattr(r, "add2"):
                # Kalico's record (also its high-precision stepping): step
                # k of n is at  k*i + k(k-1)/2*add + k(k-1)(k-2)/6*add2,
                # counted from first_clock - i, in ticks scaled by 2^shift
                # (as stepcompress_find_past_position reads it).
                i, add, add2, shift = r.interval, r.add, r.add2, r.shift
                if shift <= 0:
                    mul = 1 << -shift
                    i, add, add2, div = i * mul, add * mul, add2 * mul, 1.
                else:
                    div = float(1 << shift)
                for k in range(1, n + 1):
                    t = k * i + k * (k - 1) // 2 * add \
                        + k * (k - 1) * (k - 2) // 6 * add2
                    pos += sgn
                    steps.append((mcu.clock_to_print_time(
                        r.first_clock + (t - i) / div), pos, sgn))
                continue
            clock, interval = r.first_clock - r.interval, r.interval
            for _ in range(n):
                clock += interval
                interval += r.add
                pos += sgn
                steps.append((mcu.clock_to_print_time(clock), pos, sgn))
        with open(gcmd.get("FILE"), "w") as f:
            json.dump({"steps": steps, "step_dist": st.get_step_dist(),
                       "origin": st.mcu_to_commanded_position(0),
                       "clock_freq": mcu.seconds_to_clock(1.)}, f)
        gcmd.respond_info("MC_STEPTRACE %s: %d steps" % (name, len(steps)))


class _Req:
    """Stand-in for Klipper's WebRequest (what Moonraker's calls arrive as)."""
    def __init__(self, params):
        self.params = params
        self.result = None

    def get_str(self, k, default=None):
        v = self.params.get(k, default)
        if v is None:
            raise Exception("missing " + k)
        return str(v)

    def get_dict(self, k, default=None):
        return self.params.get(k, default)

    def error(self, msg):
        return Exception(msg)

    def send(self, data):
        self.result = data


def _web_calls(printer, gcmd):
    ml = printer.lookup_object("motioncal")
    out = []
    for name, params in (("settings", {}), ("settings", {"settings": {
            "vib_speed_step": 20, "chip": "motioncal_test_accel"}}),
            ("runs", {}), ("profiles", {}), ("stop", {}),
            ("run", {"command": "nope"}),
            ("run", {"command": "test_shaper", "args": {"AXIS": "X;G28"}}),
            ("run", {"command": "status", "args": {}})):
        r = _Req(params)
        try:
            getattr(ml.web, "_ep_" + name)(r)
            res = r.result
            _encode(res)
            out.append("%s ok: %s" % (name, str(res)[:120]))
        except Exception as e:
            out.append("%s refused: %s" % (name, e))
    runs = _Req({})
    ml.web._ep_runs(runs)
    for rr in runs.result["runs"][:3]:
        q = _Req({"run": rr["id"]})
        ml.web._ep_run_data(q)
        _encode(q.result)
        out.append("run_data %s ok (%s)" % (rr["id"], ",".join(sorted(q.result))))
    _encode(ml.get_status(printer.get_reactor().monotonic()))
    out.append("get_status ok")
    gcmd.respond_info("MC_WEBTEST\n" + "\n".join(out))


def load_config(config):
    return StepTrace(config)
