# Test rig only (not shipped): MC_EXTSTATE logs what the extruder tests see
# of the extruder driver, and MC_EXTINFO what the dashboard's extruder_info
# endpoint would return, as JSON.
import json
import logging


class McExtCall:
    def __init__(self, config):
        self.printer = config.get_printer()
        g = self.printer.lookup_object("gcode")
        g.register_command("MC_EXTSTATE", self.cmd_state)
        g.register_command("MC_EXTINFO", self.cmd_info)

    def cmd_state(self, gcmd):
        from motioncal import exp_extruder
        ml = self.printer.lookup_object("motioncal")
        _, obj = exp_extruder._driver(ml)
        st = exp_extruder.driver_state(ml, obj)
        # what the firmware's current helper remembers (Kalico: the request)
        h = exp_extruder._helper(obj)
        st["helper"] = {a: getattr(h, a) for a in (
            "actual_current", "req_run_current", "req_hold_current",
            "req_home_current") if hasattr(h, a)}
        out = json.dumps(st, sort_keys=True)
        logging.info("MC_EXTSTATE %s", out)
        gcmd.respond_info("MC_EXTSTATE " + out)

    def cmd_info(self, gcmd):
        ml = self.printer.lookup_object("motioncal")
        out = json.dumps(ml.extruder_info(), sort_keys=True, default=str)
        logging.info("MC_EXTINFO %s", out)
        gcmd.respond_info("MC_EXTINFO " + out)


def load_config(config):
    return McExtCall(config)
