#!/usr/bin/env python3
"""sky_comets.py - which comets are worth a look tonight, from the Minor Planet Center.

Data: the public Minor Planet Center file CometEls.txt (orbital elements for ~1000 comets),
downloaded into data/ and refreshed when more than a day old. Nothing about you is sent.
Skyfield turns each orbit into a position as seen from the site.

Brightness is only a rough estimate: m = g + 5*log10(distance from Earth) + k*log10(distance
from Sun), from the MPC's magnitude parameters. Real comets are often 1-2 magnitudes brighter
or fainter, and a large diffuse comet looks fainter than its number. Treat the list as a
"what to check" prompt, and cross-check against COBS or Sky & Telescope before heading out.

Usage:
    python sky_comets.py --site baa                 # tonight, comets brighter than mag 10
    python sky_comets.py --site darksite --max-mag 12
"""
import argparse
import json
import re
import ssl
import sys
import urllib.parse
import urllib.request
from datetime import date, timedelta, timezone
from zoneinfo import ZoneInfo

import certifi
import numpy as np
from skyfield import almanac
from skyfield.api import Loader, load_constellation_map, load_constellation_names, wgs84
from skyfield.constants import GM_SUN_Pitjeva_2005_km3_s2 as GM_SUN
from skyfield.data import mpc

import sky_digest as sd

DEFAULT_MAX_MAG = 10.0   # an 8-inch under Bortle 5-6 skies; raise it for dark-site hunting
MAX_MAG_CAP = 14.0
UTC = timezone.utc
COMET_FILE = "CometEls.txt"


def load_comet_table(load):
    """The MPC comet table, one row per comet. Falls back to the cached file when offline."""
    stale = (not load.exists(COMET_FILE)) or load.days_old(COMET_FILE) > 1
    try:
        with load.open(mpc.COMET_URL, reload=stale) as f:
            table = mpc.load_comets_dataframe(f)
    except Exception:
        if not load.exists(COMET_FILE):
            raise
        with load.open(mpc.COMET_URL) as f:
            table = mpc.load_comets_dataframe(f)
    table = table.dropna(subset=["magnitude_g", "magnitude_k"])
    return (table.sort_values("reference").groupby("designation", as_index=False).last()
            .set_index("designation", drop=False))


def _mag(row, r_au, delta_au):
    """MPC-parameter magnitude. Positions from the MPC are accurate (checked against JPL to
    about 1 arcsecond), but this brightness formula was 6-8 magnitudes too bright for the two
    comets checked, so it is used only to decide which comets to ask JPL about."""
    return row.magnitude_g + 5 * np.log10(delta_au) + row.magnitude_k * np.log10(r_au)


SCREEN_MARGIN = 4.5       # MPC estimates are unreliable, so screen generously, then ask JPL
HORIZONS_URL = "https://ssd.jpl.nasa.gov/api/horizons.api"
HORIZONS_CACHE = sd.ROOT / "data" / "horizons_mag.json"


def _horizons_name(designation):
    """'78P/Gehrels' -> '78P';  'C/2017 K2 (PANSTARRS)' -> 'C/2017 K2'."""
    m = re.match(r"^(\d+[PDCI])/", designation) or re.match(r"^([A-Z]/\d{4} [A-Z0-9]+)", designation)
    return m.group(1) if m else None


MAX_JPL_QUERIES = 25


def _cache_key(designation, when_utc):
    return f"{_horizons_name(designation)}|{when_utc:%Y-%m-%d}"


def horizons_total_mag(designation, when_utc, cache):
    """Total magnitude JPL Horizons predicts for a comet at a time, or None if unavailable.

    Uses Earth's centre as the viewpoint, so only the comet's name and a time leave this
    machine, never your location. Results are cached per comet per day."""
    name = _horizons_name(designation)
    if name is None:
        return None
    key = _cache_key(designation, when_utc)
    if key in cache:
        return cache[key]
    query = {"format": "text", "COMMAND": f"'DES={name};CAP'", "OBJ_DATA": "'NO'", "MAKE_EPHEM": "'YES'",
             "EPHEM_TYPE": "'OBSERVER'", "CENTER": "'500@399'", "QUANTITIES": "'9'",
             "START_TIME": f"'{when_utc:%Y-%m-%d %H:%M}'",
             "STOP_TIME": f"'{when_utc + timedelta(minutes=1):%Y-%m-%d %H:%M}'", "STEP_SIZE": "'1 m'"}
    url = HORIZONS_URL + "?" + urllib.parse.urlencode(query, quote_via=urllib.parse.quote)
    try:
        # certifi's bundle: this machine's default store rejects JPL's certificate chain.
        ctx = ssl.create_default_context(cafile=certifi.where())
        text = urllib.request.urlopen(url, timeout=30, context=ctx).read().decode()
        line = text.split("$$SOE")[1].split("$$EOE")[0].strip().splitlines()[0]
        m = re.search(r"(-?\d+\.\d+)\s+(?:-?\d+\.\d+|n\.a\.)\s*$", line)
        mag = float(m.group(1)) if m else None
    except Exception:
        return None          # not cached, so a later run can retry
    cache[key] = mag
    return mag


