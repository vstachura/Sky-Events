#!/usr/bin/env python3
"""Checks for the Messier-list selection rule in sky_agent.pick_messier, with made-up objects.

Run:  .\\.venv\\Scripts\\python.exe test_messier_list.py     (prints OK, or fails with the case name)
Needs a profile.json (copy profile.example.json), because sky_agent reads it on import.
"""
from datetime import datetime, timedelta

import sky_agent as a

T0 = datetime(2026, 12, 30, 20, 0)


def obj(n, kind, mag, alt=70, rating="GOOD", hours_after=0, hours_up=4.0):
    return {"name": f"M{n}", "kind": "dso", "status": "visible", "peak_alt": alt, "peak_az": 180.0,
            "start": T0, "end": T0 + timedelta(hours=hours_up),
            "peak_time": T0 + timedelta(hours=hours_after), "_rating": rating,
            "extra": {"type": kind, "mag": mag, "id": f"M{n}"}}


rating = lambda x: x["_rating"]


def check(name, got, want):
    assert got == want, f"{name}: got {got!r}, wanted {want!r}"


# 20 bright open clusters and 12 others of four kinds: no more than 4 clusters in a list of 12
many = [obj(i, "open cluster", 4 + i / 10, hours_after=i % 8) for i in range(1, 21)]
others = [obj(100 + i, ["galaxy", "nebula", "globular cluster", "planetary nebula"][i % 4], 8.0, hours_after=i % 8)
          for i in range(12)]
picked = a.pick_messier(many + others, rating)
check("list length", len(picked), 12)
check("cap per type", max(sum(1 for x in picked if x["extra"]["type"] == k)
                          for k in {x["extra"]["type"] for x in picked}), 4)
check("variety present", {x["extra"]["type"] for x in picked} >= {"galaxy", "nebula", "globular cluster"}, True)
check("sorted by peak time", [x["peak_time"] for x in picked], sorted(x["peak_time"] for x in picked))

# Only open clusters up: the cap is relaxed so the list still reaches 12
check("not enough variety", len(a.pick_messier(many, rating)), 12)

# A little variety (5 other objects): the cap is relaxed just enough to reach 12
few_kinds = many + others[:5]
check("cap relaxed to fill", len(a.pick_messier(few_kinds, rating)), 12)

# GOOD objects come before FAIR ones
mixed = [obj(i, "galaxy", 8.0, rating="FAIR") for i in range(1, 6)] + \
        [obj(10 + i, f"type{i}", 9.0, rating="GOOD") for i in range(1, 13)]
picked = a.pick_messier(mixed, rating)
check("GOOD first", sum(1 for x in picked if x["_rating"] == "GOOD"), 12)

# Few visible: everything is returned, and FAIR objects fill a short list
few = [obj(i, "galaxy", 8.0, rating="FAIR") for i in range(1, 8)] + [obj(50, "nebula", 7.0)]
check("short list returns all", len(a.pick_messier(few, rating)), 8)
check("empty", a.pick_messier([], rating), [])

# Brightest first within a rating when the list is cut
bright = [obj(i, f"t{i}", float(i)) for i in range(1, 30)]
check("brightest chosen", sorted(int(x["name"][1:]) for x in a.pick_messier(bright, rating)), list(range(1, 13)))

# Objects up for under an hour are left out while enough others exist, and used only to fill a short list
brief_ones = [obj(200 + i, f"b{i}", 1.0 + i / 10, hours_up=0.5) for i in range(4)]
long_ones = [obj(300 + i, f"l{i}", 6.0 + i, hours_up=3.0) for i in range(12)]
check("brief left out", any(int(x["name"][1:]) >= 200 and int(x["name"][1:]) < 300
                            for x in a.pick_messier(brief_ones + long_ones, rating)), False)
check("brief fills a short list", len(a.pick_messier(brief_ones + long_ones[:8], rating)), 12)

print("OK")
