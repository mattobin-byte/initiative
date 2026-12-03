#!/usr/bin/env python3
"""
Initiative — a UK Games Expo RPG session watcher.

Each run:
  1. Reads every page of the RPG listing (/events/?category=2&page=N).
  2. Reads event pages for new sessions, vanished sessions, and a rotating
     batch of the rest (places left, room, booking status).
  3. Compares with docs/events.json (last run's snapshot).
  4. Sends push alerts via ntfy for anything worth knowing.
  5. Writes the new snapshot, which the phone app reads.

Environment:
  NTFY_TOPIC   ntfy topic name (keep it secret: anyone who knows it can subscribe)
  APP_URL      link opened when you tap a notification (optional)
  DRY_RUN=1    print alerts instead of sending them
  LOCAL_HTML   folder of saved pages to parse instead of the live site (testing)
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import requests
from bs4 import BeautifulSoup

BASE = "https://www.ukgamesexpo.co.uk"
LIST_URL = BASE + "/events/?page={page}&category=2"
ROOT = Path(__file__).resolve().parent.parent
STATE_FILE = ROOT / "docs" / "events.json"
WATCHLIST_FILE = ROOT / "watcher" / "watchlist.txt"
DEBUG_DIR = ROOT / "debug"

EVENT_HREF = re.compile(r"/events/(\d+)-([a-z0-9-]+)/?$", re.I)
MAX_PAGES = 40
POLITE_DELAY = 1.0            # seconds between requests
DETAIL_BATCH_BEFORE = 20      # event pages re-checked per run before booking opens
DETAIL_BATCH_AFTER = 80       # ...and once places are actually moving
LOW_PLACES = 2                # "nearly gone" threshold for watchlist sessions
LOG_KEEP = 80

HEADERS = {
    "User-Agent": "Initiative/1.0 (personal UKGE RPG watcher; polite, ~1 req/sec)",
    "Accept-Language": "en-GB,en;q=0.8",
}

now = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
session = requests.Session()
session.headers.update(HEADERS)


# --------------------------------------------------------------------- fetch
def fetch(url: str) -> tuple[int, str]:
    local = os.environ.get("LOCAL_HTML")
    if local:  # test mode: map URL to a saved file
        name = re.sub(r"[^a-z0-9]+", "_", url.replace(BASE, "").lower()).strip("_") or "index"
        p = Path(local) / f"{name}.html"
        return (200, p.read_text()) if p.exists() else (404, "")
    for attempt in range(3):
        try:
            r = session.get(url, timeout=30)
            time.sleep(POLITE_DELAY)
            return r.status_code, r.text
        except requests.RequestException as e:
            print(f"  ! {url}: {e} (attempt {attempt + 1})")
            time.sleep(5 * (attempt + 1))
    return 0, ""


def text_lines(node) -> list[str]:
    raw = node.get_text("\n", strip=True)
    return [re.sub(r"\s+", " ", l).strip() for l in raw.split("\n") if l.strip()]


def after_label(lines: list[str], label: str) -> str | None:
    """Value for 'Label: value', whether on one line or split across two."""
    pat = re.compile(rf"^{label}\s*:?\s*(.*)$", re.I)
    for i, l in enumerate(lines):
        m = pat.match(l)
        if m:
            val = m.group(1).strip()
            if not val and i + 1 < len(lines):
                val = lines[i + 1]
            return val or None
    return None


# ------------------------------------------------------------------- listing
def card_for(link, eid: str):
    """Climb from a link to the smallest ancestor that holds this event's card."""
    node = link
    for _ in range(8):
        parent = node.parent
        if parent is None:
            break
        ids = {m.group(1) for a in parent.find_all("a", href=True)
               if (m := EVENT_HREF.search(a["href"].split("?")[0]))}
        if len(ids) > 1:          # we've climbed into the whole grid
            break
        node = parent
        if re.search(r"Time\s*:", node.get_text(" ", strip=True)):
            break
    return node


