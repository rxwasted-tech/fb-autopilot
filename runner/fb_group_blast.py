#!/usr/bin/env python3
"""Group poster for FB — join public groups, then post listing with photos.

usage:
  python fb_group_blast.py --groups groups.json --message-file msg.txt \
      --image a.jpg --image b.jpg --delay 30 --limit 0
"""
import argparse
import json
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fb_marketplace_groups_poster as M
from playwright.sync_api import sync_playwright

STATE = Path(__file__).resolve().parent / "group_blast_state.json"


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def load_state() -> dict:
    if STATE.exists():
        try:
            return json.loads(STATE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"joined": {}, "posted": {}, "pending": {}, "failed": {}}


def save_state(s: dict) -> None:
    STATE.write_text(json.dumps(s, ensure_ascii=False, indent=1), encoding="utf-8")


def click_if(page, names, timeout=2500) -> bool:
    for n in names:
        try:
            b = page.get_by_role("button", name=n, exact=False).first
            if b.count() > 0 and b.is_visible(timeout=timeout):
                b.click()
                return True
        except Exception:
            continue
    return False


def join_group(page) -> str:
    """Returns 'member' | 'pending' | 'failed'."""
    body = page.evaluate("() => document.body.innerText")
    if "Write something" in body or "Sell Something" in body:
        return "member"
    if not click_if(page, ["Join Group", "Join group", "Join"], 4000):
        # already member but no composer yet
        return "member" if "Joined" in body else "failed"
    page.wait_for_timeout(4000)
    body = page.evaluate("() => document.body.innerText")
    if re.search(r"Cancel (request|join request)", body, re.I):
        return "pending"
    if "Joined" in body or "Write something" in body:
        return "member"
    # private groups show "Requested"
    if re.search(r"Requested|Pending", body, re.I):
        return "pending"
    return "member"


def dismiss_dialogs(page) -> None:
    for name in ["OK", "Okay", "Close", "Got it", "I understand", "Agree", "Accept"]:
        try:
            b = page.get_by_role("button", name=name, exact=True).first
            if b.count() > 0 and b.is_visible(timeout=800):
                b.click()
                page.wait_for_timeout(600)
        except Exception:
            pass


def post_group(page, url: str, message: str, images: list[str]) -> bool:
    page.goto(url, wait_until="domcontentloaded")
    page.wait_for_timeout(3500)
    dismiss_dialogs(page)

    # open composer
    opened = False
    for maker in [
        lambda: page.locator('[role="button"]:has-text("Write something")').first,
        lambda: page.locator('[role="button"]:has-text("Write Something")').first,
        lambda: page.locator('[aria-label*="Write something"]').first,
        lambda: page.locator('[role="button"][aria-label*="Create post"]').first,
        lambda: page.get_by_text("Write something...", exact=False).first,
        lambda: page.get_by_text("Write something", exact=False).first,
        lambda: page.locator('[role="button"]:has-text("Create post")').first,
    ]:
        try:
            loc = maker()
            if loc.count() > 0 and loc.is_visible(timeout=2500):
                loc.click()
                opened = True
                break
        except Exception:
            continue
    if not opened:
        log("  no composer")
        return False
    page.wait_for_timeout(2500)

    # type into the dialog editor
    typed = False
    for maker in [
        lambda: page.locator('[role="dialog"] div[contenteditable="true"][role="textbox"]').first,
        lambda: page.locator('[role="dialog"] div[contenteditable="true"]').first,
        lambda: page.locator('div[contenteditable="true"][role="textbox"]').first,
    ]:
        try:
            loc = maker()
            if loc.count() > 0 and loc.is_visible(timeout=4000):
                loc.click()
                page.keyboard.type(message, delay=12)
                typed = True
                break
        except Exception:
            continue
    if not typed:
        log("  could not type")
        try:
            page.keyboard.press("Escape")
        except Exception:
            pass
        return False
    page.wait_for_timeout(1200)

    # attach photos
    if images:
        try:
            for maker in [
                lambda: page.locator('[role="dialog"] [aria-label="Photo/video"]').first,
                lambda: page.locator('[aria-label="Photo/video"]').first,
                lambda: page.get_by_role("button", name="Photo/video", exact=False).first,
            ]:
                try:
                    b = maker()
                    if b.count() > 0 and b.is_visible(timeout=1500):
                        b.click()
                        page.wait_for_timeout(1200)
                        break
                except Exception:
                    continue
            inp = page.locator('[role="dialog"] input[type="file"]').first
            if inp.count() == 0:
                inp = page.locator('input[type="file"][accept*="image"]').first
            inp.set_input_files(images)
            page.wait_for_timeout(4000)
        except Exception as e:
            log(f"  photo warn: {str(e)[:80]}")

    # click Post
    for maker in [
        lambda: page.locator('[role="dialog"] [aria-label="Post"]').first,
        lambda: page.locator('[role="dialog"] [role="button"]:has-text("Post")').first,
        lambda: page.get_by_role("button", name="Post", exact=True).first,
    ]:
        try:
            b = maker()
            if b.count() > 0 and b.is_visible(timeout=3000):
                if (b.get_attribute("aria-disabled") or "false") == "true":
                    page.wait_for_timeout(3000)
                b.click()
                page.wait_for_timeout(5000)
                log("  posted")
                return True
        except Exception:
            continue
    log("  post button not found")
    return False


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--groups", required=True)
    ap.add_argument("--message-file", required=True)
    ap.add_argument("--image", action="append", default=[])
    ap.add_argument("--delay", type=float, default=30.0)
    ap.add_argument("--limit", type=int, default=0, help="0 = all")
    ap.add_argument("--post-only", action="store_true", help="skip joining, only post to joined")
    ap.add_argument("--join-only", action="store_true")
    args = ap.parse_args()

    groups = json.loads(Path(args.groups).read_text(encoding="utf-8"))
    if isinstance(groups, dict):
        groups = [{"name": k, "url": v} for k, v in groups.items()]
    message = Path(args.message_file).read_text(encoding="utf-8").strip()
    images = [str(Path(i).resolve()) for i in args.image]
    st = load_state()

    done = 0
    with sync_playwright() as p:
        ctx = M.launch_context(p, r"D:\RX\outputs\fb_profile", True, 0)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        for g in groups:
            url = g["url"]
            name = g.get("name", url)
            if url in st["posted"]:
                continue
            if args.limit and done >= args.limit:
                break
            log(f"== {name[:60]} {url}")

            if not args.post_only:
                page.goto(url, wait_until="domcontentloaded")
                page.wait_for_timeout(4000)
                dismiss_dialogs(page)
                state = join_group(page)
                log(f"  membership: {state}")
                if state == "pending":
                    st["pending"][url] = name
                    save_state(st)
                    continue
                if state == "failed":
                    st["failed"][url] = name
                    save_state(st)
                    continue
                st["joined"][url] = name
                save_state(st)
                if args.join_only:
                    done += 1
                    time.sleep(max(8.0, args.delay / 2))
                    continue
                time.sleep(3)

            ok = post_group(page, url, message, images)
            if ok:
                st["posted"][url] = name
            else:
                st["failed"][url] = name
            save_state(st)
            done += 1
            log(f"  progress {done} | posted={len(st['posted'])} pending={len(st['pending'])} failed={len(st['failed'])}")
            time.sleep(args.delay)
        ctx.close()
    log(f"DONE posted={len(st['posted'])} pending={len(st['pending'])} failed={len(st['failed'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
