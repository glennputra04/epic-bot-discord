"""Deterministic fact discovery from the cached source data.

Every discovery carries a plain, accurate ``claim`` written from the data (used as-is if the
LLM is unavailable), the ``evidence`` lines and URLs that support it, and an ``interest``
score. The LLM only rewrites claims; it never decides what is true.
"""

from __future__ import annotations

import datetime as dt
import logging
import re
from collections import Counter, defaultdict
from typing import Callable

from . import sources as src
from . import store

log = logging.getLogger(__name__)

SUPERLATIVES = re.compile(r"\b(first|only|oldest|newest|last|most|least|never|hardest|easiest|longest|shortest|"
                          r"biggest|largest|smallest|highest|lowest|fastest|youngest|record)\b", re.I)
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December"]


def human_date(iso: str) -> str:
    d = dt.date.fromisoformat(iso[:10])
    return f"{MONTHS[d.month - 1]} {d.day}, {d.year}"


def listing(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + f" and {names[-1]}"


def ev(source: str, url: str, text: str) -> dict:
    return {"source": source, "url": url, "text": text}


def make(kind: str, entities: list[str], category: str, claim: str, evidence: list[dict], interest: float,
         as_of: str | None, subcategory: str | None = None, tags: list[str] | None = None,
         needs_corroboration: bool = False) -> dict:
    entities = [e for e in entities if e]
    return {
        "key": f"{kind}:" + "|".join(sorted(e.lower() for e in entities)),
        "kind": kind, "category": category, "subcategory": subcategory, "tags": tags or [],
        "entities": entities, "claim": claim, "evidence": evidence,
        "source_urls": list(dict.fromkeys(e["url"] for e in evidence)),
        "sources": sorted({e["source"] for e in evidence}),
        "interest": round(min(1.0, max(0.0, interest)), 3),
        "as_of": (as_of or src.now_iso())[:10], "needs_corroboration": needs_corroboration,
    }


# --------------------------------------------------------------------------- #
# Pointercrate
# --------------------------------------------------------------------------- #
def pointercrate(payload: dict) -> list[dict]:
    data, as_of = payload.get("data") or {}, payload.get("fetched_at")
    demons = [d for d in data.get("demons", []) if isinstance(d.get("position"), int)]
    top150 = [d for d in demons if d["position"] <= 150]
    out: list[dict] = []

    def line(d: dict, role: str = "") -> dict:
        text = f"{d['name']} is #{d['position']} on the Pointercrate Demonlist."
        if role == "verifier":
            text += f" It was verified by {d['verifier']}."
        elif role == "publisher":
            text += f" It was published by {d['publisher']}."
        elif role == "both":
            text += f" It was published and verified by {d['verifier']}."
        return ev("pointercrate", src.pc_demon_url(d["id"]), text)

    for role, cat, sub, verb in (("verifier", "verifiers", "multiple_verifications", "verified"),
                                 ("publisher", "famous_creators", None, "published")):
        groups: dict[str, list[dict]] = defaultdict(list)
        for d in top150:
            if d.get(role):
                groups[d[role]].append(d)
        for person, items in groups.items():
            if len(items) < 3:
                continue
            items.sort(key=lambda d: d["position"])
            names = [f"{d['name']} (#{d['position']})" for d in items[:3]]
            claim = (f"{person} {verb} {len(items)} of the top 150 demons on the Pointercrate Demonlist, "
                     f"including {listing(names)}.")
            out.append(make(f"pc_{role}_multi", [person], cat, claim, [line(d, role) for d in items], 0.45 + 0.05 * len(items),
                            as_of, sub, ["demonlist", "pointercrate"]))

    both = defaultdict(list)
    for d in [d for d in demons if d["position"] <= 75]:
        if d.get("verifier") and d.get("verifier") == d.get("publisher"):
            both[d["verifier"]].append(d)
    for person, items in both.items():
        if len(items) >= 2:
            names = [f"{d['name']} (#{d['position']})" for d in items[:3]]
            claim = f"{person} both published and verified {len(items)} demons in the Pointercrate Demonlist top 75: {listing(names)}."
            out.append(make("pc_self_verified", [person], "hidden_connections", claim, [line(d, "both") for d in items],
                            0.55, as_of, None, ["demonlist", "verifiers"]))

    main = [d for d in demons if d["position"] <= 75 and isinstance(d.get("requirement"), int)]
    if main:
        d = min(main, key=lambda d: (d["requirement"], d["position"]))
        text = f"{d['name']} is #{d['position']} on the Pointercrate Demonlist. Pointercrate accepts records from {d['requirement']}% on it."
        claim = (f"Pointercrate accepts progress records on {d['name']} (#{d['position']}) from just {d['requirement']}%, "
                 "the lowest record requirement in the Demonlist top 75.")
        lows = [ev("pointercrate", src.pc_demon_url(x["id"]),
                   f"{x['name']} (#{x['position']}) accepts records from {x['requirement']}%.") for x in main]
        out.append(make("pc_lowest_requirement", [d["name"]], "completion_records", claim,
                        [ev("pointercrate", src.pc_demon_url(d["id"]), text), *lows[:10]], 0.45, as_of, None, ["demonlist"]))

    details = data.get("details", {})
    with_creators = [(d, details[str(d["id"])]) for d in demons if str(d["id"]) in details and details[str(d["id"])].get("creators")]
    for d, det in sorted(with_creators, key=lambda x: -len(x[1]["creators"]))[:3]:
        n = len(det["creators"])
        if n < 5:
            continue
        claim = f"{d['name']}, currently #{d['position']} on the Pointercrate Demonlist, has {n} credited creators."
        text = f"{d['name']} is #{d['position']} on the Pointercrate Demonlist. Pointercrate lists {n} creators: {', '.join(det['creators'])}."
        out.append(make("pc_collab", [d["name"]], "collaborations", claim,
                        [ev("pointercrate", src.pc_demon_url(d["id"]), text)], 0.4 + 0.01 * n, det.get("fetched_at"),
                        "creator_counts", ["collab"]))

    for d in demons:
        det = details.get(str(d["id"]))
        if not det or "victors" not in det or d["position"] > 25:
            continue
        n = len(det["victors"])
        if n > 5:
            continue
        text = (f"{d['name']} is #{d['position']} on the Pointercrate Demonlist. It was verified by {d.get('verifier')}. "
                f"Pointercrate lists {n} approved 100% records" + (f": {', '.join(det['victors'])}." if n else "."))
        if n == 0:
            claim = (f"{d['name']} is #{d['position']} on the Pointercrate Demonlist, and Pointercrate lists no approved "
                     f"100% records on it yet besides its verification by {d.get('verifier')}.")
        else:
            claim = (f"Only {n} approved 100% record{'s appear' if n != 1 else ' appears'} on Pointercrate for "
                     f"{d['name']} (#{d['position']}): {listing(det['victors'])}.")
        out.append(make("pc_few_victors", [d["name"]], "first_victors", claim,
                        [ev("pointercrate", src.pc_demon_url(d["id"]), text)], 0.6 + (0.1 if n <= 2 else 0),
                        det.get("fetched_at"), None, ["demonlist", "victors"]))

    pdet = data.get("player_details", {})
    for p in data.get("players", [])[:5]:
        det = pdet.get(str(p["id"]))
        if not det or not det.get("completions") or not det.get("hardest"):
            continue
        h = det["hardest"]
        claim = (f"{p['name']}, #{p['rank']} on Pointercrate's player ranking, has {det['completions']} approved 100% records "
                 f"on the list, the highest-placed being {h['name']} (#{h['position']}).")
        text = (f"{p['name']} is ranked #{p['rank']} on the Pointercrate player ranking. Pointercrate lists "
                f"{det['completions']} approved 100% records; the highest-placed is {h['name']} (#{h['position']}).")
        out.append(make("pc_top_player", [p["name"]], "top_players", claim,
                        [ev("pointercrate", src.pc_player_url(p["id"]), text)], 0.5, det.get("fetched_at"), None, ["players"]))

    nations = data.get("nations", [])
    if len(nations) >= 3:
        top = [n["nation"] for n in nations[:3]]
        claim = f"{top[0]} tops Pointercrate's nation ranking, followed by {top[1]} and {top[2]}."
        text = "Pointercrate nation ranking: " + "; ".join(f"#{n['rank']} {n['nation']}" for n in nations[:5]) + "."
        out.append(make("pc_nations", top[:1], "community_records", claim,
                        [ev("pointercrate", f"{src.PC}/api/v1/nationalities/ranking/", text)], 0.3, as_of, None, ["nations"]))
    return out


# --------------------------------------------------------------------------- #
# AREDL
# --------------------------------------------------------------------------- #
def aredl(payload: dict) -> list[dict]:
    data, as_of = payload.get("data") or {}, payload.get("fetched_at")
    levels = [lv for lv in data.get("levels", []) if isinstance(lv.get("position"), int) and lv.get("status") == "MainList"]
    tags = data.get("tags", {})
    out: list[dict] = []

    def line(lv: dict, extra: str = "") -> dict:
        return ev("aredl", src.aredl_level_url(lv["id"]), f"{lv['name']} is #{lv['position']} on AREDL.{(' ' + extra) if extra else ''}")

    top100 = [lv for lv in levels if lv["position"] <= 100]
    counts = Counter(t for lv in top100 for t in lv.get("tags", []) if t in tags)
    if len(top100) == 100 and counts:
        common = [t for t, _ in counts.most_common(3)]
        rare = [t for t, c in counts.items() if c <= 3 and tags[t].get("category") in ("Gameplay", "Gamemode")]
        for t in common + rare[:2]:
            n, name = counts[t], tags[t]["name"]
            items = [lv for lv in top100 if t in lv.get("tags", [])]
            claim = (f"{'Only ' if n <= 3 else ''}{n} of the top 100 levels on the All Rated Extreme Demons List (AREDL) "
                     f"are tagged \"{name}\".")
            out.append(make("aredl_tag_share", [name], "rarest_things" if n <= 3 else "level_difficulty", claim,
                            [ev("aredl", f"{src.AREDL}/levels", f"{n} of the top 100 AREDL levels have the tag {name}."),
                             *[line(lv, f"It is tagged {name}.") for lv in items[:5]]],
                            0.35 if n > 3 else 0.5, as_of, None, ["aredl", name.lower()]))

    rated = [lv for lv in levels if lv["position"] <= 150 and isinstance(lv.get("edel_enjoyment"), (int, float))]
    if len(rated) >= 20:
        for pick, word in ((max(rated, key=lambda lv: lv["edel_enjoyment"]), "highest"),
                           (min(rated, key=lambda lv: lv["edel_enjoyment"]), "lowest")):
            score = f"{pick['edel_enjoyment']:.2f}"
            claim = (f"{pick['name']} (#{pick['position']} on AREDL) has the {word} EDEL enjoyment rating in the AREDL "
                     f"top 150, at {score}.")
            evid = [line(pick, f"EDEL enjoyment rating: {score}."),
                    ev("aredl", f"{src.AREDL}/levels", f"{len(rated)} of the AREDL top 150 have an EDEL enjoyment rating; "
                       f"the {word} is {pick['name']} at {score}.")]
            out.append(make("aredl_enjoyment", [pick["name"]], "extreme_demons", claim, evid, 0.5, as_of, None, ["enjoyment"]))

    songs = defaultdict(list)
    for lv in levels:
        if isinstance(lv.get("song"), int) and lv["song"] > 0:
            songs[lv["song"]].append(lv)
    for song, items in sorted(songs.items(), key=lambda kv: min(lv["position"] for lv in kv[1])):
        if len(items) < 2 or min(lv["position"] for lv in items) > 300:
            continue
        items.sort(key=lambda lv: lv["position"])
        names = [f"{lv['name']} (#{lv['position']})" for lv in items[:4]]
        claim = (f"{listing(names)} on the All Rated Extreme Demons List all use the same Newgrounds song, ID {song}."
                 if len(items) > 2 else f"{listing(names)} on the All Rated Extreme Demons List both use Newgrounds song ID {song}.")
        out.append(make("aredl_shared_song", [lv["name"] for lv in items[:4]], "music_and_artists", claim,
                        [line(lv, f"Newgrounds song ID: {song}.") for lv in items[:4]], 0.4 + 0.05 * len(items), as_of,
                        "shared_songs", ["music"]))
        if sum(1 for d in out if d["kind"] == "aredl_shared_song") >= 5:
            break

    details = data.get("details", {})
    for lv in levels:
        det = details.get(lv["id"])
        if not det:
            continue
        for v in det.get("verifications", [])[:1]:
            if v.get("player") and v.get("date"):
                claim = f"{lv['name']}, now #{lv['position']} on AREDL, was verified by {v['player']} on {human_date(v['date'])}."
                out.append(make("aredl_verification", [lv["name"], v["player"]], "level_verification", claim,
                                [line(lv, f"Verified by {v['player']} on {v['date']}.")], 0.45, det.get("fetched_at"),
                                None, ["verification"]))
        if len(det.get("creators", [])) >= 8:
            n = len(det["creators"])
            claim = f"{lv['name']} (#{lv['position']} on AREDL) credits {n} creators on the All Rated Extreme Demons List."
            out.append(make("aredl_collab", [lv["name"]], "collaborations", claim,
                            [line(lv, f"AREDL lists {n} creators: {', '.join(det['creators'])}.")], 0.4 + 0.01 * n,
                            det.get("fetched_at"), "creator_counts", ["collab"]))
    return out


# --------------------------------------------------------------------------- #
# Cross-source comparisons and history
# --------------------------------------------------------------------------- #
def compare_lists(pc: dict, ar: dict) -> list[dict]:
    # Pointercrate's position also counts unrated levels (which AREDL doesn't list), so the
    # gap is measured with rated_position and only real disagreements are reported.
    pdemons = {d["level_id"]: d for d in (pc.get("data") or {}).get("demons", [])
               if isinstance(d.get("level_id"), int) and isinstance(d.get("rated_position"), int)
               and isinstance(d.get("position"), int) and d["position"] <= 150}
    alevels = {lv["level_id"]: lv for lv in (ar.get("data") or {}).get("levels", [])
               if isinstance(lv.get("level_id"), int) and isinstance(lv.get("position"), int) and lv["position"] <= 150
               and not lv.get("two_player")}
    shared = [(pdemons[i], alevels[i]) for i in pdemons.keys() & alevels.keys()]
    out = []
    for d, lv in sorted(shared, key=lambda x: -abs(x[0]["rated_position"] - x[1]["position"]))[:3]:
        gap = abs(d["rated_position"] - lv["position"])
        if gap < 10:
            break
        higher, lower = ("AREDL", "Pointercrate") if lv["position"] < d["rated_position"] else ("Pointercrate", "AREDL")
        claim = (f"The two big demon lists disagree on {d['name']}: it is #{lv['position']} on the All Rated Extreme Demons List "
                 f"but #{d['rated_position']} among rated levels on the Pointercrate Demonlist, so {higher} ranks it "
                 f"{gap} places harder than {lower}.")
        evid = [ev("aredl", src.aredl_level_url(lv["id"]), f"{lv['name']} (level ID {lv['level_id']}) is #{lv['position']} on AREDL."),
                ev("pointercrate", src.pc_demon_url(d["id"]),
                   f"{d['name']} (level ID {d['level_id']}) is #{d['position']} on the Pointercrate Demonlist and "
                   f"#{d['rated_position']} among rated levels (a gap of {gap} places from AREDL's #{lv['position']}).")]
        out.append(make("list_gap", [d["name"]], "comparisons", claim, evid, 0.5 + min(0.3, gap / 200),
                        min(pc.get("fetched_at") or "", ar.get("fetched_at") or "") or None, "list_differences", ["demonlist", "aredl"]))
    return out


SNAPSHOT_KEEP_DAYS = 180


def record_snapshot(payloads: dict, day: str) -> dict:
    """Save today's top-200 positions (one entry per day) and return all snapshots."""
    file = store.path("snapshots", "historical_data.json")
    snaps = store.load(file, {})
    entry = {
        "pointercrate": {str(d["id"]): [d["name"], d["position"]] for d in (payloads.get("pointercrate", {}).get("data") or {}).get("demons", [])
                         if isinstance(d.get("position"), int) and d["position"] <= 200},
        "aredl": {lv["id"]: [lv["name"], lv["position"]] for lv in (payloads.get("aredl", {}).get("data") or {}).get("levels", [])
                  if isinstance(lv.get("position"), int) and lv["position"] <= 200},
    }
    if payloads.get("pointercrate", {}).get("ok") or payloads.get("aredl", {}).get("ok"):
        snaps[day] = {k: v for k, v in entry.items() if v} or snaps.get(day, {})
    cutoff = (dt.date.fromisoformat(day) - dt.timedelta(days=SNAPSHOT_KEEP_DAYS)).isoformat()
    snaps = {d: v for d, v in sorted(snaps.items()) if d >= cutoff}
    store.save(file, snaps)
    return snaps


def movers(snaps: dict, day: str) -> list[dict]:
    if day not in snaps:
        return []
    target = dt.date.fromisoformat(day) - dt.timedelta(days=30)
    older = [d for d in snaps if d <= (dt.date.fromisoformat(day) - dt.timedelta(days=7)).isoformat()]
    if not older:
        return []
    base = min(older, key=lambda d: abs((dt.date.fromisoformat(d) - target).days))
    out = []
    for list_name, label, url_of in (("aredl", "the All Rated Extreme Demons List", src.aredl_level_url),
                                     ("pointercrate", "the Pointercrate Demonlist", lambda i: src.pc_demon_url(int(i)))):
        now, then = snaps[day].get(list_name, {}), snaps[base].get(list_name, {})
        moves = [(then[i][1] - now[i][1], i) for i in now.keys() & then.keys()]
        for change, i in sorted(moves, reverse=True)[:2]:
            if change < 5:
                break
            name, new, old = now[i][0], now[i][1], then[i][1]
            claim = f"{name} rose from #{old} to #{new} on {label} between {human_date(base)} and {human_date(day)}."
            evid = [ev(list_name, url_of(i), f"{name} was #{old} on {label} on {base} and #{new} on {day} (daily snapshots).")]
            out.append(make("list_rise", [name, list_name], "demonlist_progression", claim, evid,
                            0.5 + min(0.3, change / 100), day, "ranking_changes", ["demonlist", "history"]))
    return out


# --------------------------------------------------------------------------- #
# GDHistory / GDBrowser
# --------------------------------------------------------------------------- #
def gdhistory(payload: dict, gdb: dict | None = None) -> list[dict]:
    data, as_of = payload.get("data") or {}, payload.get("fetched_at")
    out: list[dict] = []
    gdb_levels = ((gdb or {}).get("data") or {}).get("levels") or {}

    def lev(lid: str, lv: dict, text: str) -> list[dict]:
        evid = [ev("gdhistory", src.gdh_level_url(int(lid)), f"{lv['name']} (level ID {lid}) by {lv.get('creator')}: {text}")]
        g = gdb_levels.get(lid)
        if g and g.get("name") and g["name"].lower() == (lv.get("name") or "").lower():
            evid.append(ev("gdbrowser", f"https://gdbrowser.com/{lid}", f"{g['name']} (level ID {lid}) by {g.get('author')}."))
        return evid

    levels = {lid: lv for lid, lv in (data.get("levels") or {}).items() if lv.get("name")}
    for lid, lv in levels.items():
        if lv.get("estimated_upload"):
            month = dt.date.fromisoformat(lv["estimated_upload"])
            claim = (f"{lv['name']} by {lv.get('creator')} (level ID {lid}) was uploaded around {MONTHS[month.month - 1]} "
                     f"{month.year}, based on GDHistory's estimate from its level ID.")
            out.append(make("gdh_upload", [lv["name"]], "level_history", claim,
                            lev(lid, lv, f"estimated upload date {lv['estimated_upload']}."), 0.4,
                            lv.get("fetched_at"), "upload_dates", ["history"]))
        if isinstance(lv.get("objects"), int) and isinstance(lv.get("downloads"), int) and lv["objects"] > 0:
            claim = (f"{lv['name']} by {lv.get('creator')} is built from {lv['objects']:,} objects and has been downloaded "
                     f"{lv['downloads']:,} times, according to GDHistory.")
            out.append(make("gdh_stats", [lv["name"]], "level_statistics", claim,
                            lev(lid, lv, f"{lv['objects']:,} objects, {lv['downloads']:,} downloads, {lv.get('likes') or 0:,} likes."),
                            0.35 + min(0.25, lv["objects"] / 1_000_000), lv.get("fetched_at"), "object_counts", ["stats"]))

    sampled = [(lid, lv) for lid, lv in levels.items() if isinstance(lv.get("objects"), int) and lv["objects"] > 0]
    if len(sampled) >= 20:
        lid, lv = max(sampled, key=lambda x: x[1]["objects"])
        claim = (f"Of the {len(sampled)} top extreme demons checked on GDHistory, {lv['name']} has the most objects: "
                 f"{lv['objects']:,}.")
        evid = lev(lid, lv, f"{lv['objects']:,} objects.") + [
            ev("gdhistory", src.gdh_level_url(int(l2)), f"{v2['name']}: {v2['objects']:,} objects.")
            for l2, v2 in sorted(sampled, key=lambda x: -x[1]["objects"])[1:6]]
        out.append(make("gdh_most_objects", [lv["name"]], "biggest_and_smallest", claim, evid, 0.55,
                        lv.get("fetched_at"), "object_counts", ["stats"]))

    counts = data.get("counts") or {}
    if isinstance(counts.get("level_count"), int) and isinstance(counts.get("gduser_count"), int):
        claim = (f"The GDHistory archive tracks {counts['level_count']:,} Geometry Dash levels and "
                 f"{counts['gduser_count']:,} players.")
        out.append(make("gdh_counts", ["GDHistory"], "data_and_statistics", claim,
                        [ev("gdhistory", f"{src.GDH}/counts/", f"GDHistory counts: level_count {counts['level_count']:,}, "
                            f"gduser_count {counts['gduser_count']:,}, song_count {counts.get('song_count') or 0:,}.")],
                        0.3, as_of, None, ["archive"]))

    for group, items in (data.get("timely") or {}).items():
        first = items[0] if items else None
        if not first or not first.get("name") or not isinstance(first.get("daily_id"), int):
            continue
        number = first["daily_id"] - 100000 if first["daily_id"] > 100000 else first["daily_id"]
        if number != 1 or "weekly" not in group.lower():
            continue  # only claim "#1" where the id proves it (weekly ids start at 100001)
        claim = f"Weekly Demon #1 in Geometry Dash was {first['name']} by {first.get('creator')}, according to GDHistory."
        evid = [ev("gdhistory", f"{src.GDH}/daily/", f"GDHistory timely levels ({group}): {first['name']} by {first.get('creator')} "
                   f"has daily ID {first['daily_id']} (weekly #{number}).")]
        out.append(make("gdh_first_weekly", [first["name"]], "firsts_and_lasts", claim, evid, 0.7, as_of, None, ["weekly"]))
    return out


# --------------------------------------------------------------------------- #
# Wiki
# --------------------------------------------------------------------------- #
def first_sentences(text: str, limit: int = 2, max_chars: int = 320) -> str:
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"'])", text.strip())
    out = ""
    for p in parts[:limit]:
        if out and len(out) + len(p) + 1 > max_chars:
            break
        out = f"{out} {p}".strip()
    return out