def parse_listing(html: str) -> dict[str, dict]:
    soup = BeautifulSoup(html, "html.parser")
    found: dict[str, dict] = {}
    for a in soup.find_all("a", href=True):
        m = EVENT_HREF.search(a["href"].split("?")[0])
        if not m:
            continue
        eid, slug = m.group(1), m.group(2)
        if slug in {"my-schedule", "running-event"}:
            continue
        card = card_for(a, eid)
        lines = text_lines(card)
        ev = found.setdefault(eid, {"id": eid, "url": f"{BASE}/events/{eid}-{slug}/"})

        title = a.get_text(" ", strip=True)
        if title and not re.match(r"find out more|more info|view|book", title, re.I):
            ev.setdefault("title", title)
        if "title" not in ev:
            h = card.find(re.compile("^h[1-6]$"))
            if h:
                ev["title"] = h.get_text(" ", strip=True)

        blob = " | ".join(lines)
        if (p := re.search(r"£\s?(\d+(?:\.\d\d)?)", blob)):
            ev["price"] = float(p.group(1))
        if (d := after_label(lines, "Days?")):
            ev["days"] = d
        if (t := after_label(lines, "Time")):
            tm = re.search(r"(\d{1,2}:\d{2})\D+?(\d{1,2}:\d{2})", t)
            ev["start"], ev["end"] = (tm.group(1), tm.group(2)) if tm else (t, None)
        if (g := after_label(lines, "GM")):
            ev["gm"] = g
        if (ag := after_label(lines, "Age Restrictions?")):
            ev["age"] = ag
        # The system is printed just above the GM line on the cards.
        for i, l in enumerate(lines):
            if re.match(r"^GM\s*:", l, re.I) and i > 0:
                cand = lines[i - 1]
                if not re.search(r"£|:|roleplaying games|^" + re.escape(ev.get("title", "~")) + "$", cand, re.I):
                    ev["system"] = cand
                break
        if (pl := re.search(r"(\d+)\s*(?:tickets?|places?)?\s*(?:left|remaining)", blob, re.I)):
            ev["places_left"] = int(pl.group(1))
        if re.search(r"sold\s*out|fully\s*booked", blob, re.I):
            ev["sold_out"] = True
    return {k: v for k, v in found.items() if v.get("title")}


def read_all_listings() -> tuple[dict[str, dict], list[str]]:
    events: dict[str, dict] = {}
    pages_html = []
    for page in range(1, MAX_PAGES + 1):
        code, html = fetch(LIST_URL.format(page=page))
        if code != 200 or not html:
            break
        pages_html.append(html)
        got = parse_listing(html)
        new_ids = set(got) - set(events)
        if not new_ids:      # past the last page (sites often repeat the final page)
            break
        for k in new_ids:
            events[k] = got[k]
        print(f"  page {page}: {len(new_ids)} sessions")
    return events, pages_html


