"""Demonlist Ordering (no Discord code, so it's easy to test).

Every 12-hour round shows five random demons from the AREDL main list, labelled A–E.
Players send the labels from hardest to easiest (lowest list position first), e.g.
``C A E B D``. Each player gets a few tries per round and everyone can solve it; guesses
are deleted from chat so nobody can copy them.

Rounds start at 06:00 and 18:00 UTC, offset from the hangman's 00:00 and 12:00.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import random
import re
from dataclasses import dataclass

import aredl_rng

ROUND_HOURS = 12
OFFSET_HOURS = 6          # rounds start at 06:00 and 18:00 UTC
COUNT = 5                 # demons per round
LABELS = "ABCDE"
TRIES = 3                 # guesses per player per round
MAX_MESSAGES = 50         # board message ids remembered per guild (for replies)

# Guess outcomes
INVALID = "invalid"       # not an ordering of A–E
DONE = "done"             # this player already solved it
OUT = "out"               # this player has no tries left
WRONG = "wrong"           # one try used
CORRECT = "correct"


# --------------------------------------------------------------------------- #
# Rounds (UTC, system clock)
# --------------------------------------------------------------------------- #
def _utc(now: dt.datetime | None) -> dt.datetime:
    return now.astimezone(dt.timezone.utc) if now is not None else dt.datetime.now(dt.timezone.utc)


def round_start(now: dt.datetime | None = None) -> dt.datetime:
    """When the current round began (the latest 06:00 or 18:00 UTC)."""
    shifted = _utc(now) - dt.timedelta(hours=OFFSET_HOURS)
    start = shifted.replace(hour=shifted.hour - shifted.hour % ROUND_HOURS, minute=0, second=0, microsecond=0)
    return start + dt.timedelta(hours=OFFSET_HOURS)


def round_key(start: dt.datetime) -> str:
    return f"{start:%Y-%m-%d %H:%M}"


def current_round(now: dt.datetime | None = None) -> str:
    return round_key(round_start(now))


def previous_round(now: dt.datetime | None = None) -> str:
    return round_key(round_start(now) - dt.timedelta(hours=ROUND_HOURS))


def next_reset(now: dt.datetime | None = None) -> dt.datetime:
    return round_start(now) + dt.timedelta(hours=ROUND_HOURS)


def post_times() -> list[dt.time]:
    """The times the round post goes out (30 s after each start, so the round has rolled over)."""
    return [dt.time(hour=h, minute=0, second=30, tzinfo=dt.timezone.utc)
            for h in range(OFFSET_HOURS % ROUND_HOURS, 24, ROUND_HOURS)]


# --------------------------------------------------------------------------- #
# Picking the demons
# --------------------------------------------------------------------------- #
def snapshot(level: dict) -> dict:
    return {
        "id": level["id"],
        "name": level["name"],
        "position": level["position"],
        "level_id": level.get("level_id"),
        "two_player": bool(level.get("two_player")),
        "tags": [t for t in (level.get("tags") or []) if isinstance(t, str)],
    }


def answer(levels: list[dict]) -> str:
    """The labels from hardest (best position) to easiest, e.g. ``CAEBD``."""
    order = sorted(range(len(levels)), key=lambda i: levels[i]["position"])
    return "".join(LABELS[i] for i in order)


def pick_levels(key: str, levels: list[dict]) -> list[dict]:
    """Same round = same five demons in the same shown order, whatever order the API uses."""
    pool = sorted(aredl_rng.spawnable(levels), key=lambda lv: lv["id"])
    if len(pool) < COUNT:
        return []
    rng = random.Random(int(hashlib.sha256(f"ordering:{key}".encode()).hexdigest(), 16))
    chosen = rng.sample(pool, COUNT)  # sample order is already shuffled
    while answer(chosen) == LABELS:   # never show them already in order
        rng.shuffle(chosen)
    return [snapshot(lv) for lv in chosen]


def ensure_round(data: dict, key: str, levels: list[dict] | None) -> bool:
    """Start round ``key`` in ``data`` (storage's "ordering" dict) if it isn't already.
    Returns True when ``data`` changed. With no levels the old state is left untouched."""
    if data.get("round") == key:
        return False
    picked = pick_levels(key, levels or [])
    if not picked:
        return False
    if data.get("levels"):
        data["previous"] = {"round": data.get("round"), "levels": data["levels"]}
    data["round"] = key
    data["levels"] = picked
    data["guilds"] = {}
    return True


def current(data: dict, key: str) -> bool:
    return data.get("round") == key and bool(data.get("levels"))


# --------------------------------------------------------------------------- #
# Guesses
# --------------------------------------------------------------------------- #
def parse(text: str) -> str | None:
    """``c, a > e b-d`` -> ``CAEBD``; None unless it's each of A–E exactly once."""
    letters = re.sub(r"[\s,>\-|/.→]+", "", text.replace("||", "")).upper()
    if len(letters) == COUNT and sorted(letters) == sorted(LABELS):
        return letters
    return None


def right_spots(guess: str, solution: str) -> int:
    return sum(g == s for g, s in zip(guess, solution))


@dataclass
class GuessResult:
    outcome: str
    tries_left: int = TRIES
    spots: int = 0      # demons in the right place (wrong guesses only)
    attempt: int = 0    # which try solved it (correct guesses only)


class Board:
    """One guild's progress on the current round. ``state`` is the stored dict, mutated in place."""

    def __init__(self, levels: list[dict], state: dict):
        self.levels = levels
        self.state = state
        state.setdefault("players", {})
        state.setdefault("messages", [])
        state.setdefault("channels", [])

    @property
    def solution(self) -> str:
        return answer(self.levels)

    def player(self, user_id: int) -> dict:
        return self.state["players"].get(str(user_id), {"tries": 0, "solved": False})

    def tries_left(self, user_id: int) -> int:
        return max(0, TRIES - self.player(user_id)["tries"])

    def solvers(self) -> list[int]:
        return [int(uid) for uid, p in self.state["players"].items() if p.get("solved")]

    def remember_message(self, message_id: int, channel_id: int) -> None:
        self.state["messages"] = (self.state["messages"] + [message_id])[-MAX_MESSAGES:]
        if channel_id not in self.state["channels"]:
            self.state["channels"].append(channel_id)

    def guess(self, user_id: int, text: str) -> GuessResult:
        order = parse(text)
        player = self.player(user_id)
        if order is None:
            return GuessResult(INVALID, self.tries_left(user_id))
        if player["solved"]:
            return GuessResult(DONE, self.tries_left(user_id))
        if player["tries"] >= TRIES:
            return GuessResult(OUT, 0)
        player = self.state["players"].setdefault(str(user_id), {"tries": 0, "solved": False})
        player["tries"] += 1
        if order == self.solution:
            player["solved"] = True
            return GuessResult(CORRECT, self.tries_left(user_id), COUNT, player["tries"])
        return GuessResult(WRONG, self.tries_left(user_id), right_spots(order, self.solution))


def board_for(data: dict, guild_id: int) -> Board:
    return Board(data["levels"], data["guilds"].setdefault(str(guild_id), {}))
