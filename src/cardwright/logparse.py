"""Streaming parser for the client's ``Player.log`` (Detailed Logs enabled).

Format (verified on the sample):
- CRLF lines, some several hundred KB long.
- Requests: ``[UnityCrossThreadLogger]==> Name {json}``; the ``request`` field may be a JSON string.
- Responses: a header line ``<== Name(<uuid>)`` followed by one line, usually JSON (``DeckDeleteDeck``
  answers with the bare text ``Success``). The uuid equals the request's ``id``. The line before the
  header usually is ``[UnityCrossThreadLogger]M/D/YYYY h:mm:ss AM`` in **UTC** (the user's 17:36 CET
  action was logged as 4:36 PM), in that US form even though the user's Windows uses 24h ISO dates.
- Not logged at all: opening a booster and crafting with a wildcard (verified with a controlled
  session). Those collection changes are only visible to the memory reader.

Only lines that belong to messages of interest are passed to ``json.loads``; everything else is a
cheap bytes check. Identifiers (screen names, account ids) are never extracted.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from .redact import clean

ZONES = ("MainDeck", "Sideboard", "CommandZone", "Companions")
PRECON_PREFIX = "Decks/Precon/"
LOC_PREFIX = "?=?Loc/"  # names that are localization keys

_REQ_MARK = b"==> "
_RESP_MARK = b"<== "
_RESP_ID_RE = re.compile(rb"<== (\w+)\(([^)]*)\)")
_REQ_RE = re.compile(rb"==> (\w+) ")
_TS_RE = re.compile(rb"^\[UnityCrossThreadLogger\](\d{1,2}/\d{1,2}/\d{4} \d{1,2}:\d{2}:\d{2} [AP]M)\s*$")

# Requests whose payload we read. Responses are read for any message: inventory changes can ride
# on many of them (EventJoin, EventClaimPrize, GraphProcessV2, ...). A response JSON line is only
# parsed when it mentions one of the keys we use, so the cost stays low.
_REQUESTS = {b"DeckUpsertDeckV3", b"DeckDeleteDeck", b"EventPlayerDraftMakePick", b"GraphProcessV2"}
_RESP_KEYS = (b'"ClientPeriodicRewards"', b'"_weeklyRewardSequenceId"', b'"InventoryInfo"', b'"DecksInternal"', b'"DeckSummaries"', b'"FormatGroups"', b'"Courses"', b'"Course"', b'"CollationId"', b'"Changes"', b'"CardPool"', b'"IsPickSuccessful"')
# Responses always yielded (to confirm a pending deck request), JSON or not.
_ALWAYS_RESPONSES = {b"DeckUpsertDeckV3", b"DeckDeleteDeck"}
_LEFT_OUT = b"(reply left out)\n"
# kept in excerpts though not read: small replies about an event's own course (joining a
# match, the matches under way), so a bug report shows how a draft or an event went
_EXCERPT_ALSO = {b"EventEnterPairing", b"EventGetActiveMatches"}
# a draft's pack on offer: "Draft.Notify {...}" on a line of its own (no request or reply)
_NOTIFY = b"Draft.Notify "


@dataclass(frozen=True, slots=True)
class Periodic:
    """Daily and weekly wins as Arena last reported them: at login (StartHook's ClientPeriodicRewards)
    and after each match (PeriodicRewardsGetStatus). A count of 0 is left out (or -1) in the log."""
    seen_at: datetime | None
    daily: int
    weekly: int
    daily_reset: str | None  # ISO times, UTC
    weekly_reset: str | None
    daily_rewards: dict  # win number (str) -> {"key": header loc key, "params": {...}}
    weekly_rewards: dict

    @classmethod
    def read(cls, payload: dict, at: datetime | None) -> "Periodic | None":
        if isinstance(payload.get("ClientPeriodicRewards"), dict):
            p, pre, cap = payload["ClientPeriodicRewards"], "", True
        elif "_weeklyRewardSequenceId" in payload or "_dailyRewardResetTimestamp" in payload:
            p, pre, cap = payload, "_", False
        else:
            return None
        def key(name):  # "DailyRewardSequenceId" / "_dailyRewardSequenceId"
            return pre + (name if cap else name[0].lower() + name[1:])
        def rewards(name):
            out = {}
            for n, d in (p.get(key(name)) or {}).items():
                if isinstance(d, dict) and d.get("headerLocKey"):
                    out[str(n)] = {"key": d["headerLocKey"], "params": d.get("locParams") or {}}
            return out
        stamp = (lambda n: p.get(key(n + "Internal")) if cap else p.get(key(n)))
        return cls(seen_at=at, daily=max(0, int(p.get(key("DailyRewardSequenceId")) or 0)),
                   weekly=max(0, int(p.get(key("WeeklyRewardSequenceId")) or 0)),
                   daily_reset=stamp("DailyRewardResetTimestamp"), weekly_reset=stamp("WeeklyRewardResetTimestamp"),
                   daily_rewards=rewards("DailyRewardChestDescriptions"), weekly_rewards=rewards("WeeklyRewardChestDescriptions"))


class LogParseError(Exception):
    """A message we rely on could not be parsed. Never swallowed silently."""


@dataclass(frozen=True, slots=True)
class Message:
    kind: str  # "request" | "response"
    name: str
    line_no: int  # 1-based line of the JSON payload
    timestamp: datetime | None  # UTC
    payload: dict  # a non-JSON response body comes as {"_text": body}
    request_id: str | None = None  # pairs a response with its request


def _parse_ts(raw: bytes) -> datetime | None:
    m = _TS_RE.match(raw.rstrip(b"\r\n"))
    if not m:
        return None
    try:
        t = datetime.strptime(m.group(1).decode(), "%m/%d/%Y %I:%M:%S %p")
        return t.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _loads(raw: bytes, name: str, line_no: int) -> dict:
    try:
        obj = json.loads(raw)
    except ValueError as e:
        raise LogParseError(f"{name} at line {line_no}: invalid JSON ({e.msg})") from None
    if not isinstance(obj, dict):
        raise LogParseError(f"{name} at line {line_no}: payload is not an object")
    return obj


def iter_messages(lines: Iterable[bytes]) -> Iterator[Message]:
    """Yield the request and response messages Cardwright cares about, in log order."""
    prev = b""
    pending: tuple[bytes, str, datetime | None] | None = None  # response header awaiting its body
    for line_no, line in enumerate(lines, 1):
        if pending is not None:
            raw_name, rid, ts = pending
            pending = None
            name = raw_name.decode()
            if line.startswith(b"{") and (raw_name in _ALWAYS_RESPONSES or any(k in line for k in _RESP_KEYS)):
                yield Message("response", name, line_no, ts, _loads(line, name, line_no), rid)
            elif raw_name in _ALWAYS_RESPONSES:
                text = line.strip().decode("utf-8", errors="replace")
                yield Message("response", name, line_no, ts, {"_text": text}, rid)
            prev = line
            continue
        if line.startswith(_RESP_MARK):
            m = _RESP_ID_RE.match(line)
            if m:
                pending = (m.group(1), m.group(2).decode(), _parse_ts(prev))
        elif _NOTIFY in line and b"{" in line:
            i = line.index(b"{")
            yield Message("notify", "Draft.Notify", line_no, _parse_ts(prev), _loads(line[i:], "Draft.Notify", line_no))
        elif _REQ_MARK in line:
            m = _REQ_RE.search(line)
            if m and m.group(1) in _REQUESTS:
                name = m.group(1).decode()
                obj = _loads(line[m.end():], name, line_no)
                req = obj.get("request")
                if isinstance(req, str):
                    req = _loads(req.encode(), name, line_no)
                if not isinstance(req, dict):
                    raise LogParseError(f"{name} at line {line_no}: missing request object")
                rid = obj.get("id")
                yield Message("request", name, line_no, _parse_ts(prev), req, rid if isinstance(rid, str) else None)
        prev = line


def excerpt(lines: Iterable[bytes]) -> Iterator[bytes]:
    """The part of a log Cardwright reads, for a bug report: what iter_messages takes (the deck
    requests, every response header and the response bodies it parses), scene changes, the other
    requests' names alone, a note where a match started, and each kept line's timestamp line. It
    parses to the same state as the whole log."""
    prev, pending = b"", None
    for line in lines:
        out = None
        if pending is not None:
            if pending in _ALWAYS_RESPONSES or pending in _EXCERPT_ALSO or (line.startswith(b"{") and any(k in line for k in _RESP_KEYS)):
                out = line
            else:  # a stand-in for the body left out: the next line kept is not read as this reply
                out = _LEFT_OUT
            pending = None
        elif line.startswith(_RESP_MARK):
            if m := _RESP_ID_RE.match(line):
                pending, out = m.group(1), line
        elif _REQ_MARK in line:
            if m := _REQ_RE.search(line):
                out = line if m.group(1) in _REQUESTS else line[:m.end()].rstrip() + b"\n"
        elif b'"fromSceneName"' in line or _NOTIFY in line:
            out = line
        elif b"MatchGameRoomStateType_Playing" in line:
            out = b"(a match started: MatchGameRoomStateType_Playing)\n"
        if out is not None:
            if out is not _LEFT_OUT and _TS_RE.match(prev.rstrip(b"\r\n")):
                yield prev
            yield out
        prev = line


def read_lines(path: str | Path) -> Iterator[bytes]:
    """Stream a log file line by line in binary (lines keep their CRLF ending). A last line
    without its line end is left out: Arena is still writing it (a long reply, at login), and
    half of it would fail to parse; it is read whole the next time."""
    with open(path, "rb") as f:
        for line in f:
            if line.endswith(b"\n"):
                yield line


# ---------------------------------------------------------------------------------------------
# State built from the messages


@dataclass(slots=True)
class Deck:
    deck_id: str
    name: str
    description: str
    attributes: dict[str, str]
    zones: dict[str, dict[int, int]] | None  # zone -> {GrpId: quantity}; None = contents unknown
    source_line: int  # line the contents (or summary, if contents unknown) came from
    skins: dict[int, str] = field(default_factory=dict)  # GrpId -> style code picked in the deck (CardSkins)

    @property
    def format(self) -> str | None:
        return self.attributes.get("Format")

    @property
    def is_precon(self) -> bool:
        """An untouched preset deck: its name is still a localization key under Decks/Precon/.

        Presets the user renamed keep a Decks/Precon/ description but count as the user's own.
        """
        return self.name.startswith(LOC_PREFIX + PRECON_PREFIX)

    @property
    def loc_key(self) -> str | None:
        """Localization key of a preset deck's name, e.g. "Decks/Precon/Precon_EPP2023_BR"."""
        return self.name.removeprefix(LOC_PREFIX) if self.name.startswith(LOC_PREFIX) else None


@dataclass(frozen=True, slots=True)
class CardGain:
    seq_id: int
    source: str
    source_id: str
    line_no: int
    timestamp: datetime | None
    grp_id: int
    card_added: bool | None
    set_code: str | None


@dataclass(frozen=True, slots=True)
class StyleGain:
    seq_id: int
    source: str
    source_id: str
    line_no: int
    timestamp: datetime | None
    style_id: str
    art_id: int | None
    variant: str | None


@dataclass(slots=True)
class Inventory:
    seq_id: int = -1
    line_no: int = 0
    gold: int = 0
    gems: int = 0
    wildcards: dict[str, int] = field(default_factory=lambda: dict.fromkeys(WILDCARD_KEYS.values(), 0))
    vault_progress: float = 0
    wc_track_position: int = 0
    at: datetime | None = None  # when the log said so
    boosters: list[dict] = field(default_factory=list)  # [{CollationId, SetCode, Count}]


WILDCARD_KEYS = {
    "WildCardCommons": "common",
    "WildCardUnCommons": "uncommon",
    "WildCardRares": "rare",
    "WildCardMythics": "mythic",
}


COSMETIC_KINDS = {"ArtStyles": "style", "Sleeves": "sleeve", "Avatars": "avatar", "Pets": "pet",
                  "Emotes": "emote", "Titles": "title"}


def _cosmetics(node: dict) -> dict[str, dict]:
    """Cosmetic items in a Cosmetics list or a granting change: key ("style:450487.FF") -> info."""
    out = {}
    for field_, kind in COSMETIC_KINDS.items():
        for item in node.get(field_) or []:
            if isinstance(item, str) and item:  # a granting change may name it only ("Phrase_FDN_...")
                item = {"Id": item}
            if isinstance(item, dict) and item.get("Id"):
                info = {"kind": kind, "id": str(item["Id"])}
                for src, dst in (("ArtId", "art_id"), ("Variant", "variant"), ("Name", "name"), ("LocKey", "loc_key")):
                    if item.get(src) is not None:
                        info[dst] = item[src]
                out[f"{kind}:{item['Id']}"] = info
    return out


@dataclass(slots=True)
class EventClaim:
    """A claimed event prize (EventClaimPrize): the reply names the event and lists what it
    granted, so the source is certain. `course` is Arena's course id: kept locally, never shown."""
    key: str  # course id + time: stable when the log is read again
    event: str  # internal name, e.g. "MWM_Momir_20261215"
    course: str
    at: str | None
    cards: list[int] = field(default_factory=list)
    gold: int = 0
    gems: int = 0
    boosters: list[dict] = field(default_factory=list)  # {"set", "count"}
    cosmetics: list[str] = field(default_factory=list)  # cosmetic keys (see COSMETIC_KINDS)
    wins: int = 0
    losses: int = 0

    def as_dict(self) -> dict:
        return {k: getattr(self, k) for k in self.__slots__}


@dataclass
class JumpInRun:
    """One Jump In! event, from joining to dropping (docs/plan-card-styles-and-jump-in.md).

    Arena logs the first offer when you join (EventJoin), nothing while you pick, and the two
    chosen packets with the 40-card pool once both are picked (the next EventGetCoursesV2). The
    cards reach the collection at the picks; the prize comes with EventClaimPrize. A run whose
    course is no longer listed has ended. `key` is Arena's course id: kept locally, never shown.
    """
    key: str
    event: str
    line_no: int
    timestamp: datetime | None
    offers: list[list[dict]] = field(default_factory=list)  # each: [{packet, colors, cover}] x3
    chosen: list[dict] = field(default_factory=list)  # [{packet, colors, cover}]
    pool: list[int] = field(default_factory=list)  # GrpIds, one per copy
    prize: list[int] = field(default_factory=list)
    wins: int = 0
    losses: int = 0
    ended: bool = False

    def as_dict(self) -> dict:
        return {"key": self.key, "event": self.event, "offers": self.offers, "chosen": self.chosen,
                "pool": self.pool, "prize": self.prize, "wins": self.wins, "losses": self.losses,
                "ended": self.ended, "at": self.timestamp.isoformat() if self.timestamp else None}


LIMITED = re.compile(r"Draft|Sealed", re.I)  # events whose cards come from a pool (InternalEventName)


@dataclass
class DraftRun:
    """One draft or sealed event, from joining (its entry fee, from the log: gold, gems or a token)
    to its card pool. A player draft also logs each pack as it is offered (Draft.Notify) and each
    pick (EventPlayerDraftMakePick), in order. `key` is Arena's course id: kept locally, never shown."""
    key: str
    event: str
    joined_at: str | None = None
    fee: dict = field(default_factory=dict)  # {"gold": -n, "gems": -n, "tokens": {name: -n}}
    # {"pack", "pick", "grp_id", "offered": [grp ids], "ok": Arena took it, "last": the draft's final pick}
    picks: list[dict] = field(default_factory=list)
    pool: list[int] = field(default_factory=list)  # GrpIds, one per copy
    completed_at: str | None = None
    wins: int = 0
    losses: int = 0

    def as_dict(self) -> dict:
        return {"key": self.key, "event": self.event, "joined_at": self.joined_at, "fee": self.fee,
                "picks": self.picks, "pool": self.pool, "completed_at": self.completed_at,
                "wins": self.wins, "losses": self.losses}


def _packets(items) -> list[dict]:
    return [{"packet": str(c.get("packetName") or ""), "colors": "".join(c.get("colors") or []),
             "cover": c.get("displayGrpId")} for c in items or [] if isinstance(c, dict)]


@dataclass(slots=True)
class LogState:
    decks: dict[str, Deck] = field(default_factory=dict)
    inventory: Inventory | None = None
    card_gains: list[CardGain] = field(default_factory=list)
    style_gains: list[StyleGain] = field(default_factory=list)
    non_craftable: set[int] = field(default_factory=set)
    non_collectible: set[int] = field(default_factory=set)
    warnings: list[str] = field(default_factory=list)
    start_hooks: int = 0
    # GetFormats: banned cards per format, as card title ids (Cards.TitleId)
    format_bans: dict[str, list[int]] = field(default_factory=dict)
    format_commander_bans: dict[str, list[int]] = field(default_factory=dict)  # BannedAsCommanderTitleIds
    jump_in: dict[str, JumpInRun] = field(default_factory=dict)  # by course id, in log order
    drafts: dict[str, DraftRun] = field(default_factory=dict)  # draft and sealed events, by course id
    _offered: dict = field(default_factory=dict)  # (pack, pick) -> the pack on offer, until picked
    _claiming: str | None = None  # "Achievements_Core:RareDrafterReward": the reward node asked for last
    event_claims: dict[str, EventClaim] = field(default_factory=dict)  # prizes of other events
    # event replies and sourced inventory changes, identifiers removed (redact.clean): kept by the
    # app so support for an event can be added later, from a file the player sends
    event_messages: dict[str, dict] = field(default_factory=dict)
    # the full cosmetics list (styles, sleeves, ...) whenever it changed, in log order: (time, {key: info})
    cosmetic_snapshots: list[tuple[str | None, dict[str, dict]]] = field(default_factory=list)
    cosmetic_sources: dict[str, str] = field(default_factory=dict)  # key -> Source of the change granting it
    # each saved or deleted deck, in log order: (time, deck id, the deck before; None if new), so
    # History can tell what a deck held when a card came (decks_at)
    deck_edits: list[tuple[datetime | None, str, "Deck | None"]] = field(default_factory=list)
    # booster CollationId -> set code, from any "Boosters" list in the log (inventory, changes)
    collations: dict[str, str] = field(default_factory=dict)
    # daily and weekly wins, their reset times and the reward of each win: the last word in the log
    periodic: "Periodic | None" = None
    # every reported status, in log order: (time ISO, daily wins, daily reset ISO); History names a
    # daily win's reward from these (core/dailywins.py)
    periodic_points: list[tuple[str | None, int, str | None]] = field(default_factory=list)
    # Deck requests seen but not yet confirmed by their response, keyed by request id.
    pending_deck_requests: dict[str, Message] = field(default_factory=dict)
    _seen_changes: set[tuple[int, str]] = field(default_factory=set)

    def apply(self, msg: Message) -> None:
        p = msg.payload
        if msg.kind == "notify":
            if isinstance(p.get("PackCards"), str):
                self._offered[(p.get("SelfPack"), p.get("SelfPick"))] = [int(g) for g in p["PackCards"].split(",") if g.strip().isdigit()]
            return
        if msg.kind == "request" and msg.name == "GraphProcessV2":  # claiming an achievement's reward
            nodes = [str(n) for n in p.get("NodeIds") or [] if n]
            self._claiming = f"{p.get('GraphId')}:{nodes[0]}" if nodes and str(p.get("GraphId", "")).startswith("Achievements") else None
            return
        if msg.kind == "request" and msg.name == "EventPlayerDraftMakePick":
            run = next((r for r in reversed(self.drafts.values()) if r.completed_at is None), None)
            ids = p.get("GrpIds") or []
            if run is not None and ids:
                pack, pick = p.get("Pack"), p.get("Pick")
                run.picks.append({"pack": pack, "pick": pick, "grp_id": int(ids[0]),
                                  "offered": self._offered.pop((pack, pick), [])})
            return
        if msg.kind == "request":
            if msg.name in ("DeckUpsertDeckV3", "DeckDeleteDeck"):
                if not msg.request_id:
                    self.warnings.append(f"line {msg.line_no}: {msg.name} without request id, ignored")
                else:
                    self.pending_deck_requests[msg.request_id] = msg
            return
        if msg.name in ("DeckUpsertDeckV3", "DeckDeleteDeck"):
            self._confirm_deck_request(msg)
            return
        if msg.name == "EventPlayerDraftMakePick":  # Arena's answer to the last pick: taken or not
            run = next((r for r in reversed(self.drafts.values()) if r.picks and "ok" not in r.picks[-1]), None)
            if run is not None:
                run.picks[-1]["ok"] = p.get("IsPickSuccessful") is True
                if p.get("IsPickingCompleted"):
                    run.picks[-1]["last"] = True
            return
        if msg.name == "GetFormats":
            for f in p.get("Formats") or []:
                if isinstance(f, dict) and f.get("name"):
                    self.format_bans[f["name"]] = [int(t) for t in f.get("bannedTitleIds") or []]
                    if f.get("BannedAsCommanderTitleIds"):
                        self.format_commander_bans[f["name"]] = [int(t) for t in f["BannedAsCommanderTitleIds"]]
            return
        if msg.name == "StartHook":
            self.start_hooks += 1
            self._apply_start_hook(msg)
        found = Periodic.read(p, msg.timestamp)
        if found:
            self.periodic = found
            self.periodic_points.append((found.seen_at.isoformat() if found.seen_at else None, found.daily, found.daily_reset))
        self._find_collations(p, 0)
        self._keep_event_message(msg)
        inv = p.get("InventoryInfo")
        if isinstance(inv, dict):
            self._apply_inventory(inv, msg)
        courses = p.get("Courses") if isinstance(p.get("Courses"), list) else [p["Course"]] if isinstance(p.get("Course"), dict) else None
        if courses is None and isinstance(p.get("CardPool"), list) and p.get("CourseId"):
            courses = [p]  # DraftCompleteDraft: the course itself
        if courses is not None:
            self._apply_drafts(courses, msg)
            self._apply_courses(courses, msg, listing=msg.name == "EventGetCoursesV2" and "Courses" in p)

    def _keep_event_message(self, msg: Message) -> None:
        p = msg.payload
        inv = p.get("InventoryInfo") if isinstance(p.get("InventoryInfo"), dict) else p
        sourced = any(isinstance(c, dict) and c.get("Source") for c in (inv.get("Changes") or []))
        if not (msg.name.startswith("Event") or sourced):
            return
        slim = {k: v for k, v in p.items() if k != "InventoryInfo"}
        if isinstance(p.get("InventoryInfo"), dict):
            slim["InventoryInfo"] = {k: v for k, v in p["InventoryInfo"].items() if k != "Cosmetics"}
        elif "Cosmetics" in slim:
            del slim["Cosmetics"]
        text = clean(json.dumps(slim, separators=(",", ":")))
        key = hashlib.sha1(f"{msg.name}|{text}".encode()).hexdigest()[:16]  # the same reply once
        if key not in self.event_messages:
            self.event_messages[key] = {"at": msg.timestamp.isoformat() if msg.timestamp else None,
                                        "name": msg.name, "text": text}

    def _find_collations(self, node, depth: int) -> None:
        """Record CollationId -> SetCode pairs from "Boosters" lists anywhere near the top."""
        if depth > 4:
            return
        if isinstance(node, dict):
            for k, v in node.items():
                if k == "Boosters" and isinstance(v, list):
                    for b in v:
                        if isinstance(b, dict) and b.get("CollationId") is not None and b.get("SetCode"):
                            self.collations[str(b["CollationId"])] = str(b["SetCode"])
                elif isinstance(v, (dict, list)):
                    self._find_collations(v, depth + 1)
        elif isinstance(node, list) and len(node) <= 50:
            for v in node:
                self._find_collations(v, depth + 1)

    # -- Jump In! -----------------------------------------------------------------------------

    def _apply_courses(self, courses: list, msg: Message, listing: bool) -> None:
        seen = set()
        if msg.name == "EventClaimPrize":
            self._apply_claim(courses, msg)
        for c in courses:
            if not isinstance(c, dict) or not str(c.get("InternalEventName") or "").startswith("Jump_In"):
                continue
            js, key = c.get("JumpStart"), c.get("CourseId")
            if not isinstance(js, dict) or not isinstance(key, str):
                continue
            seen.add(key)
            run = self.jump_in.get(key)
            if run is None:
                run = self.jump_in[key] = JumpInRun(key, c["InternalEventName"], msg.line_no, msg.timestamp)
            offer = _packets(js.get("CurrentChoices"))
            if offer and (not run.offers or run.offers[-1] != offer):
                run.offers.append(offer)
            if js.get("PacketsChosen"):
                run.chosen = _packets(js["PacketsChosen"])
            if c.get("CardPool"):
                run.pool = [int(g) for g in c["CardPool"]]
            run.wins = c.get("CurrentWins") or run.wins
            run.losses = c.get("CurrentLosses") or run.losses
            if msg.name == "EventClaimPrize":
                inv = msg.payload.get("InventoryInfo") or {}
                run.prize = [int(g["GrpId"]) for ch in inv.get("Changes") or [] if ch.get("Source") == "EventReward"
                             for g in ch.get("GrantedCards") or []]
        if listing:  # a run missing from the course list has ended (dropped, or finished)
            for key, run in self.jump_in.items():
                if key not in seen:
                    run.ended = True

    def _apply_drafts(self, courses: list, msg: Message) -> None:
        at = msg.timestamp.isoformat() if msg.timestamp else None
        for c in courses:
            name, key = str(c.get("InternalEventName") or ""), c.get("CourseId")
            if not isinstance(c, dict) or not LIMITED.search(name) or not isinstance(key, str):
                continue
            run = self.drafts.get(key)
            if run is None:
                run = self.drafts[key] = DraftRun(key, name)
            if msg.name == "EventJoin":
                run.joined_at = at
                for ch in (msg.payload.get("InventoryInfo") or {}).get("Changes") or []:
                    if isinstance(ch, dict) and ch.get("Source") == "EventPayEntry":
                        fee = {"gold": int(ch.get("InventoryGold") or 0), "gems": int(ch.get("InventoryGems") or 0),
                               "tokens": {k: int(v) for k, v in (ch.get("InventoryCustomTokens") or {}).items() if v}}
                        run.fee = {k: v for k, v in fee.items() if v}
            if c.get("CardPool"):
                run.pool = [int(g) for g in c["CardPool"]]
                run.completed_at = run.completed_at or at
            run.wins = c.get("CurrentWins") or run.wins
            run.losses = c.get("CurrentLosses") or run.losses

    def _apply_claim(self, courses: list, msg: Message) -> None:
        c = courses[0] if courses and isinstance(courses[0], dict) else {}
        name, course = str(c.get("InternalEventName") or ""), str(c.get("CourseId") or "")
        if not name or name.startswith("Jump_In"):
            return  # Jump In! prizes belong to their run
        claim = EventClaim(f"{course}@{msg.timestamp}", name, course, msg.timestamp.isoformat() if msg.timestamp else None,
                           wins=int(c.get("CurrentWins") or 0), losses=int(c.get("CurrentLosses") or 0))
        inv = msg.payload.get("InventoryInfo") or {}
        for ch in inv.get("Changes") or []:
            if ch.get("Source") != "EventReward":
                continue
            claim.cards += [int(g["GrpId"]) for g in ch.get("GrantedCards") or [] if g.get("GrpId")]
            claim.gold += int(ch.get("InventoryGold") or 0)
            claim.gems += int(ch.get("InventoryGems") or 0)
            claim.boosters += [{"set": b.get("SetCode"), "count": int(b.get("Count") or 1)} for b in ch.get("Boosters") or []]
            claim.cosmetics += list(_cosmetics(ch))
        self.event_claims[claim.key] = claim

    # -- decks -----------------------------------------------------------------------------

    def _apply_start_hook(self, msg: Message) -> None:
        p = msg.payload
        meta = p.get("CardMetadataInfo") or {}
        if meta:
            self.non_craftable = set(meta.get("NonCraftableCardList") or [])
            self.non_collectible = set(meta.get("NonCollectibleCardList") or [])

        contents = p.get("DecksInternal") or {}
        summaries = p.get("DeckSummaries") or []
        if summaries:
            # A non-empty summary list is the authoritative set of decks: drop decks absent from it.
            listed = {s["DeckIdInternal"] for s in summaries}
            for gone in set(self.decks) - listed:
                del self.decks[gone]
        for s in summaries:
            did = s["DeckIdInternal"]
            old = self.decks.get(did)
            zones = _zones(contents[did]) if did in contents else (old.zones if old else None)
            line = msg.line_no if did in contents or old is None else old.source_line
            skins = _skins(contents[did]) if did in contents else (old.skins if old else {})
            self.decks[did] = Deck(did, s.get("Name") or "", s.get("Description") or "",
                                   _attrs(s.get("Attributes")), zones, line, skins)
        for did in contents.keys() - {s["DeckIdInternal"] for s in summaries}:
            if did in self.decks:
                self.decks[did].zones = _zones(contents[did])
                self.decks[did].skins = _skins(contents[did])
                self.decks[did].source_line = msg.line_no
            else:
                self.warnings.append(f"line {msg.line_no}: deck contents without a summary, skipped")

    def _confirm_deck_request(self, resp: Message) -> None:
        req = self.pending_deck_requests.pop(resp.request_id or "", None)
        if req is None:
            self.warnings.append(f"line {resp.line_no}: {resp.name} response without a matching request")
            return
        if resp.name == "DeckDeleteDeck":
            if resp.payload.get("_text") != "Success":
                self.warnings.append(f"line {resp.line_no}: deck deletion not confirmed, deck kept")
                return
            did = req.payload.get("DeckId")
            gone = self.decks.pop(did, None)
            if gone is None:
                self.warnings.append(f"line {resp.line_no}: deleted deck was not known")
            else:
                self.deck_edits.append((resp.timestamp, did, gone))
            return
        # A successful upsert answers with the saved deck's summary.
        if resp.payload.get("DeckId") != (req.payload.get("Summary") or {}).get("DeckId"):
            self.warnings.append(f"line {resp.line_no}: deck save not confirmed, change ignored")
            return
        self._apply_upsert(req, resp.timestamp or req.timestamp)

    def _apply_upsert(self, msg: Message, at: datetime | None = None) -> None:
        p = msg.payload
        action = p.get("ActionType")
        summary = p.get("Summary") or {}
        deck = p.get("Deck")
        did = summary.get("DeckId")
        # Observed: "CreatedNew" for a new deck, "Cloned" for a copy of one and "Imported" for one
        # from a deck list (each with its own id and full contents), "Updated" for renames and
        # edits. Anything else is reported, not guessed at.
        if action not in ("Updated", "CreatedNew", "Cloned", "Imported") or not did or not isinstance(deck, dict):
            self.warnings.append(f"line {msg.line_no}: DeckUpsertDeckV3 action {action!r} not handled")
            return
        old = self.decks.get(did)
        self.deck_edits.append((at or msg.timestamp, did, old))
        self.decks[did] = Deck(did, summary.get("Name") or (old.name if old else ""),
                               summary.get("Description") or (old.description if old else ""),
                               _attrs(summary.get("Attributes")) or (old.attributes if old else {}),
                               _zones(deck), msg.line_no, _skins(deck))

    # -- inventory -------------------------------------------------------------------------

    def _apply_cosmetics(self, inv: dict, msg: Message) -> None:
        for ch in inv.get("Changes") or []:
            if isinstance(ch, dict) and ch.get("Source"):
                source = str(ch["Source"])
                if msg.name == "GraphProcessV2" and self._claiming:  # the reply to that claim: it names the achievement
                    source = "Achievement:" + self._claiming
                for key in _cosmetics(ch):
                    self.cosmetic_sources[key] = source
        cos = inv.get("Cosmetics")
        if not isinstance(cos, dict) or not all(k in cos for k in COSMETIC_KINDS):
            return  # only a full list can tell what is new
        snap = _cosmetics(cos)
        if not self.cosmetic_snapshots or self.cosmetic_snapshots[-1][1].keys() != snap.keys():
            self.cosmetic_snapshots.append((msg.timestamp.isoformat() if msg.timestamp else None, snap))

    def _apply_inventory(self, inv: dict, msg: Message) -> None:
        self._apply_cosmetics(inv, msg)
        seq = inv.get("SeqId")
        if not isinstance(seq, int):
            raise LogParseError(f"{msg.name} at line {msg.line_no}: InventoryInfo without SeqId")
        # Last in log order wins: SeqId may restart across sessions (unverified), so it is not
        # used for ordering.
        self.inventory = Inventory(
            seq_id=seq,
            line_no=msg.line_no,
            gold=inv.get("Gold", 0),
            gems=inv.get("Gems", 0),
            # Rare and mythic keys are absent when the count is zero.
            wildcards={v: inv.get(k, 0) for k, v in WILDCARD_KEYS.items()},
            vault_progress=inv.get("TotalVaultProgress", 0),
            wc_track_position=inv.get("WcTrackPosition", inv.get("wcTrackPosition", 0)),
            at=msg.timestamp,
            # Zero-valued keys are omitted (seen: a booster entry without "Count" after opening it).
            boosters=[{"CollationId": b.get("CollationId"), "SetCode": b.get("SetCode"), "Count": b.get("Count", 0)}
                      for b in inv.get("Boosters") or []],
        )
        for ch in inv.get("Changes") or []:
            # Dedup key: SeqId plus the change's full content. SeqId + SourceId is not unique:
            # an event's entry fee and its prize share both (verified on the sample).
            key = (seq, json.dumps(ch, sort_keys=True, separators=(",", ":")))
            if key in self._seen_changes:  # the same change logged twice
                continue
            self._seen_changes.add(key)
            src, sid = ch.get("Source") or "", ch.get("SourceId") or ""
            for g in ch.get("GrantedCards") or []:
                self.card_gains.append(CardGain(seq, src, sid, msg.line_no, msg.timestamp,
                                                g["GrpId"], g.get("CardAdded"), g.get("SetCode")))
            for st in ch.get("ArtStyles") or []:
                self.style_gains.append(StyleGain(seq, src, sid, msg.line_no, msg.timestamp,
                                                  str(st.get("Id")), st.get("ArtId"), st.get("Variant")))


def _attrs(attrs) -> dict[str, str]:
    return {a["name"]: a["value"] for a in attrs or [] if "name" in a}


def _zones(deck: dict) -> dict[str, dict[int, int]]:
    out: dict[str, dict[int, int]] = {}
    for z in ZONES:
        counts: dict[int, int] = {}
        for e in deck.get(z) or []:
            counts[e["cardId"]] = counts.get(e["cardId"], 0) + e["quantity"]
        out[z] = counts
    return out


def _skins(deck: dict) -> dict[int, str]:
    """The styles picked in a deck: CardSkins [{GrpId, CCV}] -> {GrpId: style code}."""
    return {int(s["GrpId"]): str(s["CCV"]) for s in deck.get("CardSkins") or []
            if isinstance(s, dict) and s.get("GrpId") and s.get("CCV")}


def parse_log(lines: Iterable[bytes], state: LogState | None = None) -> LogState:
    state = state or LogState()
    for msg in iter_messages(lines):
        state.apply(msg)
    return state


def parse_files(*paths: str | Path) -> LogState:
    """Parse logs oldest first (e.g. ``Player-prev.log`` then ``Player.log``) into one state."""
    state = LogState()
    for p in paths:
        parse_log(read_lines(p), state)
    return state
