#!/usr/bin/env python3
"""sky_agent.py - the Sky Events agent.

Unlike sky_digest.py (a fixed pipeline), here the local model decides what to look up.
It is given tools, calls them in a loop, reads the results, and writes the answer.
Python still does all the astronomy; the tools return facts, the model only chooses
which facts to fetch and how to say them.

Usage:
    python sky_agent.py                                   # tonight's report (default site)
    python sky_agent.py "What's best at the dark site on Saturday?"
    python sky_agent.py --verbose "Is Saturn visible tonight?"   # show tool calls
"""
import argparse
import json
import re
import sys
import time
import urllib.request
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import sky_digest as sd
import sky_asteroids as ao
import sky_comets as sc
import sky_eclipses as ecl
import sky_events as ev
import sky_sites as ss

DEFAULT_MODEL = sd.DEFAULT_MODEL
OLLAMA_HOST = sd.OLLAMA_HOST
DEFAULT_QUESTION = "Give me tonight's observing report."
MAX_STEPS = 6          # model round trips before giving up
RUN_LOG = sd.ROOT / "data" / "agent_runs.jsonl"   # one line per run; data/ is git-ignored
NUM_CTX = 4096         # keep small: the laptop has 8 GB of RAM
KEEP_ALIVE = "3m"      # keep the model loaded between loop steps, unload at the end
CTX_WARN = 0.85        # warn when the prompt fills this fraction of the context window
CHARS_PER_TOKEN = 3.2  # rough size estimate for JSON text (checked against Ollama's own count)
MAX_TOOL_CHARS = 2500  # safety cap on one tool result; normal results are well under this

SYSTEM_PROMPT = (
    "You are Sky Events, a personal observing assistant for an amateur astronomer using a "
    "visual telescope on a GoTo mount. Use the tools to look up every fact. Never state "
    "a time, position, weather condition or object detail that a tool did not give you. Call tools "
    "before answering. For a nightly report, call get_conditions, then get_visible_objects with kind planets, then list_messier, then recommend_site. "
    "For which Messier objects can be seen, call list_messier. "
    "For which site to observe from, call recommend_site. For "
    "questions about upcoming conjunctions or occultations, call get_upcoming_events. For "
    "questions about comets, call get_bright_comets; if it says none, say plainly that no comet "
    "is bright enough tonight. For eclipses call get_upcoming_eclipses. For an asteroid blocking "
    "a star call get_asteroid_occultations. If the "
    "sky is cloudy or overcast, say observing looks poor. Use each object's rating and Moon note "
    "exactly as the tool words them; never contradict them. Your reply is only a short summary: at "
    "most 3 sentences and under 60 words, giving the overall verdict and one or two best targets "
    "(and the site recommend_site names, if you called it). Do not list every object and do not repeat "
    "times or numbers: the program prints the full tool results under your summary. Plain text, "
    "no markdown.")

# --- Tools ------------------------------------------------------------------
_profile = sd.load_profile()
_tz = ZoneInfo(_profile["timezone"])
_cache = {}   # (site id, date) -> computed night; astronomy is slow, so compute once


class ToolError(Exception):
    pass


def _site(site_id):
    site_id = site_id or _profile["default_site"]
    for s in _profile["sites"]:
        if s["id"] == site_id:
            return s
    raise ToolError(f"Unknown site '{site_id}'. Valid sites: "
                    + ", ".join(s["id"] for s in _profile["sites"]))


def _parse_date(date_str):
    """Validate a date the model passed. The model does not know today's date, so reject
    anything in the past instead of silently answering for the wrong night."""
    if not date_str:
        return None
    try:
        d = date.fromisoformat(str(date_str))
    except ValueError:
        raise ToolError("date must look like 2026-12-20")
    today = datetime.now(_tz).date()
    if d < today - timedelta(days=1):
        raise ToolError(f"{date_str} is in the past; today is {today}. Omit date to mean tonight.")
    if d > today + timedelta(days=400):
        raise ToolError("date is too far ahead")
    now = datetime.now(_tz)
    tonight = now.date() if now.hour >= sd.NIGHT_START_HOUR else now.date() - timedelta(days=1)
    return None if d == tonight else d   # naming tonight's date means "tonight"


def _label(evening):
    """Human label for the night a report covers, e.g. 'Fri Dec 18, 2026'."""
    now = datetime.now(_tz)
    d = evening or (now.date() if now.hour >= sd.NIGHT_START_HOUR else now.date() - timedelta(days=1))
    return d.strftime("%a %b %d, %Y")


