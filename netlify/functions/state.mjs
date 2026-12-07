// netlify/functions/state.mjs
// The autopilot state document lives here so the CI runner and the UI agree.
// GET  -> the stored state (404 when nothing has run yet, so the runner can seed)
// POST -> replace it (token only, written by the workflow)
import { authorized, unauthorized } from "./lib/auth.mjs";
import { readAutopilot, writeAutopilot } from "./lib/store.mjs";

const MAX_BYTES = 6 * 1024 * 1024;

export default async (req) => {
  if (!authorized(req)) return unauthorized();

  if (req.method === "GET") {
    const st = await readAutopilot();
    const empty =
      !Object.keys(st.discovered || {}).length &&
      !Object.keys(st.posted || {}).length &&
      !Object.keys(st.pending || {}).length &&
      !Object.keys(st.failed || {}).length;
    if (empty) return json({ error: "no state" }, 404);
    return json(st);
  }

  if (req.method !== "POST") return json({ error: "method" }, 405);

  const text = await req.text();
  if (text.length > MAX_BYTES) return json({ error: "too large" }, 413);

  let st;
  try {
    st = JSON.parse(text);
  } catch {
    return json({ error: "bad json" }, 400);
  }
  if (!st || typeof st !== "object") return json({ error: "object required" }, 400);
  for (const k of ["discovered", "joined", "posted", "pending", "failed", "skipped"]) {
    if (st[k] && typeof st[k] !== "object") return json({ error: `${k} must be an object` }, 400);
  }

  const prev = await readAutopilot();
  st.__lastRun = prev.__lastRun || null;
  await writeAutopilot(st);
  return json({
    ok: true,
    totals: {
      discovered: Object.keys(st.discovered || {}).length,
      posted: Object.keys(st.posted || {}).length,
      pending: Object.keys(st.pending || {}).length,
      failed: Object.keys(st.failed || {}).length,
    },
  });
};

function json(data, status = 200) {
  return new Response(JSON.stringify(data), {
    status,
    headers: { "content-type": "application/json", "cache-control": "no-store" },
  });
}
