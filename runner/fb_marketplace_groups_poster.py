#!/usr/bin/env python3
r"""
Facebook Marketplace + Groups auto-poster (Playwright, sync).

Does:
- Reuses a persistent Chromium profile (keeps FB session).
- Logs in if needed (email/password from env or args). Pauses for 2FA/checkpoint.
- Publishes a Marketplace listing (title/price/description/location/images).
- Optionally posts the same listing to Facebook groups (by URL list or by searching
  your joined groups for keywords like "algerie telephone/phone").

Setup:
  python -m pip install playwright
  python -m playwright install chromium

Examples:
  # Marketplace only
  set FB_EMAIL=you@example.com
  set FB_PASSWORD=yourpass
  python fb_marketplace_groups_poster.py marketplace ^
    --title "IPHONE 12 PRO MAX" --price 0 --price-text "Inbox" ^
    --description "Battery 78%%`n0555210867" --city "Algiers, Algeria" ^
    --image "C:\pics\1.jpg" --image "C:\pics\2.jpg"

  # Post to groups from a file (one group URL per line) - phones only filter by name
  python fb_marketplace_groups_poster.py groups ^
    --title "IPHONE 12 PRO MAX" --description "Battery 78%%`n0555210867" ^
    --image "C:\pics\1.jpg" --groups-file groups_algeria_phones.txt ^
    --only-keywords phone,telephone,telephones,smartphone,algerie,algeria,vente,achat

  # Discover joined groups matching keywords, then post
  python fb_marketplace_groups_poster.py groups ^
    --title "IPHONE 12 PRO MAX" --description "Battery 78%%`n0555210867" ^
    --image "C:\pics\1.jpg" --discover --only-keywords telephone,phone,smartphone,mobile,iphone ^
    --location-keywords algerie,algeria,alger,dz

Notes:
- FB UI changes; selectors are best-effort with fallbacks. Run --headed (default).
- Mass posting can trigger FB rate limits/checkpoints. Script rate-limits (--delay).
- Use --dry-run to verify form fill without publishing/posting.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import List, Optional

from playwright.sync_api import TimeoutError as PWTimeout
from playwright.sync_api import sync_playwright

DEFAULT_PROFILE_DIR = str(Path(__file__).resolve().parent / "fb_profile")
FB_HOME = "https://www.facebook.com/"
MARKETPLACE_CREATE_URL = "https://www.facebook.com/marketplace/create/item"
GROUPS_JOINED_URL = "https://www.facebook.com/groups/joins/?nav_source=tab&ordering=viewer_added"


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def env(name: str, default: Optional[str] = None) -> Optional[str]:
    v = os.getenv(name)
    return v if v not in (None, "") else default


def ensure_images(paths: List[str]) -> List[str]:
    out = []
    for p in paths:
        rp = str(Path(p).expanduser().resolve())
        if not Path(rp).is_file():
            raise FileNotFoundError(f"Image not found: {p}")
        out.append(rp)
    return out


def is_logged_in(page) -> bool:
    try:
        if page.locator('input[name="email"], input#email').first.is_visible(timeout=1500):
            return False
    except PWTimeout:
        pass
    for sel in ['[aria-label="Your profile"]', '[aria-label="Account controls and settings"]',
                '[aria-label="Menu"]', '[aria-label="Messenger"]']:
        try:
            if page.locator(sel).first.is_visible(timeout=1000):
                return True
        except Exception:
            pass
    try:
        cookies = page.context.cookies(["https://www.facebook.com"])
        if any(c.get("name") == "c_user" and c.get("value") for c in cookies):
            url = page.url.lower()
            if "login" not in url and "checkpoint" not in url:
                return True
    except Exception:
        pass
    return False


STATE_PATH = str(Path(__file__).resolve().parent / "fb_storage_state.json")


def save_session_state(context, reason: str = "") -> None:
    """Persist cookies/localStorage so the account stays logged in across runs."""
    try:
        context.storage_state(path=STATE_PATH)
        log(f"Session saved ({reason}) -> {STATE_PATH}")
    except Exception as e:
        log(f"Session save warning: {e}")


def _maybe_advance_passkey(page, state: dict) -> None:
    """Auto-click Continue on FB's passkey confirmation screen (reveals the QR)."""
    if state.get("clicked_continue"):
        return
    try:
        btn = page.get_by_role("button", name="Continue", exact=False).first
        if btn.count() > 0 and btn.is_visible(timeout=1200):
            body = page.content()
            if ("confirm that it's you" in body) or ("passkey" in body.lower() and "QR code" in body):
                btn.click()
                state["clicked_continue"] = True
                log("Clicked 'Continue' on the passkey screen — QR should be visible now.")
    except Exception:
        pass


