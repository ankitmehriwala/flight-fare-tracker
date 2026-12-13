"""Shared helpers: read flight lists and prices from Cleartrip and Google Flights in a headless browser."""
import os
import re
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
os.makedirs("debug", exist_ok=True)

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")


def today_ist():
    return datetime.now(IST).strftime("%Y-%m-%d")


def new_context(p):
    browser = p.chromium.launch(headless=True, args=["--disable-blink-features=AutomationControlled"])
    ctx = browser.new_context(locale="en-IN", timezone_id="Asia/Kolkata",
                              viewport={"width": 1366, "height": 900}, user_agent=UA)
    return browser, ctx


def shot(page, name):
    """Screenshot + page text, committed to debug/ for troubleshooting."""
    try:
        page.screenshot(path=f"debug/{name}.png")
        with open(f"debug/{name}.txt", "w", encoding="utf-8") as f:
            f.write(page.url + "\n\n" + page.inner_text("body")[:20000])
    except Exception:
        pass


def to_int(text):
    digits = re.sub(r"[^\d]", "", text or "")
    return int(digits) if digits else None


def norm_flight(code):
    """'6E-6439', '6E 6439', '6E6439' -> '6E-6439'."""
    m = re.match(r"\s*([A-Z0-9]{2})\s*-?\s*(\d{1,4})", code or "")
    return f"{m.group(1)}-{m.group(2)}" if m else (code or "")


def to24(t):
    """'5:35 AM' -> '05:35'; '17:05' stays."""
    t = (t or "").strip().upper()
    m = re.match(r"(\d{1,2}):(\d\d)\s*([AP]M)?", t)
    if not m:
        return t
    h, mi, ap = int(m.group(1)), m.group(2), m.group(3)
    if ap == "PM" and h != 12:
        h += 12
    if ap == "AM" and h == 12:
        h = 0
    return f"{h:02d}:{mi}"


# ------------------------------------------------------------------ Cleartrip
CT_RE = re.compile(  # handles both layouts: "QP-1323 / Non-stop / /Adult" and (from 12 Dec 2026) "QP 1323, ... / city / Non stop / /adult"
    r"([A-Za-z][A-Za-z .&]{1,30})\n+([A-Z0-9]{2})[- ](\d{1,4})(?:, [^\n]*)?\n+(\d\d:\d\d)\n+(?:[A-Za-z][^\n\d]*\n+)?"
    r"(\d+h(?: \d+m)?|\d+m)\n+(Non[- ]stop|\d+ stops?)[^\n]*\n+(\d\d:\d\d)([\s\S]{0,80}?)₹([\d,]+)\s*/[Aa]dult")


def cleartrip_list(page, frm, to, date, adults, children, infants, tag):
    """All itineraries on Cleartrip. price_pp is the price per adult shown on the results page."""
    d = datetime.strptime(date, "%Y-%m-%d").strftime("%d/%m/%Y")
    url = (f"https://www.cleartrip.com/flights/results?adults={adults}&childs={children}&infants={infants}"
           f"&class=Economy&depart_date={d}&from={frm}&to={to}&intl=n&sd=1")
    for attempt in range(2):  # the results list sometimes renders slowly: wait, then reload once
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
        try:
            page.wait_for_function("() => /₹[\\d,]+\\s*\\/adult/i.test(document.body.innerText)", timeout=90000)
            break
        except Exception:
            shot(page, f"cleartrip_{tag}_timeout{attempt + 1}")
            if attempt == 1:
                raise
            page.wait_for_timeout(10000)
    page.wait_for_timeout(2500)
    for _ in range(10):  # load lazily rendered results
        page.mouse.wheel(0, 4000)
        page.wait_for_timeout(500)
    shot(page, f"cleartrip_{tag}")
    out = parse_cleartrip(page.inner_text("body"))
    if not out:
        raise RuntimeError("Cleartrip page loaded but no flights could be read (layout may have changed)")
    return out


def parse_cleartrip(text):
    out = []
    for m in CT_RE.finditer(text):
        out.append({
            "airline": m.group(1).strip(),
            "flight": f"{m.group(2)}-{m.group(3)}",
            "dep": m.group(4),
            "duration": m.group(5),
            "stops": "Non-stop" if m.group(6).lower().startswith("non") else m.group(6),
            "arr": m.group(7) + (" +1" if re.search(r"\+\s?\d+\s?d", m.group(8)) else ""),
            "price_pp": to_int(m.group(9)),
        })
    return out


