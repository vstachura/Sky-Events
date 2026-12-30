#!/usr/bin/env python3
"""sky_sites.py - which observing site is best for a night, and is the drive worth it?

Python makes the decision; the model only words it. For each site we count the hours of
usable clear sky in the dark window (after the drive, for a site you must travel to),
compare against the home site, and recommend a trip only when it clearly pays off.

The bar (set by Vic, Dec 29, 2026): a trip is worth it if the other site has at least
2 usable clear hours while home is mostly cloudy or overcast, or at least 3 more usable
clear hours than home. The site must also have at least one GOOD target. Otherwise: stay.

Each site's cloud forecast is a separate Open-Meteo request; coordinates are rounded to
2 decimals (about 1 km) before they leave the machine.
"""
import json
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timedelta

import sky_digest as sd

CLEAR_MAX_CLOUD = 50     # % cloud below this counts as clear or partly cloudy
MIN_USABLE_HOURS = 2.0   # usable clear hours needed to justify a trip when home is clouded out
MIN_GAIN_HOURS = 3.0     # or: this many more usable clear hours than home


def fetch_hourly_clouds(lat, lon, tz_name):
    """Hourly cloud cover [(local naive datetime at the hour's start, percent)], or None."""
    query = urllib.parse.urlencode({
        "latitude": round(lat, 2), "longitude": round(lon, 2),
        "hourly": "cloud_cover", "timezone": tz_name, "forecast_days": 3})
    try:
        with urllib.request.urlopen(f"https://api.open-meteo.com/v1/forecast?{query}", timeout=20) as r:
            data = json.load(r)
        return [(datetime.fromisoformat(h), c) for h, c in
                zip(data["hourly"]["time"], data["hourly"]["cloud_cover"])]
    except Exception as exc:   # network down, API change: the comparison says so instead of guessing
        print(f"(weather unavailable: {exc})", file=sys.stderr)
        return None


def _naive(dt):
    return dt.replace(tzinfo=None)


def average_cloud(hours, dark):
    """Mean cloud cover (%) over the dark window, or None when there is no data."""
    d0, d1 = _naive(dark[0]), _naive(dark[1])
    covers = [c for h, c in hours if c is not None and d0 <= h + timedelta(minutes=30) <= d1]
    return sum(covers) / len(covers) if covers else None


def usable_hours(hours, dark, drive_minutes=0, now=None):
    """Hours of clear or partly cloudy sky inside the dark window that you could actually use.

    For tonight (`now` given) the window starts when you would arrive: now + the drive.
    Returns {"hours": float, "first": datetime or None, "last": datetime or None}."""
    d0, d1 = _naive(dark[0]), _naive(dark[1])
    start = d0
    if now is not None:
        start = max(start, _naive(now) + timedelta(minutes=drive_minutes))
    total, first, last = 0.0, None, None
    for h, cover in hours:
        if cover is None or cover >= CLEAR_MAX_CLOUD:
            continue
        a, b = max(h, start), min(h + timedelta(hours=1), d1)
        if b <= a:
            continue
        total += (b - a).total_seconds() / 3600
        first = a if first is None else first
        last = b
    return {"hours": total, "first": first, "last": last}


def decide(sites, home_id):
    """Pick the site to recommend. `sites` are dicts with id, name, drive_minutes (None if
    unknown), avg_cloud (None if no weather), usable (from usable_hours), good_targets and
    bortle (a number). Returns {"choice": site dict or None, "reason": text}."""
    home = next(s for s in sites if s["id"] == home_id)
    if home["avg_cloud"] is None:
        return {"choice": None, "reason": "weather unavailable for home, so no recommendation"}
    home_hours = home["usable"]["hours"]
    home_clouded_out = home["avg_cloud"] >= CLEAR_MAX_CLOUD
    candidates = []
    for s in sites:
        if s["id"] == home_id or s["drive_minutes"] is None or s["avg_cloud"] is None:
            continue
        if s["good_targets"] < 1:
            continue
        gain = s["usable"]["hours"] - home_hours
        if (home_clouded_out and s["usable"]["hours"] >= MIN_USABLE_HOURS) or gain >= MIN_GAIN_HOURS:
            candidates.append(s)
    if candidates:
        best = max(candidates, key=lambda s: (round(s["usable"]["hours"], 1), -s["bortle"], -s["drive_minutes"]))
        return {"choice": best, "reason": "trip pays off"}
    others_clear = any(s["usable"]["hours"] >= 1 for s in sites if s["id"] != home_id
                       and s["avg_cloud"] is not None)
    if home_hours < 1 and not others_clear:
        return {"choice": None, "reason": "clouds everywhere"}
    return {"choice": None, "reason": "no site is clearly better"}


def _leave_by(site):
    first = site["usable"]["first"]
    if first is None:
        return None
    leave = first - timedelta(minutes=site["drive_minutes"])
    return leave - timedelta(minutes=leave.minute % 5)   # round down to 5 minutes


def describe(sites, home_id, decision, when="tonight"):
    """Plain-words comparison: one line per site, then the recommendation."""
    out = []
    for s in sites:
        drive = f"{s['drive_minutes']} min drive from home; " if s["drive_minutes"] else ""
        if s["avg_cloud"] is None:
            out.append(f"- {s['name']}: {drive}no cloud forecast available")
            continue
        u = s["usable"]
        window = f" between {sd.hhmm(u['first'])} and {sd.hhmm(u['last'])}" if u["first"] else ""
        out.append(f"- {s['name']}: {drive}{sd.cloud_word(s['avg_cloud'])} ({s['avg_cloud']:.0f}% cloud); "
                   f"about {u['hours']:.1f} h of clear or partly cloudy sky{window}; "
                   f"{s['good_targets']} GOOD target(s); Bortle {s['bortle_text']}")
    home = next(s for s in sites if s["id"] == home_id)
    choice = decision["choice"]
    if choice:
        out.append(f"RECOMMENDATION: Go to {choice['name']} {when}. It is about {choice['drive_minutes']} "
                   f"minutes from home; leave by {sd.hhmm(_leave_by(choice))}. It has about "
                   f"{choice['usable']['hours']:.1f} h of usable clear sky against "
                   f"{home['usable']['hours']:.1f} h at {home['name']}.")
    elif decision["reason"] == "clouds everywhere":
        out.append(f"RECOMMENDATION: No site looks good {when}: clouds are expected at all of them.")
    elif decision["reason"] == "no site is clearly better":
        out.append(f"RECOMMENDATION: Stay at {home['name']} {when}. No other site is clearly better "
                   f"(a trip needs at least {MIN_USABLE_HOURS:g} usable clear hours when home is "
                   f"mostly cloudy, or {MIN_GAIN_HOURS:g} more than home).")
    else:
        out.append(f"RECOMMENDATION: none, {decision['reason']}.")
    return "\n".join(out)


def bortle_number(text):
    """'5-6' -> 5.0, '3' -> 3.0, None -> 5.0 (unknown sorts in the middle)."""
    try:
        return float(str(text).split("-")[0])
    except (TypeError, ValueError):
        return 5.0