def wait_for_manual_checkpoint(page, context, wait_sec: int) -> None:
    log("If Facebook asks for 2FA/checkpoint/captcha, complete it in the browser.")
    log(f"Waiting up to {wait_sec}s...")
    state: dict = {}
    deadline = time.time() + wait_sec
    while time.time() < deadline:
        _maybe_advance_passkey(page, state)
        if is_logged_in(page):
            save_session_state(context, "checkpoint-cleared")
            log("Login detected.")
            return
        time.sleep(2)
    raise RuntimeError("Timed out waiting for manual login/checkpoint completion.")


def login(page, context, email: str, password: str, wait_manual_sec: int) -> None:
    log("Opening Facebook...")
    page.goto(FB_HOME, wait_until="domcontentloaded")
    page.wait_for_timeout(1500)
    if is_logged_in(page):
        save_session_state(context, "already-logged-in")
        log("Already logged in (session reused).")
        return
    if not email or not password:
        raise RuntimeError("Not logged in and no credentials provided. Set --email/--password or FB_EMAIL/FB_PASSWORD.")
    log("Logging in...")
    page.locator('input[name="email"], input#email').first.fill(email)
    pass_loc = page.locator('input[name="pass"], input#pass').first
    pass_loc.fill(password)
    clicked = False
    for maker in [
        lambda: page.locator('button[name="login"]'),
        lambda: page.locator('[data-testid="royal-login-button"]'),
        lambda: page.get_by_role("button", name="Log in", exact=False),
        lambda: page.get_by_role("button", name="Log In", exact=False),
        lambda: page.locator('button:has-text("Log in")'),
    ]:
        try:
            loc = maker().first
            if loc.is_visible(timeout=1500):
                loc.click()
                clicked = True
                break
        except Exception:
            continue
    if not clicked:
        pass_loc.press("Enter")
    try:
        page.wait_for_load_state("domcontentloaded", timeout=15000)
    except PWTimeout:
        pass
    page.wait_for_timeout(2500)
    if is_logged_in(page):
        save_session_state(context, "fresh-login")
        log("Login successful.")
        return
    wait_for_manual_checkpoint(page, context, wait_manual_sec)


def fill_textbox_by_label(page, labels: List[str], value: str, timeout_ms: int = 6000) -> bool:
    for pat in labels:
        for maker in [
            lambda p=pat: page.get_by_label(p, exact=False),
            lambda p=pat: page.get_by_role("textbox", name=p),
        ]:
            try:
                loc = maker().first
                loc.wait_for(state="visible", timeout=timeout_ms)
                loc.fill(value)
                return True
            except Exception:
                continue
    return False


def select_dropdown_option(page, field_label: str, option_text: str, timeout_ms: int = 6000) -> bool:
    for maker in [
        lambda: page.get_by_label(field_label, exact=False),
        lambda: page.get_by_role("combobox", name=field_label),
        lambda: page.get_by_role("button", name=field_label),
    ]:
        try:
            loc = maker().first
            loc.wait_for(state="visible", timeout=timeout_ms)
            loc.click()
            page.wait_for_timeout(400)
            opt = page.get_by_role("option", name=option_text, exact=False).first
            if opt.count() == 0:
                opt = page.locator(f'[role="option"]:has-text("{option_text}")').first
            if opt.count() == 0:
                opt = page.get_by_text(option_text, exact=False).first
            opt.wait_for(state="visible", timeout=timeout_ms)
            opt.click()
            return True
        except Exception:
            continue
    return False


