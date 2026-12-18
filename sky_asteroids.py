#!/usr/bin/env python3
"""sky_asteroids.py - asteroid (and planet/moon) occultations of stars, from IOTA's prediction files.

Source: the International Occultation Timing Association (IOTA) publishes event lists as XML
input files for the Occult software at https://occultations.org/publications/rasc/<year>/.
They are public; downloading them sends nothing about you. This module reads them, keeps the
events whose star is magnitude 10 or brighter (visual), works out the shadow path with the
Besselian-style elements in each file, and says how close the path comes to your sites.

What it covers (as of Dec 2026, and only as far as IOTA has posted):
  2026: ALL North American main-belt events to mag 10.3, plus special categories
  2027: special categories only (near-Earth asteroids, asteroids with moons, Trojans, planet
        and moon events), worldwide; IOTA has not posted a complete 2027 list yet.
Add files to FILES when IOTA posts more (watch the folder for the year).

Accuracy: the geometry reproduces IOTA's published map for the Oct 12, 2026 occultation of
UCAC4 305-135676 by (19690) 1999 RD212 (path through the Mississippi delta, Pensacola and Macon),
and the sub-stellar longitude in the file to 0.0004 degrees. Real paths still shift by tens of km
as orbits improve, so confirm with IOTA's Occult Watcher before travelling.

Usage:
    python sky_asteroids.py --days 60                      # all your sites, next 60 days
    python sky_asteroids.py --lat 30.42 --lon -87.22 --name Pensacola --start 2026-10-11 --days 2
"""
import argparse
import math
import ssl
import sys
import time as _time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import certifi
import numpy as np
from skyfield import framelib
from skyfield.api import Loader, Star, wgs84

import sky_digest as sd

UTC = timezone.utc
ER_KM = 6378.137
BASE = "https://occultations.org/publications/rasc/{year}/{name}"
# (year, file). The 2026 files are North American subsets (small); 2027 files are worldwide.
FILES = [
    (2026, "nam26all.xml"),                       # ALL North American main-belt events to mag 10.3
    (2026, "namEnd26MBmostSpecial.xml"),
    (2026, "nam26endSelectedNEAsToMag14.xml"),
    (2026, "nam26Trojans.xml"),
    (2026, "nam26PlanetsAndSats.xml"),
    (2026, "End2026-19690.xml"),                  # possible contact binary; worldwide, small
    (2027, "2027MBmostSpecialToMag15.xml"),
    (2027, "2027NEAsToMag14.xml"),
    (2027, "2027Trojans.xml"),
    (2027, "2027PlanetsAndSats.xml"),
    (2027, "2027-19690.xml"),
]
CACHE_DAYS = 7
DEFAULT_MAX_MAG = 10.0
DEFAULT_TRAVEL_KM = 150.0
DARK_SUN_ALT = -12.0          # nautical twilight or darker, for stars up to mag 10


# --- Downloading ------------------------------------------------------------------
def _fetch(url, dest):
    dest.parent.mkdir(parents=True, exist_ok=True)
    for ctx in (ssl.create_default_context(), ssl.create_default_context(cafile=certifi.where())):
        try:
            with urllib.request.urlopen(url, timeout=120, context=ctx) as r, open(dest, "wb") as f:
                while chunk := r.read(1 << 20):
                    f.write(chunk)
            return True
        except ssl.SSLError:
            continue
        except Exception:
            return False
    return False


def _local_file(year, name):
    path = sd.ROOT / "data" / "iota" / f"{year}_{name}"
    stale = (not path.exists()) or (_time.time() - path.stat().st_mtime) > CACHE_DAYS * 86400
    if stale:
        ok = _fetch(BASE.format(year=year, name=name), path)
        if not ok and not path.exists():
            return None          # offline and nothing cached
    return path


# --- Parsing ----------------------------------------------------------------------
def _parse_events(path, start, end, max_mag):
    out = []
    for _, el in ET.iterparse(path, events=("end",)):
        if el.tag != "Event":
            continue
        try:
            e = el.find("Elements").text.split(",")
            y, m, d, t0 = int(e[2]), int(e[3]), int(e[4]), float(e[5])
            when = datetime(y, m, d, tzinfo=UTC) + timedelta(hours=t0)
            if not (start - timedelta(hours=6) <= when <= end):
                continue
            star = el.find("Star").text.split(",")
            vmag = float(star[4])
            if vmag > max_mag:
                continue
            c = [float(v) for v in e[6:14]]
            obj = el.find("Object").text.split(",")
            out.append({
                "id": (el.findtext("ID") or "").strip() or f"{obj[0]}|{star[0]}|{when:%Y%m%d}",
                "t0": when, "X": [c[0], c[2], c[4], c[6]], "Y": [c[1], c[3], c[5], c[7]],
                "star_id": star[0], "star_ra": float(star[1]), "star_dec": float(star[2]),
                "app_ra": float(star[9]), "app_dec": float(star[10]), "vmag": vmag,
                "number": int(obj[0]) if obj[0].strip().lstrip("-").isdigit() else 0,
                "name": obj[1].strip(), "ast_mag": float(obj[2]), "diameter": float(obj[3]),
            })
        except Exception:
            continue               # skip a malformed event, keep the rest
        finally:
            el.clear()
    return out


