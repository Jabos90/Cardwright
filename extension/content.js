// Marks EDHREC's card tiles: owned (green border), not owned (optional red border), not on Arena
// (dimmed), banned in Brawl (a red band). If the Cardwright app cannot answer, nothing is marked: never guess.
(() => {
  const api = globalThis.browser ?? globalThis.chrome;
  const known = new Map(); // card name -> {status, copies}
  const asked = new Set();
  let timer = null;

  // EDHREC's class names are generated, so use its data attribute and class-name endings.
  const tiles = () => document.querySelectorAll("[data-cardfaces-variant]");
  const nameOf = (tile) =>
    (tile.querySelector('[class*="cardFront"] [class$="_name"]') || tile.querySelector('[class$="_name"]'))
      ?.textContent.trim();

  function apply() {
    for (const tile of tiles()) {
      const name = nameOf(tile);
      const info = name && known.get(name);
      tile.classList.remove("cw-owned", "cw-missing", "cw-absent", "cw-banned", "cw-cmdban");
      if (!info) continue;
      tile.classList.add("cw-" + info.status);
      tile.classList.toggle("cw-banned", !!info.banned);
      // a commander page shows its commander above the recommendations (outside their list):
      // there, a card banned as commander in Ranked Brawl gets the banned look; in the 99 it is fine
      const cmdban = info.banned_commander && location.pathname.startsWith("/commanders/") && !tile.closest("li");
      tile.classList.toggle("cw-cmdban", !!cmdban);
      tile.title = (info.status === "owned" ? `Owned on Arena (${info.copies})`
        : info.status === "missing" ? "Not owned on Arena" : "Not on Arena")
        + (info.banned ? " · banned in Brawl" : "") + (cmdban ? " · banned as commander in Ranked Brawl" : "");
    }
  }

  async function update() {
    const fresh = [...new Set([...tiles()].map(nameOf).filter((n) => n && !asked.has(n)))];
    if (fresh.length) {
      fresh.forEach((n) => asked.add(n));
      const res = await api.runtime.sendMessage({ type: "cards", names: fresh });
      if (res?.ok) {
        for (const [n, info] of Object.entries(res.cards)) known.set(n, info);
      } else {
        fresh.forEach((n) => asked.delete(n)); // try again on the next change
        console.info("Cardwright:", res?.error);
      }
    }
    apply();
  }

  const schedule = () => { clearTimeout(timer); timer = setTimeout(update, 300); };
  new MutationObserver(schedule).observe(document.body, { childList: true, subtree: true });

  // the red border for cards you don't own is a choice on the add-on's settings page
  const setRed = (on) => document.documentElement.classList.toggle("cw-red", !!on);
  const setCmd = (on) => document.documentElement.classList.toggle("cw-cmd", on !== false); // on by default
  api.storage.local.get(["redBorder", "rankedCommander"]).then((s) => { setRed(s.redBorder); setCmd(s.rankedCommander); });
  api.storage.onChanged.addListener((c) => {
    if (c.redBorder) setRed(c.redBorder.newValue);
    if (c.rankedCommander) setCmd(c.rankedCommander.newValue);
  });

  schedule();
})();
