"""Daily fare check for a family trip on 27 Jan 2027 (1 adult + 1 child, one way, economy).

Flights tracked:
  QP 1323          BLR 05:35 -> IXB 08:30 (Akasa Air, nonstop)
  6E 6439 + 6E 7924 BLR 06:15 -> PXN 11:25 (IndiGo, via CCU)

Sources, all read in a headless browser:
  Google Flights "Cheapest" tab (total for 2), Cleartrip and ixigo (per person x 2).
  goindigo.in is used for the Purnea flight only if Cleartrip and ixigo both fail.
The lowest price found across sources is recorded as the day's fare.

Appends one row per day to data/fares.csv (replacing today's row if it already exists).
Screenshots of every page go to debug/ so a failed step can be diagnosed.
"""
import csv
import os
import re
import sys
import traceback
from datetime import datetime, timedelta, timezone

from playwright.sync_api import sync_playwright

TRAVEL_DATE = "2027-01-27"
IST = timezone(timedelta(hours=5, minutes=30))
TODAY = datetime.now(IST).strftime("%Y-%m-%d")
CSV_PATH = "data/fares.csv"
FIELDS = ["date", "qp_lowest", "qp_google", "qp_cleartrip", "qp_ixigo",
          "e6439_lowest", "e6439_cleartrip", "e6439_ixigo", "e6439_google", "e6439_indigo", "note"]
os.makedirs("debug", exist_ok=True)
notes = []


def shot(page, name):
    """Save a screenshot and the visible text of the page, for troubleshooting."""
    try:
        page.screenshot(path=f"debug/{name}.png")
        with open(f"debug/{name}.txt", "w", encoding="utf-8") as f:
            f.write(page.url + "\n\n" + page.inner_text("body")[:20000])
    except Exception:
        pass


def to_int(text):
    digits = re.sub(r"[^\d]", "", text or "")
    return int(digits) if digits else None


# ---------------------------------------------------------------- Google Flights
GF_JS = r"""
async () => {
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const tab = [...document.querySelectorAll('[role=tab]')].find(t => /Cheapest/.test(t.innerText));
  if (tab) { tab.click(); await sleep(5000); }
  // Wait until Google has finished checking all booking sites (up to ~90 s)
  for (let i = 0; i < 45 && /Fetching results|Checking prices from multiple sources/.test(document.body.innerText); i++) {
    await sleep(2000);
  }
  const more = [...document.querySelectorAll('button')].find(b => /more flights/i.test(b.innerText));
  if (more) { more.click(); await sleep(4000); }
  for (const b of [...document.querySelectorAll('button')]
        .filter(b => (b.getAttribute('aria-label') || '').startsWith('Flight details'))) {
    b.click(); await sleep(400);
  }
  await sleep(1500);
  const body = document.body.innerText;
  return {
    twoPax: /for 2 passengers/i.test(body) || /One way\s*\n\s*2\s*\n/.test(body),
    stillLoading: /Fetching results/.test(body),
    cheapestTab: !!tab,
    items: [...document.querySelectorAll('li')]
      .map(li => li.innerText)
      .filter(t => /₹[\d,]+/.test(t) && /(QP|6E|IX|AI|SG)\s?\d{2,4}/.test(t))
      .map(t => ({
        price: (t.match(/₹[\d,]+/) || [''])[0],
        flights: [...new Set(t.match(/(QP|6E|IX|AI|SG)\s?\d{2,4}/g))].map(f => f.replace(/\s/g, '')),
        dep: (t.match(/\d{1,2}:\d\d\s?[AP]M/) || [''])[0]
      }))
  };
}
"""