def upload_images(page, image_paths: List[str]) -> None:
    if not image_paths:
        log("No images to upload.")
        return
    log(f"Uploading {len(image_paths)} image(s)...")
    inp = None
    for sel in ['input[type="file"][accept*="image"]', 'input[type="file"]']:
        loc = page.locator(sel)
        if loc.count() > 0:
            inp = loc.first
            break
    if inp is None:
        raise RuntimeError("Could not find photo upload input on the form.")
    try:
        inp.set_input_files(image_paths)
    except Exception:
        for p in image_paths:
            inp.set_input_files(p)
            page.wait_for_timeout(800)
    page.wait_for_timeout(1500)
    log("Images attached.")


def pick_option(page, label: str, option_text: str, timeout_ms: int = 6000) -> bool:
    """Click a label/combobox then pick a visible text option (FB custom dropdowns)."""
    try:
        combo = page.get_by_label(label, exact=False).first
        combo.click()
        page.wait_for_timeout(900)
    except Exception:
        return False
    variants = [option_text]
    if "-" in option_text and "–" not in option_text:
        variants.append(option_text.replace(" - ", " – ").replace("-", " – "))
    for v in variants:
        try:
            opt = page.get_by_text(v, exact=False).first
            if opt.count() > 0 and opt.is_visible(timeout=1500):
                opt.click()
                page.wait_for_timeout(700)
                return True
        except Exception:
            continue
    try:
        page.keyboard.press("Escape")
    except Exception:
        pass
    return False


def fill_description(page, text: str) -> bool:
    """Fill the Marketplace Description textarea (step 1, inside 'More details').

    FB renders it as a bare <textarea> with no aria-label, so the only stable
    anchor is the nearest ancestor that also contains the literal 'Description'
    label. Returns True when the value stuck.
    """
    try:
        tid = page.evaluate("""() => {
          const vis = e => !!(e.offsetWidth || e.offsetHeight || e.getClientRects().length);
          const areas = Array.from(document.querySelectorAll('textarea')).filter(vis);
          for (const t of areas) {
            let n = t;
            for (let i = 0; i < 10 && n.parentElement; i++) {
              n = n.parentElement;
              const hit = Array.from(n.querySelectorAll('label,span,div'))
                .some(e => (e.textContent || '').trim() === 'Description');
              if (hit) return t.id || null;
            }
          }
          return null;
        }""")
        if not tid:
            return False
        loc = page.locator(f"#{tid}")
        loc.click()
        loc.fill(text)
        page.wait_for_timeout(800)
        return text.split("\n")[0] in (loc.input_value() or "")
    except Exception:
        return False


