"""Run every pending search in requests/ and write the flight list to results/<id>.json.

A request file looks like:
  {"id": "s123", "from": "BLR", "to": "PXN", "date": "2027-01-27", "adults": 1, "children": 1, "infants": 0}
"""
import glob
import json
import os
import traceback
from datetime import datetime

from playwright.sync_api import sync_playwright

from fareslib import IST, cleartrip_list, google_list, new_context

os.makedirs("results", exist_ok=True)


def run_search(ctx, req):
    notes = []
    pax_paying = int(req.get("adults", 1)) + int(req.get("children", 0))
    page = ctx.new_page()
    ct = []
    try:
        ct = cleartrip_list(page, req["from"], req["to"], req["date"], req.get("adults", 1),
                            req.get("children", 0), req.get("infants", 0), req["id"])
    except Exception as e:
        notes.append(f"Cleartrip failed: {type(e).__name__}")
        traceback.print_exc()
    gl = []
    if not req.get("infants"):
        try:
            gl = google_list(page, req["from"], req["to"], req["date"], req.get("adults", 1),
                             req.get("children", 0), req["id"])
        except Exception as e:
            notes.append(f"Google failed: {type(e).__name__}")
            traceback.print_exc()
    page.close()

    flights = {}
    for r in ct:  # one entry per itinerary: first flight + departure + arrival
        key = f'{r["flight"]}|{r["dep"]}|{r["arr"]}'
        total = r["price_pp"] * pax_paying
        if key not in flights or total < flights[key]["cleartrip"]:
            flights[key] = {"key": key, "airline": r["airline"], "flight": r["flight"], "dep": r["dep"],
                            "arr": r["arr"], "duration": r["duration"], "stops": r["stops"],
                            "cleartrip": total, "google": None, "legs": [r["flight"]]}
    for g in gl:  # attach Google's price (and full leg list) to the matching itinerary
        if not g["flights"]:
            continue
        for f in flights.values():
            if f["flight"] == g["flights"][0] and f["dep"] == g["dep"]:
                if f["google"] is None or g["price_total"] < f["google"]:
                    f["google"] = g["price_total"]
                if len(g["flights"]) > len(f["legs"]):
                    f["legs"] = g["flights"]
    out = sorted(flights.values(), key=lambda f: min(x for x in (f["cleartrip"], f["google"]) if x))
    for f in out:
        f["lowest"] = min(x for x in (f["cleartrip"], f["google"]) if x)
    return {"id": req["id"], "request": req, "searched_at": datetime.now(IST).isoformat(timespec="seconds"),
            "count": len(out), "flights": out, "notes": notes,
            "price_basis": f"Total for {pax_paying} paying passenger(s); infant fees not included"}


def main():
    pending = []
    for path in sorted(glob.glob("requests/*.json")):
        req = json.load(open(path, encoding="utf-8"))
        if not os.path.exists(f'results/{req["id"]}.json'):
            pending.append(req)
    if not pending:
        print("No pending searches")
        return
    with sync_playwright() as p:
        browser, ctx = new_context(p)
        for req in pending:
            res = run_search(ctx, req)
            with open(f'results/{req["id"]}.json', "w", encoding="utf-8") as f:
                json.dump(res, f, ensure_ascii=False, indent=1)
            print(req["id"], res["count"], "flights", res["notes"])
        browser.close()


if __name__ == "__main__":
    main()
