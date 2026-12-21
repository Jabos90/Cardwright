// Runs on pages of this computer (127.0.0.1, localhost) and does something only on Cardwright's own
// page: it tells the page which version of this extension is installed, so Options can show
// "Installed" or offer an update instead of the install steps. Nothing else is read or sent.
if (document.documentElement.dataset.app === "cardwright") {
  const api = globalThis.browser ?? globalThis.chrome;
  document.documentElement.dataset.cardwrightExtension = api.runtime.getManifest().version;
  document.dispatchEvent(new CustomEvent("cardwright-extension"));
}
