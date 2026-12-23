# Test rig only: MC_DRIVER_INFO STEPPER=<name> logs what the dashboard's
# driver_info endpoint would return, as JSON.
import json
import logging


class McCall:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.printer.lookup_object("gcode").register_command(
            "MC_DRIVER_INFO", self.cmd_info)

    def cmd_info(self, gcmd):
        ml = self.printer.lookup_object("motioncal")
        out = json.dumps(ml.driver_info(gcmd.get("STEPPER")), sort_keys=True)
        logging.info("MC_DRIVER_INFO %s", out)
        gcmd.respond_info("MC_DRIVER_INFO " + out)


def load_config(config):
    return McCall(config)