def _load_cache():
    try:
        return json.loads(HORIZONS_CACHE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_cache(cache):
    try:
        HORIZONS_CACHE.write_text(json.dumps(cache), encoding="utf-8")
    except Exception:
        pass


def find_comets(site, tz, evening=None, max_mag=DEFAULT_MAX_MAG):
    """Comets brighter than max_mag that clear the horizon mask in the dark tonight."""
    max_mag = min(float(max_mag), MAX_MAG_CAP)
    mask = {int(k): v for k, v in site["horizon_mask_deg"].items()}
    times = [x.astimezone(UTC) for x in sd.sample_times(tz, evening)]
    if not times:
        return {"comets": [], "dark": None, "screened": 0}

    load = Loader(str(sd.ROOT / "data"))
    eph = load("de421.bsp")
    ts = load.timescale()
    t = ts.from_datetimes(times)
    observer = eph["earth"] + wgs84.latlon(site["latitude"]["decimal"], site["longitude"]["decimal"],
                                           elevation_m=site.get("elevation_m") or 0.0)
    sun = eph["sun"]
    sun_app = observer.at(t).observe(sun).apparent()
    sun_alt = sun_app.altaz()[0].degrees
    dark_ok = sun_alt < sd.ASTRO_DARK_SUN_ALT
    if not dark_ok.any():
        return {"comets": [], "dark": None, "screened": 0}
    runs = sd.runs(dark_ok)
    run = sd.longest(runs)
    dark = (times[run[0]], times[run[1]])

    moon_app = observer.at(t).observe(eph["moon"]).apparent()
    moon_alt = moon_app.altaz()[0].degrees
    illum = (1 - np.cos(np.radians(almanac.moon_phase(eph, t[len(times) // 2]).degrees))) / 2
    moon_lit = np.where(moon_alt > 0, illum, 0.0)

    table = load_comet_table(load)
    t_mid = t[int(sun_alt.argmin())]
    screened = []
    for _, row in table.iterrows():            # quick screen at the darkest moment of the night
        try:
            orbit = mpc.comet_orbit(row, ts, GM_SUN)
            r = orbit.at(t_mid).distance().au
            delta = observer.at(t_mid).observe(sun + orbit).distance().au
            if _mag(row, r, delta) <= max_mag + SCREEN_MARGIN:
                screened.append((row, orbit))
        except Exception:
            continue

    constellation_at = load_constellation_map()
    names = dict(load_constellation_names())
    found = []
    for row, orbit in screened:
        body = sun + orbit
        astro = observer.at(t).observe(body)
        app = astro.apparent()
        alt, az, _ = app.altaz()
        mag = _mag(row, orbit.at(t).distance().au, astro.distance().au)
        visible = dark_ok & (alt.degrees > sd.mask_alt(mask, az.degrees))
        if not visible.any():
            continue
        vrun = sd.longest(sd.runs(visible))
        peak = int(np.where(visible, alt.degrees, -90).argmax())
        here = observer.at(t[peak]).observe(body)
        ra, dec, _ = here.radec()
        found.append({
            "name": row.designation, "mag": float(mag[peak]), "mag_source": "rough",
            "start": times[vrun[0]], "end": times[vrun[1]], "peak_time": times[peak],
            "peak_alt": float(alt.degrees[peak]), "peak_az": float(az.degrees[peak]),
            "elongation": float(app.separation_from(sun_app).degrees[peak]),
            "constellation": names.get(constellation_at(here), "unknown"),
            "ra": "{:02d}h{:02d}m".format(*(int(x) for x in ra.hms()[:2])),
            "dec": "{}{:02d}d{:02d}'".format("-" if dec.degrees < 0 else "+",
                                             *(abs(int(x)) for x in dec.dms()[:2])),
            "moon_sep": float(moon_app.separation_from(app).degrees[peak]) if moon_lit[peak] > 0.25 else None,
            "moon_lit": float(moon_lit[peak]),
        })
    # Ask JPL Horizons for each visible comet's real predicted brightness.
    # Brightest-looking first (by the rough MPC estimate), at most MAX_JPL_QUERIES new lookups
    # per run so JPL is not hammered; answers are cached for the day.
    cache = _load_cache()
    found.sort(key=lambda c: c["mag"])
    fresh = 0
    for c in found:
        if _cache_key(c["name"], c["peak_time"]) not in cache:
            if fresh >= MAX_JPL_QUERIES:
                continue
            fresh += 1
        jpl = horizons_total_mag(c["name"], c["peak_time"], cache)
        if jpl is not None:
            c["mag"], c["mag_source"] = jpl, "JPL"
    _save_cache(cache)
    candidates = len(found)
    found = [c for c in found if c["mag"] <= max_mag]
    found.sort(key=lambda c: c["mag"])
    return {"comets": found, "dark": dark, "screened": len(screened), "candidates": candidates,
            "jpl_checked": sum(1 for c in found if c["mag_source"] == "JPL")}


# --- Plain-words descriptions (the 4B model misreads raw numbers) --------------
def brightness_words(mag):
    if mag <= 6:
        return "bright, possibly visible to the naked eye or binoculars"
    if mag <= 9:
        return "moderate, an easy target in your 8-inch"
    if mag <= 11:
        return "dim, needs the 8-inch and a dark sky"
    return "very faint, only a dark site and averted vision"


def moon_words(c):
    if c["moon_sep"] is None:
        return "Moon is not a factor"
    if c["moon_lit"] > 0.5 and c["moon_sep"] < 40:
        return "Moon is VERY CLOSE and will wash it out"
    if c["moon_sep"] < 70 and c["moon_lit"] > 0.5:
        return "Moon is fairly close, some glare"
    return "Moon is far enough away"


def rating(c, bortle_num=None):
    if c["peak_alt"] < 20 or "VERY CLOSE" in moon_words(c) or c["mag"] > 11:
        return "POOR"
    if c["mag"] <= 9 and c["peak_alt"] >= 30 and "fairly close" not in moon_words(c):
        return "GOOD"
    if bortle_num and bortle_num >= 5 and c["mag"] > 9:
        return "POOR"
    return "FAIR"


def describe(c, site_name, bortle_num=None):
    hrs = (c["end"] - c["start"]).total_seconds() / 3600
    tz = ZoneInfo(sd.load_profile()["timezone"])
    s, e, p = (x.astimezone(tz) for x in (c["start"], c["end"], c["peak_time"]))
    when = f"visible {sd.hhmm(s)}-{sd.hhmm(e)} (about {hrs:.0f} h)" if hrs >= 1.5 else \
        f"visible only briefly, {sd.hhmm(s)}-{sd.hhmm(e)}"
    source = "per JPL Horizons" if c["mag_source"] == "JPL" else "ROUGH GUESS, JPL value unavailable"
    text = (f"{c['name']}: rating {rating(c, bortle_num)}; magnitude {c['mag']:.1f} {source} "
            f"({brightness_words(c['mag'])}); in {c['constellation']}; {when}; best at {sd.hhmm(p)}, "
            f"{c['peak_alt']:.0f} degrees up toward the {sd.DIRECTION_WORDS[sd.compass(c['peak_az'])]}; "
            f"{moon_words(c)}; for the GoTo controller RA {c['ra']} Dec {c['dec']}")
    if c["elongation"] < 30:
        text += "; close to the Sun in the sky, so low and in twilight"
    return text


def bortle_number(site):
    b = str(site.get("bortle") or "")
    return int(b[0]) if b[:1].isdigit() else None


def main():
    parser = argparse.ArgumentParser(description="Comets worth a look tonight")
    parser.add_argument("--site", help="site id from profile.json (default: profile default_site)")
    parser.add_argument("--date", help="evening date YYYY-MM-DD (default: tonight)")
    parser.add_argument("--max-mag", type=float, default=DEFAULT_MAX_MAG)
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    profile = sd.load_profile()
    site = sd.pick_site(profile, args.site or profile["default_site"])
    tz = ZoneInfo(profile["timezone"])
    evening = date.fromisoformat(args.date) if args.date else None
    res = find_comets(site, tz, evening, args.max_mag)
    print(f"{len(res['comets'])} comet(s) brighter than mag {args.max_mag:g} visible from {site['name']} "
          f"({res.get('candidates', 0)} comets are up tonight; JPL checked the brightness of "
          f"{res.get('jpl_checked', 0)} of the listed ones):\n")
    for c in res["comets"]:
        print("- " + describe(c, site["name"], bortle_number(site)))


if __name__ == "__main__":
    main()