def load_events(start, end, max_mag=DEFAULT_MAX_MAG):
    """All unique events with star V <= max_mag between start and end (UTC datetimes)."""
    seen, events, missing = set(), [], []
    for year, name in FILES:
        if not (start.year <= year <= end.year):
            continue
        path = _local_file(year, name)
        if path is None:
            missing.append(name)
            continue
        for ev in _parse_events(path, start, end, max_mag):
            if ev["id"] not in seen:
                seen.add(ev["id"])
                events.append(ev)
    return events, missing


# --- Geometry ---------------------------------------------------------------------
def _rel(ts, lat, lon, ev, hours):
    """Observer minus shadow centre in the fundamental plane (km), at hours after T0."""
    hours = np.atleast_1d(np.asarray(hours, dtype=float))
    t = ts.from_datetimes([ev["t0"] + timedelta(hours=float(h)) for h in hours])
    a, d = math.radians(ev["app_ra"] * 15), math.radians(ev["app_dec"])
    px, py, pz = wgs84.latlon(lat, lon).at(t).frame_xyz(framelib.true_equator_and_equinox_of_date).km
    xi = -px * math.sin(a) + py * math.cos(a)
    eta = -px * math.sin(d) * math.cos(a) - py * math.sin(d) * math.sin(a) + pz * math.cos(d)
    sx = sum(ev["X"][k] * hours**k for k in range(4)) * ER_KM
    sy = sum(ev["Y"][k] * hours**k for k in range(4)) * ER_KM
    return xi - sx, eta - sy


def closest_approach(ts, lat, lon, ev):
    """(hours after T0, miss distance km) at the moment the shadow centre is closest to the site.

    The shadow moves tens of km/s, so a time grid would be far too coarse; instead iterate the
    straight-line closest-approach solution using the relative velocity."""
    h, dh = 0.0, 1.0 / 3600
    miss = None
    for _ in range(8):
        rx, ry = _rel(ts, lat, lon, ev, [h, h + dh])
        vx, vy = (rx[1] - rx[0]) / dh, (ry[1] - ry[0]) / dh
        speed2 = vx * vx + vy * vy
        if speed2 == 0:
            break
        step = -(rx[0] * vx + ry[0] * vy) / speed2
        h += step
        miss = float(math.hypot(rx[0], ry[0]))
        if abs(step) < 0.01 / 3600 or abs(h) > 4:
            break
    rx, ry = _rel(ts, lat, lon, ev, [h])
    return h, float(math.hypot(rx[0], ry[0]))


def site_view(ts, eph, site, ev, mask):
    """How the event looks from one site: miss distance, timing, star height, Sun height."""
    lat, lon = site["latitude"]["decimal"], site["longitude"]["decimal"]
    h, miss = closest_approach(ts, lat, lon, ev)
    when = ev["t0"] + timedelta(hours=h)
    t = ts.from_datetime(when)
    observer = eph["earth"] + wgs84.latlon(lat, lon, elevation_m=site.get("elevation_m") or 0.0)
    alt, az, _ = observer.at(t).observe(Star(ra_hours=ev["star_ra"], dec_degrees=ev["star_dec"])).apparent().altaz()
    sun_alt = observer.at(t).observe(eph["sun"]).apparent().altaz()[0].degrees
    floor = float(sd.mask_alt(mask, np.array([az.degrees]))[0])
    return {"miss_km": miss, "time": when, "star_alt": float(alt.degrees), "star_az": float(az.degrees),
            "sun_alt": float(sun_alt), "mask": floor,
            "observable": bool(alt.degrees > floor and sun_alt < DARK_SUN_ALT)}


