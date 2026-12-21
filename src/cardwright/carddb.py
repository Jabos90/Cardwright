"""Read-only access to the client's local card database (SQLite, ``Raw_CardDatabase_<hash>.mtga``).

The whole card table is small (about 28k rows), so it is loaded into memory once and indexed by
``GrpId`` and by name. ``GrpId`` identifies a printing, not a card: aggregate by name for
ownership and needs.
"""

from __future__ import annotations

import sqlite3
from collections import defaultdict
from dataclasses import dataclass
from enum import IntEnum
from pathlib import Path

DB_GLOB = "Raw_CardDatabase_*.mtga"


class CardDBError(Exception):
    """The card database is missing, ambiguous or not in the expected shape."""


class Rarity(IntEnum):
    # Inferred from the data (the Enums table has no rarity rows). 0 occurs only on tokens and
    # non-primary rows.
    UNKNOWN = 0
    BASIC_LAND = 1
    COMMON = 2
    UNCOMMON = 3
    RARE = 4
    MYTHIC = 5


@dataclass(frozen=True, slots=True)
class Card:
    grp_id: int
    name: str | None  # None for the few rows without any title
    set_code: str
    collector_number: str
    rarity: Rarity
    is_token: bool
    is_primary: bool
    is_digital_only: bool
    is_rebalanced: bool
    draft_content: bool  # appears to mark a set's booster pool (inferred, unverified)
    art_id: int
    color_identity: str  # subset of "WUBRG" in that order, "" for colorless
    release_set: str = ""  # Cards.DigitalReleaseSet, e.g. "SPG-MKM"; "" for most cards
    title_id: int = 0  # Cards.TitleId: the name's localization id, used by format ban lists
    styles: str = ""  # Cards.KnownSupportedStyles: style codes ("DA,FF"); a style's own printing lists its code


# Names: Localizations_enUS has up to three rows per LocId. Formatted=1 exists for every LocId
# but may carry markup (e.g. a sprite instead of the "A-" prefix of rebalanced cards);
# Formatted=0 exists only where a plain variant differs. Prefer 0, fall back to 1.
_CARDS_SQL = """
SELECT c.GrpId,
       COALESCE(p.Loc, f.Loc) AS Name,
       c.ExpansionCode, c.CollectorNumber, c.Rarity,
       c.IsToken, c.IsPrimaryCard, c.IsDigitalOnly, c.IsRebalanced, c.DraftContent, c.ArtId,
       c.ColorIdentity, c.DigitalReleaseSet, c.TitleId, c.KnownSupportedStyles
FROM Cards c
LEFT JOIN Localizations_enUS p ON p.LocId = c.TitleId AND p.Formatted = 0
LEFT JOIN Localizations_enUS f ON f.LocId = c.TitleId AND f.Formatted = 1
"""


# Cards.ColorIdentity holds comma-separated CardColor enum values: 1 White ... 5 Green
# (names from the Enums table's localization ids).
_COLOR_LETTERS = {"1": "W", "2": "U", "3": "B", "4": "R", "5": "G"}


def _colors(raw: str | None) -> str:
    present = {_COLOR_LETTERS[v] for v in (raw or "").split(",") if v in _COLOR_LETTERS}
    return "".join(c for c in "WUBRG" if c in present)


def find_card_db(folder: str | Path) -> Path:
    """Locate the card database in a folder by pattern; the hash in its name changes with updates.

    If several exist (an old one left behind), the most recently modified wins.
    """
    folder = Path(folder)
    found = sorted(folder.glob(DB_GLOB), key=lambda p: p.stat().st_mtime, reverse=True)
    if not found:
        raise CardDBError(f"no {DB_GLOB} in {folder}")
    return found[0]


def _connect_ro(path: Path) -> sqlite3.Connection:
    if not path.is_file():
        raise CardDBError(f"card database not found: {path}")
    return sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)


class CardDB:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        con = _connect_ro(self.path)
        try:
            try:
                self.versions: dict[str, str] = dict(con.execute("SELECT Type, Version FROM Versions"))
                rows = con.execute(_CARDS_SQL).fetchall()
                alt = con.execute("SELECT BaseGrpId, AltGrpId FROM AltToBasePrintings").fetchall()
                skins = con.execute("SELECT b.BaseGrpId, a.SkinCode, a.AltGrpId FROM AltToBasePrintings b "
                                    "JOIN AltPrintings a ON a.AltGrpId = b.AltGrpId WHERE a.SkinCode IS NOT NULL").fetchall()
            except sqlite3.DatabaseError as e:
                raise CardDBError(f"unexpected card database layout in {self.path.name}: {e}") from e
        finally:
            con.close()

        self.by_id: dict[int, Card] = {}
        by_name: defaultdict[str, list[Card]] = defaultdict(list)
        for g, name, setc, num, rar, tok, prim, dig, reb, draft, art, ci, drs, title, styles in rows:
            card = Card(g, name, setc or "", num or "", Rarity(rar), bool(tok), bool(prim),
                        bool(dig), bool(reb), bool(draft), art or 0, _colors(ci), drs or "", title or 0, styles or "")
            self.by_id[g] = card
            if name is not None:
                by_name[name].append(card)
        self.by_name: dict[str, list[Card]] = dict(by_name)
        # Many-to-many: one alt printing can map to several base printings.
        alt_to_base: defaultdict[int, list[int]] = defaultdict(list)
        for base, a in alt:
            alt_to_base[a].append(base)
        self.alt_to_base: dict[int, tuple[int, ...]] = {a: tuple(b) for a, b in alt_to_base.items()}
        # A card and a style code -> the style's own printing (Howlsquad Heavy + "FF" -> DFT #342)
        self.style_printings: dict[tuple[int, str], int] = {}
        for base, code, a in skins:
            self.style_printings.setdefault((base, code), a)

    def style_printing(self, grp_id: int, code: str | None) -> int | None:
        """The printing that shows `code` on this card, if Arena's data has one. Depth art is a
        moving version of another art: "DA" alone is the card's own art (None: show the card),
        "OM1_DA" is depth art on the OM1 style (the OM1 printing)."""
        if not code:
            return None
        base = code.removesuffix("_DA").removeprefix("DA_")
        if base == "DA":
            return None
        return self.style_printings.get((grp_id, base))

    @property
    def data_version(self) -> str | None:
        return self.versions.get("Data")

    def __len__(self) -> int:
        return len(self.by_id)

    def get(self, grp_id: int) -> Card:
        try:
            return self.by_id[grp_id]
        except KeyError:
            raise CardDBError(f"GrpId {grp_id} not in card database {self.data_version}") from None

    def canonical_name(self, grp_id: int) -> str:
        """The name Arena tracks ownership under: an alternate printing whose base cards all share
        one other name counts as that card (Through the Omenpaths cards are alternates of their
        Spider-Man versions with different names). A rebalanced Alchemy printing ("A-") counts as
        its original: Arena's Alchemy deck builder shows the original's copies (2026-12-17)."""
        name = self.name_of(grp_id)
        if self.get(grp_id).is_rebalanced and name.startswith("A-"):
            return name[2:]
        bases = self.alt_to_base.get(grp_id)
        if bases:
            names = {self.by_id[b].name for b in bases if b in self.by_id}
            if len(names) == 1 and name not in names:
                return names.pop()
        return name

    def name_of(self, grp_id: int) -> str:
        name = self.get(grp_id).name
        if name is None:
            raise CardDBError(f"GrpId {grp_id} has no name in card database {self.data_version}")
        return name
