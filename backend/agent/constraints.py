"""Evaluate user constraints against candidate evidence."""
from math import asin, cos, radians, sin, sqrt


def _distance_m(lat, lng, place):
    phi, other_phi = radians(lat), radians(place["lat"])
    delta = radians(place["lng"] - lng)
    value = sin((other_phi - phi) / 2)**2 + cos(phi) * cos(other_phi) * sin(delta / 2)**2
    return 12_742_000 * asin(sqrt(min(1, value)))


def evaluate_candidate(candidate, station, intent, rent):
    checks = {}
    if limit := intent.max_station_distance_m:
        places = station.get("data", {}).get("places", [])
        distance = min(
            (_distance_m(candidate["lat"], candidate["lng"], place)
             for place in places if "lat" in place and "lng" in place),
            default=None,
        )
        if distance is None:
            status = "not_met" if station["ok"] and not places and not station["data"].get("has_more") else "needs_verification"
        else:
            status = "met" if distance <= limit else "not_met"
        checks["station_distance_m"] = {"actual": distance, "limit": limit, "status": status}
    if limit := intent.max_monthly_rent_krw:
        value = rent.monthly_rent_krw if rent else None
        status = "needs_verification" if value is None else ("met" if value <= limit else "not_met")
        checks["monthly_rent_krw"] = {"actual": value, "limit": limit, "status": status}
    statuses = {item["status"] for item in checks.values()}
    if "not_met" in statuses:
        overall = "not_met"
    elif "needs_verification" in statuses:
        overall = "needs_verification"
    else:
        overall = "met"
    return checks, overall