# -------------------------------------------------------------------- detail
def parse_detail(html: str) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    for junk in soup(["script", "style", "noscript"]):
        junk.decompose()
    main = soup.find("main") or soup.find(id=re.compile("content|main", re.I)) or soup.body or soup
    lines = text_lines(main)
    blob = " | ".join(lines)
    d: dict = {}

    # Each run of a session is a block like:
    #   Friday (Hilton - York room) / 14:00 - 18:00 / 6 / remaining (of 6)
    day_re = re.compile(r"^((?:Mon|Tues|Wednes|Thurs|Fri|Satur|Sun)day)\s*\((.+)\)$", re.I)
    starts = [i for i, l in enumerate(lines) if day_re.match(l)]
    slots = []
    for n, i in enumerate(starts):
        stop = starts[n + 1] if n + 1 < len(starts) else min(len(lines), i + 8)
        m = day_re.match(lines[i])
        window = " ".join(lines[i + 1:stop][:6])
        slot = {"day": m.group(1).title(), "location": m.group(2).strip(" -")}
        if (tm := re.search(r"(\d{1,2}:\d{2})\D+?(\d{1,2}:\d{2})", window)):
            slot["start"], slot["end"] = tm.group(1), tm.group(2)
        if (pl := re.search(r"(\d+)\s*remaining\s*\(\s*of\s*(\d+)\s*\)", window, re.I)):
            slot["left"], slot["total"] = int(pl.group(1)), int(pl.group(2))
        if re.search(r"sold\s*out|fully\s*booked", window, re.I):
            slot["left"] = 0
        slots.append(slot)
    if slots:
        d["slots"] = slots
        known_left = [s_["left"] for s_ in slots if "left" in s_]
        if known_left:
            d["places_left"] = sum(known_left)
            d["places_total"] = sum(s_.get("total", 0) for s_ in slots)
            d["sold_out"] = all(x == 0 for x in known_left)
        d["location"] = slots[0]["location"]
    else:
        if (m := re.search(r"(\d+)[\s|]*remaining\s*\(\s*of\s*(\d+)\s*\)", blob, re.I)):
            d["places_left"], d["places_total"] = int(m.group(1)), int(m.group(2))
            d["sold_out"] = d["places_left"] == 0
        if re.search(r"sold\s*out|fully\s*booked", blob, re.I):
            d["sold_out"] = True
    if (sys_ := after_label(lines, "System")):
        d["system"] = sys_

    # Booking status. The "tickets will go on sale" notice is the canary: when
    # it vanishes from the event pages, something has happened. (Every page has
    # a basket form for "Add to My Schedule", so forms alone prove nothing.)
    notice = re.search(r"[^|]*tickets?\s+will\s+go\s+on\s+sale[^|]*", blob, re.I)
    buttons = " ".join(
        el.get_text(" ", strip=True) or el.get("value", "")
        for el in main.find_all(["button", "input"]) if el.get("type") not in ("hidden", "radio")
    )
    buttons = re.sub(r"add to my schedule", "", buttons, flags=re.I)
    # Each run is a radio button; they're all disabled until booking opens.
    radios = main.find_all("input", attrs={"name": "item_id"})
    live = [r for r in radios if not r.has_attr("disabled")]
    d["radios"], d["radios_live"] = len(radios), len(live)
    if notice and not live:
        d["booking"] = "not_open"
        d["booking_msg"] = notice.group(0).strip()
    elif live:
        d["booking"] = "open"
    elif radios and not notice:
        d["booking"] = "changed"   # notice gone but buttons still locked
    elif notice:
        d["booking"] = "not_open"
        d["booking_msg"] = notice.group(0).strip()
    elif re.search(r"add to (basket|cart)|book|buy", buttons, re.I):
        d["booking"] = "open"
    else:
        d["booking"] = "unknown"
    return d


def slot_key(sl: dict) -> str:
    return f"{sl.get('day', '')}|{sl.get('start', '')}"


# ---------------------------------------------------------------------- ntfy
ALERTS: list[dict] = []


def alert(title: str, message: str, priority: int = 3, tags: list[str] | None = None, click: str | None = None):
    ALERTS.append({"title": title, "message": message, "priority": priority,
                   "tags": tags or [], "click": click or os.environ.get("APP_URL") or BASE + "/events/?category=2"})


def send_alerts():
    topic = os.environ.get("NTFY_TOPIC", "").strip()
    for a in ALERTS:
        print(f"\n[ALERT p{a['priority']}] {a['title']}\n{a['message']}")
        if os.environ.get("DRY_RUN") or not topic:
            continue
        try:
            requests.post("https://ntfy.sh/", json={"topic": topic, **a}, timeout=20).raise_for_status()
        except requests.RequestException as e:
            print(f"  ! ntfy failed: {e}")


# --------------------------------------------------------------------- utils
def load_state() -> dict:
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text())
        except json.JSONDecodeError:
            pass
    return {}


def load_watchlist() -> list[str]:
    if not WATCHLIST_FILE.exists():
        return []
    return [l.strip().lower() for l in WATCHLIST_FILE.read_text().splitlines()
            if l.strip() and not l.lstrip().startswith("#")]


def watched(ev: dict, words: list[str]) -> bool:
    hay = " ".join(str(ev.get(k, "")) for k in ("title", "system", "gm")).lower()
    return any(w in hay for w in words)


def line(ev: dict) -> str:
    day = (ev.get("days") or "")[:3]
    when = f"{day} {ev.get('start') or ''}".strip()
    bits = [when, ev.get("title", "?")]
    if ev.get("system"):
        bits.append(f"({ev['system']})")
    if ev.get("gm"):
        bits.append(f"– {ev['gm']}")
    return " ".join(b for b in bits if b)


def summarise(evs: list[dict], limit: int = 12) -> str:
    out = [line(e) for e in evs[:limit]]
    if len(evs) > limit:
        out.append(f"…and {len(evs) - limit} more in the app")
    return "\n".join(out)


