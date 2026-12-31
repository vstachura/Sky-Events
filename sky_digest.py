#!/usr/bin/env python3
"""sky_digest.py - a nightly "what's worth observing, and where to look" digest.

Python decides what is visible; the local model only writes the intro.

Each run:
  1. loads the observer profile (profile.json) and picks a site
  2. computes tonight's darkness, Moon phase and the position of every target
     (planets, Moon, 19 deep-sky objects) with Skyfield
  3. removes anything below the horizon mask (trees, house) or washed out by twilight
  4. fetches the cloud forecast from Open-Meteo
  5. asks the local Ollama model for a short intro (the list prints even if that fails)

Usage:
    python sky_digest.py                    # default site from profile.json, tonight
    python sky_digest.py --site darksite   # another site id from profile.json
    python sky_digest.py --date 2026-12-20  # the night starting on that evening
    python sky_digest.py --no-model         # skip the model intro
"""
import argparse
import json
import sys
import urllib.parse
import urllib.request
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
from skyfield import almanac
from skyfield.api import Loader, Star, wgs84

ROOT = Path(__file__).resolve().parent

# --- Settings ---------------------------------------------------------------
DEFAULT_MODEL = "qwen3.5:4b"
OLLAMA_HOST = "http://localhost:11434"
STEP_MINUTES = 10          # sampling step through the night
ASTRO_DARK_SUN_ALT = -18   # deep-sky objects need astronomical darkness
BRIGHT_SUN_ALT = -6        # planets and the Moon only need the sky to be dim
NIGHT_START_HOUR = 5       # before 05:00 local we are still in "last evening's" night

# --- Targets ----------------------------------------------------------------
PLANETS = ["Mercury", "Venus", "Mars", "Jupiter", "Saturn", "Uranus", "Neptune"]

# Deep-sky targets: the Messier catalog (plus the Double Cluster) from catalog/messier.json, built from
# OpenNGC by build_messier.py. J2000 coordinates; good for finding objects, not for precision work.
CATALOG = ROOT / "catalog" / "messier.json"
DEEP_SKY = json.loads(CATALOG.read_text(encoding="utf-8"))["objects"]
DIGEST_DSO_LIMIT = 15      # the plain digest lists this many deep-sky objects, brightest first


def dso_mag_limit(site):
    """Faintest deep-sky magnitude worth listing for a site's sky (8-inch scope)."""
    try:
        bortle = float(str(site.get("bortle")).split("-")[0])
    except ValueError:
        bortle = 4.0   # unknown Bortle: assume a dark site (the BAA observatory)
    return 10.5 if bortle <= 4 else 9.5

COMPASS = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE",
           "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"]
DIRECTION_WORDS = {"N": "north", "NNE": "north-northeast", "NE": "northeast", "ENE": "east-northeast",
                   "E": "east", "ESE": "east-southeast", "SE": "southeast", "SSE": "south-southeast",
                   "S": "south", "SSW": "south-southwest", "SW": "southwest", "WSW": "west-southwest",
                   "W": "west", "WNW": "west-northwest", "NW": "northwest", "NNW": "north-northwest"}


