"""MotionCal: integrated motion calibration for Klipper and Kalico printers.

0.5: full feature set. Phase correction (engine, calibration, verification),
input shaper (Klipper's fit, Wobblescope standard), belts, vibrations profile,
axes map, capture health, motor survey, before/after reports and run
comparison.
"""

__version__ = "0.43.0"

# The install revision: a whole number that goes up by one whenever a new
# version needs install.sh to be run again (a changed service unit, a new
# link into Klipper). An update through Moonraker only pulls the files and
# restarts the services; install.sh does not run by itself. install.sh
# records this number in the data folder, and MotionCal says so at start
# when the recorded one is lower (motioncal/installrev.py). Revision 1 is
# what every installer from 0.30.0 to 0.40.3 sets up. Keep the line in
# exactly this form: install.sh reads it.
INSTALL_REV = 1