def _night(site_id, date_str):
    site = _site(site_id)
    evening = _parse_date(date_str)
    key = (site["id"], str(evening) if evening else "tonight")
    if key not in _cache:
        _cache[key] = (site, sd.compute(site, _tz, evening))
    return _cache[key]


DIRECTIONS = sd.DIRECTION_WORDS
RATING_RANK = {"GOOD": 0, "FAIR": 1, "POOR": 2, "-": 3}


def _height(alt):
    if alt >= 60:
        return "very high"
    if alt >= 45:
        return "high"
    if alt >= 30:
        return "medium height"
    return "low"


def _is_faint(x):
    """Deep-sky objects and Uranus/Neptune are faint; the Moon's glare matters for them."""
    return x["kind"] == "dso" or x["name"] in ("Uranus", "Neptune")


def _moon_effect(x):
    """Plain-words Moon verdict for one object, so the model need not interpret degrees."""
    if x["kind"] == "moon":
        return ""
    if "moon_sep" not in x:
        return "Moon is not a factor"
    sep, lit = x["moon_sep"], x["moon_lit"]
    if not _is_faint(x):
        return "Moon is very close (glare)" if sep < 15 else "Moon is not a problem for a bright planet"
    if lit > 0.5:
        if sep < 40:
            return "Moon is VERY CLOSE and will wash it out"
        if sep < 70:
            return "Moon is fairly close, some glare"
    elif sep < 25:
        return "Moon is fairly close, some glare"
    return "Moon is far enough away"


def _rating(x):
    """GOOD / FAIR / POOR for a visible object; '-' for the Moon itself."""
    if x["kind"] == "moon":
        return "-"
    alt, effect = x["peak_alt"], _moon_effect(x)
    if not _is_faint(x):   # bright planets
        if alt < 25:
            return "POOR"
        return "GOOD" if alt >= 40 and "very close" not in effect else "FAIR"
    if alt < 30 or "VERY CLOSE" in effect:
        return "POOR"
    clear_of_moon = "far enough" in effect or "not a factor" in effect
    return "GOOD" if alt >= 45 and clear_of_moon else "FAIR"


def _brightness(mag):
    """Plain-words brightness for a deep-sky object, so the model need not read magnitudes."""
    if mag is None:
        return ""
    if mag < 6:
        return "bright"
    return "moderate" if mag < 8.5 else "faint"


def _describe(x):
    """One plain-words line for a visible object."""
    hours = (x["end"] - x["start"]).total_seconds() / 3600
    kind = f" ({x['extra']['type']}, {_brightness(x['extra'].get('mag'))})" if x["kind"] == "dso" else ""
    parts = [f"{x['name']}{kind}: rating {_rating(x)}" if x["kind"] != "moon" else "Moon: the Moon itself",
             f"visible {sd.hhmm(x['start'])}-{sd.hhmm(x['end'])} (about {hours:.0f} h)"
             if hours >= 1.5 else f"visible only briefly, {sd.hhmm(x['start'])}-{sd.hhmm(x['end'])}",
             f"best at {sd.hhmm(x['peak_time'])}, {_height(x['peak_alt'])} in the sky "
             f"({x['peak_alt']:.0f} degrees, toward the {DIRECTIONS[sd.compass(x['peak_az'])]})"]
    effect = _moon_effect(x)
    if effect:
        parts.append(effect)
    return "; ".join(parts)


def tool_list_sites():
    lines = [f"{s['id']}: {s['name']} (Bortle {s.get('bortle') or 'unknown'})" for s in _profile["sites"]]
    return "\n".join(lines) + f"\nDefault site: {_profile['default_site']}"


def tool_get_conditions(site=None, date=None):
    s, night = _night(site, date)
    dark = night["dark"]
    out = [f"Site: {s['name']}; night of {_label(_parse_date(date))}"]
    out.append(f"Astronomical dark: {sd.hhmm(dark[0])}-{sd.hhmm(dark[1])}" if dark
               else "Astronomical dark: none in the window")
    clouds = sd.fetch_clouds(s["latitude"]["decimal"], s["longitude"]["decimal"],
                             _profile["timezone"], dark)
    if clouds:
        out.append(f"Sky: {sd.cloud_word(clouds['avg'])} ({clouds['avg']:.0f}% average cloud cover); "
                   f"clearest around {sd.hhmm(clouds['best_hour'])} ({clouds['best']:.0f}%)")
    else:
        out.append("Sky: cloud forecast unavailable for that date")
    moon = night["moon"]
    brightness = "faint" if moon["illum"] < 0.25 else "moderate" if moon["illum"] < 0.6 else "bright"
    glare = ("it will wash out faint deep-sky objects near it" if brightness == "bright"
             else "little effect on deep-sky viewing")
    out.append(f"Moon: {brightness}, {sd.moon_line(moon)}; {glare}")
    return "\n".join(out)


