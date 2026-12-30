"""Deterministic fact checks. The LLM never verifies its own output: every number, date,
name and strong word in a fact must be backed by the discovery's evidence."""

from __future__ import annotations

import datetime as dt
import re

from .discovery import MONTHS, SUPERLATIVES

REQUIRED = {"date": str, "title": str, "fact": str, "category": str, "subcategory": (str, type(None)),
            "tags": list, "source_urls": list, "evidence": list, "fact_as_of": str}
WORD_NUMBERS = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
                "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
                "twenty": 20, "hundred": 100, "thousand": 1000}
# Capitalized words that are fine without evidence (sentence starters, common GD words).
COMMON = {"the", "a", "an", "in", "on", "it", "its", "this", "that", "these", "those", "of", "and", "but", "with",
          "only", "both", "all", "every", "according", "geometry", "dash", "gd", "demon", "demons", "extreme", "list",
          "demonlist", "pointercrate", "aredl", "all rated extreme demons list", "gdhistory", "gdbrowser", "wiki",
          "newgrounds", "edel", "gddl", "nlw", "weekly", "daily", "level", "levels", "id", "players", "player", "did",
          "you", "know", "fun", "fact", "today", "now", "currently", "here", "while", "despite", "even", "since",
          "after", "before", "when", "as", "at", "by", "for", "from", "to", "who", "which", "what", "there", "they",
          "he", "she", "his", "her", "their", "one", "two", "three", "four", "five", "if", "so", "not", "no", "yes",
          "rated", "all", "tier", "top", "update", "version", "official", "of"} | {m.lower() for m in MONTHS}


