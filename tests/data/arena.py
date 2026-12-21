"""Made-up Arena files for the tests (docs/test-data.md): a card database, a text file, logs, a
scan and a drop-rate page, written into a folder when the tests start.

Nothing here is copied from Wizards' files or the user's data. Card names the tests ask about are
plain names with the facts the tests need (set, rarity, which printing is which); every other card
is invented ("NEO Common 7"). Ids, decks, names and numbers in the logs are made up.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

DATA_VERSION = "2026.1.0.1"
C, U, R, M, L = 2, 3, 4, 5, 1  # rarities: common, uncommon, rare, mythic, basic land

# Sets sold as packs: a pool needs 50 commons (core/boosters.MIN_COMMONS).
SOLD = ["KLR", "KHM", "TRK", "FDN", "NEO", "STX", "SPM", "EOE", "DSK", "GRN", "FRA", "MKM", "DAR"]
SIZES = {C: 50, U: 12, R: 8, M: 4, L: 1}
_COLORS = ["1", "2", "3", "4", "5"]
_RNAME = {C: "Common", U: "Uncommon", R: "Rare", M: "Mythic"}


def _card(grp, name, code, rarity, colors="", primary=True, draft=True, release="", rebalanced=False, token=False):
    return dict(grp=grp, name=name, set=code, rarity=rarity, colors=colors, primary=primary, draft=draft,
                release=release, rebalanced=rebalanced, token=token)


W, B, G, Re, Bl, WR = "1", "3", "5", "4", "2", "1,4"
# Cards the tests name, with the ids some of them use.
NAMED = [
    # a Jump In! run (test_jumpin): a DSK packet, an EOE packet with its dual land, basics, the prize
    _card(92215, "Enduring Courage", "DSK", R, Re), _card(92252, "Violent Urge", "DSK", U, Re),
    _card(92217, "Fear of Burning Alive", "DSK", U, Re), _card(92216, "Fear of Being Hunted", "DSK", U, Re),
    _card(92250, "Vengeful Possession", "DSK", U, Re), _card(92234, "Piggy Bank", "DSK", U, Re),
    _card(92223, "Hand That Feeds", "DSK", C, Re), _card(92224, "Impossible Inferno", "DSK", C, Re),
    _card(92240, "Ripchain Razorkin", "DSK", C, Re), _card(92222, "Grab the Prize", "DSK", C, Re),
    _card(92343, "Bear Trap", "DSK", C), _card(92205, "Bedhead Beastie", "DSK", C, Re),
    _card(96612, "Starfighter Pilot", "EOE", C, W), _card(96812, "Dawnsire, Sunstar Dreadnought", "EOE", M),
    _card(96744, "Zookeeper Mechan", "EOE", C, Re), _card(96591, "Flight-Deck Coordinator", "EOE", C, W),
    _card(96799, "Sami, Ship's Engineer", "EOE", U, WR), _card(96617, "Wedgelight Rammer", "EOE", U, W),
    _card(96740, "Vaultguard Trooper", "EOE", U, Re), _card(96584, "Dawnstrike Vanguard", "EOE", U, W),
    _card(96730, "Rig for War", "EOE", C, Re), _card(96717, "Melded Moxite", "EOE", C, Re),
    _card(96723, "Orbital Plunge", "EOE", C, Re),
    _card(95073, "Wind-Scarred Crag", "DFT", L, WR), _card(95799, "Wind-Scarred Crag", "TDM", L, WR),
    _card(98594, "Mountain", "ECL", L, Re, draft=False), _card(98591, "Plains", "ECL", L, W, draft=False),
    _card(98386, "Shinestriker", "ECL", U, Bl), _card(100493, "Donatello, Mutant Mechanic", "TMT", M, Bl),
    # two packs opened together (test_history): a FRA pack and a NEO pack
    _card(106226, "Academic Ascent", "FRA", C, W), _card(106233, "Generous Revival", "FRA", U, W),
    _card(106271, "Theorist's Proxy", "FRA", R, Bl), _card(106280, "Cast Away Doubt", "FRA", C, B),
    _card(106338, "Greenhouse Propagator", "FRA", C, G),
    _card(106467, "Traxos, Academy Guardian", "FRA", U, Bl, release="FRA-PAIRED"),
    _card(106484, "Way of the Necromancer", "FRA", U, B, release="FRA-PAIRED"),
    _card(79492, "Moon-Circuit Hacker", "NEO", C, Bl), _card(79506, "Suit Up", "NEO", C, Bl),
    _card(79528, "Kaito's Pursuit", "NEO", C, B), _card(79587, "Peerless Samurai", "NEO", C, Re),
    _card(79608, "Blossom Prancer", "NEO", U, G), _card(79631, "Jukai Preserver", "NEO", C, G),
    _card(79672, "Raiyuu, Storm's Edge", "NEO", R, WR), _card(79696, "Reito Sentinel", "NEO", U),
    _card(75521, "Ogre Battledriver", "ANB", R, Re),
    # one name in several printings and rarities
    _card(300001, "Rest in Peace", "AKR", R, W), _card(300002, "Rest in Peace", "BIG", M, W, primary=False),
    _card(300003, "Rest in Peace", "BIG", M, W), _card(300004, "Rest in Peace", "MAR", M, W, release="MAR-SPM"),
    _card(300005, "Rest in Peace", "OMB", R, W, release="OMB-OM1"), _card(300006, "Rest in Peace", "WOT", R, W),
    _card(300010, "Geological Appraiser", "LCI", U, Re),
    _card(300011, "A-Geological Appraiser", "LCI", U, Re, primary=False, rebalanced=True),
    _card(300020, "Llanowar Elves", "DAR", C, G), _card(300021, "Llanowar Elves", "FDN", C, G),
    _card(300022, "Llanowar Elves", "M19", C, G),
    _card(300030, "Lightning Helix", "MKM", U, WR), _card(300031, "Lightning Helix", "STA", R, WR),
    _card(300040, "Shock", "M19", C, Re), _card(300041, "Shock", "MKM", C, Re), _card(300042, "Shock", "ANB", C, Re),
    # the EDHREC extension's statuses and Brawl's ban lists
    _card(300050, "Wear // Tear", "PIO", U, WR, release="PIO-SPELLS"),
    _card(300051, "Witch Enchanter", "MH3", U, W),
    _card(300052, "Fable of the Mirror-Breaker", "NEO", R, Re),
    _card(300053, "Mana Crypt", "2XM", M, release="CUBE-52.60"),
    _card(300054, "Food Chain", "TMC", M, G, release="TMC-PIZZABUNDLE"),
    _card(300055, "Demonic Tutor", "STA", M, B),
    _card(300056, "Nadu, Winged Wisdom", "MH3", R, "2,5"),
    _card(300057, "Field of the Dead", "M20", R), _card(300058, "Field of the Dead", "SPG", M, release="SPG-MKM"),
    _card(300059, "Yuriko, the Tiger's Shadow", "FCA", R, "2,3"),
    # precons, hover pictures, Omenpaths, a set's promo printing
    _card(300060, "Heartfire Hero", "BLB", U, Re), _card(300061, "Kona, Rescue Beastie", "DSK", R, G),
    _card(300070, "Stomping Ground", "EOE", R, "4,5"), _card(300071, "Stomping Ground", "RNA", R, "4,5"),
    _card(300072, "Stomping Ground", "TRK", R, "4,5"),
    _card(300080, "Aunt May", "SPM", U, W), _card(300081, "Aunt May", "MSC", U, W, draft=False),
    _card(300082, "Zora, Spider Fancier", "OM1", U, W),
    _card(300083, "Comeuppance", "OMB", R, W, release="OMB-OM1"),
    _card(300090, "Starfleet Promo", "TRK", R, draft=False),
    _card(300091, "Gingerbread Guard", "WOE", C, Re),
    _card(300092, "Soldier", "FDN", C, W, token=True),
]
# Alternate printings: Zora is Aunt May's Omenpaths printing (two bases); a style printing of Llanowar Elves.
ALT = [(300080, 300082), (300081, 300082), (300021, 300093)]
STYLES = {300093: "DA"}
NAMED.append(_card(300093, "Llanowar Elves", "FDN", C, G, primary=False, draft=False))
UNTITLED = [6, 7, 8, 9]  # rows without a name (Arena's wildcards)
MARKUP = {"Witch Enchanter": "Witch <nobr>Enchanter</nobr>"}  # a formatted name with a plain variant


def generated() -> list[dict]:
    cards = []
    for i, code in enumerate(SOLD):
        grp = 200000 + i * 1000
        for rarity, n in SIZES.items():
            for k in range(1, n + 1):
                grp += 1
                name = "Forest" if rarity == L else f"{code} {_RNAME[rarity]} {k}"
                cards.append(_card(grp, name, code, rarity, "5" if rarity == L else _COLORS[k % 5]))
    return cards


def all_cards() -> list[dict]:
    return NAMED + generated()


def by_name(name: str, code: str | None = None) -> int:
    """The grp id of a card by name (and set)."""
    return next(c["grp"] for c in all_cards() if c["name"] == name and (code is None or c["set"] == code) and c["primary"])


def card_database(path: Path) -> None:
    con = sqlite3.connect(path)
    con.executescript("""
        CREATE TABLE Versions (Type TEXT, Version TEXT);
        CREATE TABLE Cards (GrpId INTEGER, TitleId INTEGER, ExpansionCode TEXT, CollectorNumber TEXT, Rarity INTEGER,
            IsToken INTEGER, IsPrimaryCard INTEGER, IsDigitalOnly INTEGER, IsRebalanced INTEGER, DraftContent INTEGER,
            ArtId INTEGER, ColorIdentity TEXT, DigitalReleaseSet TEXT, KnownSupportedStyles TEXT);
        CREATE TABLE Localizations_enUS (LocId INTEGER, Loc TEXT, Formatted INTEGER);
        CREATE TABLE AltToBasePrintings (BaseGrpId INTEGER, AltGrpId INTEGER);
        CREATE TABLE AltPrintings (AltGrpId INTEGER, SkinCode TEXT);
    """)
    con.execute("INSERT INTO Versions VALUES ('Data', ?)", (DATA_VERSION,))
    titles: dict[str, int] = {}
    for n, c in enumerate(all_cards(), 1):
        title = titles.setdefault(c["name"], 1000 + len(titles))
        con.execute("INSERT INTO Cards VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (c["grp"], title, c["set"], str(n), c["rarity"], int(c["token"]), int(c["primary"]), 0,
                     int(c["rebalanced"]), int(c["draft"]), c["grp"], c["colors"], c["release"], STYLES.get(c["grp"], "")))
    for name, title in titles.items():
        con.execute("INSERT INTO Localizations_enUS VALUES (?,?,1)", (title, MARKUP.get(name, name)))
        if name in MARKUP:
            con.execute("INSERT INTO Localizations_enUS VALUES (?,?,0)", (title, name))
    for g in UNTITLED:
        con.execute("INSERT INTO Cards VALUES (?,0,'WC','',0,0,0,0,0,0,0,'','','')", (g,))
    con.executemany("INSERT INTO AltToBasePrintings VALUES (?,?)", ALT)
    con.executemany("INSERT INTO AltPrintings VALUES (?,?)", [(a, STYLES.get(a)) for _, a in ALT])
    con.commit()
    con.close()


def title_id(name: str) -> int:
    seen: dict[str, int] = {}
    for c in all_cards():
        seen.setdefault(c["name"], 1000 + len(seen))
    return seen[name]


TEXTS = {
    "MainNav/DeckFormat/HistoricBrawl": "Brawl",
    "MainNav/DeckFormat/TraditionalExplorer": "Traditional Pioneer",
    "MainNav/DeckFormat/DirectGameLimited": "Limited",
    "MainNav/DeckFormat/HistoricBrawlWithAllowList_20260825": "Brawl Builder Challenge",
    "General/Sets/DAR": "Dominaria",
    "General/Sets/EOE": "Edge of Eternities",
    "Events/Event_Title_Jump_In": "Jump In!",
    "Events/Packets/SJMP_PacketName_DSK_Delirium": "Delirium",
    "Decks/Precon/Precon_Test_1": "Test Precon One",
    "Achievements/Core/RareDrafter": "Rare Drafter",
}


def client_texts(path: Path) -> None:
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE Loc (Key TEXT, Bundle TEXT, enUS TEXT)")
    con.executemany("INSERT INTO Loc VALUES (?, 'Test', ?)", TEXTS.items())
    con.commit()
    con.close()


# -- logs ------------------------------------------------------------------------------------

def ts(time: str, day: str = "12/15/2026") -> bytes:
    return f"[UnityCrossThreadLogger]{day} {time}\r\n".encode()


def resp(t: str, name: str, payload, rid: str = "00000000-0000-0000-0000-000000000001") -> list[bytes]:
    body = payload if isinstance(payload, str) else json.dumps(payload)
    return [ts(t), f"<== {name}({rid})\r\n".encode(), body.encode() + b"\r\n"]


def req(t: str, name: str, request: dict, rid: str) -> list[bytes]:
    body = {"id": rid, "request": json.dumps(request)}
    return [ts(t), f"[UnityCrossThreadLogger]==> {name} {json.dumps(body)}\r\n".encode()]


def _entries(cards: dict[int, int]) -> list[dict]:
    return [{"cardId": g, "quantity": n} for g, n in cards.items()]


def gen(code: str, rarity: int, k: int) -> int:
    return 200000 + SOLD.index(code) * 1000 + sum(n for r, n in SIZES.items() if r < rarity and r != L) + k \
        if rarity != L else 200000 + SOLD.index(code) * 1000 + sum(n for r, n in SIZES.items() if r != L) + k


def decks() -> dict[str, tuple[dict, dict]]:
    """deck id -> (summary, contents): own Brawl decks (one with a card listed twice), other
    formats, and untouched precons."""
    out = {}

    def add(did, name, fmt, main, commander=None):
        summary = {"DeckIdInternal": did, "Name": name, "Description": "", "Attributes": [{"name": "Format", "value": fmt}]}
        contents = {"MainDeck": main, "Sideboard": [], "CommandZone": _entries({commander: 1}) if commander else [],
                    "Companions": [], "CardSkins": []}
        out[did] = (summary, contents)

    # Brawl deck: 12 owned NEO commons and 8 NEO commons not owned (see scan()): 8 missing
    add("deck-brawl-1", "Test Brawl", "HistoricBrawl",
        _entries({gen("NEO", C, k): 1 for k in range(1, 21)}), commander=79672)
    add("deck-brawl-2", "Elves", "HistoricBrawl",
        _entries({300021: 1, 300040: 1, gen("FDN", R, 1): 1, gen("FDN", M, 1): 1})
        + [{"cardId": 300021, "quantity": 1}], commander=300061)  # Llanowar Elves listed twice in one zone
    add("deck-brawl-3", "Peace", "HistoricBrawlWithAllowList_20260825",
        _entries({300001: 1, 300030: 1, gen("STX", U, 2): 1}), commander=300059)
    add("deck-std-1", "Red", "Standard", _entries({300041: 4, gen("MKM", C, 3): 4}))
    add("deck-alc-1", "Alchemy", "Alchemy", _entries({300011: 2, gen("DSK", U, 1): 3}))
    add("deck-pio-1", "Pioneer", "TraditionalExplorer", _entries({300052: 2}))
    for i in (1, 2):
        add(f"deck-precon-{i}", f"?=?Loc/Decks/Precon/Precon_Test_{i}", "Standard",
            _entries({gen("EOE", C, i): 2, gen("EOE", U, i): 1}))
    return out


def start_hook(t: str, seq: int, wildcards: tuple, gold: int, gems: int, boosters: list) -> list[bytes]:
    ds = decks()
    inv = {"SeqId": seq, "Gold": gold, "Gems": gems, "TotalVaultProgress": 214, "WcTrackPosition": 3,
           "WildCardCommons": wildcards[0], "WildCardUnCommons": wildcards[1], "WildCardRares": wildcards[2],
           "WildCardMythics": wildcards[3], "Boosters": boosters}
    return resp(t, "StartHook", {
        "InventoryInfo": inv,
        "DeckSummaries": [s for s, _ in ds.values()],
        "DecksInternal": {did: c for did, (_, c) in ds.items()},
        "CardMetadataInfo": {"NonCraftableCardList": [300090, 300081],
                             "NonCollectibleCardList": [300053, 98594, 98591]},
    })


def formats(t: str) -> list[bytes]:
    bans = [title_id(n) for n in ("Demonic Tutor", "Nadu, Winged Wisdom", "Field of the Dead")]
    return resp(t, "GetFormats", {"FormatGroups": [], "Formats": [
        {"name": "HistoricBrawl", "bannedTitleIds": bans},
        {"name": "HistoricBrawlRanked", "bannedTitleIds": bans,
         "BannedAsCommanderTitleIds": [title_id("Yuriko, the Tiger's Shadow")]}]})


EOE_BOOSTER = [{"CollationId": 100055, "SetCode": "EOE", "Count": 1}]


def player_log() -> list[bytes]:
    """A start, the format list, then an event prize: a WOE card and a card style."""
    prize = {"Source": "EventReward", "SourceId": "course-1", "InventoryGold": 100,
             "GrantedCards": [{"GrpId": 300091, "CardAdded": True, "SetCode": "WOE"}],
             "ArtStyles": [{"Id": "300091.DA", "ArtId": 300091, "Variant": "DA"}]}
    course = {"CourseId": "course-1", "InternalEventName": "Sealed_Test_20261201", "CurrentWins": 2, "CurrentLosses": 3,
              "CardPool": []}
    return (start_hook("10:00:00 AM", 1, (60, 25, 3, 1), 3670, 640, EOE_BOOSTER) + formats("10:00:01 AM")
            + resp("10:20:00 AM", "EventClaimPrize", {"Course": course, "InventoryInfo": {
                "SeqId": 2, "Gold": 3770, "Gems": 640, "WildCardCommons": 60, "WildCardUnCommons": 25,
                "WildCardRares": 3, "WildCardMythics": 1, "Changes": [prize]}}))


def actions_log() -> list[bytes]:
    """A session (times UTC): a deck made at 16:41, renamed, edited, deleted at 16:42."""
    def upsert(t, action, name, main, rid):
        request = {"ActionType": action, "Summary": {"DeckId": "deck-new", "Name": name,
                   "Attributes": [{"name": "Format", "value": "Standard"}]}, "Deck": {"MainDeck": _entries(main)}}
        return req(t, "DeckUpsertDeckV3", request, rid) + resp(t, "DeckUpsertDeckV3", {"DeckId": "deck-new", "Name": name}, rid)
    return (start_hook("4:30:00 PM", 1, (68, 27, 1, 0), 3770, 640, EOE_BOOSTER)
            + upsert("4:41:10 PM", "CreatedNew", "New Deck", {300041: 4}, "req-1")
            + upsert("4:41:30 PM", "Updated", "Renamed", {300041: 4}, "req-2")
            + upsert("4:41:50 PM", "Updated", "Renamed", {300041: 4, 300040: 2}, "req-3")
            + req("4:42:05 PM", "DeckDeleteDeck", {"DeckId": "deck-new"}, "req-4")
            + resp("4:42:05 PM", "DeckDeleteDeck", "Success", "req-4"))


def relaunch_log() -> list[bytes]:
    """Arena started again: every deck sent again, SeqId from 1; a common wildcard was spent."""
    return start_hook("5:04:00 PM", 1, (67, 27, 1, 0), 3770, 640, EOE_BOOSTER)


def draft_log() -> list[bytes]:
    """A Premier Draft of Dominaria in 3 packs of 3 picks: joined with a Draft Token, 0-3, a prize
    of 50 gems and a Dominaria pack, and an achievement's emote claimed on the way."""
    t = "6:00:00 PM"
    course = {"CourseId": "course-draft", "InternalEventName": "PremierDraft_DAR_20261215", "CurrentModule": "PlayerDraft",
              "CardPool": []}
    fee = {"Source": "EventPayEntry", "SourceId": "course-draft", "InventoryCustomTokens": {"DraftToken": -1}}
    lines = resp(t, "EventJoin", {"Course": course, "InventoryInfo": {"SeqId": 11, "Gold": 870, "Gems": 300,
                                                                     "CustomTokens": {"DraftToken": 3}, "Changes": [fee]}})
    pool = []
    for pack in (1, 2, 3):
        for pick in (1, 2, 3):
            offered = [gen("DAR", C, 10 * pack + 3 * pick + k) for k in range(4 - pick)]
            taken = offered[-1]
            pool.append(taken)
            lines += [f"[UnityCrossThreadLogger]Draft.Notify {json.dumps({'draftId': 'draft-1', 'SelfPick': pick, 'SelfPack': pack, 'PackCards': ','.join(map(str, offered))})}\r\n".encode()]
            lines += req(t, "EventPlayerDraftMakePick", {"DraftId": "draft-1", "GrpIds": [taken], "Pack": pack, "Pick": pick},
                         f"pick-{pack}-{pick}")
            last = pack == 3 and pick == 3
            lines += resp(t, "EventPlayerDraftMakePick", {"IsPickingCompleted": True, "IsPickSuccessful": True} if last
                          else {"IsPickSuccessful": True}, f"pick-{pack}-{pick}")
    lines += resp("6:20:00 PM", "DraftCompleteDraft", {**course, "CardPool": pool, "CurrentModule": "DeckSelect"})
    emote = {"Source": "AccumulativePayoutNode", "Emotes": ["Phrase_Test_RareDrafter"]}
    lines += req("6:40:00 PM", "GraphProcessV2", {"GraphId": "Achievements_Core", "NodeIds": ["RareDrafterReward"],
                                                  "Payload": None}, "graph-1")
    lines += resp("6:40:00 PM", "GraphProcessV2", {"InventoryInfo": {"SeqId": 15, "Gold": 870, "Gems": 300, "Changes": [emote]}},
                  "graph-1")
    prize = {"Source": "EventReward", "SourceId": "course-draft", "InventoryGems": 50,
             "Boosters": [{"CollationId": 100018, "SetCode": "DAR", "Count": 1}]}
    done = {**course, "CurrentModule": "ClaimPrize", "CurrentLosses": 3, "CardPool": pool}
    lines += resp("7:00:00 PM", "EventClaimPrize", {"Course": done, "InventoryInfo": {
        "SeqId": 18, "Gold": 870, "Gems": 350, "Changes": [prize]}})
    return lines