def post_marketplace(page, args) -> None:
    log("Opening Marketplace create listing page...")
    page.goto(MARKETPLACE_CREATE_URL, wait_until="domcontentloaded")
    page.wait_for_timeout(4000)

    upload_images(page, args.image)
    page.wait_for_timeout(2500)

    log("Filling title...")
    if not fill_textbox_by_label(page, ["Title"], args.title):
        raise RuntimeError("Could not fill title field.")

    log("Filling price...")
    if not fill_textbox_by_label(page, ["Price"], str(args.price)):
        raise RuntimeError("Could not fill price field.")

    category = (getattr(args, "category", "") or "Mobile phones").strip()
    log(f"Selecting category: {category}")
    if not pick_option(page, "Category", category):
        log("Warning: category not selected automatically.")

    condition = (getattr(args, "condition", "") or "Used - Good").strip()
    log(f"Selecting condition: {condition}")
    if not pick_option(page, "Condition", condition):
        log("Warning: condition not selected automatically.")

    # Description lives on step 1 (inside the expanded "More details" panel).
    desc = getattr(args, "description", "") or ""
    if desc and fill_description(page, desc):
        log("Description filled.")
    elif desc:
        log("Warning: description field not found on step 1.")

    page.wait_for_timeout(800)

    # Step 1 -> Next
    log("Clicking Next...")
    next_btn = page.get_by_role("button", name="Next", exact=False).first
    next_btn.wait_for(state="visible", timeout=15000)
    for _ in range(40):
        if (next_btn.get_attribute("aria-disabled") or "false") != "true":
            break
        page.wait_for_timeout(500)
    next_btn.click()
    page.wait_for_timeout(5000)

    page.wait_for_timeout(800)
    if args.dry_run:
        log("Dry run: form filled through step 2, NOT published. Holding 20s.")
        page.wait_for_timeout(20000)
        return

    # Publish
    log("Publishing...")
    pub = page.get_by_role("button", name="Publish", exact=False).first
    pub.wait_for(state="visible", timeout=15000)
    for _ in range(30):
        if (pub.get_attribute("aria-disabled") or "false") != "true":
            break
        page.wait_for_timeout(500)
    pub.click()
    page.wait_for_timeout(7000)

    body = ""
    try:
        body = page.content()
    except Exception:
        pass
    if "Your listing is" in body or "listing is now live" in body or "Manage your listings" in body:
        log("Publish confirmed by page text.")
    log(f"Marketplace post done. URL: {page.url}")
    page.screenshot(path=str(Path(__file__).resolve().parent / "fb_marketplace_result.png"), full_page=False)


def load_groups_file(path: str) -> List[str]:
    urls = []
    for line in Path(path).read_text(encoding="utf-8", errors="ignore").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        urls.append(line)
    return urls


def discover_joined_groups(page, only_keywords: List[str], location_keywords: List[str], limit: int) -> List[dict]:
    """Scroll joined-groups page and collect group links matching keyword filters."""
    log("Discovering joined groups...")
    page.goto(GROUPS_JOINED_URL, wait_until="domcontentloaded")
    page.wait_for_timeout(3000)
    seen = set()
    results = []
    last_count = 0
    stale = 0
    for _ in range(60):
        links = page.evaluate("""() => Array.from(document.querySelectorAll('a[href*="/groups/"]')).map(a => ({
            href: a.href.split('?')[0],
            text: (a.innerText || a.getAttribute('aria-label') || '').trim().slice(0,120)
        }))""")
        for item in links:
            href = item.get("href", "")
            text = (item.get("text") or "").strip()
            if not href or "/groups/" not in href:
                continue
            # normalize
            href = href.split("?")[0].rstrip("/")
            # skip generic/nav links
            if href.rstrip("/").endswith("/groups") or "/groups/joins" in href or "/groups/feed" in href:
                continue
            if "/groups/" in href and re.search(r"/groups/[^/]+/?$", href):
                key = href.lower()
                if key in seen:
                    continue
                seen.add(key)
                name_l = text.lower()
                href_l = href.lower()
                matches_phone = not only_keywords or any(k in name_l or k in href_l for k in only_keywords)
                matches_loc = not location_keywords or any(k in name_l or k in href_l for k in location_keywords)
                if matches_phone and matches_loc and text:
                    results.append({"url": href, "name": text})
                    log(f"  [match] {text} -> {href}")
        if len(results) >= limit:
            break
        if len(results) == last_count:
            stale += 1
        else:
            stale = 0
            last_count = len(results)
        if stale >= 5:
            break
        page.mouse.wheel(0, 2500)
        page.wait_for_timeout(1200)
    log(f"Discovered {len(results)} matching groups.")
    return results[:limit]