def tool_get_visible_objects(site=None, date=None, kind="all", limit=8):
    s, night = _night(site, date)
    try:
        limit = max(1, min(int(limit), 12))
    except (TypeError, ValueError):
        limit = 8
    targets = night["targets"]
    visible = [x for x in targets if x["status"] == "visible"]
    bright = sorted([x for x in visible if x["kind"] in ("planet", "moon")], key=lambda x: -x["peak_alt"])
    bright = sorted(bright, key=lambda x: (RATING_RANK[_rating(x)], -x["peak_alt"]))
    dso = sorted([x for x in visible if x["kind"] == "dso"],
                 key=lambda x: (RATING_RANK[_rating(x)], x["extra"].get("mag") or 99, -x["peak_alt"]))
    chosen = {"planets": bright, "deepsky": dso}.get(kind, bright + dso)[:limit]
    out = [f"Visible from {s['name']} (clear of the horizon mask), best first:"]
    out += [f"- {_describe(x)}" for x in chosen]
    if len(out) == 1:
        out.append("- nothing")
    blocked = [x["name"] for x in targets if x["status"] == "blocked"]
    if blocked:
        out.append("Blocked by trees/house: " + ", ".join(blocked))
    return "\n".join(out)


MESSIER_COUNT = 12     # objects in the Messier list (at least 10 whenever 10 are up)
MESSIER_PER_TYPE = 4   # at most this many of one kind, so galaxies and nebulae get a place
MESSIER_MIN_HOURS = 1.0   # objects up for less than this are listed only to fill a short list


def pick_messier(visible, rating, count=MESSIER_COUNT, per_type=MESSIER_PER_TYPE):
    """Choose `count` objects: best rating then brightest first, at most `per_type` of one kind,
    topped up from the rest if there is not enough variety. Objects up for under an hour come last.
    Returned in the order they peak."""
    def brief(x):
        return (x["end"] - x["start"]).total_seconds() < MESSIER_MIN_HOURS * 3600
    ranked = sorted(visible, key=lambda x: (brief(x), RATING_RANK[rating(x)],
                                            x["extra"].get("mag") or 99, -x["peak_alt"]))
    chosen, left, seen = [], [], {}
    for x in ranked:
        kind = x["extra"]["type"]
        if len(chosen) < count and seen.get(kind, 0) < per_type:
            chosen.append(x)
            seen[kind] = seen.get(kind, 0) + 1
        else:
            left.append(x)
    chosen += left[:max(0, count - len(chosen))]
    return sorted(chosen, key=lambda x: x["peak_time"])


def tool_list_messier(site=None, date=None, count=MESSIER_COUNT):
    s, night = _night(site, date)
    try:
        count = max(10, min(int(count), 20))
    except (TypeError, ValueError):
        count = MESSIER_COUNT
    visible = [x for x in night["targets"] if x["kind"] == "dso" and x["status"] == "visible"
               and re.fullmatch(r"M\d+", x["extra"].get("id", ""))]
    chosen = pick_messier(visible, _rating, count)
    out = [f"Messier objects visible from {s['name']} on the night of {_label(_parse_date(date))} if the sky is "
           f"clear (horizon mask already applied): {len(visible)} clear the horizon."]
    if len(visible) < 10:
        out.append("Fewer than 10 are up in the viewing window; all are listed.")
    out.append(f"The best {len(chosen)}, in the order they peak:")
    for x in chosen:
        effect = _moon_effect(x)
        note = "" if "far enough" in effect or "not a factor" in effect else f"; {effect}"
        out.append(f"- {x['name']} ({x['extra']['type']}, {_brightness(x['extra'].get('mag'))}): "
                   f"{_rating(x)}; best at {sd.hhmm(x['peak_time'])}, {_height(x['peak_alt'])} toward the "
                   f"{DIRECTIONS[sd.compass(x['peak_az'])]}{note}")
    return "\n".join(out)