# ------------------------------------------------------------------ Google Flights
GF_JS = r"""
async () => {
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const tab = [...document.querySelectorAll('[role=tab]')].find(t => /Cheapest/.test(t.innerText));
  if (tab) { tab.click(); await sleep(5000); }
  for (let i = 0; i < 45 && /Fetching results|Checking prices from multiple sources/.test(document.body.innerText); i++) {
    await sleep(2000);
  }
  const more = [...document.querySelectorAll('button')].find(b => /more flights/i.test(b.innerText));
  if (more) { more.click(); await sleep(4000); }
  for (const b of [...document.querySelectorAll('button')]
        .filter(b => (b.getAttribute('aria-label') || '').startsWith('Flight details'))) {
    b.click(); await sleep(300);
  }
  await sleep(1500);
  return [...document.querySelectorAll('li')]
    .map(li => li.innerText)
    .filter(t => /₹[\d,]+/.test(t) && /(?<![A-Z0-9])(?:[A-Z]{2}|[A-Z]\d|\d[A-Z])[ \u00a0]\d{2,4}(?!\d)/.test(t))
    .map(t => ({
      price: (t.match(/₹[\d,]+/) || [''])[0],
      flights: [...new Set(t.match(/(?<![A-Z0-9])(?:[A-Z]{2}|[A-Z]\d|\d[A-Z])[ \u00a0]\d{2,4}(?!\d)/g) || [])],
      dep: (t.match(/\d{1,2}:\d\d\s?[AP]M/) || [''])[0]
    }));
}
"""


def google_list(page, frm, to, date, adults, children, tag):
    """Itineraries from Google Flights' Cheapest tab. price_total is for all passengers."""
    pax = f"{adults}%20adult{'s' if adults > 1 else ''}"
    if children:
        pax += f"%20{children}%20child{'ren' if children > 1 else ''}"
    url = (f"https://www.google.com/travel/flights?q=Flights%20from%20{frm}%20to%20{to}%20on%20{date}"
           f"%20one%20way%20{pax}&curr=INR&hl=en&gl=in")
    for attempt in range(3):
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
        for label in ("Reject all", "Accept all"):
            btn = page.get_by_role("button", name=label)
            if btn.count():
                btn.first.click()
                page.wait_for_timeout(3000)
                break
        try:
            page.wait_for_selector("text=Prices include", timeout=45000)
            page.wait_for_timeout(3000)
            items = page.evaluate(GF_JS)
            if not items:  # e.g. "Oops, something went wrong" / "No results returned": reload and try again
                raise RuntimeError("Google Flights returned no results")
            break
        except Exception:
            shot(page, f"google_{tag}_try{attempt + 1}")
            if attempt == 2:
                raise
            page.wait_for_timeout(20000 * (attempt + 1))
    shot(page, f"google_{tag}")
    try:
        import json
        with open(f"debug/google_{tag}_items.json", "w", encoding="utf-8") as f:
            json.dump({"count": len(items), "items": items[:30],
                       "li_total": page.evaluate("document.querySelectorAll('li').length")}, f, ensure_ascii=False, indent=1)
    except Exception:
        pass
    return [{"flights": [norm_flight(f) for f in i["flights"]], "dep": to24(i["dep"]),
             "price_total": to_int(i["price"])} for i in items if to_int(i["price"])]


# ------------------------------------------------------------------ EaseMyTrip
EMT_RE = re.compile(
    r"([A-Za-z][A-Za-z .&]{1,30})\n([A-Z0-9]{2})-\s?(\d{1,4})\n+(\d\d:\d\d)\n+[^\n]+\n(\d\dh \d\dm)\n"
    r"(Non-stop|\d+ stops?)\n(\d\d:\d\d)([^\n]*)\n+[^\n]+\n\s*([\d,]+)\nAvg")
EMT_CITY = {}


def easemytrip_list(page, frm, to, date, adults, children, infants, tag):
    """All itineraries on EaseMyTrip. price_total is EaseMyTrip's total for all passengers."""
    d = datetime.strptime(date, "%Y-%m-%d").strftime("%d/%m/%Y")
    url = (f"https://flight.easemytrip.com/FlightList/Index?srch={frm}-{frm}-India|{to}-{to}-India|{d}"
           f"&px={adults}-{children}-{infants}&cbn=0&ar=undefined&isow=true&isdm=true&lang=en-us"
           f"&IsDoubleSeat=false&CCODE=IN&curr=INR&apptype=B2C")
    for attempt in range(2):
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
        try:
            page.wait_for_function("() => /\\nAvg\\s/.test(document.body.innerText)", timeout=90000)
            break
        except Exception:
            shot(page, f"easemytrip_{tag}_timeout{attempt + 1}")
            if attempt == 1:
                raise
            page.wait_for_timeout(10000)
    page.wait_for_timeout(2000)
    for _ in range(15):  # results render as you scroll
        page.mouse.wheel(0, 3000)
        page.wait_for_timeout(500)
    shot(page, f"easemytrip_{tag}")
    out = []
    for m in EMT_RE.finditer(page.inner_text("body")):
        h, mi = re.match(r"(\d+)h (\d+)m", m.group(5)).groups()
        out.append({
            "airline": m.group(1).strip().replace("AkasaAir", "Akasa Air"),
            "flight": f"{m.group(2)}-{m.group(3)}",
            "dep": m.group(4),
            "duration": f"{int(h)}h" + (f" {int(mi)}m" if int(mi) else ""),
            "stops": m.group(6),
            "arr": m.group(7) + (" +1" if "+" in (m.group(8) or "") else ""),
            "price_total": to_int(m.group(9)),
        })
    return out