def post_to_group(page, group_url: str, message: str, image_paths: List[str], dry_run: bool, delay: float) -> bool:
    log(f"Opening group: {group_url}")
    try:
        page.goto(group_url, wait_until="domcontentloaded")
        page.wait_for_timeout(2500)
    except Exception as e:
        log(f"  Failed to open group: {e}")
        return False

    # Open composer
    opened = False
    for maker in [
        lambda: page.get_by_role("button", name="Write something...", exact=False),
        lambda: page.get_by_text("Write something...", exact=False),
        lambda: page.get_by_role("button", name="Sell something", exact=False),
        lambda: page.get_by_text("Sell something", exact=False),
        lambda: page.locator('[aria-label="Write something..."]'),
        lambda: page.locator('[role="button"]:has-text("Write something")'),
    ]:
        try:
            loc = maker().first
            if loc.is_visible(timeout=3000):
                loc.click()
                opened = True
                break
        except Exception:
            continue
    if not opened:
        log("  Could not open composer (not a member / posting restricted / selector miss).")
        return False
    page.wait_for_timeout(1500)

    # Type message
    typed = False
    for maker in [
        lambda: page.get_by_role("textbox").first,
        lambda: page.locator('[contenteditable="true"][role="textbox"]').first,
        lambda: page.locator('[aria-label*="Write something"][contenteditable="true"]').first,
        lambda: page.locator('div[contenteditable="true"]').first,
    ]:
        try:
            loc = maker().first
            if loc.is_visible(timeout=4000):
                loc.click()
                page.keyboard.type(message, delay=20)
                typed = True
                break
        except Exception:
            continue
    if not typed:
        log("  Could not type message into composer.")
        return False

    # Attach images
    if image_paths:
        try:
            # click photo button if present to reveal input
            for maker in [
                lambda: page.get_by_label("Photo/video", exact=False),
                lambda: page.get_by_role("button", name="Photo/video", exact=False),
                lambda: page.locator('[aria-label="Photo/video"]'),
            ]:
                try:
                    b = maker().first
                    if b.is_visible(timeout=1500):
                        b.click()
                        page.wait_for_timeout(800)
                        break
                except Exception:
                    continue
            file_inp = page.locator('input[type="file"][accept*="image"]').first
            if file_inp.count() == 0:
                file_inp = page.locator('input[type="file"]').first
            if file_inp.count() > 0:
                file_inp.set_input_files(image_paths)
                page.wait_for_timeout(2500)
                log(f"  Attached {len(image_paths)} image(s).")
        except Exception as e:
            log(f"  Image attach warning: {e}")

    if dry_run:
        log("  Dry run: not posting. Holding 5s.")
        page.wait_for_timeout(5000)
        # close composer
        try:
            page.keyboard.press("Escape")
        except Exception:
            pass
        return True

    # Click Post
    posted = False
    for maker in [
        lambda: page.get_by_role("button", name="Post", exact=True),
        lambda: page.get_by_role("button", name="Post", exact=False),
        lambda: page.locator('[aria-label="Post"]'),
        lambda: page.locator('div[role="button"]:has-text("Post")'),
    ]:
        try:
            btn = maker().first
            if btn.is_visible(timeout=4000):
                # avoid clicking the composer opener; ensure it's the submit
                txt = (btn.inner_text() or "").strip().lower()
                if "post" in txt or btn.get_attribute("aria-label") == "Post":
                    btn.click()
                    posted = True
                    break
        except Exception:
            continue
    if not posted:
        log("  Could not find Post button.")
        return False

    page.wait_for_timeout(3000)
    log("  Posted.")
    time.sleep(delay)
    return True


def free_profile_lock(profile_dir: str) -> None:
    """Kill any browser still holding this profile and clear stale singleton files."""
    try:
        ps1 = Path(__file__).resolve().parent / "kill_profile_browsers.ps1"
        if ps1.exists():
            subprocess.run(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps1)],
                capture_output=True, timeout=25,
            )
    except Exception:
        pass
    for name in ("SingletonLock", "SingletonCookie", "SingletonSocket", "lockfile"):
        try:
            f = Path(profile_dir) / name
            if f.exists():
                f.unlink()
        except Exception:
            pass


