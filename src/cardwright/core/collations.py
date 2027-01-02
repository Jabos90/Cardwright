"""Booster CollationIds Arena uses, with their sets: the ones known when Cardwright was built.

Arena names a pack type's set only in the log's inventory at login, so a pack bought and opened
within one session would otherwise be unknown until its cards give it away (History learns it then,
history.learn_collations). These are shipped so every copy of Cardwright knows them from the start;
what the log or an opening says still wins.
"""

KNOWN: dict[str, str] = {
    "100005": "XLN",  # learned from an opening, 2027-01-02
    "100007": "DAR",
    "100009": "GRN",  # learned from an opening, 2026-12-20
    "100027": "NEO",
    "100040": "WOE",  # learned from an opening, 2026-12-21
    "100041": "LCI",  # named by the user from Arena, 2026-12-23
    "100043": "MKM",  # learned from an opening, 2026-12-23
    "100044": "OTJ",  # learned from an opening, 2026-12-27
    "100046": "BLB",  # learned from an opening, 2026-12-24
    "100048": "FDN",  # learned from an opening, 2026-12-26
    "100052": "DFT",  # learned from an opening, 2026-12-27
    "100053": "TDM",  # learned from an opening, 2026-12-29
    "100055": "EOE",
    "100058": "ECL",
    "100060": "SOS",  # learned from an opening, 2026-12-25
    "100063": "FRA",
    "100064": "TRK",
}

# A Golden Pack is of no set: "6 rares, each with a normal chance to upgrade to mythic rare" (Arena's
# own text), from any set. FIXED wins over everything else: 1.1.1 and older could learn a set for it.
GOLDEN = "GOLDEN"
GOLDEN_CARDS = 6
FIXED: dict[str, str] = {
    "900980": GOLDEN,  # an opening, 2026-12-23
}
