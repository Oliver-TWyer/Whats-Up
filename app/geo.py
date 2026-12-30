"""Small geometry helpers (no dependencies)."""
from __future__ import annotations

import math

EARTH_RADIUS_KM = 6371.0088
KM_PER_NM = 1.852


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance between two points in kilometres."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(math.sqrt(a))


def km_to_nm(km: float) -> float:
    return km / KM_PER_NM


def is_wow(plane, max_distance_km: float, max_altitude_ft: float) -> bool:
    """A plane is a WOW PLANE when it's airborne, close and low."""
    return (
        not plane.on_ground
        and plane.alt_ft is not None
        and plane.dist_km <= max_distance_km
        and plane.alt_ft <= max_altitude_ft
    )
