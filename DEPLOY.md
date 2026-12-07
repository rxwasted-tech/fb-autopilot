# DEPLOY — web only, no git and no Node on the machine

Everything below is done in a browser. There is no `git`, `npm` or CLI step
(neither is installed on this PC).

Files you need first:

| what | where |
|---|---|
| the repo to upload | `D:\RX\outputs\fb_autopilot_site\` (or `fb_autopilot_site.zip`) |
| the session file | `D:\RX\outputs\fb-session.json` |

**Never upload `fb-session.json` to GitHub.** It is a live Facebook session.

---

## 1. GitHub repo

1. <https://github.com/new> → name `fb-autopilot` → **Public** (public repos get
   unlimited Actions minutes; a private repo runs out at 2000 min/month and this
   cron would burn that in five days) → Create repository.
2. On the empty repo page: **Add file → Upload files**.
3. Drag the **contents** of `D:\RX\outputs\fb_autopilot_site\` in
   (`public`, `netlify`, `runner`, `scripts`, `.github`, `netlify.toml`,
   `package.json`, `README.md`, `.gitignore`).
   If the browser file picker hides `.github`, drag the folder itself, or create
   it by hand in step 4.
4. Confirm the workflow exists:
   `https://github.com/<you>/fb-autopilot/blob/main/.github/workflows/autopilot.yml`
   If it is missing: **Add file → Create new file**, filename
   `.github/workflows/autopilot.yml`, paste the contents of that file from disk,
   Commit.
5. **Actions** tab → if it asks, click *I understand my workflows, go ahead and
   enable them*.

---

## 2. Netlify site

1. <https://app.netlify.com/start> → **Import an existing project** → **GitHub**
   → authorise → pick `fb-autopilot`.
2. Build settings are read from `netlify.toml` — publish `public`, functions
   `netlify/functions`. Leave them alone.
3. **Site configuration → Environment variables → Add a variable**:
   - key `SITE_TOKEN`, value: a long random string (30+ chars). Generate one at
     <https://randomkeygen.com/> if you like.
4. **Deploy site**. Wait for the deploy to go green.
5. Copy the site URL, e.g. `https://sparkly-panda-123abc.netlify.app`.
6. Smoke test in a browser:
   - `https://<site>/` → the panel renders (badges show `session: none`).
   - `https://<site>/api/session` → `{"error":"unauthorized"}` until the token
     is sent, which is correct.

---

## 3. Wire the runner to the site

GitHub repo → **Settings → Secrets and variables → Actions → New repository
secret**, twice:

| name | value |
|---|---|
| `SITE_URL` | `https://<site>.netlify.app` (no trailing slash) |
| `SITE_TOKEN` | the same string you set in Netlify |

Then **Actions → fb-autopilot → Run workflow** with defaults. It will fail at
`Pull session + state` on the first run with a clear message — expected, there is
no session on the site yet. Do step 4 and run it again.

---

## 4. Upload the session

1. Open `https://<site>/`.
2. **Setup** → Site token: paste `SITE_TOKEN`. (PAT and repo can stay empty until
   you want the Run-now button; see step 6.)
3. **Session** → choose `D:\RX\outputs\fb-session.json` → **Save session**.
4. Badge flips to `session: logged in`.

The file was produced by:

```powershell
cd D:\RX\outputs\fb_autopilot_site
python scripts\capture_session.py
```

It reads the still-logged-in profile at `D:\RX\outputs\fb_profile` and writes
`D:\RX\outputs\fb-session.json` in about five seconds. If that profile is gone,
the same command opens a window and waits for a manual login.

---

## 5. First real batch

**Actions → fb-autopilot → Run workflow**:

- Posts this run: `25`
- Budget: `45`
- Skip discovery: unchecked
- Dry run: `true` for the first one if you want to watch it choose targets

Watch the log. A healthy run looks like:

```
state: discovered=473 posted=65 pending=1 failed=15
photos: 5 | budget: 45 min | cap: 25
session: loading fb_storage_state.json
session: logged in
-- بيع وشراء الهواتف ...
  membership: member
  posted (66 total)
```

After it finishes, reload the site: counters move, **Last run** shows what
happened. The cron then continues every 3 hours on its own.

---

## 6. The Run-now button (optional)

So you can start a batch from the site instead of GitHub:

1. <https://github.com/settings/personal-access-tokens/new> → fine-grained token,
   **only** the `fb-autopilot` repo, permission **Actions: Read and write**,
   expiry 90 days → generate.
2. On the site: **Setup** → paste the PAT, repo as `<you>/fb-autopilot` →
   **Save setup**.
3. **Run now** → the batch is queued in a few seconds. `open workflow runs ↗`
   shows it.

The PAT stays in this browser's localStorage; it is only ever sent to
`api.github.com`.

---

## Troubleshooting

| symptom | cause | fix |
|---|---|---|
| workflow fails at *Pull session*: `No session on the site` | nothing uploaded | step 4 |
| `stored session has no c_user/xs` | session expired | re-run the capture, re-upload |
| run ends with `NOT LOGGED IN` | FB rejected the replay (new IP / checkpoint) | open the site, re-capture locally, re-upload; or log in once from the old local flow |
| counters never move | state POST rejected | check `SITE_TOKEN` matches in Netlify env and in the site's Setup |
| `restriction banner` | FB rate limit | normal — wait a few hours, the cron resumes |
| deploy fails: `Cannot find module @netlify/blobs` | function bundler did not install deps | Netlify → Deploys → *Clear cache and deploy site* |
