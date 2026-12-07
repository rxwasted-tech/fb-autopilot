#!/usr/bin/env python3
"""Autopilot: discover Algeria phone groups -> join -> post the listing.

Runs in cycles. Each cycle re-searches Facebook groups for phone/buy-sell
keywords, harvests group links, skips anything already handled, joins the
group (public groups join instantly, private ones go to pending), then posts
the listing with photos.

usage:
  python fb_autopilot.py                       # one discovery+post cycle
  python fb_autopilot.py --cycles 3 --cycle-sleep 900
  python fb_autopilot.py --discover-only       # harvest, do not join/post
  python fb_autopilot.py --max-posts 20        # cap posts this run
"""
import argparse
import json
import random
import re
import sys
import time
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fb_marketplace_groups_poster as M
import fb_group_blast as B
from playwright.sync_api import sync_playwright

BASE = Path(__file__).resolve().parent
STATE_PATH = BASE / "autopilot_state.json"
BLAST_STATE = BASE / "group_blast_state.json"

# search phrases -> FB group search. Mix of ar/fr/en, buy-sell + phone + DZ.
QUERIES = [
    "بيع وشراء الهواتف الجزائر",
    "بيع هواتف مستعملة الجزائر",
    "هواتف مستعملة للبيع",
    "سوق الهواتف الجزائر",
    "أيفون للبيع الجزائر",
    "ايفون الجزائر بيع",
    "بيع وشراء ايفون",
    "هواتف سامسونج الجزائر",
    "بيع وشراء الهواتف وهران",
    "بيع وشراء الهواتف قسنطينة",
    "بيع وشراء الهواتف عنابة",
    "بيع وشراء الهواتف سطيف",
    "بيع وشراء الهواتف تلمسان",
    "بيع وشراء الهواتف بجاية",
    "بيع وشراء الهواتف بليدة",
    "بيع وشراء الهواتف باتنة",
    "بيع وشراء الهواتف بسكرة",
    "بيع وشراء الهواتف ورقلة",
    "بيع وشراء الهواتف تيزي وزو",
    "بيع وشراء الهواتف جيجل",
    "téléphone algerie",
    "telephone occasion algerie",
    "vente telephone dz",
    "achat vente telephone algerie",
    "smartphone algerie",
    "iphone algerie",
    "iphone dz",
    "gsm algerie",
    "telephone portable algerie",
    "vente achat iphone alger",
    "telephone ouedkniss",
    "mobile phone algeria",
    "used phone algeria",
]

PHONE_HINTS = [
    "phone", "telephone", "téléphone", "هاتف", "هواتف", "ايفون", "أيفون", "آيفون",
    "iphone", "smartphone", "smart phone", "gsm", "portable", "نقال", "جوال",
    "mobile", "samsung", "سامسونج", "android", "اندرويد", "أندرويد",
]

LOCATION_HINTS = [
    "algerie", "algérie", "algeria", "alger", "dz", "dza", "الجزائر", "جزائري",
    "وهران", "قسنطينة", "عنابة", "سطيف", "تلمسان", "بجاية", "بليدة", "باتنة",
    "بسكرة", "ورقلة", "تيزي", "جيجل", "سوق", "بيع", "شراء", "vente", "achat",
    "occasion", "souk",
]

BLOCK_HINTS = [
    "accessoire", "accessoires", "réparation", "reparation", "repair", "réparer",
    "gaming", "gamer", "pc ", "ordinateur", "informatique", "console", "jeux",
    "كارت", "حواسيب", "كمبيوتر", "لابتوب", "بلايستيشن", "playstation", "xbox",
    "location", "emploi", "immobilier", "unlock", "déblocage", "deblocage",
    "pes ", "pes2", "efootball", "fifa", "لعبة", "العاب", "ألعاب", "game",
    "free fire", "pubg", "fortnite", "minecraft",
]