def tool_get_object_details(name, site=None, date=None):
    s, night = _night(site, date)
    # whole-word match, so "M1" finds M1 and not M10 or M100
    word = re.compile(r"(?<![\w])" + re.escape(name.strip()) + r"(?![\w])", re.IGNORECASE)
    matches = [x for x in night["targets"] if word.search(x["name"])]
    if not matches:
        raise ToolError(f"No object matching '{name}'. Try a planet, the Moon, or a Messier number like M31.")
    x = matches[0]
    if x["status"] == "visible":
        text = f"{_describe(x)}."
    elif x["status"] == "blocked":
        text = (f"{x['name']} is blocked by trees or the house: it only reaches {x['peak_alt']:.0f} degrees "
                f"toward the {DIRECTIONS[sd.compass(x['peak_az'])]}, but the horizon mask there is "
                f"{x['needed']:.0f} degrees.")
    else:
        text = f"{x['name']} is not above the horizon in the viewing window."
    if x["extra"].get("radec"):
        text += f" {x['extra']['type']}; {x['extra']['radec']}."
    return text


MODEL_NOTE = "(Note for the model only:"   # lines starting this way are hidden from the printed details


def tool_recommend_site(date=None):
    """Compare every site in the profile for a night and recommend where to observe.
    Python makes the decision (sky_sites.decide); this only gathers the inputs."""
    evening = _parse_date(date)
    now = datetime.now(_tz) if evening is None else None   # arrival time only matters tonight
    home_id = _profile["default_site"]
    sites = []
    for p in _profile["sites"]:
        site, night = _night(p["id"], date)
        drive = 0 if p["id"] == home_id else p.get("drive_minutes_from_home")
        hours = ss.fetch_hourly_clouds(site["latitude"]["decimal"], site["longitude"]["decimal"],
                                       _profile["timezone"]) if night["dark"] else None
        entry = {"id": p["id"], "name": site["name"], "drive_minutes": drive, "avg_cloud": None,
                 "usable": {"hours": 0.0, "first": None, "last": None},
                 "good_targets": sum(1 for x in night["targets"]
                                     if x["status"] == "visible" and _rating(x) == "GOOD"),
                 "bortle": ss.bortle_number(site.get("bortle")),
                 "bortle_text": site.get("bortle") or "unknown"}
        if hours:
            entry["avg_cloud"] = ss.average_cloud(hours, night["dark"])
            entry["usable"] = ss.usable_hours(hours, night["dark"], drive or 0, now)
        sites.append(entry)
    decision = ss.decide(sites, home_id)
    when = "tonight" if evening is None else f"on {_label(evening)}"
    return (f"Site comparison for the night of {_label(evening)}:\n"
            f"{MODEL_NOTE} Tell the user the RECOMMENDATION line in your own short words; do not "
            f"change which site it names.)\n" + ss.describe(sites, home_id, decision, when))


_eclipse_cache = {}


def tool_get_upcoming_eclipses(site=None, days=730, kind="all"):
    s = _site(site)
    try:
        days = max(1, min(int(days), ecl.MAX_DAYS))
    except (TypeError, ValueError):
        days = ecl.DEFAULT_DAYS
    key = (s["id"], days)
    if key not in _eclipse_cache:
        _eclipse_cache[key] = ecl.find_eclipses(s, _tz, days)
    events = [e for e in _eclipse_cache[key] if kind not in ("lunar", "solar") or e["type"] == kind]
    seen = [e for e in events if e["observable"]]
    out = [f"Upcoming {kind if kind in ('lunar', 'solar') else 'lunar and solar'} eclipses seen from "
           f"{s['name']}, next {days} days (soonest first):"]
    out += [f"- {ecl.describe(e, s['name'], _tz)}" for e in seen[:6]]
    if not seen:
        out.append("- none observable from this site")
    hidden = len(events) - len(seen)
    if hidden:
        out.append(f"({hidden} more eclipse(s) happen but cannot be seen from this site.)")
    return "\n".join(out)


def tool_get_asteroid_occultations(days=60, max_star_magnitude=10, max_travel_km=150):
    try:
        mag = max(4.0, min(float(max_star_magnitude), 12.0))
    except (TypeError, ValueError):
        mag = ao.DEFAULT_MAX_MAG
    try:
        travel = max(10.0, min(float(max_travel_km), 600.0))
    except (TypeError, ValueError):
        travel = ao.DEFAULT_TRAVEL_KM
    try:
        days = max(1, min(int(days), 400))
    except (TypeError, ValueError):
        days = 60
    results, missing, scanned = ao.find_occultations(_profile, days, None, mag, travel)
    out = [f"{len(results)} asteroid(s) will pass in front of a star brighter than magnitude {mag:g} "
           f"with the shadow path within {travel:g} km of one of the user's sites, next {days} days. "
           f"List each one for the user with its date and drive distance:"]
    out += [f"- {ao.describe(r, _profile)}" for r in results[:5]]
    if not results:
        out.append("- none")
    if len(results) > 5:
        out.append(f"({len(results) - 5} more not shown.)")
    out.append(ao.FOOTER)
    if days > 14:
        out.append("Note: IOTA has only published a complete event list through the end of 2026; for 2027 "
                   "only special asteroid categories are listed, so later months are incomplete.")
    if missing:
        out.append(f"(Could not download: {', '.join(missing)}.)")
    return "\n".join(out)


