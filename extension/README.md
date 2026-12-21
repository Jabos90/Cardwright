# Cardwright for EDHREC

A browser extension that marks cards on edhrec.com using the Cardwright app on this computer:

- green border: you own the card on Arena;
- red border (off by default, switch on the add-on's settings page in `about:addons`): you don't own it;
- dimmed and grey: the card is not on Arena at all;
- a red tint with a "BANNED" band: the card is banned in Brawl on Arena (Arena's own ban list, from its log);
- the same with "BANNED IN RANKED": at the top of its own commander page, a card that may not be the commander in Ranked Brawl (switch on the settings page).

The extension asks only the app on this computer (`127.0.0.1:27315` unless changed) and sends
it nothing but card names.
The EDHREC page itself cannot reach the app: the app accepts these requests only from an
extension origin. If the app is not running, nothing is marked.

## Address

The app listens on `127.0.0.1:27315` by default (set in `Cardwright/data/settings.json`, or for
one launch with `--port <number>`). If that port is taken, the app uses the next free one, up to
19 higher, for that launch and prints a yellow warning. The extension looks for the app on the
saved port first, then on those next ports (asking each `GET /api/hello`, which tells Cardwright
from other programs), so it follows on its own; the settings page then adds a yellow line
such as "Port 27315 was busy. Using port 27316 instead." If it is on none of them, the page
says "Could not find Cardwright." Its settings page has four IP fields and a port field (`.` and `:` move on, an empty part is 0, a pasted address fills them all);
only addresses on this computer are accepted.

## Try it in Firefox (until the next restart)

1. Start Cardwright.
2. Open `about:debugging#/runtime/this-firefox`, press **Load Temporary Add-on…** and pick
   `manifest.json` in this folder.
3. Open an EDHREC commander page. If nothing is marked, open `about:addons`, Cardwright for
   EDHREC, **Permissions**, and allow both sites.

Keeping it across restarts needs Mozilla to sign it (free, unlisted, not public); see
`docs/plan-edhrec-overlay.md`.

## Sign it (stays installed)

Firefox keeps only signed add-ons across restarts. Mozilla signs them for free, also privately:

1. Sign in on addons.mozilla.org and open Tools > Manage API Keys. Generate a key pair.
2. Save it yourself in `Cardwright/data/amo-keys.json` (never committed):
   `{"issuer": "user:…", "secret": "…"}`, or set `AMO_JWT_ISSUER` and `AMO_JWT_SECRET`.
3. Run `uv run python scripts/sign_extension.py`. It uploads only the files of this folder as an
   *unlisted* add-on (never shown on the site), waits for the signature and saves
   `Cardwright/dist/cardwright-edhrec-<version>.xpi`.
4. In Firefox: `about:addons` > gear menu > Install Add-on From File…, pick that file.

Each signing needs a new version number: after changing the extension, run with `--bump`.
`--dry-run` only builds and checks the package.