# -- the scan ----------------------------------------------------------------------------------

def scan() -> dict:
    """What the reader saw after the relaunch: the log's inventory, an EOE pack, and a collection.
    Owned: every DSK, EOE and FDN common once, 12 of NEO's 50 commons, each named card the decks
    use once (Brawl decks need 8 NEO commons), and two rebalanced/original printings."""
    counts: dict[int, int] = {}
    for code in ("DSK", "EOE", "FDN"):
        for k in range(1, SIZES[C] + 1):
            counts[gen(code, C, k)] = 1
    for k in range(1, 13):
        counts[gen("NEO", C, k)] = 1
    for g in (79672, 300021, 300040, 300061, 300001, 300030, 300059, 300041, 300010, 300052, 300091):
        counts[g] = counts.get(g, 0) + 1
    counts[300010] = 2
    counts[300011] = 1
    return {"ok": True, "source": "memory", "reader": "cardwright-reader test", "taken_at": 1797354907, "elapsed_ms": 80,
            "reads": 1000, "inventory": {"wildcards": {"common": 67, "uncommon": 27, "rare": 1, "mythic": 0},
                                         "gold": 3770, "gems": 640, "vault_progress": 21.4},
            "boosters": [{"collation_id": 100055, "count": 1}],
            "checks": [{"name": "process_running", "ok": True, "detail": "test"}],
            "counts": {str(g): n for g, n in counts.items()}}