_event_cache = {}


def tool_get_upcoming_events(site=None, days=30, kind="all"):
    s = _site(site)
    try:
        days = max(1, min(int(days), ev.MAX_DAYS))
    except (TypeError, ValueError):
        days = 30
    key = (s["id"], days)
    if key not in _event_cache:
        _event_cache[key] = ev.find_events(s, _tz, days)
    events = _event_cache[key]
    wanted = {"conjunctions": "conjunction", "occultations": "occultation"}.get(kind)
    if wanted:
        events = [e for e in events if e["type"] == wanted]
    seen = [e for e in events if e["observable"]]
    out = [f"Upcoming {kind if wanted else 'conjunctions and Moon occultations'} for {s['name']}, "
           f"next {days} days (soonest first):"]
    out += [f"- {ev.describe(e, s['name'], _tz)}" for e in seen[:8]]
    if not seen:
        out.append("- none observable from this site")
    hidden = len(events) - len(seen)
    if hidden:
        out.append(f"({hidden} more event(s) happen but are not observable from this site.)")
    return "\n".join(out)


def tool_get_bright_comets(site=None, date=None, max_magnitude=10):
    s, _ = _site(site), None
    try:
        limit = max(4.0, min(float(max_magnitude), sc.MAX_MAG_CAP))
    except (TypeError, ValueError):
        limit = sc.DEFAULT_MAX_MAG
    evening = _parse_date(date)
    res = sc.find_comets(s, _tz, evening, limit)
    out = [f"Comets brighter than magnitude {limit:g} visible from {s['name']} on the night of "
           f"{_label(evening)} (brightness from JPL Horizons; {res.get('candidates', 0)} comets are "
           f"above the horizon):"]
    bn = sc.bortle_number(s)
    out += [f"- {sc.describe(c, s['name'], bn)}" for c in res["comets"][:5]]
    if not res["comets"]:
        out.append(f"- none. No comet is predicted to be brighter than magnitude {limit:g} that night.")
    out.append("(Magnitudes are predictions; real comets can be 1-2 magnitudes off, and diffuse "
               "comets look fainter than their number.)")
    return "\n".join(out)


TOOLS = {
    "list_messier": tool_list_messier,
    "recommend_site": tool_recommend_site,
    "get_upcoming_eclipses": tool_get_upcoming_eclipses,
    "get_asteroid_occultations": tool_get_asteroid_occultations,
    "get_bright_comets": tool_get_bright_comets,
    "list_sites": tool_list_sites,
    "get_conditions": tool_get_conditions,
    "get_visible_objects": tool_get_visible_objects,
    "get_object_details": tool_get_object_details,
    "get_upcoming_events": tool_get_upcoming_events,
}

_SITE = {"type": "string", "description": "Site id: " + ", ".join(s["id"] for s in _profile["sites"])
         + ". Defaults to the user's default site."}
_DATE = {"type": "string", "description": "Evening date YYYY-MM-DD, today or later. OMIT for tonight; "
                                          "never guess a date."}

