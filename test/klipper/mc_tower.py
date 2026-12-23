# Test rig only (not shipped in the package's Klipper part): the shaper tower
# in Klipper's batch mode.
#   MC_TOWER_INFO            logs what the service would get from Klipper
#   MC_TOWER_STATE [TAG=]    logs the shaper, pressure advance and limits now
#   MC_TOWER_MAKE REQ=<file> runs the service's "make" against this Klipper
#                            (same code path, asked directly instead of over
#                            the API socket) and logs where the file went
import json
import logging


class McTower:
    def __init__(self, config):
        self.printer = config.get_printer()
        gc = self.printer.lookup_object("gcode")
        gc.register_command("MC_TOWER_INFO", self.cmd_info)
        gc.register_command("MC_TOWER_STATE", self.cmd_state)
        gc.register_command("MC_TOWER_MAKE", self.cmd_make)

    def _ml(self):
        return self.printer.lookup_object("motioncal")

    def cmd_info(self, gcmd):
        out = json.dumps(self._ml().tower_info(gcmd.get("START", None),
                                               gcmd.get("END", None)), sort_keys=True)
        logging.info("MC_TOWER_INFO %s", out)
        gcmd.respond_info("MC_TOWER_INFO " + out)

    def cmd_state(self, gcmd):
        ml = self._ml()
        out = json.dumps(dict(ml.tower.snapshot(), guard=ml.tower.status(),
                              tag=gcmd.get("TAG", "")), sort_keys=True)
        logging.info("MC_TOWER_STATE %s", out)
        gcmd.respond_info("MC_TOWER_STATE " + out)

    def cmd_make(self, gcmd):
        from motioncal import tower_print
        ml = self._ml()

        class Svc:
            data_dir = ml.data_dir
            info = {"klipper_path": ml.klipper_path}
        with open(gcmd.get("REQ")) as f:
            req = json.load(f)
        ask = lambda params: json.loads(json.dumps(ml.tower_info(
            params.get("start"), params.get("end"))))
        try:
            res = tower_print.service_handle(Svc(), "POST", "/api/tower/make", {}, req, ask=ask)
        except ValueError as e:
            logging.info("MC_TOWER_MAKE refused: %s", e)
            gcmd.respond_info("MC_TOWER_MAKE refused: %s" % e)
            return
        out = json.dumps({k: res[k] for k in ("file", "bytes", "lines", "summary", "notes")},
                         sort_keys=True)
        logging.info("MC_TOWER_MAKE %s", out)
        gcmd.respond_info("MC_TOWER_MAKE " + out)


def load_config(config):
    return McTower(config)