def find_occultations(profile, days=60, start=None, max_mag=DEFAULT_MAX_MAG, travel_km=DEFAULT_TRAVEL_KM,
                      sites=None):
    """Events with a star of magnitude <= max_mag passing within travel_km of any site."""
    tz = ZoneInfo(profile["timezone"])
    t0 = datetime.combine(start, time(0, 0), tz).astimezone(UTC) if start else datetime.now(UTC)
    t1 = t0 + timedelta(days=max(1, min(int(days), 400)))
    max_mag = min(float(max_mag), 12.0)
    events, missing = load_events(t0, t1, max_mag)

    load = Loader(str(sd.ROOT / "data"))
    eph, ts = load("de421.bsp"), load.timescale()
    sites = sites or profile["sites"]
    results = []
    for ev in events:
        views = {}
        for s in sites:
            mask = {int(k): v for k, v in s["horizon_mask_deg"].items()}
            v = site_view(ts, eph, s, ev, mask)
            if v["miss_km"] <= travel_km and v["observable"] and t0 <= v["time"] <= t1:
                views[s["id"]] = v
        if views:
            speed = math.hypot(ev["X"][1], ev["Y"][1]) * ER_KM / 3600          # km/s
            fs, fa = 10 ** (-0.4 * ev["vmag"]), 10 ** (-0.4 * ev["ast_mag"])
            results.append({**ev, "views": views, "speed_kms": speed,
                            "duration_s": ev["diameter"] / speed if speed else 0.0,
                            "drop": 2.5 * math.log10((fs + fa) / fa)})
    results.sort(key=lambda r: min(v["time"] for v in r["views"].values()))
    return results, missing, len(events)


# --- Plain-words descriptions ---------------------------------------------------------
def _local(dt, tz):
    return dt.astimezone(tz).strftime("%a %b %d, %H:%M:%S")


def describe(r, profile):
    tz = ZoneInfo(profile["timezone"])
    names = {s["id"]: s["name"] for s in profile["sites"]}
    body = f"({r['number']}) {r['name']}" if r["number"] > 0 else r["name"]
    width = r["diameter"]
    head = (f"{body} (about {r['diameter']:.0f} km across) passes in front of a magnitude {r['vmag']:.1f} "
            f"star ({r['star_id']}); the star fades by about {r['drop']:.1f} magnitudes for up to "
            f"{r['duration_s']:.1f} seconds")
    ordered = sorted(r["views"].items(), key=lambda kv: kv[1]["miss_km"])
    sid, v = ordered[0]                                   # the closest of your sites
    if v["miss_km"] <= width / 2:
        where = f"{names[sid]} is INSIDE the shadow path"
    else:
        where = (f"from {names[sid]} you would drive about {v['miss_km']:.0f} km to reach the center "
                 f"of the shadow path")
    text = (f"{head}. Closest site: {where}. It happens at {_local(v['time'], tz)}, with the star "
            f"{v['star_alt']:.0f} degrees up toward the {sd.DIRECTION_WORDS[sd.compass(v['star_az'])]} "
            f"in a dark sky")
    others = [f"{names[s]} {x['miss_km']:.0f} km" for s, x in ordered[1:]]
    return text + (f". Drive distance to the path from the other sites: {', '.join(others)}" if others else "")


FOOTER = ("Each of these is an opportunity if you drive to the path: you must stand within a few km of "
          "the shadow's center line (it is only about the asteroid's width). Predictions shift by tens "
          "of km, so confirm with IOTA's Occult Watcher before you go.")


def main():
    parser = argparse.ArgumentParser(description="Asteroid occultations of stars from IOTA predictions")
    parser.add_argument("--days", type=int, default=60)
    parser.add_argument("--start", help="start date YYYY-MM-DD (default: now)")
    parser.add_argument("--max-mag", type=float, default=DEFAULT_MAX_MAG, help="faintest star (visual mag)")
    parser.add_argument("--travel-km", type=float, default=DEFAULT_TRAVEL_KM)
    parser.add_argument("--lat", type=float)
    parser.add_argument("--lon", type=float)
    parser.add_argument("--name", default="Test site")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    profile = sd.load_profile()
    sites = None
    if args.lat is not None and args.lon is not None:      # ad-hoc site, for testing
        sites = [{"id": "test", "name": args.name, "latitude": {"decimal": args.lat},
                  "longitude": {"decimal": args.lon}, "horizon_mask_deg": {str(a): 0 for a in range(0, 360, 10)}}]
        profile = {**profile, "sites": sites}
    start = date.fromisoformat(args.start) if args.start else None
    results, missing, scanned = find_occultations(profile, args.days, start, args.max_mag, args.travel_km, sites)
    print(f"{len(results)} occultation(s) of stars brighter than mag {args.max_mag:g} within "
          f"{args.travel_km:g} km of your sites ({scanned} events scanned in IOTA's files"
          + (f"; could not download: {', '.join(missing)}" if missing else "") + "):\n")
    for r in results:
        print("- " + describe(r, profile))
    print("\n" + FOOTER)


if __name__ == "__main__":
    main()