def log(state: dict, kind: str, text: str):
    state.setdefault("log", []).insert(0, {"time": now, "kind": kind, "text": text})
    state["log"] = state["log"][:LOG_KEEP]


# ---------------------------------------------------------------------- main
def main() -> int:
    state = load_state()
    first_run = not state.get("events")
    known: dict[str, dict] = state.setdefault("events", {})
    booking = state.setdefault("booking", {"status": "unknown"})
    words = load_watchlist()

    print("Reading listing pages…")
    listed, pages_html = read_all_listings()
    print(f"  {len(listed)} sessions listed")

    # Keep a copy of the raw pages for debugging the parser.
    DEBUG_DIR.mkdir(exist_ok=True)
    save_debug = not (DEBUG_DIR / "listing_page1.html").exists() or not listed
    if pages_html and save_debug:
        (DEBUG_DIR / "listing_page1.html").write_text(pages_html[0])

    live_known = [e for e in known.values() if e.get("status") == "listed"]
    if not listed:
        if not state.get("broken"):
            alert("Initiative watcher needs a look",
                  "Couldn't find any RPG sessions on the UKGE events page. The site may have "
                  "changed its layout. Check the latest run on GitHub.", 4, ["warning"])
            state["broken"] = True
        send_alerts()
        STATE_FILE.write_text(json.dumps(state, indent=1, ensure_ascii=False))
        return 1
    if len(listed) < 0.5 * len(live_known) and len(live_known) > 10:
        print("  Listing shrank by over half; treating as a glitch, not mass cancellation.")
        send_alerts()
        return 0
    if state.pop("broken", None):
        alert("Initiative watcher is working again", f"Tracking {len(listed)} RPG sessions.", 2, ["white_check_mark"])

    new_ids = [i for i in listed if i not in known]
    vanished = [i for i, e in known.items() if e.get("status") == "listed" and i not in listed]

    # Merge listing data.
    for eid, ev in listed.items():
        rec = known.setdefault(eid, {"first_seen": now})
        rec.update({k: v for k, v in ev.items() if v is not None})
        rec["status"] = "listed"
        rec["last_seen"] = now

    # Decide which event pages to read this run.
    open_now = booking.get("status") == "open"
    batch = DETAIL_BATCH_AFTER if open_now else DETAIL_BATCH_BEFORE
    rest = sorted((i for i in listed if i not in new_ids),
                  key=lambda i: known[i].get("detail_checked", ""))
    # Watched sessions always get checked once booking is open.
    priority = [i for i in rest if open_now and watched(known[i], words)]
    missing = [i for i in rest if "slots" not in known[i]]
    to_check = list(dict.fromkeys(new_ids + vanished + missing + priority + rest[:batch]))
    print(f"Reading {len(to_check)} event pages…")

    booking_seen: list[tuple[str, str]] = []
    places_drops: list[dict] = []
    slot_drops: list[tuple[dict, dict]] = []
    sold_out_now: list[dict] = []
    gone: list[dict] = []

    for n, eid in enumerate(to_check):
        rec = known[eid]
        code, html = fetch(rec["url"])
        if n == 0 and html and not (DEBUG_DIR / "event_page.html").exists():
            (DEBUG_DIR / "event_page.html").write_text(html)
        if code == 404:
            if eid in vanished:
                rec["status"] = "gone"
                gone.append(rec)
            continue
        if code != 200:
            continue
        d = parse_detail(html)
        rec["detail_checked"] = now
        before_left = rec.get("places_left")
        was_sold = rec.get("sold_out", False)
        old_slots = {slot_key(x): x for x in rec.get("slots", [])}
        for k in ("places_left", "places_total", "location", "slots"):
            if k in d:
                rec[k] = d[k]
        for sl in d.get("slots", []):
            prev = old_slots.get(slot_key(sl))
            if prev and prev.get("left") is not None and sl.get("left") is not None \
                    and sl["left"] < prev["left"]:
                slot_drops.append((rec, sl))
        if d.get("system") and not rec.get("system"):
            rec["system"] = d["system"]
        rec["sold_out"] = bool(d.get("sold_out", rec.get("sold_out")))
        booking_seen.append((d["booking"], d.get("booking_msg", "")))

        if eid in vanished:
            if rec["sold_out"]:
                rec["status"] = "sold_out"
            else:
                rec["status"] = "listed"   # still exists, just off the default listing
        if rec["sold_out"] and not was_sold:
            sold_out_now.append(rec)
        elif (before_left is not None and rec.get("places_left") is not None
              and rec["places_left"] < before_left):
            places_drops.append(rec)

    # ---------------------------------------------------------- booking status
    if booking_seen:
        statuses = [s for s, _ in booking_seen]
        half = max(1, (len(statuses) + 1) // 2)
        new_status = ("not_open" if statuses.count("not_open") >= half else
                      "open" if statuses.count("open") >= 1 else
                      "changed" if statuses.count("changed") >= 1 else
                      "unknown")
        msg = next((m for s, m in booking_seen if m), "") if new_status == "not_open" else ""
        old_status, old_msg = booking.get("status"), booking.get("message", "")
        if not first_run and old_status == "not_open" and new_status == "open":
            alert("🚨 UKGE RPG booking is OPEN",
                  "Session booking buttons on the UKGE site have just unlocked. Get in there now!",
                  5, ["rotating_light", "game_die"], BASE + "/events/?category=2")
            log(state, "booking", "Booking buttons unlocked: booking is open")
        elif not first_run and old_status == "not_open" and new_status != "not_open":
            alert("🚨 UKGE RPG booking may be about to open",
                  "The 'tickets will go on sale' notice has gone from the event pages. "
                  "Check the site now.", 5, ["rotating_light", "game_die"], BASE + "/events/?category=2")
            log(state, "booking", "Booking notice disappeared")
        elif not first_run and new_status == "not_open" and msg and old_msg and msg != old_msg:
            alert("UKGE booking notice changed", msg, 4, ["calendar"])
            log(state, "booking", f"Notice changed: {msg}")
        if new_status != old_status:
            booking["changed"] = now
        booking.update({"status": new_status, "message": msg, "checked": now})

    # ------------------------------------------------------------------ alerts
    new_events = [known[i] for i in new_ids]
    new_events.sort(key=lambda e: (e.get("days", ""), e.get("start", "")))
    if first_run:
        alert("Initiative is watching 🎲",
              f"Now tracking {len(listed)} UKGE RPG sessions. You'll hear when new ones appear, "
              f"when places run low on your watchlist, and the moment booking opens.", 3, ["game_die"])
        log(state, "start", f"Started watching {len(listed)} sessions")
    else:
        hits = [e for e in new_events if watched(e, words)]
        if hits:
            alert(f"⭐ {len(hits)} new session{'s' * (len(hits) > 1)} on your watchlist",
                  summarise(hits), 4, ["star"])
        others = [e for e in new_events if e not in hits]
        if others:
            alert(f"🎲 {len(others)} new RPG session{'s' * (len(others) > 1)} at UKGE",
                  summarise(others), 3, ["game_die"])
        if new_events:
            log(state, "new", f"{len(new_events)} new: " + "; ".join(e["title"] for e in new_events[:8]))

        w_sold = [e for e in sold_out_now if watched(e, words)]
        if w_sold:
            alert("Watchlist session sold out", summarise(w_sold), 3, ["no_entry"])
        if sold_out_now:
            log(state, "sold_out", "Sold out: " + "; ".join(e["title"] for e in sold_out_now[:10]))

        low = [(e, sl) for e, sl in slot_drops if watched(e, words) and sl["left"] <= LOW_PLACES]
        if low:
            alert("⏳ Watchlist sessions nearly full",
                  "\n".join(f"{sl['day'][:3]} {sl.get('start', '')} {e['title']}: "
                            + ("SOLD OUT" if sl["left"] == 0 else f"{sl['left']} left") for e, sl in low),
                  4, ["hourglass"])

        if gone:
            alert("Sessions removed from UKGE", summarise(gone), 2, ["wastebasket"])
            log(state, "gone", "Removed: " + "; ".join(e["title"] for e in gone))

    if new_ids or gone or sold_out_now or places_drops or first_run:
        state["last_change"] = now
    state["updated"] = now
    state["count"] = len(listed)
    state["watchlist"] = words

    send_alerts()
    STATE_FILE.write_text(json.dumps(state, indent=1, ensure_ascii=False, sort_keys=False))
    print(f"\nDone: {len(new_ids)} new, {len(gone)} gone, {len(sold_out_now)} sold out, "
          f"booking={booking.get('status')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
