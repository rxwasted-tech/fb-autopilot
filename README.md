# FB Autopilot — always online, nothing left running

**Deployed and linked:**

| | |
|---|---|
| site | https://fb-autopilot.netlify.app |
| repo | https://github.com/rxwasted-tech/fb-autopilot |
| runs | https://github.com/rxwasted-tech/fb-autopilot/actions/workflows/autopilot.yml |

Nothing to deploy by hand — push to `main` and Netlify rebuilds, the cron picks
up the rest. The panel's **Run now** button fires `repository_dispatch`.

A site plus a scheduled runner that publishes the listing
(`IPHONE 12 PRO MAX`, `Battery 78%`, `0555210867`, 5 photos) to Facebook groups
in Algeria: it discovers new phone groups, joins the public ones, posts the
listing with photos, and remembers every group it has already handled.

Nothing has to stay on. There is no VPS, no tunnel, no PC that must be awake.

---

## The shape

```
        you (phone or any browser)
                  │
                  ▼
     Netlify site  ── UI + /api/state + /api/session ──▶  Netlify Blobs
        ▲                                                   ▲
        │  "Run now" → repository_dispatch                   │ state + session
        │                                                    │
   GitHub Actions  ── cron every 3 h ──▶  headless Chromium ─┘
   (runner/ci_run.py)
```

| part | where | job |
|---|---|---|
| UI | Netlify (static) | counters, last run, session upload, **Run now** |
| state + session | Netlify Blobs | the only database; session is a `storage_state` JSON |
| posting | GitHub Actions | headless Chromium, the same Python engine that posted the live groups |

Netlify functions are short-lived and cannot hold a logged-in browser, so posting
does not happen there. GitHub Actions can run a real headless Chromium for 45
minutes at a time, on a cron, for free on a public repo — that is the "always
online" part.

---

## Deploy

Full click-path in **[DEPLOY.md](DEPLOY.md)**. Short version:

1. Put this folder in a GitHub repo (public → unlimited Actions minutes).
2. Netlify → *Add new site → Import from GitHub* → build settings come from
   `netlify.toml` → set env `SITE_TOKEN` → deploy.
3. GitHub repo → *Settings → Secrets → Actions*: `SITE_URL` = the Netlify URL,
   `SITE_TOKEN` = the same string.
4. Open the site, paste the token under **Setup**, upload `fb-session.json`
   under **Session**, press **Run now**.

---

## The one-time session capture

Facebook will not let a fresh browser post. It lets an **existing session** post.
So the session is captured once, on your PC, and replayed:

```powershell
cd D:\RX\outputs\fb_autopilot_site
python scripts\capture_session.py
```

It tries the profile the old autopilot already used (`D:\RX\outputs\fb_profile`)
— which is still logged in, so it exports in about five seconds. If that profile
is gone it opens a window and waits for you to log in and approve the QR.

Output: `D:\RX\outputs\fb-session.json` (10 cookies, `c_user` + `xs` present).
**Treat it like a password** — it is a live Facebook session. Upload it on the
site; do not commit it.

After every run the workflow pushes a refreshed copy back to Blobs, so the
session keeps sliding forward instead of expiring.

---

## What a run does

`runner/ci_run.py` — one bounded batch:

1. Pull state + session from the site.
2. Open headless Chromium, replay the cookies, verify `c_user`/`xs`. If they are
   gone → stop with `needs_login` (the UI shows it; re-capture and re-upload).
3. **Discovery** — 32 search phrases (Arabic / French / English + per-wilaya),
   five scroll pages each. Filter out accessories, repair, unlock, gaming
   (PES/FIFA/Free Fire) and foreign countries (Maroc, Tunisie, Iraq, France…).
   Score: phone word +3, iphone/apple +2, buy-sell word +3, Algeria/DZ +2,
   wholesale −2.
4. **Backlog** — every discovered group not already posted/pending/failed,
   score ≥ 3, best first.
5. Per group: open → dismiss dialogs → check for a restriction banner →
   `Join group` (public joins instantly, private → `pending`, no button →
   `failed`) → reload → open the composer → type title + description → attach
   the 5 photos → `Post`.
6. Pacing: 32–45 s jitter between groups, a 2.5–5 min pause every 10 posts,
   stop the batch the moment a restriction banner appears.
7. Push state + refreshed session back to the site.

Batch limits: 25 posts / 45 min by default. The state file makes batches
additive — nothing is ever posted twice.

---

## Limits worth knowing

- **15-minute Netlify functions, 6-hour Actions limit.** Batches are bounded on
  purpose. Run again to continue; state carries over.
- **Facebook rate-limits automation.** ~25 groups per batch with 32–45 s gaps is
  sustainable. Hundreds in an hour trips a posting block, and the runner stops
  when it sees one.
- **A datacenter IP can be challenged.** The cookies are minted on this PC and
  replayed from GitHub's runners. If FB demands a checkpoint, open the session
  from the site, or re-capture locally and re-upload. The old local path
  (`python fb_autopilot.py`) still works and shares the same state.
- **Marketplace is already live**:
  <https://www.facebook.com/marketplace/item/1824908268719949> — this project
  posts to groups, not Marketplace.
- **Seed state**: `runner/state/seed_state.json` holds the 65 groups already
  posted, so the first cloud run continues from there instead of starting over.

---

## Files

```
netlify.toml                     publish + functions + /api redirect
public/index.html                the panel
public/app.js                    counters, Run now (repository_dispatch), session upload
netlify/functions/session.mjs    GET status / GET ?raw=1 / POST / DELETE
netlify/functions/state.mjs      GET / POST autopilot state
netlify/functions/lib/store.mjs  Netlify Blobs
netlify/functions/lib/auth.mjs   single-token gate
.github/workflows/autopilot.yml  cron + manual dispatch + dispatch from the site
runner/ci_run.py                 the batch runner (headless, storage_state)
runner/fb_autopilot.py           discovery / join / scoring / pacing
runner/fb_group_blast.py         composer + photo + post primitives
runner/fb_marketplace_groups_poster.py   marketplace + shared launch helpers
runner/state/seed_state.json     65 posted / 473 discovered already
runner/group_msg.txt             the message text
runner/assets/*.jpg              the 5 listing photos
scripts/capture_session.py       one-time session export (Python, no Node)
```
