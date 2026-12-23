"""Trinamic driver capability table.

Feature columns follow Klipper's config reference (which TMC config sections
exist and which fields each exposes). Phase-correction status records whether
a published report of step-timing correction on that driver was found
("reported") or the driver only exposes the register access it needs
("expected"). MotionCal's own phase module does not exist yet (phase 4).
"""

from dataclasses import dataclass, field, asdict


@dataclass(frozen=True)
class DriverCaps:
    section: str                 # Klipper config section prefix, e.g. "tmc5160"
    chips: tuple                 # chips normally configured with this section
    interface: str               # "spi", "uart" or "spi_or_uart"
    current_ref: str             # "sense_resistor" or "rref"
    stealthchop: bool
    interpolate: str             # "any" or "16_only"
    coolstep: bool
    fullstep_switch: bool        # high-velocity full-step switching
    sine_table: bool             # programmable microstep table (MSLUT)
    tpfd: bool                   # passive fast decay field exposed by Klipper
    phase_correction: str        # "reported" or "expected"
    notes: tuple = field(default_factory=tuple)

    def features(self):
        """MotionCal features available on this driver."""
        f = ["shaper", "belts", "vibrations", "driver_current", "driver_chopper",
             "phase_correction"]
        if self.sine_table:
            f.append("sine_table_offset")
        if self.fullstep_switch:
            f.append("fullstep_threshold")
        if self.tpfd:
            f.append("tpfd")
        return f

    def as_dict(self):
        d = asdict(self)
        d["features"] = self.features()
        return d


DRIVERS = {
    "tmc5160": DriverCaps(
        "tmc5160", ("TMC5160", "TMC2160"), "spi", "sense_resistor",
        True, "any", True, True, True, True, "reported"),
    "tmc2240": DriverCaps(
        "tmc2240", ("TMC2240",), "spi_or_uart", "rref",
        True, "any", True, True, True, True, "reported",
        ("Current is set through RREF (Klipper default 12000 ohm).",)),
    "tmc5262": DriverCaps(
        "tmc5262", ("TMC5262",), "spi", "rref",
        True, "any", False, False, True, True, "expected",
        ("Current is set through RREF; run_current picks the smallest "
         "hardware range.",)),
    "tmc2130": DriverCaps(
        "tmc2130", ("TMC2130",), "spi", "sense_resistor",
        True, "any", True, True, True, False, "expected"),
    "tmc2209": DriverCaps(
        "tmc2209", ("TMC2209", "TMC2226"), "uart", "sense_resistor",
        True, "any", True, False, False, False, "reported",
        ("Step filter (multistep_filt) with dual-edge stepping acts above "
         "about 750 full steps/s; recorded in the fingerprint.",)),
    "tmc2208": DriverCaps(
        "tmc2208", ("TMC2208", "TMC2224", "TMC2225"), "uart", "sense_resistor",
        True, "any", False, False, False, False, "expected",
        ("Step filter caveat as for TMC2209.",)),
    "tmc2660": DriverCaps(
        "tmc2660", ("TMC2660",), "spi", "sense_resistor",
        False, "16_only", False, False, False, False, "expected",
        ("Interpolation only at 16 microsteps; sense_resistor is required.",)),
}

NO_DRIVER = {
    "section": None, "chips": (), "interface": "none",
    "features": ["shaper", "belts", "vibrations"],
    "notes": ("Standalone or non-Trinamic driver: measurements only.",),
}


def caps_for(section_name):
    """Return DriverCaps for a config section name like 'tmc5160 stepper_x'."""
    prefix = section_name.split()[0].lower()
    return DRIVERS.get(prefix)
