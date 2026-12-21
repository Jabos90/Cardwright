"""Booster CollationIds Arena uses, with their sets: the ones known when Cardwright was built.

Arena names a pack type's set only in the log's inventory at login, so a pack bought and opened
within one session would otherwise be unknown until its cards give it away (History learns it then,
history.learn_collations). These are shipped so every copy of Cardwright knows them from the start;
what the log or an opening says still wins.
"""

KNOWN: dict[str, str] = {
    "100009": "GRN",  # learned from an opening, 2026-12-20
    "100027": "NEO",
    "100040": "WOE",  # learned from an opening, 2026-12-21
    "100055": "EOE",
    "100058": "ECL",
    "100063": "FRA",
    "100064": "TRK",
}
