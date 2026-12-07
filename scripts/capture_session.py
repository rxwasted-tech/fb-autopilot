#!/usr/bin/env python3
"""Export the Facebook session from this PC as a Playwright storage_state file.

One command, no Node. Two paths:

  1. the profile the autopilot already uses (D:\\RX\\outputs\\fb_profile) is
     still logged in -> the session is exported immediately, no login needed;
  2. that profile is gone or logged out -> a window opens, you log in, and the
     script waits for c_user + xs before writing the file.

usage:
    python scripts/capture_session.py                 # auto (profile -> manual)
    python scripts/capture_session.py --fresh         # skip the profile, log in
    python scripts/capture_session.py --out fb-session.json
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
DEFAULT_PROFILE = Path(r"D:\RX\outputs\fb_profile")

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def names_of(state: dict) -> set[str]:
    return {c.get("name") for c in state.get("cookies", [])}


def has_login(state: dict) -> bool:
    n = names_of(state)
    return "c_user" in n and "xs" in n


def export_from_profile(p, profile: Path, out: Path) -> bool:
    if not profile.exists():
        print(f"  profile not found: {profile}")
        return False
    # a stale singleton lock from a crashed run makes launch_persistent hang
    for name in ("SingletonLock", "SingletonCookie", "SingletonSocket"):
        f = profile / name
        try:
            if f.exists() or f.is_symlink():
                f.unlink()
        except Exception:
            pass
    try:
        ctx = p.chromium.launch_persistent_context(
            user_data_dir=str(profile),
            headless=True,
            viewport={"width": 1280, "height": 900},
            locale="en-US",
            user_agent=UA,
            args=["--disable-blink-features=AutomationControlled"],
        )
    except Exception as e:
        print(f"  could not open profile: {str(e)[:120]}")
        return False

    try:
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto("https://www.facebook.com/", wait_until="domcontentloaded", timeout=60_000)
        page.wait_for_timeout(4000)
        state = ctx.storage_state()
        state["__savedAt"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        state["__loggedIn"] = has_login(state)
        if not has_login(state):
            print("  profile is not logged in (c_user/xs missing)")
            return False
        out.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"  exported {len(state['cookies'])} cookies -> {out}")
        return True
    finally:
        try:
            ctx.close()
        except Exception:
            pass


def export_from_login(p, out: Path) -> bool:
    browser = p.chromium.launch(
        headless=False,
        args=["--disable-blink-features=AutomationControlled", "--start-maximized"],
    )
    ctx = browser.new_context(
        viewport={"width": 1280, "height": 900},
        locale="en-US",
        timezone_id="Africa/Algiers",
        user_agent=UA,
    )
    page = ctx.new_page()
    page.goto("https://www.facebook.com/", wait_until="domcontentloaded")

    print("\nLog into Facebook in the window that just opened.")
    print("Approve the QR / device checkpoint on your phone if it appears.")
    print("Waiting for c_user + xs cookies (up to 15 minutes)...\n")

    deadline = time.time() + 15 * 60
    ok = False
    while time.time() < deadline:
        if has_login({"cookies": ctx.cookies("https://www.facebook.com")}):
            ok = True
            break
        try:
            btn = page.get_by_role("button", name="Continue", exact=False).first
            if btn.count() > 0 and btn.is_visible(timeout=800):
                btn.click()
        except Exception:
            pass
        page.wait_for_timeout(2500)

    if not ok:
        print("timed out before c_user/xs appeared — run it again and finish the login")
        browser.close()
        return False

    state = ctx.storage_state()
    state["__savedAt"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    state["__loggedIn"] = True
    out.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\nexported {len(state['cookies'])} cookies -> {out}")
    browser.close()
    return True


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(REPO.parent / "fb-session.json"))
    ap.add_argument("--profile", default=str(DEFAULT_PROFILE))
    ap.add_argument("--fresh", action="store_true", help="skip the profile, log in by hand")
    args = ap.parse_args()

    out = Path(args.out).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as p:
        if not args.fresh:
            print(f"[1/2] trying the saved profile: {args.profile}")
            if export_from_profile(p, Path(args.profile), out):
                print(f"\nOK — upload this file on the site under Session:\n  {out}\n")
                return 0
            print("[1/2] profile path failed, falling back to manual login")
        print("[2/2] manual login")
        if export_from_login(p, out):
            print(f"\nOK — upload this file on the site under Session:\n  {out}\n")
            return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