TOOL_SPECS = [
    {"type": "function", "function": {
        "name": "list_messier",
        "description": "The best Messier objects that can be seen on a night if the sky is clear, at least 10, "
                       "mixed types, in the order they peak.",
        "parameters": {"type": "object", "properties": {
            "site": _SITE, "date": _DATE,
            "count": {"type": "integer", "description": "How many to list (default 12, 10 to 20)."}}}}},
    {"type": "function", "function": {
        "name": "recommend_site",
        "description": "Compare all of the user's observing sites for a night (cloud forecast, good targets, "
                       "drive time) and recommend where to observe, or to stay home.",
        "parameters": {"type": "object", "properties": {"date": _DATE}}}},
    {"type": "function", "function": {
        "name": "list_sites", "description": "List the observing sites and the default site.",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "get_conditions",
        "description": "Darkness window, cloud forecast and Moon phase for a night at a site.",
        "parameters": {"type": "object", "properties": {"site": _SITE, "date": _DATE}}}},
    {"type": "function", "function": {
        "name": "get_visible_objects",
        "description": "Planets, Moon and deep-sky objects visible that night (already clear of "
                       "trees and house), best first, with times, peak height and direction.",
        "parameters": {"type": "object", "properties": {
            "site": _SITE, "date": _DATE,
            "kind": {"type": "string", "enum": ["all", "planets", "deepsky"]},
            "limit": {"type": "integer", "description": "Max objects to return (default 8)."}}}}},
    {"type": "function", "function": {
        "name": "get_object_details",
        "description": "Details for one object by name (e.g. Saturn, Moon, M31, Orion): visibility, "
                       "times, and RA/Dec for the GoTo controller.",
        "parameters": {"type": "object", "properties": {
            "name": {"type": "string", "description": "Object name or catalog id."},
            "site": _SITE, "date": _DATE}, "required": ["name"]}}},
    {"type": "function", "function": {
        "name": "get_upcoming_eclipses",
        "description": "Upcoming lunar and solar eclipses seen from a site, with start, maximum and "
                       "end times and whether they can be observed. Looks up to 2 years ahead.",
        "parameters": {"type": "object", "properties": {
            "site": _SITE,
            "days": {"type": "integer", "description": "How many days ahead (default 730)."},
            "kind": {"type": "string", "enum": ["all", "lunar", "solar"]}}}}},
    {"type": "function", "function": {
        "name": "get_asteroid_occultations",
        "description": "Asteroids passing in front of stars (the star blinks out for seconds) whose shadow "
                       "path comes near the user's sites. Only stars of magnitude 10 or brighter by default. "
                       "Not for the Moon covering a star or planet; use get_upcoming_events for that.",
        "parameters": {"type": "object", "properties": {
            "days": {"type": "integer", "description": "How many days ahead (default 60)."},
            "max_star_magnitude": {"type": "number", "description": "Faintest star to include (default 10)."},
            "max_travel_km": {"type": "number", "description": "How far from a site the path may pass (default 150)."}}}}},
    {"type": "function", "function": {
        "name": "get_bright_comets",
        "description": "Comets bright enough to observe tonight from a site, brightest first, with "
                       "JPL's predicted magnitude, constellation, times and RA/Dec. Slow (about a minute).",
        "parameters": {"type": "object", "properties": {
            "site": _SITE, "date": _DATE,
            "max_magnitude": {"type": "number",
                              "description": "Faintest magnitude to include (default 10; 12 for a dark site)."}}}}},
    {"type": "function", "function": {
        "name": "get_upcoming_events",
        "description": "Upcoming conjunctions (planets or the Moon passing close together) and "
                       "occultations (the Moon covering a planet or bright star) that can be "
                       "observed from a site, soonest first, with times in local time.",
        "parameters": {"type": "object", "properties": {
            "site": _SITE,
            "days": {"type": "integer", "description": "How many days ahead to search (default 30, max 90)."},
            "kind": {"type": "string", "enum": ["all", "conjunctions", "occultations"]}}}}},
]


def _cap(text):
    """Cut an over-long tool result at a line break so it cannot crowd out the context."""
    if len(text) <= MAX_TOOL_CHARS:
        return text
    cut = text[:MAX_TOOL_CHARS].rsplit("\n", 1)[0]
    return cut + "\n(output shortened to fit the model's memory; ask for fewer days or items)"


def run_tool(name, args):
    fn = TOOLS.get(name)
    if fn is None:
        return f"Error: unknown tool '{name}'. Available: {', '.join(TOOLS)}"
    try:
        return _cap(fn(**(args or {})))
    except ToolError as exc:
        return f"Error: {exc}"
    except TypeError as exc:   # the model passed arguments the tool does not accept
        return f"Error: bad arguments for {name}: {exc}"
    except Exception as exc:
        return f"Error: {name} failed: {exc}"


# --- Agent loop -------------------------------------------------------------
def chat(messages, model, host, num_ctx):
    payload = {"model": model, "stream": False, "think": False, "keep_alive": KEEP_ALIVE,
               "tools": TOOL_SPECS, "messages": messages,
               "options": {"num_ctx": num_ctx, "temperature": 0.2}}
    req = urllib.request.Request(f"{host}/api/chat", data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=600) as r:
        return json.load(r)   # whole reply: "message" plus token counts


