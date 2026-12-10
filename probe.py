"""One-off check: which fare sites can be read from this computer? Writes debug/probe.json."""
import json
import re
import time

from playwright.sync_api import sync_playwright

from fareslib import new_context, shot

SITES = {
    "cleartrip": "https://www.cleartrip.com/flights/results?adults=1&childs=1&infants=0&class=Economy&depart_date=27/01/2027&from=BLR&to=IXB&intl=n&sd=1",
    "easemytrip": "https://flight.easemytrip.com/FlightList/Index?srch=BLR-Bengaluru-India|IXB-Bagdogra-India|27/01/2027&px=1-1-0&cbn=0&ar=undefined&isow=true&isdm=true&lang=en-us&IsDoubleSeat=false&CCODE=IN&curr=INR&apptype=B2C",
    "yatra": "https://flight.yatra.com/air-search-ui/dom2/trigger?type=O&viewName=normal&flexi=0&noOfSegments=1&origin=BLR&originCountry=IN&destination=IXB&destinationCountry=IN&flight_depart_date=27/01/2027&ADT=1&CHD=1&INF=0&class=Economy&source=fresco-home",
    "kayak": "https://www.kayak.co.in/flights/BLR-IXB/2027-01-27/1adults/children-11?sort=price_a",
    "ixigo": "https://www.ixigo.com/search/result/flight?from=BLR&to=IXB&date=27012027&adults=1&children=1&infants=0&class=e&source=Search%20Form",
    "akasa": "https://www.akasaair.com/booking/select-flight?origin=BLR&destination=IXB&departureDate=2027-01-27&adults=1&children=1&infants=0&tripType=O",
    "google": "https://www.google.com/travel/flights?q=Flights%20from%20BLR%20to%20IXB%20on%202027-01-27%20one%20way%201%20adult%201%20child&curr=INR&hl=en&gl=in",
}
OK = re.compile(r"(QP[\s -]?1323|Akasa Air[\s\S]{0,80}₹)")
BLOCK = re.compile(r"robot|captcha|challenge|verify you are human|access denied|too many requests|something went wrong|security verification", re.I)

out = {}
with sync_playwright() as p:
    browser, ctx = new_context(p)
    for name, url in SITES.items():
        page = ctx.new_page()
        t0 = time.time()
        status, snippet = "timeout", ""
        try:
            resp = page.goto(url, wait_until="domcontentloaded", timeout=60000)
            code = resp.status if resp else None
            for _ in range(45):
                page.wait_for_timeout(2000)
                txt = page.inner_text("body")
                m = OK.search(txt)
                if m:
                    status = "ok"
                    snippet = txt[m.start():m.start() + 250]
                    break
            if status != "ok":
                txt = page.inner_text("body")
                status = "blocked" if BLOCK.search(txt[:3000]) else "timeout"
                snippet = txt[:300]
            out[name] = {"status": status, "http": code, "secs": round(time.time() - t0), "snippet": snippet}
        except Exception as e:
            out[name] = {"status": "error", "error": f"{type(e).__name__}: {str(e)[:200]}"}
        shot(page, f"probe_{name}")
        page.close()
        print(name, out[name].get("status"))
    browser.close()
json.dump(out, open("debug/probe.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