# groups from these places are not Algeria — drop them
FOREIGN_HINTS = [
    "benin", "bénin", "kribi", "cameroun", "cameroon", "maroc", "morocco",
    "tunisie", "tunisia", "sénégal", "senegal", "ivoire", "abidjan", "mali",
    "niger", "egypte", "egypt", "libye", "libya", "qatar", "kuwait", "arabie",
    "france", "paris", "marseille", "belgique", "canada", "turquie", "türkiye",
    "iraq", "العراق", "syrie", "سوريا", "مصر", "egypte", "السعودية", "saudi",
    "emirates", "الامارات", "الإمارات", "koweit", "kuwait", "الكويت", "قطر",
]

BUYSELL_HINTS = [
    "بيع", "شراء", "تبديل", "سوق", "vente", "achat", "troc", "occasion",
    "souk", "sell", "buy", "market", "prix",
]

RESTRICT_HINTS = [
    "you're temporarily blocked", "temporarily blocked", "you are temporarily",
    "we limit how often", "try again later", "action blocked", "you can't post",
    "can't post right now", "restricted", "تم تقييد", "لا يمكنك النشر",
]


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def load_state() -> dict:
    st = {"discovered": {}, "joined": {}, "posted": {}, "pending": {}, "failed": {}, "skipped": {}, "cycles": 0}
    if STATE_PATH.exists():
        try:
            st.update(json.loads(STATE_PATH.read_text(encoding="utf-8")))
        except Exception:
            pass
    # seed already-posted groups from the earlier manual blast
    if BLAST_STATE.exists():
        try:
            b = json.loads(BLAST_STATE.read_text(encoding="utf-8"))
            for url, name in (b.get("posted") or {}).items():
                st["posted"].setdefault(url, name)
        except Exception:
            pass
    # re-clean every stored name (older entries kept FB's aria prefix)
    for bucket in ("discovered", "joined", "posted", "pending", "failed"):
        st[bucket] = {u: clean_name(n) for u, n in (st.get(bucket) or {}).items()}
    return st


def save_state(st: dict) -> None:
    STATE_PATH.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")


def normalize(url: str) -> str:
    u = (url or "").split("?")[0].rstrip("/")
    return u


def looks_like_group(url: str) -> bool:
    return bool(re.search(r"/groups/[^/]+$", url)) and "/groups/joins" not in url and not url.endswith("/groups")


def clean_name(raw: str) -> str:
    n = (raw or "").strip()
    n = re.sub(r"^(profile photo of|unread|welcome to)\s*", "", n, flags=re.I)
    n = re.sub(r"\s*Last active.*$", "", n, flags=re.I)
    n = re.sub(r"\s+", " ", n).strip()
    return n


def qualifies(name: str, url: str) -> bool:
    n = clean_name(name).lower()
    h = url.lower()
    if not n:
        return False
    if any(b in n for b in BLOCK_HINTS):
        return False
    if any(f in n for f in FOREIGN_HINTS):
        return False
    if not any(p in n or p in h for p in PHONE_HINTS):
        return False
    return True


def score(name: str) -> int:
    """Higher = more likely a phone buy/sell group worth posting to."""
    n = clean_name(name).lower()
    s = 0
    if any(k in n for k in ("هواتف", "الهواتف", "هاتف", "telephone", "téléphone", "phone", "smartphone")):
        s += 3
    if any(k in n for k in ("iphone", "ايفون", "أيفون", "آيفون", "apple", "ابل", "آبل")):
        s += 2
    if any(k in n for k in BUYSELL_HINTS):
        s += 3
    if any(k in n for k in ("الجزائر", "algerie", "algérie", "algeria", "dz")):
        s += 2
    if any(k in n for k in ("gros", "grosiste", "wholesale", "مغلق", "closed")):
        s -= 2
    return s


