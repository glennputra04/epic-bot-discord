"""Duplicate detection against the publication history: exact text, normalized text,
same event (discovery key), and word-overlap similarity."""

from __future__ import annotations

import datetime as dt
import re

STOP = {"the", "a", "an", "of", "on", "in", "is", "was", "and", "to", "by", "it", "its", "has", "for", "with", "as",
        "at", "from", "that", "this", "be", "are", "were", "according"}


def normalize(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]+", " ", text.lower())).strip()


def words(text: str) -> set[str]:
    return {w for w in normalize(text).split() if w not in STOP}


def similarity(a: str, b: str) -> float:
    wa, wb = words(a), words(b)
    return len(wa & wb) / len(wa | wb) if wa and wb else 0.0


def days_between(a: str, b: str) -> int:
    try:
        return abs((dt.date.fromisoformat(a[:10]) - dt.date.fromisoformat(b[:10])).days)
    except ValueError:
        return 10**6


def duplicate_reason(text: str, key: str | None, history: list[dict], today: str,
                     threshold: float = 0.6, repeat_after_days: int = 365) -> str | None:
    """Why ``text`` repeats something already published, or None."""
    norm = normalize(text)
    for past in history:
        old = past.get("fact", "")
        if old == text:
            return f"exact repeat of {past.get('date')}"
        if normalize(old) == norm:
            return f"same wording as {past.get('date')}"
        if key and past.get("discovery_key") == key and days_between(today, past.get("date", "")) < repeat_after_days:
            return f"same event as {past.get('date')}"
        if similarity(old, text) >= threshold:
            return f"too similar to {past.get('date')}"
    return None


def recent(history: list[dict], today: str, days: int) -> list[dict]:
    return [h for h in history if days_between(today, h.get("date", "")) <= days]