def launch_context(p, profile_dir: str, headless: bool, slow_mo: int):
    """Launch persistent context; if the profile is locked, free it and retry."""
    last = None
    for attempt in range(1, 6):
        try:
            return p.chromium.launch_persistent_context(
                user_data_dir=profile_dir, headless=headless, slow_mo=slow_mo,
                viewport={"width": 1280, "height": 900}, locale="en-US",
                args=["--disable-blink-features=AutomationControlled"],
            )
        except Exception as e:
            last = e
            msg = str(e)
            if any(k in msg for k in ("existing browser session", "ProcessSingleton", "SingletonLock", "already in use")):
                log(f"Profile busy (attempt {attempt}/5) — freeing lock...")
                free_profile_lock(profile_dir)
                time.sleep(2.5)
                continue
            raise
    raise last


def cmd_marketplace(args) -> int:
    with sync_playwright() as p:
        context = launch_context(p, args.profile_dir, args.headless, args.slow_mo)
        context.set_default_timeout(args.timeout)
        page = context.pages[0] if context.pages else context.new_page()
        try:
            login(page, context, args.email or "", args.password or "", args.wait_manual_sec)
            post_marketplace(page, args)
            save_session_state(context, "post-marketplace")
            return 0
        except Exception as e:
            log(f"ERROR: {e}")
            try:
                save_session_state(context, "on-error")
                page.screenshot(path=str(Path(__file__).resolve().parent / "fb_error.png"), full_page=True)
            except Exception:
                pass
            return 1
        finally:
            try:
                save_session_state(context, "close")
            except Exception:
                pass
            context.close()


def cmd_groups(args) -> int:
    with sync_playwright() as p:
        context = launch_context(p, args.profile_dir, args.headless, args.slow_mo)
        context.set_default_timeout(args.timeout)
        page = context.pages[0] if context.pages else context.new_page()
        try:
            login(page, context, args.email or "", args.password or "", args.wait_manual_sec)
            groups = []
            if args.groups_file:
                groups = [{"url": u, "name": u} for u in load_groups_file(args.groups_file)]
            if args.discover:
                only = [k.strip().lower() for k in (args.only_keywords or "").split(",") if k.strip()]
                loc = [k.strip().lower() for k in (args.location_keywords or "").split(",") if k.strip()]
                groups.extend(discover_joined_groups(page, only, loc, args.limit))
            # dedupe
            seen = set()
            uniq = []
            for g in groups:
                u = g["url"].rstrip("/").lower()
                if u in seen:
                    continue
                seen.add(u)
                uniq.append(g)
            groups = uniq
            if not groups:
                log("No groups to post to. Provide --groups-file or --discover.")
                return 2
            message = f"{args.title}\n\n{args.description}".strip()
            log(f"Posting to {len(groups)} group(s). dry_run={args.dry_run} delay={args.delay}s")
            ok = fail = 0
            for i, g in enumerate(groups, 1):
                log(f"[{i}/{len(groups)}] {g.get('name', g['url'])}")
                success = post_to_group(page, g["url"], message, args.image, args.dry_run, args.delay)
                if success:
                    ok += 1
                else:
                    fail += 1
                if i % 5 == 0:
                    save_session_state(context, f"groups-progress-{i}")
            log(f"Groups done. ok={ok} fail={fail} total={len(groups)}")
            save_session_state(context, "post-groups")
            return 0 if fail == 0 else 1
        except Exception as e:
            log(f"ERROR: {e}")
            try:
                save_session_state(context, "on-error")
                page.screenshot(path=str(Path(__file__).resolve().parent / "fb_error.png"), full_page=True)
            except Exception:
                pass
            return 1
        finally:
            try:
                save_session_state(context, "close")
            except Exception:
                pass
            context.close()


