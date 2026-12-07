// public/app.js — the control panel. Talks to /api/* on this site and, for the
// "Run now" button, straight to api.github.com (repository_dispatch).
const $ = (id) => document.getElementById(id);
const LS = {
  site: "fb.siteToken",
  pat: "fb.ghPat",
  repo: "fb.ghRepo",
};

const get = (k) => localStorage.getItem(k) || "";
const set = (k, v) => localStorage.setItem(k, v.trim());

/* ------------------------------------------------------------------ setup */

$("siteToken").value = get(LS.site);
$("ghPat").value = get(LS.pat);
$("ghRepo").value = get(LS.repo);
if (!get(LS.pat) || !get(LS.repo)) $("setupBox").open = true;

$("saveSetup").addEventListener("click", () => {
  set(LS.site, $("siteToken").value);
  set(LS.pat, $("ghPat").value);
  set(LS.repo, $("ghRepo").value);
  $("setupMsg").className = "msg ok";
  $("setupMsg").textContent = "saved";
  updateRunsLink();
  load();
});

function ghHeaders() {
  return {
    authorization: `Bearer ${get(LS.pat)}`,
    accept: "application/vnd.github+json",
    "x-github-api-version": "2022-11-28",
    "content-type": "application/json",
  };
}

function updateRunsLink() {
  const repo = get(LS.repo);
  const a = $("runsLink");
  if (repo) {
    a.href = `https://github.com/${repo}/actions/workflows/autopilot.yml`;
    a.style.display = "";
  } else {
    a.style.display = "none";
  }
}

/* ------------------------------------------------------------------- state */

async function load() {
  $("bSite").className = "badge";
  $("bSite").textContent = "site: …";
  try {
    const res = await fetch("/api/session", {
      headers: { "x-site-token": get(LS.site) },
      cache: "no-store",
    });
    if (!res.ok) throw new Error(String(res.status));
    const s = await res.json();

    const sb = $("bSession");
    sb.className = "badge " + (s.loggedIn ? "ok" : s.saved ? "warn" : "err");
    sb.textContent = s.loggedIn ? "session: logged in" : s.saved ? "session: stale" : "session: none";

    $("sessionText").textContent = s.loggedIn
      ? `Saved ${s.savedAt || "earlier"} · ${s.cookies} cookies · the workflow replays these into a headless browser and re-saves them after every run.`
      : s.saved
        ? "Cookies exist but c_user/xs are missing — the session expired. Capture a fresh one and upload it."
        : "No session yet. Run the capture script once, log in, upload fb-session.json here.";

    const st = await fetchState();
    renderTotals(st, s.autopilot);
    $("bSite").className = "badge ok";
    $("bSite").textContent = "site: live";
  } catch {
    $("bSite").className = "badge err";
    $("bSite").textContent = "site: error";
    $("bSession").className = "badge err";
    $("bSession").textContent = "session: unknown";
  }
}

async function fetchState() {
  const res = await fetch("/api/state", {
    headers: { "x-site-token": get(LS.site) },
    cache: "no-store",
  });
  if (res.status === 404) return null;
  if (!res.ok) throw new Error(String(res.status));
  return res.json();
}

function renderTotals(st, fallback) {
  const n = (o) => (o ? Object.keys(o).length : 0);
  const t = st
    ? {
        discovered: n(st.discovered),
        joined: n(st.joined),
        posted: n(st.posted),
        pending: n(st.pending),
        failed: n(st.failed),
      }
    : {
        discovered: fallback?.discovered ?? 0,
        joined: fallback?.joined ?? 0,
        posted: fallback?.posted ?? 0,
        pending: fallback?.pending ?? 0,
        failed: fallback?.failed ?? 0,
      };
  $("sDiscovered").textContent = t.discovered;
  $("sJoined").textContent = t.joined;
  $("sPosted").textContent = t.posted;
  $("sPending").textContent = t.pending;
  $("sFailed").textContent = t.failed;

  const run = st?.__lastRun || fallback?.lastRun;
  const box = $("lastRun");
  if (!run) {
    box.innerHTML = '<div class="kv"><span>no run recorded yet</span><b>–</b></div>';
    return;
  }
  const rows = [
    ["finished", run.finishedAt || "—"],
    ["posted this run", run.postedThisRun ?? 0],
    ["failed this run", run.failedThisRun ?? 0],
    ["new groups found", run.discoveredThisRun ?? 0],
    ["restricted", run.restricted ? "yes — batch stopped" : "no"],
    ["note", run.note || "—"],
  ];
  box.innerHTML = rows
    .map(([k, v]) => `<div class="kv"><span>${k}</span><b>${String(v)}</b></div>`)
    .join("");
}

/* ------------------------------------------------------------------- run */

$("runNow").addEventListener("click", async () => {
  const repo = get(LS.repo);
  const pat = get(LS.pat);
  const msg = $("runMsg");
  if (!repo || !pat) {
    $("setupBox").open = true;
    msg.className = "msg err";
    msg.textContent = "set the repo and a PAT under Setup first";
    return;
  }
  $("runNow").disabled = true;
  msg.className = "msg";
  msg.textContent = "triggering…";
  try {
    const res = await fetch(`https://api.github.com/repos/${repo}/dispatches`, {
      method: "POST",
      headers: ghHeaders(),
      body: JSON.stringify({
        event_type: "run-now",
        client_payload: {
          max_posts: Number($("maxPosts").value || 25),
          budget_min: Number($("budget").value || 45),
          skip_harvest: $("skipHarvest").checked,
          dry_run: $("dryRun").checked,
        },
      }),
    });
    if (res.status === 204) {
      msg.className = "msg ok";
      msg.textContent = "batch queued — it starts within a few seconds";
    } else {
      const t = await res.text();
      msg.className = "msg err";
      msg.textContent = `github: ${res.status} ${t.slice(0, 160)}`;
    }
  } catch (e) {
    msg.className = "msg err";
    msg.textContent = String(e.message);
  } finally {
    $("runNow").disabled = false;
  }
});

/* --------------------------------------------------------------- session */

$("saveSession").addEventListener("click", async () => {
  const file = $("sessionFile").files[0];
  const msg = $("sessionMsg");
  if (!file) {
    msg.className = "msg err";
    msg.textContent = "pick fb-session.json first";
    return;
  }
  let state;
  try {
    state = JSON.parse(await file.text());
  } catch {
    msg.className = "msg err";
    msg.textContent = "that file is not valid JSON";
    return;
  }
  msg.className = "msg";
  msg.textContent = "saving…";
  try {
    const res = await fetch("/api/session", {
      method: "POST",
      headers: { "content-type": "application/json", "x-site-token": get(LS.site) },
      body: JSON.stringify(state),
    });
    const out = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(out.error || `HTTP ${res.status}`);
    msg.className = out.loggedIn ? "msg ok" : "msg warn";
    msg.textContent = out.loggedIn
      ? `saved — ${out.cookies} cookies, logged in`
      : "saved, but no c_user/xs — log in again and re-capture";
    load();
  } catch (e) {
    msg.className = "msg err";
    msg.textContent = `save failed: ${String(e.message).slice(0, 160)}`;
  }
});

/* ------------------------------------------------------------------ boot */

$("refresh").addEventListener("click", load);
updateRunsLink();
load();
setInterval(load, 60_000);
