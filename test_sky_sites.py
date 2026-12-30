#!/usr/bin/env python3
"""Checks for the site-recommendation rule in sky_sites.py, using made-up weather.

Run:  .\\.venv\\Scripts\\python.exe test_sky_sites.py     (prints OK, or fails with the case name)
"""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import sky_sites as ss

TZ = ZoneInfo("America/New_York")
DARK = (datetime(2026, 12, 29, 20, 0, tzinfo=TZ), datetime(2026, 12, 30, 5, 0, tzinfo=TZ))
BASE = datetime(2026, 12, 29, 18, 0)   # naive local, like Open-Meteo's hourly times


def weather(clear_from, clear_to, clear=10, cloudy=95):
    """Hourly cloud cover from 18:00 for 14 h; clear between the two hours (24 h clock, 0-30)."""
    return [(BASE + timedelta(hours=i), clear if clear_from <= 18 + i < clear_to else cloudy)
            for i in range(14)]


def site(sid, hours, drive, good=3, bortle=5.0, now=None):
    avg = ss.average_cloud(hours, DARK) if hours else None
    return {"id": sid, "name": sid.title(), "drive_minutes": drive, "avg_cloud": avg,
            "usable": ss.usable_hours(hours, DARK, drive or 0, now) if hours else
            {"hours": 0.0, "first": None, "last": None},
            "good_targets": good, "bortle": bortle, "bortle_text": str(bortle)}


def pick(sites):
    d = ss.decide(sites, "home")
    return d["choice"]["id"] if d["choice"] else d["reason"]


def check(name, got, want):
    assert got == want, f"{name}: got {got!r}, wanted {want!r}"


# Home overcast all night, the dark site clear 21:00-04:00 -> go to the dark site
home, darksite = site("home", weather(0, 0), 0), site("darksite", weather(21, 28), 45)
check("clouded-out home, clear site", pick([home, darksite]), "darksite")

# Both clear -> stay home
check("both clear", pick([site("home", weather(20, 29), 0), site("darksite", weather(20, 29), 45)]),
      "no site is clearly better")

# Home clear 4 h, other clear 7 h: gain 3 -> go. Gain 2 -> stay.
check("gain of exactly 3 hours", pick([site("home", weather(20, 24), 0), site("darksite", weather(20, 27), 45)]),
      "darksite")
check("gain of 2 hours", pick([site("home", weather(20, 27), 0), site("darksite", weather(20, 29), 45)]),
      "no site is clearly better")

# Edge case, by the approved wording: home averages 57% cloud over the dark window (4 clear hours
# of 9), which counts as "mostly cloudy", so 6 clear hours elsewhere qualify even though the gain is 2.
check("home mostly cloudy on average", pick([site("home", weather(20, 24), 0), site("darksite", weather(20, 26), 45)]),
      "darksite")

# Home overcast, other site clear only 1 h: below the 2 h minimum -> stay
check("only one clear hour", pick([site("home", weather(0, 0), 0), site("darksite", weather(23, 24), 45)]),
      "no site is clearly better")

# Home overcast, other site clear exactly 2 h -> go
check("two clear hours", pick([site("home", weather(0, 0), 0), site("darksite", weather(23, 25), 45)]), "darksite")

# Clouds everywhere
check("overcast everywhere", pick([site("home", weather(0, 0), 0), site("darksite", weather(0, 0), 45)]),
      "clouds everywhere")

# A clear site with no GOOD target is not worth a drive
check("no good targets", pick([site("home", weather(0, 0), 0), site("darksite", weather(21, 28), 45, good=0)]), "no site is clearly better")

# Tie between two clear sites: the darker one (lower Bortle) wins
check("darker site wins a tie", pick([site("home", weather(0, 0), 0),
                                      site("darksite", weather(21, 28), 45, bortle=3.0),
                                      site("baa", weather(21, 28), 45, bortle=5.0)]), "darksite")

# Unknown drive time: never recommended
check("unknown drive", pick([site("home", weather(0, 0), 0), site("darksite", weather(21, 28), None)]),
      "no site is clearly better")

# No weather for home: no recommendation
check("home weather missing", pick([site("home", None, 0), site("darksite", weather(21, 28), 45)]),
      "weather unavailable for home, so no recommendation")

# Tonight: it is 21:00 and the drive is 45 min, so only sky after 21:45 counts
now = datetime(2026, 12, 29, 21, 0, tzinfo=TZ)
u = ss.usable_hours(weather(20, 22), DARK, 45, now)
check("arrival cuts the window", round(u["hours"], 2), 0.25)
# Leave-by: it is 21:00, the drive is 45 min, so you arrive 21:45 and must leave at 21:00
pair = [site("home", weather(0, 0), 0, now=now), site("darksite", weather(20, 29), 45, now=now)]
text = ss.describe(pair, "home", ss.decide(pair, "home"))
check("leave-by time", "leave by 21:00" in text, True)

print("OK")
