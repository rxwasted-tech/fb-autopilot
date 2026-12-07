// netlify/functions/lib/store.mjs
// Netlify Blobs is the only database: the session, the autopilot state.
import { getStore } from "@netlify/blobs";

const NAME = "fb-autopilot";
const store = () => getStore({ name: NAME, consistency: "strong" });

export async function readSession() {
  try {
    const raw = await store().get("session/state.json", { type: "text" });
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}

export async function writeSession(state) {
  if (!state) {
    await store().delete("session/state.json").catch(() => {});
    return;
  }
  await store().set("session/state.json", JSON.stringify(state));
}

export async function sessionInfo() {
  const s = await readSession();
  if (!s) return { saved: false, loggedIn: false, savedAt: null, cookies: 0 };
  const names = (s.cookies || []).map((c) => c.name);
  return {
    saved: true,
    loggedIn: names.includes("c_user") && names.includes("xs"),
    savedAt: s.__savedAt || null,
    cookies: names.length,
  };
}

const EMPTY = {
  discovered: {},
  joined: {},
  posted: {},
  pending: {},
  failed: {},
  skipped: {},
  cycles: 0,
};

export async function readAutopilot() {
  try {
    const raw = await store().get("autopilot/state.json", { type: "text" });
    if (!raw) return structuredClone(EMPTY);
    return { ...structuredClone(EMPTY), ...JSON.parse(raw) };
  } catch {
    return structuredClone(EMPTY);
  }
}

export async function writeAutopilot(state) {
  await store().set("autopilot/state.json", JSON.stringify(state));
}
