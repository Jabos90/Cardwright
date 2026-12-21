const api = globalThis.browser ?? globalThis.chrome;
const red = document.getElementById("red");
const cmd = document.getElementById("cmd");
api.storage.local.get(["redBorder", "rankedCommander"]).then((s) => {
  red.checked = !!s.redBorder;
  cmd.checked = s.rankedCommander !== false; // on by default
});
red.addEventListener("change", () => api.storage.local.set({ redBorder: red.checked }));
cmd.addEventListener("change", () => api.storage.local.set({ rankedCommander: cmd.checked }));

const status = document.getElementById("status");
// The address: four IP parts and a port, each its own fixed-width field.
// "." (or a full part) moves to the next part, ":" to the port, Backspace in an empty field back
// one; an empty part counts as 0; pasting a whole address fills every field.
const fields = [...document.querySelectorAll("#addr input")]; // 4 parts, then the port
const port = fields[4];
const addrMsg = document.getElementById("addr-msg");
const setAddress = (h, p) => {
  const parts = (h === "localhost" ? "127.0.0.1" : h).split(".");
  fields.slice(0, 4).forEach((f, i) => { f.value = parts[i] ?? "0"; });
  port.value = p;
};
api.storage.local.get(["host", "port"]).then((s) => setAddress(s.host || "127.0.0.1", s.port || 27315));
const go = (i) => { const f = fields[i]; if (f) { f.focus(); f.select(); } };
fields.forEach((f, i) => {
  const max = i < 4 ? 3 : 5;
  f.addEventListener("keydown", (e) => {
    if (e.key === "." && i < 4) { e.preventDefault(); if (f.value) go(i + 1); }
    else if (e.key === ":") { e.preventDefault(); go(4); }
    else if (e.key === "Backspace" && !f.value && i > 0) { e.preventDefault(); go(i - 1); }
    else if (e.key === "ArrowRight" && f.selectionStart === f.value.length && i < 4) { e.preventDefault(); go(i + 1); }
    else if (e.key === "ArrowLeft" && f.selectionEnd === 0 && i > 0) { e.preventDefault(); go(i - 1); }
  });
  f.addEventListener("input", () => {
    f.value = f.value.replace(/\D/g, "").slice(0, max);
    if (i < 4 && f.value.length === 3) go(i + 1);
  });
  f.addEventListener("blur", () => { if (i < 4 && !f.value) f.value = "0"; });
  f.addEventListener("paste", (e) => {
    const m = /(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})(?::(\d{1,5}))?/.exec(e.clipboardData.getData("text"));
    if (!m) return;
    e.preventDefault();
    setAddress(m.slice(1, 5).join("."), m[5] ?? port.value);
  });
});
document.getElementById("addr-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const parts = fields.slice(0, 4).map((f) => +(f.value || 0));
  const h = parts.join("."), p = +port.value;
  // only this computer: a loopback address (127.x.x.x)
  const okHost = parts[0] === 127 && parts.every((n) => n <= 255);
  if (!okHost || !(p >= 1024 && p <= 65535)) {
    addrMsg.textContent = !okHost ? "The IP must be this computer's (127.x.x.x), such as 127.0.0.1." : "The port must be a number from 1024 to 65535.";
    addrMsg.className = "err";
    return;
  }
  setAddress(h, p);
  await api.storage.local.set({ host: h, port: p });
  await api.storage.local.remove("address");
  addrMsg.textContent = "Saved."; addrMsg.className = "ok";
  check();
});

// Check on opening, after saving, and again every 3 s while the page is open, so starting or
// closing Cardwright shows here without reopening the page.
function check(quiet = false) {
  if (!quiet) { status.textContent = "Checking…"; status.className = ""; }
  api.runtime.sendMessage({ type: "cards", names: [] }).then(show);
}
check();
setInterval(() => { if (!document.hidden) check(true); }, 3000);

const note = document.getElementById("note");
function show(r) {
  note.hidden = !(r?.ok && r.address !== r.saved);
  if (r?.ok) {
    status.textContent = `Connected to Cardwright (${r.address})`;
    status.className = "ok";
    if (!note.hidden) note.textContent = `Port ${r.saved.split(":")[1]} was busy. Using port ${r.address.split(":")[1]} instead.`;
  } else {
    const text = r?.error || "Could not find Cardwright";
    status.textContent = /[.!?]$/.test(text) ? text : text + ".";
    status.className = r?.connected ? "warn" : "err";  // connected, but nothing to show yet (no scan)
  }
}
