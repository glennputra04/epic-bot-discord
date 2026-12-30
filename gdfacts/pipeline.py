"""Daily GD Facts: collect -> discover -> retrieve -> generate -> verify -> dedupe -> pick ONE."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from pathlib import Path

from . import discovery as disc
from . import duplicates, generation, retrieval, sources, store, verification

log = logging.getLogger(__name__)

CONFIG_FILE = Path(__file__).with_name("categories.json")
_lock = asyncio.Lock()


def load_config() -> dict:
    try:
        cfg = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        log.error("Can't read %s (%s); using no categories", CONFIG_FILE, exc)
        cfg = {}
    cfg.setdefault("categories", [])
    cfg.setdefault("scoring", {"accuracy": 0.4, "interest": 0.25, "novelty": 0.15, "diversity": 0.1, "clarity": 0.1})
    cfg.setdefault("selection", {})
    return cfg


def daily_file() -> Path:
    return store.path("facts", "daily_fact.json")


def history_file() -> Path:
    return store.path("facts", "published_history.json")


def today_fact(day: str) -> dict | None:
    fact = store.load(daily_file(), {})
    return fact if fact.get("date") == day else None


def score(d: dict, cfg: dict, history: list[dict], day: str) -> float:
    sel, w = cfg["selection"], cfg["scoring"]
    cat = {c["id"]: c for c in cfg["categories"]}[d["category"]]
    accuracy = 0.7 + (0.3 if len(d["sources"]) >= 2 else 0) - (0.2 if d["kind"] == "wiki_lead" else 0)
    interest = d["interest"] * float(cat.get("weight", 1.0))
    recent_entities = {e.lower() for h in duplicates.recent(history, day, sel.get("entity_cooldown_days", 30))
                       for e in h.get("entities", [])}
    novelty = 0.0 if {e.lower() for e in d["entities"]} & recent_entities else 1.0
    recent_cats = {h.get("category") for h in duplicates.recent(history, day, sel.get("category_cooldown_days", 7))}
    diversity = 0.2 if d["category"] in recent_cats else 1.0
    clarity = 1.0 if len(d["claim"]) <= 200 else 0.7 if len(d["claim"]) <= 300 else 0.4
    jitter = int(hashlib.sha256(f"{day}:{d['key']}".encode()).hexdigest(), 16) % 1000 / 20000  # stable tie-breaker
    return (w["accuracy"] * accuracy + w["interest"] * interest + w["novelty"] * novelty
            + w["diversity"] * diversity + w["clarity"] * clarity + jitter)


def eligible(discoveries: list[dict], cfg: dict, history: list[dict], day: str) -> tuple[list[dict], dict]:
    enabled = {c["id"] for c in cfg["categories"] if c.get("enabled", True)}
    sel = cfg["selection"]
    keep, skipped = [], {}
    for d in discoveries:
        if d["category"] not in enabled:
            skipped[d["key"]] = f"category {d['category']} is unknown or disabled"
        elif d.get("needs_corroboration"):
            skipped[d["key"]] = "needs a second source"
        elif duplicates.days_between(day, d["as_of"]) > sel.get("max_source_age_days", 14):
            skipped[d["key"]] = "source data too old"
        elif reason := duplicates.duplicate_reason(d["claim"], d["key"], history, day, sel.get("similarity_threshold", 0.6),
                                                   sel.get("repeat_after_days", 365)):
            skipped[d["key"]] = reason
        else:
            keep.append(d)
    keep.sort(key=lambda d: score(d, cfg, history, day), reverse=True)
    return keep, skipped


def as_fact(d: dict, title: str, text: str, day: str, extra_evidence: list[dict]) -> dict:
    evidence = (d["evidence"] + extra_evidence)[:6]  # what's saved and shown; verification uses all of it
    return {
        "date": day, "title": title, "fact": text, "category": d["category"], "subcategory": d.get("subcategory"),
        "tags": d["tags"], "source_urls": list(dict.fromkeys(e["url"] for e in evidence)),
        "evidence": [e["text"][:300] for e in evidence], "fact_as_of": d["as_of"],
    }


def context_for(d: dict, index: retrieval.Index) -> list[dict]:
    """Retrieved documents about the same subject (title or entity match) from the cached sources."""
    found = index.search(" ".join(d["entities"]) + " " + d["claim"], k=8)
    subject = {e.lower() for e in d["entities"]}
    used = set(d["source_urls"])
    return [doc for doc in found if doc["url"] not in used
            and (doc["title"].lower() in subject or subject & {e.lower() for e in doc["entities"]})][:3]


async def run(day: str, force: bool = False, offline: bool = False) -> dict | None:
    """Make (or return) ``day``'s fact. Returns None when nothing reliable is available;
    the previous daily_fact.json is kept in that case."""
    async with _lock:
        if not force and (existing := today_fact(day)):
            return existing
        cfg = load_config()
        sel = cfg["selection"]
        names = {c["id"]: c["name"] for c in cfg["categories"]}
        payloads = sources.load_cached() if offline else await sources.refresh_all(cfg)
        for name, p in payloads.items():
            log.info("Source %s: %s%s", name, "ok" if p.get("ok") else "unavailable",
                     f" ({p.get('error')})" if p.get("error") else "")
        docs = retrieval.build_documents(payloads)
        index = retrieval.Index(docs)
        known_urls = {doc["url"] for doc in docs}

        found = disc.discover_all(payloads, cfg, day, docs)
        for d in found:
            known_urls.update(d["source_urls"])  # URLs built from fetched data
        history = store.load(history_file(), [])
        ranked, skipped = eligible(found, cfg, history, day)
        log.info("Discoveries: %d found, %d eligible", len(found), len(ranked))

        report: dict = {"date": day, "discoveries": len(found), "eligible": len(ranked), "skipped": len(skipped),
                        "llm": generation.enabled(), "tried": []}
        chosen: tuple[dict, dict, str] | None = None
        categories = set(names)
        max_age = sel.get("max_source_age_days", 14)

        def check(d: dict, title: str, text: str, extra: list[dict]) -> tuple[dict, list[str]]:
            fact = as_fact(d, title, text, day, extra)
            problems = verification.verify(fact, {**d, "evidence": d["evidence"] + extra,
                                                  "source_urls": fact["source_urls"]}, categories, max_age, known_urls)
            if not problems and (dup := duplicates.duplicate_reason(text, d["key"], history, day,
                                                                     sel.get("similarity_threshold", 0.6),
                                                                     sel.get("repeat_after_days", 365))):
                problems = [dup]
            return fact, problems

        for d in ranked[: sel.get("candidates_to_try", 3)]:
            context = context_for(d, index)
            extra = [{"source": c["source"], "url": c["url"], "text": c["text"]} for c in context]
            attempt = {"key": d["key"], "candidates": []}
            for cand in await generation.generate(d, context, sel.get("llm_alternatives", 2)):
                fact, problems = check(d, cand["title"], cand["fact"], extra)
                attempt["candidates"].append({"fact": cand["fact"], "problems": problems})
                if not problems:
                    chosen = (fact, d, "llm")
                    break
            report["tried"].append(attempt)
            if chosen:
                break

        if not chosen:  # fall back to the plain template sentence of an unused, verified discovery
            for d in ranked[:40]:
                fact, problems = check(d, names.get(d["category"], "Geometry Dash fact"), d["claim"], [])
                if not problems:
                    chosen = (fact, d, "template")
                    break
                report["tried"].append({"key": d["key"], "template_problems": problems})

        store.save(store.path("facts", "last_run.json"), report)
        if not chosen:
            log.error("No reliable GD fact for %s; keeping the previous daily fact", day)
            return None

        fact, d, method = chosen
        store.save(daily_file(), fact)
        history.append({**fact, "discovery_key": d["key"], "entities": d["entities"], "method": method})
        store.save(history_file(), history)
        log.info("GD fact for %s (%s, %s): %s", day, d["category"], method, fact["fact"])
        return fact
