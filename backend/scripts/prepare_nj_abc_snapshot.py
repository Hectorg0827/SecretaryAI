"""Generate an atomic SQL import, never connect to a database.

Input is a reviewed, normalized current official NJ ABC retail export with
premise coordinates independently verified; not an arbitrary address list.
See docs/field-sales-prospecting.md. Invalid or duplicate records fail closed.
"""
import argparse
import csv
from datetime import date
from pathlib import Path
import re

URL = "https://www.njoag.gov/about/divisions-and-offices/division-of-alcoholic-beverage-control-home/licensing-bureau-applications-and-information/licensing-reports/"
TYPES = {"32": "On-premise", "33": "On-premise", "43": "Grocery retail", "44": "Package retail"}


def literal(value):
    return "'" + str(value).replace("'", "''") + "'"


def generate(path, stamp):
    if not 0 <= (date.today()-stamp).days <= 45:
        raise ValueError("Source report must be current and not future-dated")
    rows, seen = [], set()
    with Path(path).open(encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            if r["status"].strip().lower() != "active":
                continue
            code = r["license_type"].strip()
            if code not in TYPES:
                continue
            permit, name, street, city, zip_code = (r[k].strip() for k in ("permit","name","street","city","zip"))
            # Municipal license numbers encode the ABC type in digits 5-6.
            if not re.fullmatch(r"[0-9]{4}-?" + code + r"-?[0-9]{3}-?[0-9]{3}", permit):
                raise ValueError("License number and type must agree")
            expiry, lat, lon = date.fromisoformat(r["expiry"]), float(r["lat"]), float(r["lon"])
            if expiry < stamp:
                continue
            if (not re.fullmatch(r"[A-Za-z0-9-]{1,40}", permit) or permit in seen
                    or not all((name, street, city)) or not re.fullmatch(r"\d{5}", zip_code)
                    or not 38.8 <= lat <= 41.5 or not -75.7 <= lon <= -73.8):
                raise ValueError("Invalid or duplicate premise: " + permit)
            seen.add(permit)
            values = (stamp, permit, name, street, city, zip_code, TYPES[code], code, expiry, lat, lon)
            rows.append("(" + ",".join(map(literal, values)) + ")")
    if not rows:
        raise ValueError("No verified eligible premises")
    print("BEGIN;\nSET LOCAL standard_conforming_strings = on;")
    print(f"INSERT INTO public.field_nj_snapshots(source_date,source_url,row_count) VALUES ({literal(stamp)},{literal(URL)},{len(rows)});")
    for start in range(0, len(rows), 500):
        print("INSERT INTO public.field_nj_licenses(source_date,permit,name,street,city,zip,category,license_type,expiry,lat,lon) VALUES " + ",\n".join(rows[start:start+500]) + ";")
    print("COMMIT;")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv")
    parser.add_argument("--source-date", required=True, type=date.fromisoformat)
    parser.add_argument("--verified-official-source", required=True, action="store_true")
    args = parser.parse_args()
    generate(args.csv, args.source_date)
