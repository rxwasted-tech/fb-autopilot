// netlify/functions/lib/auth.mjs
// Single-operator gate: one shared token, checked on every function.
export function authorized(req) {
  const expected = process.env.SITE_TOKEN;
  if (!expected) return true; // dev / unset: open, but the README says set it
  const header = req.headers.get("x-site-token") || "";
  const url = new URL(req.url);
  const qs = url.searchParams.get("token") || "";
  return header === expected || qs === expected;
}

export const unauthorized = () =>
  new Response(JSON.stringify({ error: "unauthorized" }), {
    status: 401,
    headers: { "content-type": "application/json" },
  });