def estimate_tokens(messages):
    """Rough size of what the model is sent: every message plus the tool definitions."""
    return round((len(json.dumps(messages)) + len(json.dumps(TOOL_SPECS))) / CHARS_PER_TOKEN)


def unload(model, host):
    """Free the model's memory when the run is over (the laptop has 8 GB)."""
    try:
        req = urllib.request.Request(f"{host}/api/generate", data=json.dumps(
            {"model": model, "keep_alive": 0}).encode(), headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=30).read()
    except Exception:
        pass


# --- Checking the answer ----------------------------------------------------
# The model words the answer, and nothing else audits it. These checks are plain Python:
# they cannot prove an answer right, but they catch the failures seen so far (a skipped
# tool, a figure the tools never gave).
TOPIC_TOOLS = {   # word in the question or answer -> tools that must have been called
    "eclipse": ("get_upcoming_eclipses",),
    "comet": ("get_bright_comets",),
    "conjunction": ("get_upcoming_events",),
    "occultation": ("get_upcoming_events", "get_asteroid_occultations"),
    "asteroid": ("get_asteroid_occultations",),
    "messier": ("list_messier",),
    "which site": ("recommend_site",),
    "best site": ("recommend_site",),
    "where should": ("recommend_site",),
    "where to observe": ("recommend_site",),
    "where to go": ("recommend_site",),
}
FIGURE = re.compile(r"(\d{1,2}:\d{2})|(\d+(?:\.\d+)?)\s*(%|degrees|°|km|hours?\b|h\b|magnitude|mag\b)")


def missing_tools(question, answer, called):
    """Tools the question or answer calls for that the model never called: [(tool, reason)]."""
    called = set(called)
    out = []
    if question == DEFAULT_QUESTION:
        out += [(t, "the nightly report needs it") for t in ("get_conditions", "get_visible_objects", "list_messier", "recommend_site")
                if t not in called]
    text = (question + " " + answer).lower()
    for word, tools in TOPIC_TOOLS.items():
        if word in text and not called.intersection(tools):
            out.append((tools[0], f"the {word} topic came up"))
    seen = set()
    return [(t, r) for t, r in out if not (t in seen or seen.add(t))]


def check_answer(question, answer, calls, results):
    """Return a list of plain-words problems found in the answer (empty means none found)."""
    problems = []
    for tool, reason in missing_tools(question, answer, [n for n, _ in calls]):
        problems.append(f"{tool} was never called although {reason}, so that part is unchecked")
    known = " ".join(results) + " " + question
    unverified = []
    for m in FIGURE.finditer(answer):
        figure = m.group(1) or m.group(2)
        if not re.search(r"(?<![\d.:])" + re.escape(figure) + r"(?![\d])", known):
            unverified.append(m.group(0).strip())
    if unverified:
        problems.append("figures in the answer that no tool returned: " + ", ".join(sorted(set(unverified))))
    return problems


def details_block(calls, results):
    """The facts, word for word as the tools produced them, printed under the model's summary.
    Skips the site list and any tool that returned an error."""
    parts = ["\n".join(ln for ln in r.splitlines() if not ln.startswith(MODEL_NOTE))
             for (name, _), r in zip(calls, results)
             if name != "list_sites" and not r.startswith("Error:")]
    if not parts:
        return ""
    return "\n\n--- Details (straight from the tools, not reworded by the model) ---\n" + "\n\n".join(parts)


