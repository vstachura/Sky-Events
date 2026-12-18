#!/usr/bin/env python3
"""sky_eclipses.py - upcoming lunar and solar eclipses as seen from a site, computed locally.

No outside data: everything comes from the JPL ephemeris (data/de421.bsp, valid to 2053).

  lunar eclipses - found by Skyfield; contact times from the Moon's path through Earth's shadow
  solar eclipses - found here: at each new Moon, does the Moon's disk overlap the Sun's as seen
                   from the site (so parallax is included)? Total/annular/partial, with times.

Each event says whether it is observable from the site (Moon or Sun above the horizon mask).

Usage:
    python sky_eclipses.py --site home --days 730
    python sky_eclipses.py --site home --start 2024-04-01 --days 30   # test: 2024 total solar eclipse
"""
import argparse
import sys
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import numpy as np
from skyfield import almanac, eclipselib
from skyfield.api import Loader, wgs84
from skyfield.functions import angle_between

import sky_digest as sd

UTC = timezone.utc
DEFAULT_DAYS = 730
MAX_DAYS = 3650
SUN_RADIUS_KM = 696340.0
MOON_RADIUS_KM = 1737.4
LUNAR_TYPES = ["Penumbral", "Partial", "Total"]


def _times(center, half_h, step_s):
    n = int(half_h * 3600 / step_s)
    return [center + timedelta(seconds=step_s * k) for k in range(-n, n + 1)]


def _first_last(flags, times):
    idx = np.where(flags)[0]
    return (times[int(idx[0])], times[int(idx[-1])]) if len(idx) else (None, None)


def _setup(site):
    mask = {int(k): v for k, v in site["horizon_mask_deg"].items()}
    load = Loader(str(sd.ROOT / "data"))
    eph = load("de421.bsp")
    ts = load.timescale()
    observer = eph["earth"] + wgs84.latlon(site["latitude"]["decimal"], site["longitude"]["decimal"],
                                           elevation_m=site.get("elevation_m") or 0.0)
    return mask, eph, ts, observer


# --- Lunar eclipses -----------------------------------------------------------
def _lunar(mask, eph, ts, observer, t0, t1):
    out = []
    te, codes, det = eclipselib.lunar_eclipses(ts.from_datetime(t0), ts.from_datetime(t1), eph)
    for i in range(len(te)):
        peak = te[i].utc_datetime()
        times = _times(peak, 5, 60)
        t = ts.from_datetimes(times)
        earth = eph["earth"]
        sun_v = earth.at(t).observe(eph["sun"]).position.au
        moon_v = earth.at(t).observe(eph["moon"]).position.au
        sep = angle_between(-sun_v, moon_v)                 # Moon to the centre of Earth's shadow
        pr, ur, mr = (float(det[k][i]) for k in ("penumbra_radius_radians", "umbra_radius_radians",
                                                  "moon_radius_radians"))
        p1, p4 = _first_last(sep < pr + mr, times)
        u1, u4 = _first_last(sep < ur + mr, times)
        u2, u3 = _first_last(sep < ur - mr, times)
        moon = observer.at(t).observe(eph["moon"]).apparent()
        alt, az, _ = moon.altaz()
        up = alt.degrees > sd.mask_alt(mask, az.degrees)
        k_max = int(np.abs(np.array([(x - peak).total_seconds() for x in times])).argmin())
        first, last = (u1, u4) if u1 else (p1, p4)           # the part worth watching
        in_window = np.array([first <= x <= last for x in times])
        share = float(up[in_window].mean()) if in_window.any() else 0.0
        in_totality = np.array([bool(u2) and u2 <= x <= u3 for x in times])
        out.append({"type": "lunar", "kind": LUNAR_TYPES[int(codes[i])], "max": peak,
                    "u1": u1, "u2": u2, "u3": u3, "u4": u4,
                    "alt": float(alt.degrees[k_max]), "az": float(az.degrees[k_max]),
                    "share_visible": share, "totality_visible": bool(in_totality.any() and up[in_totality].any()),
                    "observable": share > 0})
    return out


# --- Solar eclipses -----------------------------------------------------------
def _solar_pass(mask, eph, ts, observer, times):
    t = ts.from_datetimes(times)
    sun = observer.at(t).observe(eph["sun"]).apparent()
    moon = observer.at(t).observe(eph["moon"]).apparent()
    sun_r = np.arcsin(SUN_RADIUS_KM / sun.distance().km)
    moon_r = np.arcsin(MOON_RADIUS_KM / moon.distance().km)
    sep = moon.separation_from(sun).radians
    alt, az, _ = sun.altaz()
    return {"sep": sep, "sun_r": sun_r, "moon_r": moon_r,
            "inside": sep < sun_r + moon_r, "central": sep < np.abs(moon_r - sun_r),
            "alt": alt.degrees, "az": az.degrees,
            "up": alt.degrees > sd.mask_alt(mask, az.degrees)}