def harvest(page, st: dict) -> list[dict]:
    """Run every query, scroll, collect new group links."""
    new: dict[str, str] = {}
    for q in QUERIES:
        url = "https://www.facebook.com/search/groups/?q=" + urllib.parse.quote(q)
        try:
            page.goto(url, wait_until="domcontentloaded")
            page.wait_for_timeout(4000)
            for _ in range(5):
                page.mouse.wheel(0, 2600)
                page.wait_for_timeout(1300)
            rows = page.evaluate("""() => Array.from(document.querySelectorAll('a[href*="/groups/"]')).map(a => ({
                h: (a.href || '').split('?')[0].replace(/\\/$/, ''),
                t: (a.innerText || a.getAttribute('aria-label') || '').trim().replace(/\\s+/g, ' ').slice(0, 120)
            }))""")
        except Exception as e:
            log(f"  search fail [{q}]: {str(e)[:60]}")
            continue
        added = 0
        for r in rows:
            u = normalize(r.get("h", ""))
            t = (r.get("t") or "").strip()
            if not looks_like_group(u) or not t:
                continue
            if re.match(r"^(unread|welcome to|discover|create|see all)", t, re.I):
                continue
            if u in st["discovered"] or u in st["posted"] or u in st["pending"]:
                continue
            if not qualifies(t, u):
                st["skipped"].setdefault(u, clean_name(t))
                continue
            nm = clean_name(t)
            st["discovered"][u] = nm
            new[u] = nm
            added += 1
        log(f"  query '{q[:32]}' -> +{added} new (total discovered {len(st['discovered'])})")
        time.sleep(random.uniform(2.5, 5.0))
    return [{"url": u, "name": n} for u, n in new.items()]


def join_group(page, url: str) -> str:
    """Join via the group header. Returns member|pending|not_joined."""
    # let the SPA header render
    for _ in range(10):
        body = page.evaluate("() => document.body.innerText")
        if "Write something" in body or re.search(r"join group", body, re.I):
            break
        page.wait_for_timeout(1000)

    if "Write something" in body:
        return "member"

    clicked = page.evaluate("""() => {
      const vis = e => !!(e.offsetWidth || e.offsetHeight || e.getClientRects().length);
      const cands = Array.from(document.querySelectorAll('[role=button],a,div[tabindex="0"]')).filter(vis);
      const j = cands.find(e => /^(join group|join)$/i.test(((e.getAttribute('aria-label') || e.innerText || '') + '').trim()));
      if (!j) return false;
      j.click();
      return true;
    }""")
    if not clicked:
        return "not_joined"
    page.wait_for_timeout(5000)
    body = page.evaluate("() => document.body.innerText")
    if re.search(r"cancel (join )?request|requested|pending approval|in review", body, re.I):
        return "pending"
    if "Write something" in body or re.search(r"\bjoined\b", body, re.I):
        return "member"
    return "not_joined"


def composer_ready(page) -> bool:
    try:
        loc = page.locator('[role="button"]:has-text("Write something")').first
        return loc.count() > 0 and loc.is_visible(timeout=2000)
    except Exception:
        return False


