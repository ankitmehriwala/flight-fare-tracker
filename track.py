"""Daily check: price every active flight in trips.json and append to data/history.csv.

trips.json entry:
  {"id": "t1", "from": "BLR", "to": "IXB", "date": "2027-01-27", "adults": 1, "children": 1, "infants": 0,
   "airline": "Akasa Air", "flight": "QP-1323", "dep": "05:35", "arr": "08:30", "stops": "Non-stop",
   "legs": ["QP-1323"], "added": "2026-12-10"}
history.csv: date,trip_id,lowest,google,cleartrip,note
"""
import csv
import json
import os
import sys
import traceback

from playwright.sync_api import sync_playwright

from fareslib import cleartrip_list, google_list, new_context, today_ist

HIST = "data/history.csv"
FIELDS = ["date", "trip_id", "lowest", "google", "cleartrip", "note"]


def main():
    today = today_ist()
    trips = [t for t in json.load(open("trips.json", encoding="utf-8")) if t["date"] >= today]
    if not trips:
        print("No active trips")
        return
    groups = {}  # one page load per route/date/passengers
    for t in trips:
        k = (t["from"], t["to"], t["date"], t.get("adults", 1), t.get("children", 0), t.get("infants", 0))
        groups.setdefault(k, []).append(t)

    new_rows = {}
    with sync_playwright() as p:
        browser, ctx = new_context(p)
        page = ctx.new_page()
        for (frm, to, date, ad, ch, inf), group in groups.items():
            tag = f"{frm}-{to}-{date}"
            notes = []
            ct, gl = [], []
            try:
                ct = cleartrip_list(page, frm, to, date, ad, ch, inf, tag)
            except Exception as e:
                notes.append(f"Cleartrip failed: {type(e).__name__}")
                traceback.print_exc()
            if not inf:
                try:
                    gl = google_list(page, frm, to, date, ad, ch, tag)
                except Exception as e:
                    notes.append(f"Google failed: {type(e).__name__}")
                    traceback.print_exc()
            for t in group:
                pax = int(t.get("adults", 1)) + int(t.get("children", 0))
                c = [r["price_pp"] * pax for r in ct
                     if r["flight"] == t["flight"] and r["dep"] == t["dep"] and r["arr"] == t["arr"]]
                g = [i["price_total"] for i in gl if i["flights"] and i["flights"][0] == t["flight"]
                     and i["dep"] == t["dep"]]
                row = {"date": today, "trip_id": t["id"], "google": min(g) if g else "",
                       "cleartrip": min(c) if c else "", "note": "; ".join(notes)}
                vals = [v for v in (row["google"], row["cleartrip"]) if v != ""]
                row["lowest"] = min(vals) if vals else ""
                if not vals:
                    row["note"] = (row["note"] + "; " if row["note"] else "") + "flight not found today"
                new_rows[t["id"]] = row
        browser.close()

    rows = list(csv.DictReader(open(HIST, encoding="utf-8"))) if os.path.exists(HIST) else []
    for tid, row in new_rows.items():  # a second run on the same day keeps prices found earlier
        old = next((r for r in rows if r["date"] == today and r["trip_id"] == tid), None)
        if old:
            for k in ("google", "cleartrip"):
                if row[k] == "" and old.get(k):
                    row[k] = int(old[k])
            vals = [int(v) for v in (row["google"], row["cleartrip"]) if v != ""]
            row["lowest"] = min(vals) if vals else ""
    rows = [r for r in rows if not (r["date"] == today and r["trip_id"] in new_rows)]
    rows += list(new_rows.values())
    rows.sort(key=lambda r: (r["date"], r["trip_id"]))
    os.makedirs("data", exist_ok=True)
    with open(HIST, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    print(json.dumps(new_rows, indent=1))
    if not any(r["lowest"] != "" for r in new_rows.values()):
        sys.exit(1)


if __name__ == "__main__":
    main()