def _solar(mask, eph, ts, observer, t0, t1):
    out = []
    tn, phase = almanac.find_discrete(ts.from_datetime(t0), ts.from_datetime(t1), almanac.moon_phases(eph))
    for t_new in tn[phase == 0]:
        centre = t_new.utc_datetime()
        # Quick screen: an eclipse needs the Moon within ~2.2 degrees of the Sun geocentrically.
        e = eph["earth"].at(ts.from_datetime(centre))
        if e.observe(eph["moon"]).separation_from(e.observe(eph["sun"])).degrees > 2.2:
            continue
        coarse_times = _times(centre, 4, 60)
        coarse = _solar_pass(mask, eph, ts, observer, coarse_times)
        if not coarse["inside"].any():
            continue
        c1, c4 = _first_last(coarse["inside"], coarse_times)
        # If the Sun never clears the true horizon during the overlap, nothing happens for this
        # site (the Moon's shadow misses it); skip instead of listing a phantom eclipse.
        in_window = np.array([c1 <= x <= c4 for x in coarse_times])
        if not (coarse["alt"][in_window] > 0).any():
            continue
        fine_times = _times(coarse_times[int(coarse["sep"].argmin())], 0.75, 5)   # 5-second steps
        fine = _solar_pass(mask, eph, ts, observer, fine_times)
        k = int(fine["sep"].argmin())
        c2, c3 = _first_last(fine["central"], fine_times)
        sr, mr = fine["sun_r"][k], fine["moon_r"][k]
        if fine["central"].any():
            kind, magnitude = ("Total" if mr >= sr else "Annular"), float(mr / sr)
        else:
            kind, magnitude = "Partial", float((sr + mr - fine["sep"][k]) / (2 * sr))
        out.append({"type": "solar", "kind": kind, "max": fine_times[k], "c1": c1, "c4": c4,
                    "c2": c2, "c3": c3, "magnitude": magnitude,
                    "alt": float(fine["alt"][k]), "az": float(fine["az"][k]),
                    "observable": bool(fine["up"][k]),
                    "central_seconds": (c3 - c2).total_seconds() + 5 if c2 and c3 else 0.0})
    return out


def find_eclipses(site, tz, days=DEFAULT_DAYS, start=None):
    """Lunar and solar eclipses seen from the site in the next `days` days, soonest first."""
    days = max(1, min(int(days), MAX_DAYS))
    mask, eph, ts, observer = _setup(site)
    t0 = datetime.combine(start, time(0, 0), tz).astimezone(UTC) if start else datetime.now(UTC)
    t1 = t0 + timedelta(days=days)
    events = _lunar(mask, eph, ts, observer, t0, t1) + _solar(mask, eph, ts, observer, t0, t1)
    events.sort(key=lambda ev: ev["max"])
    return events


# --- Plain-words descriptions (the 4B model misreads raw numbers) ---------------
def _hm(dt, tz):
    return dt.astimezone(tz).strftime("%H:%M") if dt else "-"


def _day(dt, tz):
    return dt.astimezone(tz).strftime("%a %b %d, %Y")


def describe(ev, site_name, tz):
    direction = sd.DIRECTION_WORDS[sd.compass(ev["az"])]
    if ev["type"] == "lunar":
        head = f"{ev['kind']} lunar eclipse on {_day(ev['max'], tz)}: maximum {_hm(ev['max'], tz)}"
        if ev["kind"] == "Penumbral":
            head += " (only a faint shading of the Moon, hard to notice)"
        else:
            head += f"; Earth's dark shadow starts to cover the Moon {_hm(ev['u1'], tz)}"
            if ev["kind"] == "Total":
                head += f", totality {_hm(ev['u2'], tz)}-{_hm(ev['u3'], tz)}"
            head += f", and it leaves {_hm(ev['u4'], tz)}"
        if not ev["observable"]:
            return f"{head}. Observable from {site_name}: NO (the Moon is below your horizon or behind your trees)."
        how = ("the whole eclipse is visible" if ev["share_visible"] > 0.95
               else "only part of it is visible (the Moon rises or sets during it)")
        extra = ""
        if ev["kind"] == "Total":
            extra = "; totality is visible" if ev["totality_visible"] else "; totality happens while the Moon is down"
        return (f"{head}. Observable from {site_name}: YES, {how}{extra}. At maximum the Moon is "
                f"{ev['alt']:.0f} degrees up toward the {direction}. Safe to watch with the naked eye.")
    if ev["kind"] == "Partial":
        what = f"the Moon covers about {ev['magnitude'] * 100:.0f}% of the Sun's width at maximum"
    else:
        what = (f"{'totality' if ev['kind'] == 'Total' else 'the ring of fire'} "
                f"{_hm(ev['c2'], tz)}-{_hm(ev['c3'], tz)} (about {ev['central_seconds'] / 60:.1f} minutes)")
    label = "Partial" if ev["kind"] == "Partial" else ev["kind"].upper()
    head = (f"{label} solar eclipse on {_day(ev['max'], tz)}: starts {_hm(ev['c1'], tz)}, maximum "
            f"{_hm(ev['max'], tz)}, ends {_hm(ev['c4'], tz)}; {what}")
    if not ev["observable"]:
        return (f"{head}. Observable from {site_name}: NO (the Sun is below your horizon or behind "
                f"your trees at maximum).")
    return (f"{head}. Observable from {site_name}: YES; at maximum the Sun is {ev['alt']:.0f} degrees up "
            f"toward the {direction}. Never look at the Sun without certified eclipse glasses or a "
            f"proper solar filter.")


def main():
    parser = argparse.ArgumentParser(description="Upcoming eclipses seen from a site")
    parser.add_argument("--site", help="site id from profile.json (default: profile default_site)")
    parser.add_argument("--days", type=int, default=DEFAULT_DAYS)
    parser.add_argument("--start", help="start date YYYY-MM-DD (default: now)")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    profile = sd.load_profile()
    site = sd.pick_site(profile, args.site or profile["default_site"])
    tz = ZoneInfo(profile["timezone"])
    start = date.fromisoformat(args.start) if args.start else None
    events = find_eclipses(site, tz, args.days, start)
    print(f"{len(events)} eclipse(s) for {site['name']}, next {args.days} days:\n")
    for ev in events:
        print("- " + describe(ev, site["name"], tz))


if __name__ == "__main__":
    main()
