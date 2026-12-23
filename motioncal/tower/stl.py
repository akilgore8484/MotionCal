# MotionCal - shaper comparison tower: reading an STL file
#
# This file may be distributed under the terms of the GNU GPLv3 license.
"""Reads a triangle mesh from an STL file, text ("ASCII") or binary.

Only the corner points are used; the normals stored in the file are ignored
and the facing of each triangle is taken from the order of its corners.
"""
import os
import re
import struct

import numpy as np

from .errors import TowerError

MAX_BYTES = 64 * 1024 * 1024        # far above any tower model
MAX_TRIANGLES = 1000000

_VERTEX = re.compile(
    rb"vertex\s+([-+0-9.eE]+)\s+([-+0-9.eE]+)\s+([-+0-9.eE]+)", re.I)


def _binary(data):
    """Triangles of a binary STL, or None when the size does not fit one."""
    if len(data) < 84:
        return None
    count = struct.unpack_from("<I", data, 80)[0]
    if count < 1 or len(data) != 84 + 50 * count:
        return None
    if count > MAX_TRIANGLES:
        raise TowerError("The model file has too many triangles (%d)." % count)
    rec = np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")])
    return np.frombuffer(data, dtype=rec, count=count,
                         offset=84)["v"].astype(float)


def _ascii(data):
    found = _VERTEX.findall(data)
    if not found or len(found) % 3:
        return None
    if len(found) // 3 > MAX_TRIANGLES:
        raise TowerError("The model file has too many triangles (%d)."
                         % (len(found) // 3))
    try:
        return np.array(found, dtype=float).reshape(-1, 3, 3)
    except ValueError:
        return None


def read_stl(path):
    """The triangles of an STL file as an (n, 3, 3) array of millimetres."""
    try:
        found = os.path.isfile(path)
    except (TypeError, ValueError):
        found = False
    if not found:
        if isinstance(path, (str, bytes)) and os.path.exists(path):
            raise TowerError("This is not a model file: %s" % (path,))
        raise TowerError("The model file was not found: %s" % (path,))
    try:
        with open(path, "rb") as f:
            # never more than the limit, whatever the file claims to be
            data = f.read(MAX_BYTES + 1)
    except (OSError, MemoryError) as e:
        raise TowerError("The model file could not be read: %s" % e)
    if len(data) > MAX_BYTES:
        raise TowerError("The model file is too large to be the ringing "
                         "tower (more than %d MB)." % (MAX_BYTES // (1024 * 1024)))
    # A binary file is recognised by its exact length; text otherwise. (A
    # binary header may start with the word "solid", so that is no test.)
    tris = _binary(data)
    if tris is None:
        tris = _ascii(data)
    if tris is None or not len(tris):
        raise TowerError("The file is not an STL model: %s" % (path,))
    if not np.isfinite(tris).all():
        raise TowerError("The model file holds numbers that are not valid.")
    return tris