def google_cheapest(page, dest):
    url = ("https://www.google.com/travel/flights?q=Flights%20from%20BLR%20to%20" + dest +
           "%20on%20" + TRAVEL_DATE + "%20one%20way%201%20adult%201%20child&curr=INR&hl=en&gl=in")
    # Google sometimes answers data-centre computers with "Oops, something went wrong":
    # retry up to 3 times with a pause in between.
    for attempt in range(3):
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
        for label in ("Reject all", "Accept all"):  # consent screen in some regions
            btn = page.get_by_role("button", name=label)
            if btn.count():
                btn.first.click()
                page.wait_for_timeout(3000)
                break
        try:
            page.wait_for_selector("text=Prices include", timeout=45000)
            break
        except Exception:
            shot(page, f"google_{dest}_try{attempt + 1}")
            if attempt == 2:
                raise
            page.wait_for_timeout(20000 * (attempt + 1))
    page.wait_for_timeout(3000)
    data = page.evaluate(GF_JS)
    shot(page, f"google_{dest}")
    if not data["twoPax"]:
        notes.append(f"Google {dest}: passenger count not confirmed")
    if data.get("stillLoading"):
        notes.append(f"Google {dest}: results still loading")
    if not data["cheapestTab"]:
        notes.append(f"Google {dest}: Cheapest tab missing")
    return data["items"]


