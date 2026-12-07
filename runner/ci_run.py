#!/usr/bin/env python3
"""Headless batch runner for CI (GitHub Actions).

Same engine that posted the live groups, minus the two things CI does not have:
a persistent Chromium profile and a human at the screen. Session comes in as a
Playwright storage_state JSON, goes out refreshed at the end.

    python ci_run.py --budget-min 45 --max-posts 25
"""
from __future__ import annotations

import argparse
import json
import os
import random
import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))

import fb_autopilot as A          # noqa: E402  (harvest / join / scoring / state)
import fb_group_blast as B        # noqa: E402  (post_group / dismiss_dialogs)
from playwright.sync_api import sync_playwright  # noqa: E402

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

OUT_DIR = BASE / "out"
OUT_DIR.mkdir(exist_ok=True)


def log(msg: str) -> None:
    print(msg, flush=True)


def state_file() -> Path:
    return Path(os.environ.get("STATE_FILE") or (BASE / "autopilot_state.json"))


def session_in() -> Path:
    return Path(os.environ.get("SESSION_FILE") or (BASE / "fb_storage_state.json"))


def session_out() -> Path:
    return Path(os.environ.get("SESSION_OUT") or (BASE / "fb_storage_state.out.json"))


def load_state() -> dict:
    p = state_file()
    if p.exists():
        st = json.loads(p.read_text(encoding="utf-8"))
    else:
        seed = BASE / "state" / "seed_state.json"
        st = json.loads(seed.read_text(encoding="utf-8")) if seed.exists() else {}
    for key in ("discovered", "joined", "posted", "pending", "failed", "skipped"):
        st.setdefault(key, {})
    st.setdefault("cycles", 0)
    return st


def save_state(st: dict) -> None:
    p = state_file()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")


