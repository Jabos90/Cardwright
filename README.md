# Cardwright

A local Windows helper for MTG Arena. It reads your collection and decks, then shows which
booster packs and wildcard crafts finish your unfinished decks fastest, and keeps a history of
what came into your collection.

Cardwright is unofficial fan-made software. It is not affiliated with, endorsed or sponsored by
Wizards of the Coast.

## What it shows

- **History**: what each pack, craft, event prize, draft, Jump In! run and store purchase gave
  you, card by card, with the cards your decks needed marked.
- **Boosters**: the sets whose packs are most likely to give cards your decks are missing, with
  each set's own mythic rate.
- **Wildcards**: the cards to craft, ordered by how many of your decks need them, and which you
  can craft now.
- **Decks**: your decks with what each is missing.
- **Jump In!**: the packets on offer and what they hold.
- **EDHREC extension** (optional, Firefox, Chrome, Edge): marks on edhrec.com the cards you own,
  the ones not on Arena, and Brawl bans. See [extension/README.md](extension/README.md).

## How it reads your data

- **Collection**: `cardwright-reader.exe` reads the running Arena's memory, read-only (the
  process is opened with `PROCESS_VM_READ | PROCESS_QUERY_INFORMATION` only). Nothing is injected
  and no game file is changed. It reads only your own collection and inventory.
- **Decks, events and inventory**: Arena's own log (`Player.log`), read-only.
- **Card data**: Arena's card database in its install folder, read-only.

## Privacy

Everything stays on your computer. The app's server listens on `127.0.0.1` only. Cardwright
reaches the internet only for:

- card pictures and set icons from Scryfall, kept in a local cache;
- Jump In! packet lists (mtgabuddy.com) and Wizards' published drop rates, when a set or packet
  is missing from what it already has;
- one check at start for a newer Cardwright release on GitHub.

None of these requests carries anything about you, your collection or your decks.

## Using it

Download the zip from the [latest release](https://github.com/Jabos90/Cardwright/releases/latest), unpack it and start `Cardwright.exe`. It opens in your browser and
puts an icon in the notification area. On first start it looks for Arena (Steam, Epic or the
standard install folder) and asks for the path to `MTGA.exe` if it cannot find it. Windows may
ask to allow `Cardwright.exe` the first time, because it is not from a known publisher.

## Building from source

Needs Python 3.12 with [uv](https://docs.astral.sh/uv/), and Rust for the reader.

```powershell
uv sync
```

```powershell
uv run pytest
```

```powershell
cargo build --release --manifest-path reader/Cargo.toml
```

```powershell
uv run python scripts/build_exe.py
```

The last step writes `release/Cardwright` (the app, the reader, the extension and a short
README). The tests use made-up Arena data that they generate themselves (`tests/data`).

## Layout

- `src/cardwright/`: the app: card database and log readers, the ranking (`core/`), the local
  server and the page (`web/`).
- `reader/`: the Rust memory reader.
- `extension/`: the EDHREC browser extension.
- `packaging/`: the launcher and icon for `Cardwright.exe`.
- `tests/`: the tests and their made-up data.

## Licence

MIT, see [LICENSE](LICENSE).

## Credits

The reader's collection walk comes from [scry-2](https://github.com/ShawnMcCool/scry-2) by Shawn
McCool, MIT licensed (see [reader/LICENSE-scry2](reader/LICENSE-scry2)). Card pictures and set
icons come from [Scryfall](https://scryfall.com).