# -- Wizards' drop-rate page -------------------------------------------------------------------

def drop_rates() -> str:
    """The page lists the rates twice, each list with sets the other lacks."""
    first = [("8", ["Dominaria", "Core Set 2019"]), ("8.4", ["Magic: The Gathering® — FINAL FANTASY"]),
             ("7.4", ["Star Trek"]), ("7", ["Tarkir: Dragonstorm", "Foundations", "Bloomburrow"]),
             ("5.4", ["Pioneer Masters"]), ("6.8", ["The Lost Caverns of Ixalan"])]
    second = [("8.1", ["Marvel's Spider-Man"]), ("7", ["Duskmourn: House of Horror", "Aetherdrift", "Tarkir: Dragonstorm"]),
              ("8", ["Dominaria"])]

    def block(rates):
        items = "".join(f"<li>At a rate of approximately 1:{r} for Sets: {', '.join(names)}</li>" for r, names in rates)
        return f"<h3>Rares may upgrade to a mythic rare</h3><ul>{items}</ul>"
    return f"<html><body><h2>Drop rates</h2>{block(first)}{block(second)}</body></html>"


def build(folder: Path) -> Path:
    """Write every made-up file into `folder` (named as Arena's are, so the app finds them)."""
    folder.mkdir(parents=True, exist_ok=True)
    card_database(folder / "Raw_CardDatabase_test.mtga")
    client_texts(folder / "Raw_ClientLocalization_test.mtga")
    for name, lines in (("Player.log", player_log()), ("Player-actions.log", actions_log()),
                        ("Player-2.log", relaunch_log()), ("draft.log", draft_log())):
        (folder / name).write_bytes(b"".join(lines))
    (folder / "scan-test.json").write_text(json.dumps(scan()), encoding="utf-8")
    (folder / "drop-rates.html").write_text(drop_rates(), encoding="utf-8")
    return folder