# ---------------------------------------------------------------- IndiGo
def indigo_6e6439(page):
    page.goto("https://www.goindigo.in/", wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(6000)
    shot(page, "indigo_home")
    ess = page.get_by_text("Accept Essential Only")
    if ess.count():
        ess.first.click()
        page.wait_for_timeout(1000)

    page.locator("#radio-input-triptype-oneWay").check(force=True)

    def pick_city(field_class, query, code):
        page.locator(f"[class*='{field_class}']").first.click()
        page.wait_for_timeout(800)
        page.keyboard.type(query, delay=80)
        page.wait_for_timeout(2500)
        page.locator(".city-selection__list-item-wrapper", has_text=code).first.click()
        page.wait_for_timeout(1000)

    pick_city("search-widget-form-body__from", "Bengaluru", "BLR")
    pick_city("search-widget-form-body__to", "Purnea", "PXN")

    # Date: open the calendar and move forward until 27 January 2027 is visible
    page.locator("[class*='search-widget-form-body__departure']").first.click()
    page.wait_for_timeout(1000)
    target = page.locator("[aria-label='Wednesday, 27 January 2027']")
    for _ in range(14):
        if target.count() and target.first.is_visible():
            break
        page.locator(".rdrNextButton").first.click()
        page.wait_for_timeout(500)
    target.first.click()
    page.wait_for_timeout(1000)

    # Travellers: 1 adult (default) + 1 child
    page.locator("[class*='search-widget-form-body__pax-fare-selection']").first.click()
    page.wait_for_timeout(1000)
    page.get_by_role("button", name="Added Children").first.click()
    page.wait_for_timeout(500)
    page.get_by_role("button", name=re.compile(r"2 Passenger.*Continue")).first.click()
    page.wait_for_timeout(500)
    shot(page, "indigo_form")

    page.get_by_role("button", name="Search", exact=True).first.click()
    page.wait_for_url("**/flight-select**", timeout=60000)
    page.wait_for_timeout(10000)
    shot(page, "indigo_results")

    row = page.get_by_role("row", name=re.compile(r"departing at 06:15"))
    if not row.count():
        if "6E 6439" not in page.inner_text("body"):
            notes.append("IndiGo: 6E 6439 + 6E 7924 not listed")
            return None
        row = page.locator("text=6E 6439").first
    row.first.locator("text=/₹[\\d,]+/").first.click()
    page.wait_for_timeout(3000)
    shot(page, "indigo_fares")
    text = page.inner_text("body")
    adult = re.search(r"₹([\d,]+)\s*/Adult", text)
    child = re.search(r"₹([\d,]+)\s*/Child", text)
    if not adult:
        notes.append("IndiGo: fare breakdown not found")
        return None
    total = to_int(adult.group(1)) + (to_int(child.group(1)) if child else to_int(adult.group(1)))
    if not child:
        notes.append("IndiGo: child fare not shown, assumed equal to adult")
    return total


# ---------------------------------------------------------------- Cleartrip / ixigo
OTA_URLS = {
    "cleartrip": "https://www.cleartrip.com/flights/results?adults=1&childs=1&infants=0&class=Economy"
                 "&depart_date=27/01/2027&from=BLR&to={dest}&intl=n&sd=1",
    "ixigo": "https://www.ixigo.com/search/result/flight?from=BLR&to={dest}&date=27012027"
             "&adults=1&children=1&infants=0&class=e&source=Search%20Form",
}
PATTERNS = {"QP1323": r"QP\s?-?\s?1323", "6E6439": r"6E\s?-?\s?6439"}


def ota_price(page, site, dest, code):
    """Per-person price of the flight on Cleartrip/ixigo, doubled for 1 adult + 1 child."""
    page.goto(OTA_URLS[site].format(dest=dest), wait_until="domcontentloaded", timeout=60000)
    try:
        page.wait_for_function(
            "re => new RegExp(re).test(document.body.innerText)", arg=PATTERNS[code], timeout=45000)
    except Exception:
        shot(page, f"{site}_{dest}")
        notes.append(f"{site} {dest}: {code} not found")
        return None
    page.wait_for_timeout(2000)
    shot(page, f"{site}_{dest}")
    m = re.search(PATTERNS[code] + r"[\s\S]{0,400}?₹\s?([\d,]+)", page.inner_text("body"))
    if not m:
        notes.append(f"{site} {dest}: price not found")
        return None
    return to_int(m.group(1)) * 2


# ---------------------------------------------------------------- main
def safe(label, fn, *args):
    try:
        return fn(*args)
    except Exception as e:
        notes.append(f"{label} failed: {type(e).__name__}")
        traceback.print_exc()
        return None


def main():
    row = {k: "" for k in FIELDS}
    row["date"] = TODAY
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--disable-blink-features=AutomationControlled"])
        ctx = browser.new_context(
            locale="en-IN", timezone_id="Asia/Kolkata", viewport={"width": 1366, "height": 900},
            user_agent=("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"))
        page = ctx.new_page()

        # Bagdogra - QP 1323
        items = safe("Google IXB", google_cheapest, page, "IXB") or []
        qp = [i for i in items if "QP1323" in i["flights"]]
        row["qp_google"] = to_int(qp[0]["price"]) if qp else None
        row["qp_cleartrip"] = safe("Cleartrip IXB", ota_price, page, "cleartrip", "IXB", "QP1323")
        row["qp_ixigo"] = safe("ixigo IXB", ota_price, page, "ixigo", "IXB", "QP1323")

        # Purnea - 6E 6439 + 6E 7924
        items = safe("Google PXN", google_cheapest, page, "PXN") or []
        mine = [i for i in items if "6E6439" in i["flights"]]
        row["e6439_google"] = to_int(mine[0]["price"]) if mine else None
        row["e6439_cleartrip"] = safe("Cleartrip PXN", ota_price, page, "cleartrip", "PXN", "6E6439")
        row["e6439_ixigo"] = safe("ixigo PXN", ota_price, page, "ixigo", "PXN", "6E6439")
        if not (row["e6439_cleartrip"] or row["e6439_ixigo"] or row["e6439_google"]):
            row["e6439_indigo"] = safe("IndiGo", indigo_6e6439, ctx.new_page())
        browser.close()

    for pre in ("qp", "e6439"):
        vals = [v for k, v in row.items() if k.startswith(pre + "_") and k != pre + "_lowest" and isinstance(v, int)]
        row[pre + "_lowest"] = min(vals) if vals else ""
    for k in FIELDS:
        if row[k] is None:
            row[k] = ""
    row["note"] = "; ".join(notes)

    rows = []
    if os.path.exists(CSV_PATH):
        with open(CSV_PATH, newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
    earlier = next((r for r in rows if r["date"] == TODAY), None)
    if earlier:  # a second run on the same day keeps prices the first run found
        for k in FIELDS[1:-1]:
            if row[k] == "" and earlier.get(k):
                row[k] = int(earlier[k])
        for pre in ("qp", "e6439"):
            vals = [v for k, v in row.items() if k.startswith(pre + "_") and k != pre + "_lowest" and isinstance(v, int)]
            row[pre + "_lowest"] = min(vals) if vals else ""
    rows = [r for r in rows if r["date"] != TODAY]
    rows.append(row)
    rows.sort(key=lambda r: r["date"])
    with open(CSV_PATH, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    print("Saved:", row)
    if not (row["qp_lowest"] or row["e6439_lowest"]):
        sys.exit(1)  # nothing captured at all: mark the run as failed


if __name__ == "__main__":
    main()