def logged_in(ctx) -> bool:
    try:
        names = {c["name"] for c in ctx.cookies("https://www.facebook.com")}
    except Exception:
        return False
    return "c_user" in names and "xs" in names


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--budget-min", type=float, default=45.0)
    ap.add_argument("--max-posts", type=int, default=25)
    ap.add_argument("--delay", type=float, default=32.0)
    ap.add_argument("--pause-every", type=int, default=10)
    ap.add_argument("--skip-harvest", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--message-file", default=str(BASE / "group_msg.txt"))
    ap.add_argument("--image-dir", default=str(BASE / "assets"))
    args = ap.parse_args()

    started = time.time()
    deadline = started + args.budget_min * 60

    message = Path(args.message_file).read_text(encoding="utf-8").strip()
    images = [str(p) for p in sorted(Path(args.image_dir).glob("*.jpg"))]
    st = load_state()

    summary = {
        "startedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(started)),
        "postedThisRun": 0,
        "failedThisRun": 0,
        "pendingThisRun": 0,
        "discoveredThisRun": 0,
        "restricted": False,
        "needsLogin": False,
        "note": "",
    }

    log(f"state: discovered={len(st['discovered'])} posted={len(st['posted'])} "
        f"pending={len(st['pending'])} failed={len(st['failed'])}")
    log(f"photos: {len(images)} | budget: {args.budget_min:g} min | cap: {args.max_posts}")

    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            headless=True,
            args=[
                "--disable-blink-features=AutomationControlled",
                "--no-sandbox",
                "--disable-dev-shm-usage",
            ],
        )
        ctx_kwargs = dict(
            viewport={"width": 1366, "height": 900},
            locale="en-US",
            timezone_id="Africa/Algiers",
            user_agent=UA,
            device_scale_factor=1,
        )
        if session_in().exists():
            ctx_kwargs["storage_state"] = str(session_in())
            log(f"session: loading {session_in().name}")
        else:
            log("session: NO storage state found — login will fail")

        ctx = browser.new_context(**ctx_kwargs)
        ctx.add_init_script(
            "Object.defineProperty(navigator,'webdriver',{get:()=>undefined});"
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.set_default_timeout(45_000)

        try:
            page.goto("https://www.facebook.com/", wait_until="domcontentloaded", timeout=60_000)
            page.wait_for_timeout(4000)

            if not logged_in(ctx):
                summary["needsLogin"] = True
                summary["note"] = "c_user/xs missing — the stored session is dead or was rejected"
                log("NOT LOGGED IN — stopping. Re-capture the session and save it on the site.")
                return finish(summary, st, ctx, 2)

            log("session: logged in")

            if not args.skip_harvest:
                log("-- discovery --")
                before = len(st["discovered"])
                try:
                    A.harvest(page, st)
                except Exception as e:
                    log(f"harvest error: {str(e)[:100]}")
                summary["discoveredThisRun"] = len(st["discovered"]) - before
                save_state(st)
                log(f"discovered now {len(st['discovered'])} (+{summary['discoveredThisRun']})")

            st["cycles"] = st.get("cycles", 0) + 1
            backlog = [
                (u, n) for u, n in st["discovered"].items()
                if u not in st["posted"] and u not in st["pending"] and u not in st["failed"]
            ]
            backlog = [(u, n) for u, n in backlog if A.score(n) >= 3]
            backlog.sort(key=lambda x: A.score(x[1]), reverse=True)
            log(f"backlog: {len(backlog)} groups eligible")

            if args.dry_run:
                for u, n in backlog[:5]:
                    log(f"  would post: {n[:60]} -> {u}")
                summary["note"] = "dry run"
                return finish(summary, st, ctx, 0)

            posted = 0
            for url, name in backlog:
                if posted >= args.max_posts:
                    log("post cap reached")
                    break
                if time.time() > deadline:
                    log("time budget reached")
                    break

                log(f"-- {name[:60]}")
                try:
                    page.goto(url, wait_until="domcontentloaded", timeout=60_000)
                    page.wait_for_timeout(4200)
                    B.dismiss_dialogs(page)

                    if A.restricted(page):
                        summary["restricted"] = True
                        log("restriction banner — stopping the batch")
                        break

                    membership = A.join_group(page, url)
                    log(f"  membership: {membership}")

                    if membership == "pending":
                        st["pending"][url] = name
                        summary["pendingThisRun"] += 1
                        save_state(st)
                        pause(8, 14)
                        continue
                    if membership == "not_joined":
                        st["failed"][url] = name
                        summary["failedThisRun"] += 1
                        save_state(st)
                        pause(8, 14)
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
                        posted += 1
                        summary["postedThisRun"] = posted
                        log(f"  posted ({len(st['posted'])} total)")
                    else:
                        st["failed"][url] = name
                        summary["failedThisRun"] += 1
                        log("  post failed")
                    save_state(st)

                    if posted and posted % args.pause_every == 0:
                        log(f"  pacing pause after {posted} posts")
                        pause(150, 300)

                    if A.restricted(page):
                        summary["restricted"] = True
                        log("restriction after post — stopping")
                        break
                except Exception as e:
                    log(f"  error: {str(e)[:90]}")
                    st["failed"][url] = name
                    summary["failedThisRun"] += 1
                    save_state(st)

                pause(args.delay * 0.8, args.delay * 1.4)

            return finish(summary, st, ctx, 0)
        finally:
            try:
                browser.close()
            except Exception:
                pass


def pause(lo: float, hi: float) -> None:
    time.sleep(random.uniform(lo, hi))


def finish(summary: dict, st: dict, ctx, code: int) -> int:
    save_state(st)
    try:
        ctx.storage_state(path=str(session_out()))
        log(f"session refreshed -> {session_out()}")
    except Exception as e:
        log(f"session save skipped: {str(e)[:80]}")

    summary["finishedAt"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    summary["totals"] = {
        "discovered": len(st["discovered"]),
        "joined": len(st["joined"]),
        "posted": len(st["posted"]),
        "pending": len(st["pending"]),
        "failed": len(st["failed"]),
    }
    st["__lastRun"] = summary
    save_state(st)
    (OUT_DIR / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    log("SUMMARY " + json.dumps(summary, ensure_ascii=False))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
