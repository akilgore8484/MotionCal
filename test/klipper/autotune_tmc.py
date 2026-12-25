# Test rig only: stands in for klipper_tmc_autotune ([autotune_tmc <stepper>]),
# which sets the driver's chopper (and other) fields when Klipper connects,
# whatever printer.cfg says.
class AutotuneTMC:
    SETS = {"hstrt": 1, "hend": 9, "tbl": 1, "tcoolthrs": 120}

    def __init__(self, config):
        self.printer = config.get_printer()
        self.name = config.get_name().split(None, 1)[1]
        # required, as klipper_tmc_autotune itself does (0.44.0: a leftover
        # section without it must stop the test printer as it stops a real one)
        config.get("motor")
        config.get("tuning_goal", None)
        self.printer.register_event_handler("klippy:connect", self._connect)

    def _connect(self):
        for sec in ("tmc2240", "tmc5160", "tmc2209", "tmc2130", "tmc2660"):
            tmc = self.printer.lookup_object("%s %s" % (sec, self.name), None)
            if tmc is None:
                continue
            for f, v in self.SETS.items():
                if tmc.fields.lookup_register(f, None) is not None:
                    tmc.fields.set_field(f, v)


def load_config_prefix(config):
    return AutotuneTMC(config)
