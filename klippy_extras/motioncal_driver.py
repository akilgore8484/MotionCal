# MotionCal driver section: which motor a driver runs
#
# [motioncal_driver stepper_x]
# motor: ldo-42sth48-2504ac     a name from MotionCal's motor list, or "custom"
# # for "custom" (any of them may be left out; what needs a missing value
# # is then skipped):
# #resistance: 1.5              ohm per phase
# #inductance: 0.0028           henry per phase
# #holding_torque: 0.55         N*m
# #max_current: 2.5             rated current per phase, A
# #steps_per_revolution: 200
# #voltage: 24                  motor supply voltage (a TMC2240's own
# #                             measurement is used when it can be read)
# #coolstep: False              True keeps CoolStep when MotionCal sets the driver
#
# [motioncal_driver extruder] records the extruder's motor the same way
# (0.40.1; the first extruder only).
#
# The section only records the motor: nothing here touches a driver. The
# driver report and MOTIONCAL_DRIVER_SET (motioncal/driver_report.py) read
# it. MOTIONCAL_DRIVER_MOTOR writes it through MotionCal's waiting list.
#
# This file may be distributed under the terms of the GNU GPLv3 license.

OPTIONS = ("motor", "resistance", "inductance", "holding_torque",
           "max_current", "steps_per_revolution", "voltage", "coolstep")


class MotionCalDriver:
    def __init__(self, config):
        self.name = config.get_name().split()[-1]
        self.motor = config.get("motor", None)
        self.resistance = config.getfloat("resistance", None, above=0.)
        self.inductance = config.getfloat("inductance", None, above=0.)
        self.holding_torque = config.getfloat("holding_torque", None, above=0.)
        self.max_current = config.getfloat("max_current", None, above=0.)
        self.steps = config.getint("steps_per_revolution", None, minval=1)
        self.voltage = config.getfloat("voltage", None, above=0., maxval=60.)
        self.coolstep = config.getboolean("coolstep", False)

    def get_status(self, eventtime=None):
        return {"stepper": self.name, "motor": self.motor,
                "resistance": self.resistance, "inductance": self.inductance,
                "holding_torque": self.holding_torque,
                "max_current": self.max_current,
                "steps_per_revolution": self.steps, "voltage": self.voltage,
                "coolstep": self.coolstep}


def load_config_prefix(config):
    return MotionCalDriver(config)
