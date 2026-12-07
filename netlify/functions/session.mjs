// netlify/functions/session.mjs
// GET             -> session status (never the cookies)
// GET ?raw=1      -> the full storageState JSON (token only — this is a live session)
// POST            -> store a Playwright storageState captured once from a real browser
// DELETE          -> forget it
import { authorized, unauthorized } from "./lib/auth.mjs";
import { readSession, writeSession, sessionInfo, readAutopilot } from "./lib/store.mjs";

export default async (req) => {
  if (!authorized(req)) return unauthorized();
  const raw = new URL(req.url).searchParams.get("raw") === "1";

  if (req.method === "GET") {
    if (raw) {
      const state = await readSession();
      if (!state) return json({ error: "no session" }, 404);
      return json(state);
    }
    const [sess, ap] = await Promise.all([sessionInfo(), readAutopilot()]);
    return json({
      ...sess,
      autopilot: {
        posted: Object.keys(ap.posted || {}).length,
        pending: Object.keys(ap.pending || {}).length,
        failed: Object.keys(ap.failed || {}).length,
        discovered: Object.keys(ap.discovered || {}).length,
        joined: Object.keys(ap.joined || {}).length,
        cycles: ap.cycles || 0,
        lastRun: ap.__lastRun || null,
      },
    });
  }

  if (req.method === "DELETE") {
    await writeSession(null);
    return json({ ok: true });
  }

  if (req.method !== "POST") return json({ error: "method" }, 405);

  let state;
  try {
    const body = await req.json();
    state = body.storageState || body;
  } catch {
    return json({ error: "bad json" }, 400);
  }
  if (!state || !Array.isArray(state.cookies) || state.cookies.length === 0) {
    return json({ error: "storageState.cookies missing" }, 400);
  }

  const names = state.cookies.map((c) => c.name);
  const loggedIn = names.includes("c_user") && names.includes("xs");
  await writeSession({ ...state, __savedAt: new Date().toISOString(), __loggedIn: loggedIn });
  return json({ ok: true, loggedIn, cookies: state.cookies.length });
};

function json(data, status = 200) {
  return new Response(JSON.stringify(data), {
    status,
    headers: { "content-type": "application/json", "cache-control": "no-store" },
  });
}
