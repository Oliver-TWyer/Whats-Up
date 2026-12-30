import json
from pathlib import Path

import pytest

from app.geo import haversine_km
from app.sources.livefeed import normalise, parse_response, point_url

HOME = (51.4700, -0.4543)
FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "adsblol_point.json").read_text())


def by_hex(planes):
    return {p.hex: p for p in planes}


def test_parse_fixture_drops_ground_vehicle():
    planes = by_hex(parse_response(FIXTURE, *HOME))
    assert "42592e" not in planes  # SQB09, category C2 / t=GND
    assert len(planes) == 5


def test_airborne_plane_fields():
    p = by_hex(parse_response(FIXTURE, *HOME))["4080e4"]
    assert p.callsign == "BAW801"  # padding stripped
    assert p.alt_ft == 10000
    assert not p.on_ground
    assert p.track == pytest.approx(10.35)
    assert p.type == "A20N"
    assert p.dist_km > 0


def test_ground_aircraft_uses_heading_fallback():
    p = by_hex(parse_response(FIXTURE, *HOME))["400a25"]
    assert p.on_ground
    assert p.alt_ft == 0
    assert p.track == 180.0  # from true_heading


def test_missing_callsign_is_none():
    p = by_hex(parse_response(FIXTURE, *HOME))["ac76ff"]
    assert p.callsign is None


def test_sorted_by_distance():
    planes = parse_response(FIXTURE, *HOME)
    assert [p.dist_km for p in planes] == sorted(p.dist_km for p in planes)


def test_radius_filter():
    planes = parse_response(FIXTURE, *HOME, radius_km=13)
    assert planes and all(p.dist_km <= 13 for p in planes)


@pytest.mark.parametrize(
    "raw",
    [
        {},
        {"hex": "abc123"},                                         # no position
        {"hex": "abc123", "lat": 51.5, "lon": None},
        {"hex": "abc123", "lat": 51.5, "lon": -0.4, "seen_pos": 120},  # stale
        {"lat": 51.5, "lon": -0.4},                                # no hex
    ],
)
def test_unusable_entries_dropped(raw):
    assert normalise(raw, *HOME) is None


def test_tower_dropped():
    assert normalise({"hex": "42584b", "t": "TWR", "lat": 51.47, "lon": -0.45}, *HOME) is None


def test_minimal_entry():
    p = normalise({"hex": "ABC123", "lat": 51.5, "lon": -0.4}, *HOME)
    assert p.hex == "abc123"
    assert p.callsign is None and p.track is None and p.alt_ft is None


def test_garbage_response():
    assert parse_response({}, *HOME) == []
    assert parse_response({"ac": None}, *HOME) == []
    assert parse_response({"ac": ["x", 3]}, *HOME) == []


def test_point_url_converts_km_to_nm():
    assert point_url(51.47, -0.4543, 40) == \
        "https://opendata.adsb.fi/api/v3/lat/51.4700/lon/-0.4543/dist/22"
    assert point_url(51.47, -0.4543, 40, "adsblol") == \
        "https://api.adsb.lol/v2/point/51.4700/-0.4543/22"


def test_haversine_known_distance():
    # London Heathrow -> Gatwick is ~41 km
    assert haversine_km(51.4700, -0.4543, 51.1537, -0.1821) == pytest.approx(41, abs=1.5)
