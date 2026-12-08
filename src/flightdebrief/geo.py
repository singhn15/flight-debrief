"""Great-circle distance and bearing, vectorized over numpy arrays.

Ports docs/missed_thermals.py's haversine()/bearing() (lines 9-21), widened
to accept scalars or arrays so series.py can call them once over a whole
flight instead of looping in Python.
"""
from __future__ import annotations

import numpy as np

EARTH_RADIUS_M = 6371000.0


def haversine(lat1, lon1, lat2, lon2):
    """Great-circle distance in meters between (lat1, lon1) and (lat2, lon2),
    each in degrees. Accepts scalars or numpy arrays (broadcasting rules
    apply)."""
    lat1, lon1, lat2, lon2 = map(np.asarray, (lat1, lon1, lat2, lon2))
    p1, p2 = np.radians(lat1), np.radians(lat2)
    dphi = np.radians(lat2 - lat1)
    dlambda = np.radians(lon2 - lon1)
    a = np.sin(dphi / 2) ** 2 + np.cos(p1) * np.cos(p2) * np.sin(dlambda / 2) ** 2
    return 2 * EARTH_RADIUS_M * np.arcsin(np.sqrt(a))


def bearing(lat1, lon1, lat2, lon2):
    """Initial bearing in degrees [0, 360) from (lat1, lon1) toward
    (lat2, lon2), each in degrees. Accepts scalars or numpy arrays."""
    lat1, lon1, lat2, lon2 = map(np.asarray, (lat1, lon1, lat2, lon2))
    p1, p2 = np.radians(lat1), np.radians(lat2)
    dlambda = np.radians(lon2 - lon1)
    y = np.sin(dlambda) * np.cos(p2)
    x = np.cos(p1) * np.sin(p2) - np.sin(p1) * np.cos(p2) * np.cos(dlambda)
    return (np.degrees(np.arctan2(y, x)) + 360) % 360


def signed_heading_delta(a, b):
    """Signed difference b - a in degrees, wrapped to [-180, 180).

    Used for turn-rate and total-degrees-turned calculations. An exact 180
    degree reversal is genuinely ambiguous -- equally a left or a right turn
    -- and resolves to -180 here, matching the prototypes' formula.
    """
    a, b = np.asarray(a), np.asarray(b)
    return (b - a + 180) % 360 - 180


def local_xy(lat, lon, lat0, lon0):
    """Equirectangular projection to local meters around (lat0, lon0).
    Not for distance measurement (haversine is used for that) -- only for
    the circle-centre / principal-axis geometry in segments.py and wind.py,
    which both need a flat coordinate system. Ports the kx/ky projection in
    docs/igc_analyze.py lines 198-201."""
    lat, lon = np.asarray(lat), np.asarray(lon)
    kx = 111320.0 * np.cos(np.radians(lat0))
    ky = 110574.0
    x = (lon - lon0) * kx
    y = (lat - lat0) * ky
    return x, y