# --- Helpers ----------------------------------------------------------------
def compass(az_deg):
    return COMPASS[int((az_deg + 11.25) // 22.5) % 16]


def hhmm(dt):
    return dt.strftime("%H:%M")


def runs(flags):
    """Return (start, end) index pairs (inclusive) for each stretch of True."""
    out, start = [], None
    for i, f in enumerate(flags):
        if f and start is None:
            start = i
        elif not f and start is not None:
            out.append((start, i - 1))
            start = None
    if start is not None:
        out.append((start, len(flags) - 1))
    return out


def longest(run_list):
    return max(run_list, key=lambda r: r[1] - r[0]) if run_list else None


def fmt_ra_dec(ra_hours, dec_deg):
    h, m = divmod(round(ra_hours * 60), 60)
    d, dm = divmod(round(abs(dec_deg) * 60), 60)
    return f"RA {h % 24:02d}h{m:02d}m  Dec {'-' if dec_deg < 0 else '+'}{d:02d}d{dm:02d}'"


def load_profile():
    path = ROOT / "profile.json"
    if not path.exists():
        sys.exit("profile.json not found. Copy profile.example.json to profile.json and put in your "
                 "own sites (profile.json holds your coordinates, so it is never committed).")
    return json.loads(path.read_text(encoding="utf-8"))


def pick_site(profile, site_id):
    for s in profile["sites"]:
        if s["id"] == site_id:
            return s
    ids = ", ".join(s["id"] for s in profile["sites"])
    sys.exit(f"Unknown site '{site_id}'. Choices: {ids}")


def sample_times(tz, evening=None):
    """Noon-to-noon samples for the coming night (or the one in progress)."""
    now = datetime.now(tz)
    live = evening is None   # no --date given: drop samples that are already in the past
    if live:
        evening = now.date() if now.hour >= NIGHT_START_HOUR else now.date() - timedelta(days=1)
    start = datetime.combine(evening, time(12, 0), tz)
    n = int(24 * 60 / STEP_MINUTES) + 1
    times = [start + timedelta(minutes=STEP_MINUTES * k) for k in range(n)]
    return [t for t in times if t >= now] if live else times


# --- Astronomy --------------------------------------------------------------
def track(observer, t, body):
    app = observer.at(t).observe(body).apparent()
    alt, az, _ = app.altaz()
    return app, alt.degrees, az.degrees


def mask_alt(mask, az):
    """Minimum altitude from the horizon mask (10-degree steps) for each azimuth."""
    idx = (np.rint(az / 10).astype(int) % 36) * 10
    return np.array([mask.get(int(i), 20.0) for i in idx])


def moon_phase_name(angle):
    names = ["New Moon", "waxing crescent", "First Quarter", "waxing gibbous",
             "Full Moon", "waning gibbous", "Last Quarter", "waning crescent"]
    return names[int(((angle % 360) + 22.5) // 45) % 8]


def analyse(name, kind, body, observer, t, times, sky_ok, mask, moon_app, moon_up_illum, extra=None):
    """Classify one target as visible, blocked by the mask, or below the horizon."""
    app, alt, az = track(observer, t, body)
    floor = mask_alt(mask, az)
    visible = sky_ok & (alt > floor)
    info = {"name": name, "kind": kind, "extra": extra or {}}
    if visible.any():
        run = longest(runs(visible))
        peak = int(np.where(visible, alt, -90).argmax())
        info.update(status="visible", start=times[run[0]], end=times[run[1]],
                    peak_alt=float(alt[peak]), peak_az=float(az[peak]), peak_time=times[peak])
        if kind != "moon" and moon_up_illum is not None:
            sep = float(moon_app.separation_from(app).degrees[peak])
            if moon_up_illum[peak] > 0.25:
                info["moon_sep"], info["moon_lit"] = sep, float(moon_up_illum[peak])
        return info
    above = sky_ok & (alt > 0)
    if above.any():
        peak = int(np.where(above, alt, -90).argmax())
        info.update(status="blocked", peak_alt=float(alt[peak]), peak_az=float(az[peak]),
                    peak_time=times[peak], needed=float(floor[peak]))
    else:
        info["status"] = "below"
    return info


def compute(site, tz, evening):
    lat = site["latitude"]["decimal"]
    lon = site["longitude"]["decimal"]
    mask = {int(k): v for k, v in site["horizon_mask_deg"].items()}

    times = sample_times(tz, evening)
    if not times:
        sys.exit("No time samples left for tonight; try --date.")

    load = Loader(str(ROOT / "data"))   # de421.bsp is downloaded here on first run
    eph = load("de421.bsp")
    ts = load.timescale()
    t = ts.from_datetimes(times)
    observer = eph["earth"] + wgs84.latlon(lat, lon, elevation_m=site.get("elevation_m") or 0.0)

    _, sun_alt, _ = track(observer, t, eph["sun"])
    bright_ok = sun_alt < BRIGHT_SUN_ALT
    dark_ok = sun_alt < ASTRO_DARK_SUN_ALT

    moon_app, moon_alt, _ = track(observer, t, eph["moon"])
    phase = almanac.moon_phase(eph, t[len(times) // 2]).degrees
    illum = (1 - np.cos(np.radians(phase))) / 2
    moon_up_illum = np.where(moon_alt > 0, illum, 0.0)

    moon_info = {"illum": float(illum), "phase": moon_phase_name(float(phase)),
                 "up_runs": [(times[a], times[b], a == 0, b == len(times) - 1)
                             for a, b in runs(moon_alt > 0)]}

    targets = []
    for name in PLANETS:
        targets.append(analyse(name, "planet", eph[f"{name.lower()} barycenter"], observer, t, times,
                               bright_ok, mask, moon_app, moon_up_illum))
    targets.append(analyse("Moon", "moon", eph["moon"], observer, t, times,
                           bright_ok, mask, moon_app, None))
    limit = dso_mag_limit(site)
    for o in DEEP_SKY:
        if o["mag"] is not None and o["mag"] > limit:
            continue   # too faint to be worth listing under this sky
        star = Star(ra_hours=o["ra_hours"], dec_degrees=o["dec_deg"])
        label = f"{o['name']} ({o['id']})" if o["name"] != o["id"] else o["id"]
        targets.append(analyse(label, "dso", star, observer, t, times,
                               dark_ok, mask, moon_app, moon_up_illum,
                               extra={"type": o["type"], "radec": fmt_ra_dec(o["ra_hours"], o["dec_deg"]),
                                      "mag": o["mag"], "size": o["size_arcmin"], "id": o["id"]}))

    dark_run = longest(runs(dark_ok))
    dark = (times[dark_run[0]], times[dark_run[1]]) if dark_run else None
    return {"times": times, "dark": dark, "moon": moon_info, "targets": targets}


# --- Weather ----------------------------------------------------------------
def fetch_clouds(lat, lon, tz_name, dark):
    """Average cloud cover (%) across the dark window, from Open-Meteo.

    Coordinates are rounded to 2 decimals (about 1 km) before leaving the machine."""
    if dark is None:
        return None
    query = urllib.parse.urlencode({
        "latitude": round(lat, 2), "longitude": round(lon, 2),
        "hourly": "cloud_cover", "timezone": tz_name, "forecast_days": 3})
    try:
        with urllib.request.urlopen(f"https://api.open-meteo.com/v1/forecast?{query}", timeout=20) as r:
            data = json.load(r)
        start = dark[0].replace(tzinfo=None, minute=0, second=0)
        end = dark[1].replace(tzinfo=None)
        hours = [(datetime.fromisoformat(h), c) for h, c in
                 zip(data["hourly"]["time"], data["hourly"]["cloud_cover"])]
        covers = [(h, c) for h, c in hours if start <= h <= end and c is not None]
        if not covers:
            return None
        best = min(covers, key=lambda x: x[1])
        return {"avg": sum(c for _, c in covers) / len(covers), "best_hour": best[0], "best": best[1]}
    except Exception as exc:  # network down, API change, etc. - the digest still works
        print(f"(weather unavailable: {exc})", file=sys.stderr)
        return None


# --- Digest text ------------------------------------------------------------
def describe_visible(x):
    line = (f"{x['name']:<34} {hhmm(x['start'])}-{hhmm(x['end'])}  "
            f"peak {x['peak_alt']:.0f}\u00b0 {compass(x['peak_az'])} at {hhmm(x['peak_time'])}")
    return line


def moon_line(moon):
    runs_txt = []
    for start, end, from_start, to_end in moon["up_runs"]:
        a = "already up" if from_start else f"rises {hhmm(start)}"
        b = "until dawn" if to_end else f"sets {hhmm(end)}"
        runs_txt.append(f"{a}, {b}")
    up = "; ".join(runs_txt) if runs_txt else "not up tonight"
    return f"{moon['illum'] * 100:.0f}% lit, {moon['phase']}; {up}"


def build_digest(site, result, clouds, evening_label):
    lines = [f"SKY DIGEST - {evening_label} - {site['name']}", ""]
    dark = result["dark"]
    lines.append("CONDITIONS")
    if dark:
        lines.append(f"  Astronomical dark: {hhmm(dark[0])}-{hhmm(dark[1])}")
    else:
        lines.append("  Astronomical dark: none in the remaining window (deep-sky objects skipped)")
    if clouds:
        lines.append(f"  Clouds: {clouds['avg']:.0f}% average in the dark; clearest around "
                     f"{hhmm(clouds['best_hour'])} ({clouds['best']:.0f}%)")
    else:
        lines.append("  Clouds: forecast unavailable")
    lines.append(f"  Moon: {moon_line(result['moon'])}")

    visible = [x for x in result["targets"] if x["status"] == "visible"]
    blocked = [x for x in result["targets"] if x["status"] == "blocked"]
    below = [x for x in result["targets"] if x["status"] == "below"]

    bright = sorted([x for x in visible if x["kind"] in ("planet", "moon")], key=lambda x: -x["peak_alt"])
    # Deep-sky objects washed out by a bright, nearby Moon sort below the clean ones.
    dso = sorted([x for x in visible if x["kind"] == "dso"],
                 key=lambda x: (x.get("moon_sep", 180) < 60 and x.get("moon_lit", 0) > 0.5,
                                x["extra"].get("mag") or 99, -x["peak_alt"]))

    lines += ["", "PLANETS AND MOON"]
    lines += [f"  {describe_visible(x)}" for x in bright] or ["  Nothing clears the horizon mask tonight."]

    lines += ["", "DEEP-SKY (for the GoTo hand controller)"]
    for x in dso[:DIGEST_DSO_LIMIT]:
        note = ""
        if "moon_sep" in x:
            note = f"   [Moon {x['moon_sep']:.0f}\u00b0 away, {x['moon_lit'] * 100:.0f}% lit]"
        lines.append(f"  {describe_visible(x)}{note}")
        lines.append(f"      {x['extra']['type']}; {x['extra']['radec']}")
    if len(dso) > DIGEST_DSO_LIMIT:
        lines.append(f"  (+{len(dso) - DIGEST_DSO_LIMIT} fainter objects also up; the brightest are listed)")
    if not dso:
        lines.append("  Nothing visible in the dark window.")

    if blocked:
        lines += ["", "BLOCKED BY YOUR HORIZON MASK"]
        for x in sorted(blocked, key=lambda x: -x["peak_alt"]):
            lines.append(f"  {x['name']}: tops out at {x['peak_alt']:.0f}\u00b0 {compass(x['peak_az'])} "
                         f"but the mask there is {x['needed']:.0f}\u00b0")
    if below:
        lines += ["", "Not above the horizon tonight: " + ", ".join(x["name"] for x in below)]
    return "\n".join(lines), visible, blocked


# --- Local model ------------------------------------------------------------
SYSTEM_PROMPT = (
    "You write a friendly 2 to 3 sentence introduction for an amateur astronomer's nightly "
    "observing digest. Use ONLY the facts provided. Never invent objects, times, numbers or "
    "weather. Describe the sky exactly as the 'Sky tonight' line words it; if it is cloudy or "
    "overcast, say observing looks poor. Do not list every object. Plain text only, no "
    "headings or markdown.")


def cloud_word(avg):
    """Plain-language sky condition, so the model never has to interpret a percentage."""
    if avg < 20:
        return "clear"
    if avg < 50:
        return "partly cloudy"
    if avg < 80:
        return "mostly cloudy"
    return "overcast"


def model_facts(site, result, clouds, visible, blocked):
    lines = [f"Site: {site['name']} (Bortle {site.get('bortle') or 'unknown'})."]
    if clouds:
        lines.append(f"Sky tonight: {cloud_word(clouds['avg'])} ({clouds['avg']:.0f}% cloud cover on average).")
    lines.append(f"Moon: {moon_line(result['moon'])}.")
    top = sorted(visible, key=lambda x: (x["kind"] == "dso", x["extra"].get("mag") or 99
                                         if x["kind"] == "dso" else -x["peak_alt"]))[:5]
    for x in top:
        lines.append(f"Visible: {x['name']} peaks at {x['peak_alt']:.0f} degrees in the "
                     f"{compass(x['peak_az'])} around {hhmm(x['peak_time'])}.")
    for x in blocked[:2]:
        lines.append(f"Blocked by trees or house: {x['name']}.")
    return "\n".join(lines)


def model_intro(facts, model, host):
    payload = {
        "model": model, "stream": False, "think": False, "keep_alive": 0,
        "options": {"num_ctx": 4096, "temperature": 0.2},
        "messages": [{"role": "system", "content": SYSTEM_PROMPT},
                     {"role": "user", "content": facts}],
    }
    req = urllib.request.Request(f"{host}/api/chat", data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=240) as r:
            return json.load(r)["message"]["content"].strip()
    except Exception as exc:  # Ollama not running, model missing, timeout...
        print(f"(model intro unavailable: {exc})", file=sys.stderr)
        return None


# --- Main -------------------------------------------------------------------
def main():
    parser = argparse.ArgumentParser(description="Nightly sky digest")
    parser.add_argument("--site", help="site id from profile.json (default: profile default_site)")
    parser.add_argument("--date", help="evening date, YYYY-MM-DD (default: tonight)")
    parser.add_argument("--no-model", action="store_true", help="skip the local model intro")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--ollama-host", default=OLLAMA_HOST)
    args = parser.parse_args()

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    profile = load_profile()
    site = pick_site(profile, args.site or profile["default_site"])
    tz = ZoneInfo(profile["timezone"])
    evening = date.fromisoformat(args.date) if args.date else None

    result = compute(site, tz, evening)
    first = result["times"][0]
    label = (evening or (first.date() if first.hour >= NIGHT_START_HOUR else first.date() - timedelta(days=1)))
    clouds = fetch_clouds(site["latitude"]["decimal"], site["longitude"]["decimal"],
                          profile["timezone"], result["dark"])
    digest, visible, blocked = build_digest(site, result, clouds, label.strftime("%a %b %d, %Y"))

    if not args.no_model:
        intro = model_intro(model_facts(site, result, clouds, visible, blocked), args.model, args.ollama_host)
        if intro:
            digest = digest.replace("\n\nCONDITIONS", f"\n\n{intro}\n\nCONDITIONS", 1)
    print(digest)


if __name__ == "__main__":
    main()