def restricted(page) -> bool:
    try:
        body = page.evaluate("() => document.body.innerText").lower()
    except Exception:
        return False
    return any(h in body for h in RESTRICT_HINTS)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cycles", type=int, default=1, help="discovery cycles to run")
    ap.add_argument("--cycle-sleep", type=int, default=900, help="seconds between cycles")
    ap.add_argument("--max-posts", type=int, default=0, help="0 = no cap")
    ap.add_argument("--delay", type=float, default=45.0, help="seconds between groups")
    ap.add_argument("--pause-every", type=int, default=12, help="long pause after N posts")
    ap.add_argument("--discover-only", action="store_true")
    ap.add_argument("--skip-harvest", action="store_true", help="process the stored backlog without searching")
    ap.add_argument("--message-file", default=str(BASE / "group_msg.txt"))
    ap.add_argument("--image-dir", default=str(BASE / "phone_uploads" / "20261204_151833"))
    args = ap.parse_args()

    message = Path(args.message_file).read_text(encoding="utf-8").strip()
    images = [str(p) for p in sorted(Path(args.image_dir).glob("*.jpg"))]
    st = load_state()
    posted_this_run = 0

    with sync_playwright() as p:
        ctx = M.launch_context(p, str(BASE / "fb_profile"), True, 0)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()

        for cycle in range(1, args.cycles + 1):
            st["cycles"] = st.get("cycles", 0) + 1
            log(f"=== cycle {cycle}/{args.cycles} | discovered={len(st['discovered'])} posted={len(st['posted'])} pending={len(st['pending'])} failed={len(st['failed'])}")
            if args.skip_harvest:
                log("skipping discovery — processing the stored backlog")
                new_groups = []
            else:
                new_groups = harvest(page, st)
                save_state(st)
            # always work the whole backlog, best matches first
            backlog = {u: n for u, n in st["discovered"].items()
                       if u not in st["posted"] and u not in st["pending"] and u not in st["failed"]}
            new_groups = [{"url": u, "name": n} for u, n in backlog.items()]
            new_groups = [g for g in new_groups if score(g["name"]) >= 3]
            new_groups.sort(key=lambda g: score(g["name"]), reverse=True)
            log(f"cycle {cycle}: {len(new_groups)} new groups to process (top: {new_groups[0]['name'][:40] if new_groups else '-'})")
            if args.discover_only:
                continue

            for g in new_groups:
                if args.max_posts and posted_this_run >= args.max_posts:
                    log("post cap reached")
                    break
                url, name = g["url"], g["name"]
                if url in st["posted"] or url in st["pending"]:
                    continue
                log(f"-- {name[:60]}")
                try:
                    page.goto(url, wait_until="domcontentloaded")
                    page.wait_for_timeout(4200)
                    B.dismiss_dialogs(page)
                    if restricted(page):
                        log("  posting restricted — backing off 25 min")
                        save_state(st)
                        time.sleep(1500)
                        page.goto(url, wait_until="domcontentloaded")
                        page.wait_for_timeout(4000)
                    state = join_group(page, url)
                    log(f"  membership: {state}")
                    if state == "pending":
                        st["pending"][url] = name
                        save_state(st)
                        time.sleep(random.uniform(8, 14))
                        continue
                    if state == "not_joined":
                        log("  could not join (no button) — skip")
                        st["failed"][url] = name
                        save_state(st)
                        time.sleep(random.uniform(8, 14))
                        continue
                    st["joined"][url] = name
                    save_state(st)
                    page.reload(wait_until="domcontentloaded")
                    page.wait_for_timeout(4500)
                    B.dismiss_dialogs(page)
                    ok = B.post_group(page, url, message, images)
                    if ok:
                        st["posted"][url] = name
                        st["failed"].pop(url, None)
                        posted_this_run += 1
                        log(f"  posted ({len(st['posted'])} total)")
                    else:
                        st["failed"][url] = name
                        log("  post failed")
                    save_state(st)
                    if posted_this_run and posted_this_run % args.pause_every == 0:
                        log(f"  pacing pause after {posted_this_run} posts")
                        time.sleep(random.uniform(150, 300))
                    if restricted(page):
                        log("  restriction detected after post — 25 min backoff")
                        time.sleep(1500)
                except Exception as e:
                    log(f"  error: {str(e)[:90]}")
                    st["failed"][url] = name
                    save_state(st)
                time.sleep(random.uniform(args.delay * 0.8, args.delay * 1.4))
            save_state(st)
            if cycle < args.cycles:
                log(f"cycle done — sleeping {args.cycle_sleep}s before re-discovery")
                time.sleep(args.cycle_sleep)
        ctx.close()

    log(f"AUTOPILOT DONE posted={len(st['posted'])} pending={len(st['pending'])} failed={len(st['failed'])} discovered={len(st['discovered'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
