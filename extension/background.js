// Asks the Cardwright app on this computer about card names. Only this script talks to the app:
// the EDHREC page itself never can (the app refuses web origins). Nothing leaves the computer.
const api = globalThis.browser ?? globalThis.chrome;
const DEFAULT = { host: "127.0.0.1", port: 27315 };
const TRIES = 20; // when its port is taken, the app moves up to 19 ports higher for that launch
let found = null; // where Cardwright was found, if not on the saved port

api.storage.onChanged.addListener((c) => { if (c.host || c.port) found = null; });

api.runtime.onMessage.addListener((msg, _sender, reply) => {
  if (msg?.type !== "cards" || !Array.isArray(msg.names)) return false;
  ask(msg.names).then(reply);
  return true; // answer comes later
});

// "cardwright", "other" (something else answered) or null (nothing answered)
async function hello(address) {
  try {
    const r = await fetch(`http://${address}/api/hello`, { signal: AbortSignal.timeout(1500) });
    const data = await r.json().catch(() => null);
    return data?.app === "cardwright" ? "cardwright" : "other";
  } catch {
    return null;
  }
}

async function locate() {
  const { host = DEFAULT.host, port = DEFAULT.port } = await api.storage.local.get(["host", "port"]);
  const saved = `${host}:${port}`;
  if (found && (await hello(found)) === "cardwright") return { address: found, saved };
  if ((await hello(saved)) === "cardwright") return { address: saved, saved };
  const next = Array.from({ length: TRIES - 1 }, (_, i) => `${host}:${port + i + 1}`).filter((a) => +a.split(":")[1] <= 65535);
  const answers = await Promise.all(next.map(hello));
  const i = answers.indexOf("cardwright");
  if (i >= 0) return { address: (found = next[i]), saved };
  return { address: null, saved };
}

async function ask(names) {
  const { address, saved } = await locate();
  if (!address) return { ok: false, error: "Could not find Cardwright" };
  try {
    const r = await fetch(`http://${address}/api/cards`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Cardwright": "1" },
      body: JSON.stringify({ names }),
    });
    const data = await r.json().catch(() => ({}));
    return r.ok ? { ok: true, address, saved, ...data } : { ok: false, connected: true, error: data.error || `Cardwright answered ${r.status}` };
  } catch {
    return { ok: false, error: "Could not find Cardwright" };
  }
}