def cmd_login(args) -> int:
    """Open browser, let user log in/approve checkpoint, then save session."""
    with sync_playwright() as p:
        context = launch_context(p, args.profile_dir, False, args.slow_mo)
        context.set_default_timeout(args.timeout)
        page = context.pages[0] if context.pages else context.new_page()
        try:
            login(page, context, args.email or "", args.password or "", args.wait_manual_sec)
            # Extra verification: navigate to marketplace to confirm session works
            page.goto("https://www.facebook.com/marketplace/create/item", wait_until="domcontentloaded")
            page.wait_for_timeout(3000)
            if is_logged_in(page):
                save_session_state(context, "login-verified")
                log("Account session verified and saved.")
                log(f"Profile: {args.profile_dir}")
                log(f"State:   {STATE_PATH}")
                return 0
            log("WARNING: opened marketplace but login not confirmed. Complete login in the browser.")
            wait_for_manual_checkpoint(page, context, args.wait_manual_sec)
            save_session_state(context, "login-verified-after-wait")
            return 0
        except Exception as e:
            log(f"ERROR: {e}")
            try:
                save_session_state(context, "login-error")
            except Exception:
                pass
            return 1
        finally:
            try:
                save_session_state(context, "login-close")
            except Exception:
                pass
            context.close()


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="FB Marketplace + Groups poster")
    p.add_argument("--email", default=env("FB_EMAIL"))
    p.add_argument("--password", default=env("FB_PASSWORD"))
    p.add_argument("--profile-dir", default=env("FB_PROFILE_DIR", DEFAULT_PROFILE_DIR))
    p.add_argument("--headed", action="store_true", default=True)
    p.add_argument("--headless", action="store_true")
    p.add_argument("--slow-mo", type=int, default=60)
    p.add_argument("--timeout", type=int, default=30000)
    p.add_argument("--wait-manual-sec", type=int, default=300)
    p.add_argument("--dry-run", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)

    m = sub.add_parser("marketplace", help="Publish a Marketplace listing")
    m.add_argument("--title", required=True)
    m.add_argument("--price", required=True)
    m.add_argument("--price-text", default=None)
    m.add_argument("--description", default="")
    m.add_argument("--city", default="")
    m.add_argument("--category", default="")
    m.add_argument("--condition", default="Used - Good")
    m.add_argument("--image", action="append", default=[])

    g = sub.add_parser("groups", help="Post to Facebook groups")
    g.add_argument("--title", required=True)
    g.add_argument("--description", default="")
    g.add_argument("--image", action="append", default=[])
    g.add_argument("--groups-file", default=None, help="Text file with one group URL per line")
    g.add_argument("--discover", action="store_true", help="Discover joined groups matching keywords")
    g.add_argument("--only-keywords", default="phone,telephone,smartphone,mobile,iphone,samsung",
                   help="Comma keywords: group name must contain one (phone-only filter)")
    g.add_argument("--location-keywords", default="algerie,algeria,alger,oran,constantine,annaba,setif,tlemcen,blida,dz",
                   help="Comma keywords: group name must contain one (location filter)")
    g.add_argument("--limit", type=int, default=200)
    g.add_argument("--delay", type=float, default=20.0, help="Seconds between group posts")

    sub.add_parser("login", help="Open browser to login/approve checkpoint and save session")
    return p


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    args.headless = bool(getattr(args, "headless", False))
    if args.headless:
        args.headed = False
    # normalize
    args.profile_dir = str(Path(args.profile_dir).expanduser().resolve())
    Path(args.profile_dir).mkdir(parents=True, exist_ok=True)
    if hasattr(args, "image"):
        args.image = ensure_images(args.image)
    if args.cmd == "marketplace":
        return cmd_marketplace(args)
    if args.cmd == "groups":
        return cmd_groups(args)
    if args.cmd == "login":
        return cmd_login(args)
    parser.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