def wiki(payload: dict, config: dict, other_docs_text: str) -> list[dict]:
    pages = ((payload.get("data") or {}).get("pages") or {})
    mapping = config.get("wiki_categories", {})
    out: list[dict] = []
    for title, page in pages.items():
        url = src.wiki_url(title)
        cat = next((mapping[c] for c in page.get("categories", []) if c in mapping), "game_history")
        lead = page.get("lead") or ""
        claim = first_sentences(lead.split("\n")[0])
        if 40 <= len(claim) <= 320:
            evid = [ev("wiki", url, lead[:900])]
            # Superlative or historical claims need a second source that knows the same thing.
            needs = bool(SUPERLATIVES.search(claim))
            corroborated = needs and title.lower() in other_docs_text
            out.append(make("wiki_lead", [title], cat, claim, evid, 0.55, page.get("fetched_at"), None,
                            ["wiki", *[c.lower() for c in page.get("categories", [])]],
                            needs_corroboration=needs and not corroborated))
        box = page.get("infobox", {})
        music, artist = box.get("music"), box.get("artist")
        if music and artist and len(music) < 80 and len(artist) < 60:
            claim = f"{title} uses the song \"{music}\" by {artist}."
            out.append(make("wiki_song", [title, artist], "music_and_artists", claim,
                            [ev("wiki", url, f"{title} infobox: music: {music}; artist: {artist}.")], 0.4,
                            page.get("fetched_at"), "level_songs", ["music"]))
        objects = re.sub(r"[^\d]", "", box.get("objects", ""))
        if objects and 3 <= len(objects) <= 8:
            claim = f"According to the Geometry Dash Wiki, {title} contains {int(objects):,} objects."
            out.append(make("wiki_objects", [title], "level_statistics", claim,
                            [ev("wiki", url, f"{title} infobox: objects: {box['objects']}.")], 0.35,
                            page.get("fetched_at"), "object_counts", ["stats"]))
    return out


# --------------------------------------------------------------------------- #
def discover_all(payloads: dict, config: dict, day: str, docs: list[dict]) -> list[dict]:
    """Every discovery from every available source; one failing builder never stops the rest."""
    other_text = " ".join(f"{d['title']} {d['text']}" for d in docs if d["source"] != "wiki").lower()
    snaps = record_snapshot(payloads, day)
    builders: list[tuple[str, Callable[[], list[dict]]]] = [
        ("pointercrate", lambda: pointercrate(payloads.get("pointercrate") or {})),
        ("aredl", lambda: aredl(payloads.get("aredl") or {})),
        ("compare", lambda: compare_lists(payloads.get("pointercrate") or {}, payloads.get("aredl") or {})),
        ("movers", lambda: movers(snaps, day)),
        ("gdhistory", lambda: gdhistory(payloads.get("gdhistory") or {}, payloads.get("gdbrowser"))),
        ("wiki", lambda: wiki(payloads.get("wiki") or {}, config, other_text)),
    ]
    out: list[dict] = []
    for name, build in builders:
        try:
            found = build()
            out += found
            log.info("Discovery %s: %d candidates", name, len(found))
        except Exception:
            log.exception("Discovery %s failed", name)
    return out