def norm(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9#%.]+", " ", text.lower())).strip()


def numbers_in(text: str) -> set[str]:
    """Numbers as normalized strings: ``1,234`` -> ``1234``, ``#5`` -> ``5``, ``76%`` -> ``76``, ``2.2`` stays."""
    out = set()
    for raw in re.findall(r"\d[\d,]*(?:\.\d+)?", text):
        n = raw.replace(",", "").rstrip(".")
        out.add(n)
        if "." in n:
            out.add(n.rstrip("0").rstrip("."))
    for word in re.findall(r"[a-z]+", text.lower()):
        if word in WORD_NUMBERS:
            out.add(str(WORD_NUMBERS[word]))
    return out


def _evidence_numbers(text: str) -> set[str]:
    nums = numbers_in(text)
    # ISO dates give their parts too (2015-08-12 -> 2015, 8, 12).
    for y, m, d in re.findall(r"(\d{4})-(\d{2})-(\d{2})", text):
        nums |= {y, str(int(m)), str(int(d))}
    for n in list(nums):
        if "." in n:  # 7.25 -> rounding like 7.3 / 7 is still the same value
            try:
                v = float(n)
                nums |= {f"{v:.1f}", str(round(v))}
            except ValueError:
                pass
    return nums


def dates_in(text: str) -> list[tuple[int, int, int | None]]:
    """(year, month, day|None) for dates like 'August 12, 2015', '12 August 2015', 'August 2015', '2015-08-12'."""
    month_re = "|".join(MONTHS)
    out = []
    for m, d, y in re.findall(rf"\b({month_re}) (\d{{1,2}}),? (\d{{4}})", text):
        out.append((int(y), MONTHS.index(m) + 1, int(d)))
    for d, m, y in re.findall(rf"\b(\d{{1,2}}) ({month_re}),? (\d{{4}})", text):
        out.append((int(y), MONTHS.index(m) + 1, int(d)))
    for m, y in re.findall(rf"\b({month_re}),? (\d{{4}})\b", text):
        if not any(o[:2] == (int(y), MONTHS.index(m) + 1) for o in out):
            out.append((int(y), MONTHS.index(m) + 1, None))
    for y, m, d in re.findall(r"\b(\d{4})-(\d{2})-(\d{2})\b", text):
        out.append((int(y), int(m), int(d)))
    return out


def proper_names(text: str) -> set[str]:
    """Capitalized words/phrases that aren't sentence starters or common words."""
    names = set()
    for sentence in re.split(r"(?<=[.!?])\s+", text):
        words = re.findall(r"[\w\[\]'’\-]+", sentence)
        for i, w in enumerate(words):
            if i == 0 or not w[:1].isupper() or w.lower().strip("'’") in COMMON:
                continue
            names.add(re.sub(r"['’]s$", "", w.strip("'’")))
    return names


def check_schema(fact: dict, categories: set[str]) -> list[str]:
    problems = []
    for key, kind in REQUIRED.items():
        if key not in fact:
            problems.append(f"missing field {key}")
        elif not isinstance(fact[key], kind):
            problems.append(f"field {key} has the wrong type")
    if problems:
        return problems
    for key in ("date", "fact_as_of"):
        try:
            dt.date.fromisoformat(fact[key])
        except ValueError:
            problems.append(f"{key} is not YYYY-MM-DD")
    if fact["category"] not in categories:
        problems.append(f"unknown category {fact['category']}")
    if not fact["fact"].strip() or not fact["title"].strip():
        problems.append("empty title or fact")
    if len(fact["title"]) > 90:
        problems.append("title too long")
    sentences = [s for s in re.split(r"(?<=[.!?])\s+", fact["fact"].strip()) if s]
    if not 1 <= len(sentences) <= 3:
        problems.append(f"fact has {len(sentences)} sentences (1-3 allowed)")
    if len(fact["fact"]) > 420:
        problems.append("fact too long")
    if not fact["source_urls"] or not all(isinstance(u, str) and u.startswith("https://") for u in fact["source_urls"]):
        problems.append("source_urls must be https URLs")
    if not fact["evidence"] or not all(isinstance(e, str) and e.strip() for e in fact["evidence"]):
        problems.append("evidence must be non-empty strings")
    if not all(isinstance(t, str) for t in fact["tags"]):
        problems.append("tags must be strings")
    return problems


def check_against_evidence(text: str, discovery: dict, max_age_days: int, today: str) -> list[str]:
    """Does the evidence support every specific part of ``text``?"""
    problems = []
    support = " ".join([discovery["claim"], *(e["text"] for e in discovery["evidence"])])
    support_norm = norm(support)

    if not discovery["evidence"] or not discovery["source_urls"]:
        problems.append("discovery has no evidence or sources")
    if discovery.get("needs_corroboration"):
        problems.append("historical/superlative claim without a second source")

    missing = sorted(numbers_in(text) - _evidence_numbers(support))
    if missing:
        problems.append(f"numbers not in evidence: {', '.join(missing)}")

    ev_dates = dates_in(support)
    for y, m, d in dates_in(text):
        if not any(ey == y and em == m and (d is None or ed is None or ed == d) for ey, em, ed in ev_dates):
            problems.append(f"date {y}-{m:02d}" + (f"-{d:02d}" if d else "") + " not in evidence")

    unknown = sorted(n for n in proper_names(text) if norm(n) and norm(n) not in support_norm)
    if unknown:
        problems.append(f"names not in evidence: {', '.join(unknown)}")
    if discovery["entities"] and not any(norm(e) in norm(text) for e in discovery["entities"]):
        problems.append("fact doesn't mention the discovery's subject")

    strong = {w.lower() for w in SUPERLATIVES.findall(text)} - {w.lower() for w in SUPERLATIVES.findall(support)}
    if strong:
        problems.append(f"unsupported strong words: {', '.join(sorted(strong))}")

    try:
        age = (dt.date.fromisoformat(today) - dt.date.fromisoformat(discovery["as_of"][:10])).days
        if age > max_age_days:
            problems.append(f"source data is {age} days old")
    except ValueError:
        problems.append("unknown data date")
    return problems


def verify(fact: dict, discovery: dict, categories: set[str], max_age_days: int, known_urls: set[str]) -> list[str]:
    """Every problem found; an empty list means the fact may be published."""
    problems = check_schema(fact, categories)
    if problems:
        return problems
    unknown_urls = [u for u in fact["source_urls"] if u not in known_urls or u not in discovery["source_urls"]]
    if unknown_urls:
        problems.append(f"source URLs not from fetched data: {', '.join(unknown_urls)}")
    problems += check_against_evidence(fact["fact"], discovery, max_age_days, fact["date"])
    problems += [f"title: {p}" for p in check_against_evidence(fact["title"], {**discovery, "entities": []},
                                                                 max_age_days, fact["date"]) if p.startswith("numbers")]
    return problems
