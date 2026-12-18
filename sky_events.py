#!/usr/bin/env python3
"""sky_events.py - upcoming conjunctions and Moon occultations, computed locally.

No outside data is used: positions come from the JPL ephemeris Skyfield already loaded
(data/de421.bsp), seen from the chosen site, so Moon parallax is included.

  conjunction  - two bodies pass close together in the sky (planet-planet, Moon-planet)
  occultation  - the Moon passes in front of a planet or a bright star

Each event says whether it is observable from the site: dark enough (Sun below -6 degrees)
and above the horizon mask (trees/house).

Usage:
    python sky_events.py --site baa --days 30
    python sky_events.py --site baa --start 2020-12-19 --days 5   # test: Jupiter-Saturn 2020
"""
import argparse
import sys
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import numpy as np
from skyfield.api import Loader, Star, wgs84

import sky_digest as sd

NAKED_EYE = ["Mercury", "Venus", "Mars", "Jupiter", "Saturn"]
PLANET_PLANET_MAX_SEP = 3.0   # degrees: closer than this is worth a mention
MOON_PLANET_MAX_SEP = 5.0     # the Moon often passes a planet at 3-5 degrees
MOON_RADIUS_KM = 1737.4
COARSE_STEP_MIN = 30
MAX_DAYS = 90

# Bright stars the Moon can pass in front of (near the ecliptic). J2000, rounded.
STARS = [
    ("Aldebaran", (4, 35, 55.2),  (16, 30, 33)),
    ("Regulus",   (10, 8, 22.3),  (11, 58, 2)),
    ("Spica",     (13, 25, 11.6), (-11, 9, 41)),
    ("Antares",   (16, 29, 24.5), (-26, 25, 55)),
    ("Acrab (Beta Scorpii)", (16, 5, 26.2), (-19, 48, 19)),
    ("Alcyone (Pleiades)",   (3, 47, 29.1), (24, 6, 19)),
]

UTC = timezone.utc


def _local(dt, tz):
    return dt.astimezone(tz)


def _stamp(dt):
    return dt.strftime("%a %b %d %H:%M")


def _pair(ts, observer, sun, a, b, center, half_h, step_min, mask):
    """Fine-grained track of two bodies around `center` (UTC), as seen from the site."""
    n = int(half_h * 60 / step_min)
    times = [center + timedelta(minutes=step_min * k) for k in range(-n, n + 1)]
    t = ts.from_datetimes(times)
    app_a = observer.at(t).observe(a).apparent()
    app_b = observer.at(t).observe(b).apparent()
    alt_a, az_a, _ = app_a.altaz()
    alt_b, az_b, _ = app_b.altaz()
    sun_alt = observer.at(t).observe(sun).apparent().altaz()[0].degrees
    vis = ((sun_alt < sd.BRIGHT_SUN_ALT)
           & (alt_a.degrees > sd.mask_alt(mask, az_a.degrees))
           & (alt_b.degrees > sd.mask_alt(mask, az_b.degrees)))
    return {"times": times, "sep": app_a.separation_from(app_b).degrees,
            "alt_a": alt_a.degrees, "az_a": az_a.degrees,
            "alt_b": alt_b.degrees, "az_b": az_b.degrees,
            "sun": sun_alt, "vis": vis,
            "moon_r": np.degrees(np.arcsin(MOON_RADIUS_KM / app_a.distance().km))}


def _minima(sep, limit):
    return [i for i in range(1, len(sep) - 1)
            if sep[i] < sep[i - 1] and sep[i] <= sep[i + 1] and sep[i] < limit]