def _log_run(record):
    try:
        RUN_LOG.parent.mkdir(exist_ok=True)
        with open(RUN_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError as exc:
        print(f"[log] could not write {RUN_LOG}: {exc}", file=sys.stderr)


# --- Running ----------------------------------------------------------------
def run_agent(question, model, host, num_ctx, max_steps, verbose):
    """Run the loop. Returns a dict: text, status ('ok', 'checks' or 'failed'), problems."""
    started = time.time()
    today = datetime.now(_tz)
    system = (SYSTEM_PROMPT + f" Today is {today:%A %Y-%m-%d} (local time). Leave the date argument "
              "out of tool calls unless the user names a specific future date.")
    messages = [{"role": "system", "content": system},
                {"role": "user", "content": question}]
    calls, results = [], []
    problems = []
    peak = 0
    limit = int(num_ctx * CTX_WARN)
    text, failed = "", False
    forced = []          # tools Python ran itself because the model skipped them
    step = 0
    try:
        while step < max_steps:
            step += 1
            # Ollama silently drops the oldest messages when the prompt is too long, so check
            # before sending. The estimate covers the whole prompt; Ollama's own count can be
            # lower than the real size when it reuses cached text, so it is only a floor.
            est = estimate_tokens(messages)
            resp = chat(messages, model, host, num_ctx)
            reply = resp["message"]
            used = max(est, resp.get("prompt_eval_count") or 0)
            peak = max(peak, used)
            if used >= limit:
                msg = (f"the model's memory was nearly full at step {step} (about {used} of "
                       f"{num_ctx} tokens); older messages may have been dropped")
                problems.append(msg)
                print(f"[context] {msg}", file=sys.stderr)
            if verbose:
                print(f"[step {step}] estimate {est} tokens, Ollama counted "
                      f"{resp.get('prompt_eval_count')}", file=sys.stderr)
            messages.append(reply)
            tool_calls = reply.get("tool_calls") or []
            if not tool_calls:
                text = (reply.get("content") or "").strip()
                if not text:
                    text, failed = "(the model returned no answer)", True
                    break
                todo = [] if forced else missing_tools(question, text, [n for n, _ in calls])
                if not todo:
                    break
                # The model skipped a tool the question needs. Run it here, drop the draft
                # answer, and let the model write again with the result in front of it.
                messages.pop()
                site = next((a["site"] for _, a in reversed(calls) if a.get("site")), None)
                fake = []
                for tool, reason in todo:
                    props = next(sp["function"]["parameters"]["properties"] for sp in TOOL_SPECS
                                 if sp["function"]["name"] == tool)
                    args = {"site": site} if site and "site" in props else {}
                    result = run_tool(tool, args)
                    print(f"[check] model skipped {tool} ({reason}); ran it", file=sys.stderr)
                    forced.append(tool)
                    calls.append((tool, args))
                    results.append(result)
                    fake.append((tool, args, result))
                messages.append({"role": "assistant", "content": "", "tool_calls": [
                    {"function": {"name": t, "arguments": a}} for t, a, _ in fake]})
                messages += [{"role": "tool", "tool_name": t, "content": r} for t, _, r in fake]
                step -= 1    # the forced round does not use up one of the model's steps
                continue
            for call in tool_calls:
                fn = call["function"]
                args = fn.get("arguments") or {}
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except ValueError:
                        args = {}
                result = run_tool(fn["name"], args)
                calls.append((fn["name"], args))
                results.append(result)
                if verbose:
                    print(f"[step {step}] {fn['name']}({json.dumps(args)})\n"
                          + "\n".join("    " + ln for ln in result.splitlines()), file=sys.stderr)
                messages.append({"role": "tool", "tool_name": fn["name"], "content": result})
        else:
            text, failed = "(stopped: the model used all its steps without giving an answer)", True
    except Exception as exc:
        text, failed = f"(agent failed: {exc}. Is Ollama running? Try sky_digest.py for the plain digest.)", True
    finally:
        unload(model, host)

    if not failed:
        problems += check_answer(question, text, calls, results)
    status = "failed" if failed else "checks" if problems else "ok"
    print(f"[context] peak {peak} of {num_ctx} tokens", file=sys.stderr)
    summary = text
    if not failed:
        # Python states the facts; the model only wrote the summary above them.
        if problems:
            text += ("\n\nCHECK THIS SUMMARY, problems found:\n" + "\n".join(f"- {p}" for p in problems)
                     + "\nTrust the details below over the summary.")
        text += details_block(calls, results)
    _log_run({"time": today.isoformat(timespec="seconds"), "question": question, "model": model,
              "seconds": round(time.time() - started), "status": status, "peak_tokens": peak,
              "tools": [{"tool": n, "args": a} for n, a in calls], "problems": problems,
              "answer": summary})
    return {"text": text, "status": status, "problems": problems}


EXIT_CODES = {"ok": 0, "failed": 1, "checks": 2}   # 2 = an answer, but flagged for a look


def main():
    parser = argparse.ArgumentParser(description="Sky Events agent")
    parser.add_argument("question", nargs="*", help=f"what to ask (default: '{DEFAULT_QUESTION}')")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--ollama-host", default=OLLAMA_HOST)
    parser.add_argument("--num-ctx", type=int, default=NUM_CTX)
    parser.add_argument("--max-steps", type=int, default=MAX_STEPS)
    parser.add_argument("--verbose", action="store_true", help="show each tool call and result")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    question = " ".join(args.question) or DEFAULT_QUESTION
    run = run_agent(question, args.model, args.ollama_host, args.num_ctx, args.max_steps, args.verbose)
    print(run["text"])
    sys.exit(EXIT_CODES[run["status"]])


if __name__ == "__main__":
    main()
