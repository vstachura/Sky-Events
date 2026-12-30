#!/usr/bin/env python3
"""build_messier.py - rebuild catalog/messier.json from the OpenNGC catalog.

Only needed to refresh the catalog; the agent just reads catalog/messier.json.

    python build_messier.py path\\to\\NGC.csv
    python build_messier.py https://raw.githubusercontent.com/mattiaverga/OpenNGC/master/database_files/NGC.csv

OpenNGC (https://github.com/mattiaverga/OpenNGC) is licensed CC BY-SA 4.0; the output file
keeps the attribution. OpenNGC has no entry for M45 (it lives under another catalog name) and
none for M40 (a double star) or M102 (disputed), so M45 is added by hand and M40 and M102 are
left out. The Double Cluster is added too (it is not a Messier object but is a favorite).
"""
import csv
import io
import json
import sys
import urllib.request
from pathlib import Path

OUT = Path(__file__).resolve().parent / "catalog" / "messier.json"

TYPES = {   # OpenNGC type code -> plain words
    "G": "galaxy", "GPair": "galaxy", "GTrpl": "galaxy", "GGroup": "galaxy",
    "OCl": "open cluster", "GCl": "globular cluster", "PN": "planetary nebula",
    "SNR": "supernova remnant", "Neb": "nebula", "EmN": "nebula", "RfN": "nebula", "HII": "nebula",
    "Cl+N": "cluster with nebula", "*Ass": "star cloud", "Other": "asterism",
}
EXTRA = [   # objects OpenNGC lacks or lists differently; coordinates J2000
    {"id": "M45", "name": "Pleiades", "type": "open cluster", "ra_hours": 3.79167, "dec_deg": 24.11667,
     "mag": 1.6, "size_arcmin": 110.0},
    {"id": "NGC 869/884", "name": "Double Cluster", "type": "open clusters", "ra_hours": 2.33333,
     "dec_deg": 57.13333, "mag": 3.7, "size_arcmin": 60.0},
]


def hms(text):
    h, m, s = text.split(":")
    return float(h) + float(m) / 60 + float(s) / 3600


def dms(text):
    sign = -1 if text.startswith("-") else 1
    d, m, s = text.lstrip("+-").split(":")
    return sign * (float(d) + float(m) / 60 + float(s) / 3600)


def number(text):
    try:
        return float(text)
    except ValueError:
        return None


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    src = sys.argv[1]
    if src.startswith("http"):
        text = urllib.request.urlopen(src, timeout=60).read().decode("utf-8")
    else:
        text = Path(src).read_text(encoding="utf-8")
    objects = []
    for r in csv.DictReader(io.StringIO(text), delimiter=";"):
        if not r["M"].strip():
            continue
        number_m = int(r["M"])
        mag = number(r["V-Mag"])
        if mag is None:
            mag = number(r["B-Mag"])   # M35 has no V magnitude
        names = [n.strip() for n in r["Common names"].split(",") if n.strip()]
        objects.append({
            "id": f"M{number_m}", "name": names[0] if names else f"M{number_m}",
            "type": TYPES.get(r["Type"], "deep-sky object"),
            "ra_hours": round(hms(r["RA"]), 5), "dec_deg": round(dms(r["Dec"]), 5),
            "mag": mag, "size_arcmin": number(r["MajAx"])})
    objects += EXTRA
    objects.sort(key=lambda o: (0, int(o["id"][1:])) if o["id"][1:].isdigit() and o["id"][0] == "M" else (1, 0))
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps({
        "source": "OpenNGC (https://github.com/mattiaverga/OpenNGC), CC BY-SA 4.0, Mattia Verga and contributors; "
                  "M45 and the Double Cluster added by hand; M40 and M102 omitted",
        "epoch": "J2000", "objects": objects}, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {len(objects)} objects to {OUT}")


if __name__ == "__main__":
    main()
