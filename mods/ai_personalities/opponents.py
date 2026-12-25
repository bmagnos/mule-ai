"""How the personalities show on the opponent screen (scenes/opponents.py):
what each one does and a strength in stars - the one place for the opponents'
descriptions (the opponent screen shows the pointed one's in full under the
seats; the mods screen's opponent page shows them too).

The game offers four personalities (the rest of personalities/ is
"training_only": for the tools, see __init__.py). The stars come from the
league's measured results (docs/AI_LEAGUE.md, tools/league_results): 5 the
cunning computer's level and above - the Adaptive Champion (53% wins at
tables of strong computers, the cunning computer 47%) and the Neural
Champion, the strongest (v9: 86% wins on the neural evaluation's fresh
tables, mostly of strong computers, at Beginner, Standard and Tournament by
turns; 96-98% against three original computers); 3 the original computer. The spoiler and the helper do not play to win: a note instead of
stars. A personality not listed here (a new file in personalities/) shows
the first sentences of its own description and, if its file has one, its
"stars".
"""
from __future__ import annotations

# id: (stars, what it does) - the opponent screen shows the whole text under
# the pointed opponent (and the mods screen's opponent page), so each must fit
# DESCRIPTION_LINES lines of DESCRIPTION_WIDTH (tests/mods/test_opponent_choice.py)
FLAVOUR: dict[str, tuple[int, str]] = {
    "neural": (5, "The strongest opponent. A neural network makes every choice: land, each M.U.L.E., "
                  "soil samples, bids and trades. Wins 8 games in 10 against mixed computers, "
                  "more against weaker ones."),
    "adaptive": (5, "Bred against the best computers. Re-plans its whole farm every turn and switches "
                    "between energy, smithore and crystite as the game changes. Re-outfits M.U.L.E.s "
                    "when it pays."),
}
# the spoiler and the helper do not play to win: a note instead of stars
NOTES = {
    "spoiler": "Plays to wreck the colony, not to win: the colony usually fails.",
    "helper": "Plays to lift the colony, not to win: it rarely fails.",
    "colony": "A neural network trained with three copies of itself to make the colony as rich as it can.",
    "director": "One mind plays all its seats together for the richest colony: it corners smithore and "
                "trades inside the colony.",
}
NOTE_LINE = {"spoiler": "SINKS COLONY", "helper": "HELPS COLONY", "colony": "COLONY FIRST", "director": "RUNS COLONY"}      # (at most 12)
# the opponents that are not personalities (the screen's ORIGINAL, the
# cunning computer of mods/smart_ai, RANDOM)
ORIGINAL_TEXT = "The original game's computer player."
CUNNING_TEXT = ("Hand-built planner. Plans the farm with exact production math, watches shortages, "
                "times crystite sales, corners and squeezes. Wins about 9 games in 10 against the "
                "originals.")
RANDOM_TEXT = "A random personality for this seat."


def description(pid: str, data: dict | None = None) -> str:
    """What the screen says of opponent ``pid``: the text above, or (a
    personality not listed: a new file in personalities/) its file's
    "description", shortened to its first sentences."""
    if pid in NOTES:
        return NOTES[pid]
    if pid in FLAVOUR:
        return FLAVOUR[pid][1]
    return {"original": ORIGINAL_TEXT, "cunning": CUNNING_TEXT, "random": RANDOM_TEXT}.get(pid) \
        or first_sentences((data or {}).get("description", ""))


def first_sentences(text: str, limit: int = 160) -> str:
    """As many whole sentences of ``text`` as fit ``limit`` characters (at
    least the first)."""
    text = " ".join((text or "").split())
    out = first_sentence(text)
    while len(out) < len(text):
        more = first_sentence(text[len(out):].lstrip())
        if len(out) + 1 + len(more) > limit:
            break
        out = f"{out} {more}"
    return out


def first_sentence(text: str) -> str:
    text = (text or "").strip()
    end = text.find(". ")
    return text if end < 0 else text[:end + 1]
