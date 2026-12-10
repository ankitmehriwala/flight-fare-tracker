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

from fareslib import IST, cleartrip_list, easemytrip_list, google_list, new_context

os.makedirs("results", exist_ok=True)


SOURCES = ("cleartrip", "easemytrip", "google")
LABEL = {"cleartrip": "Cleartrip", "easemytrip": "EaseMyTrip", "google": "Google Flights"}


def gather(page, req, notes):
    """Flight lists from every source for one route/date/passenger mix."""
    a, c, i, tag = int(req.get("adults", 1)), int(req.get("children", 0)), int(req.get("infants", 0)), req["id"]
    got = {}
    for name, fn, args in (("cleartrip", cleartrip_list, (a, c, i, tag)),
                           ("easemytrip", easemytrip_list, (a, c, i, tag)),
                           ("google", google_list, (a, c, tag))):
        if name == "google" and i:
            continue  # Google's quick search can't express infants
        try:
            got[name] = fn(page, req["from"], req["to"], req["date"], *args)
        except Exception as e:
            got[name] = []
            notes.append(f"{LABEL[name]} failed: {type(e).__name__}")
            traceback.print_exc()
    return got


def merge(got, pax_paying):
    flights = {}

    def add(r, src, total):
        key = f'{r["flight"]}|{r["dep"]}|{r["arr"]}'
        f = flights.setdefault(key, {"key": key, "airline": r["airline"], "flight": r["flight"], "dep": r["dep"],
                                     "arr": r["arr"], "duration": r["duration"], "stops": r["stops"],
                                     "legs": [r["flight"]], "cleartrip": None, "easemytrip": None, "google": None})
        if f[src] is None or total < f[src]:
            f[src] = total

    for r in got.get("cleartrip", []):
        add(r, "cleartrip", r["price_pp"] * pax_paying)
    for r in got.get("easemytrip", []):
        add(r, "easemytrip", r["price_total"])
    for g in got.get("google", []):  # Google only adds a price (and full legs) to itineraries already found
        if not g["flights"]:
            continue
        for f in flights.values():
            if f["flight"] == g["flights"][0] and f["dep"] == g["dep"]:
                if f["google"] is None or g["price_total"] < f["google"]:
                    f["google"] = g["price_total"]
                if len(g["flights"]) > len(f["legs"]):
                    f["legs"] = g["flights"]
    out = []
    for f in flights.values():
        priced = [(f[s], s) for s in SOURCES if f[s]]
        if not priced:
            continue
        f["lowest"], best = min(priced)
        f["best"] = LABEL[best]
        f["sources"] = len(priced)
        out.append(f)
    out.sort(key=lambda f: f["lowest"])
    return out


def run_search(ctx, req):
    notes = []
    pax_paying = int(req.get("adults", 1)) + int(req.get("children", 0))
    page = ctx.new_page()
    got = gather(page, req, notes)
    page.close()
    out = merge(got, pax_paying)
    return {"id": req["id"], "request": req, "searched_at": datetime.now(IST).isoformat(timespec="seconds"),
            "count": len(out), "flights": out, "notes": notes,
            "price_basis": f"Total for {pax_paying} paying passenger(s), lowest of Cleartrip, EaseMyTrip and Google Flights; "
                           "Cleartrip totals are its per-adult fare x passengers; infant fees not included"}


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