def find_events(site, tz, days=30, start=None):
    """Return upcoming conjunctions and Moon occultations for a site, sorted by time."""
    days = max(1, min(int(days), MAX_DAYS))
    mask = {int(k): v for k, v in site["horizon_mask_deg"].items()}
    now = datetime.now(UTC)
    start_dt = (datetime.combine(start, time(0, 0), tz).astimezone(UTC) if start else now)

    load = Loader(str(sd.ROOT / "data"))
    eph = load("de421.bsp")
    ts = load.timescale()
    observer = eph["earth"] + wgs84.latlon(site["latitude"]["decimal"], site["longitude"]["decimal"],
                                           elevation_m=site.get("elevation_m") or 0.0)
    sun = eph["sun"]

    bodies = {"Moon": eph["moon"]}
    for name in sd.PLANETS:
        bodies[name] = eph[f"{name.lower()} barycenter"]
    for name, ra, dec in STARS:
        bodies[name] = Star(ra_hours=ra, dec_degrees=dec)

    n = int(days * 24 * 60 / COARSE_STEP_MIN)
    coarse_times = [start_dt + timedelta(minutes=COARSE_STEP_MIN * k) for k in range(n + 1)]
    t = ts.from_datetimes(coarse_times)
    apps = {name: observer.at(t).observe(body).apparent() for name, body in bodies.items()}

    events = []

    # --- Conjunctions: local minima of the separation between two bodies ---
    pairs = [(a, b, PLANET_PLANET_MAX_SEP) for i, a in enumerate(NAKED_EYE) for b in NAKED_EYE[i + 1:]]
    pairs += [("Moon", p, MOON_PLANET_MAX_SEP) for p in NAKED_EYE]
    for a, b, limit in pairs:
        sep = apps[a].separation_from(apps[b]).degrees
        for i in _minima(sep, limit):
            f = _pair(ts, observer, sun, bodies[a], bodies[b], coarse_times[i], 18, 5, mask)
            k = int(f["sep"].argmin())
            ev = {"type": "conjunction", "a": a, "b": b, "time": f["times"][k], "sep": float(f["sep"][k]),
                  "observable": bool(f["vis"].any())}
            if ev["observable"]:
                kv = int(np.where(f["vis"], f["sep"], np.inf).argmin())
                ev.update(vis_time=f["times"][kv], vis_sep=float(f["sep"][kv]),
                          alt_a=float(f["alt_a"][kv]), alt_b=float(f["alt_b"][kv]),
                          az=float(f["az_a"][kv]))
            events.append(ev)

    # --- Occultations: the Moon's disk covers a planet or bright star ---
    targets = sd.PLANETS + [s[0] for s in STARS]
    for name in targets:
        sep = apps["Moon"].separation_from(apps[name]).degrees
        for i in _minima(sep, 2.0):
            f = _pair(ts, observer, sun, bodies["Moon"], bodies[name], coarse_times[i], 3, 1, mask)
            inside = f["sep"] < f["moon_r"]
            if not inside.any():
                continue
            idx = np.where(inside)[0]
            i0, i1 = int(idx[0]), int(idx[-1])
            mid = (i0 + i1) // 2
            ev = {"type": "occultation", "body": name, "start": f["times"][i0], "end": f["times"][i1],
                  "start_visible": bool(f["vis"][i0]), "end_visible": bool(f["vis"][i1]),
                  "mid_alt": float(f["alt_a"][mid]), "mid_az": float(f["az_a"][mid]),
                  "daylight": bool(f["sun"][mid] >= sd.BRIGHT_SUN_ALT)}
            ev["observable"] = ev["start_visible"] or ev["end_visible"]
            events.append(ev)

    events.sort(key=lambda e: e.get("time") or e["start"])
    return events


# --- Plain-words descriptions (the 4B model misreads raw degrees) -------------
def _closeness(sep):
    return "very close (under 1 degree)" if sep < 1 else "close" if sep < 2.5 else "moderately close"


def _where(az):
    return sd.DIRECTION_WORDS[sd.compass(az)]


def describe(ev, site_name, tz):
    if ev["type"] == "conjunction":
        a = "the Moon" if ev["a"] == "Moon" else ev["a"]
        when = _stamp(_local(ev["time"], tz))
        head = (f"{a} and {ev['b']}: {_closeness(ev['sep'])} pairing, {ev['sep']:.1f} degrees apart "
                f"at closest ({when})")
        if ev["observable"]:
            return (f"{head}. Observable from {site_name}: YES. Best view {_stamp(_local(ev['vis_time'], tz))}, "
                    f"{ev['vis_sep']:.1f} degrees apart, {ev['b']} {ev['alt_b']:.0f} degrees up toward the "
                    f"{_where(ev['az'])}.")
        return f"{head}. Observable from {site_name}: NO (they are never both up in a dark sky above your trees)."
    body = ev["body"]
    head = (f"Occultation: the Moon covers {body}, disappearing {_stamp(_local(ev['start'], tz))} "
            f"and reappearing {_stamp(_local(ev['end'], tz))}")
    if ev["observable"]:
        parts = []
        if ev["start_visible"]:
            parts.append("the disappearance is observable")
        if ev["end_visible"]:
            parts.append("the reappearance is observable")
        return (f"{head}. Observable from {site_name}: YES ({' and '.join(parts)}); Moon is "
                f"{ev['mid_alt']:.0f} degrees up toward the {_where(ev['mid_az'])}.")
    reason = "it happens in daylight or bright twilight" if ev["daylight"] else \
        "the Moon is below your horizon or behind your trees"
    return f"{head}. Observable from {site_name}: NO ({reason})."


def main():
    parser = argparse.ArgumentParser(description="Upcoming conjunctions and Moon occultations")
    parser.add_argument("--site", help="site id from profile.json (default: profile default_site)")
    parser.add_argument("--days", type=int, default=30)
    parser.add_argument("--start", help="start date YYYY-MM-DD (default: now)")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    profile = sd.load_profile()
    site = sd.pick_site(profile, args.site or profile["default_site"])
    tz = ZoneInfo(profile["timezone"])
    start = date.fromisoformat(args.start) if args.start else None
    events = find_events(site, tz, args.days, start)
    print(f"{len(events)} event(s) for {site['name']}, next {args.days} days:\n")
    for ev in events:
        print("- " + describe(ev, site["name"], tz))


if __name__ == "__main__":
    main()
