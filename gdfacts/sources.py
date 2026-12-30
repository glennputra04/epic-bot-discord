"""Collectors for the Geometry Dash data sources.

Each source is independent: it is cached in ``data/gdfacts/sources/<name>.json``, refreshed
only when its cache is older than its TTL, and a failure keeps the previous cache (marked
``stale``) so the rest of the pipeline carries on. Endpoints and fields below were checked
against the live APIs and their docs:

* Pointercrate  https://pointercrate.com/documentation/  (public, no auth for reads)
    GET /api/v2/demons/listed/?limit=100&after=N   position, name, requirement, video, publisher, verifier, level_id
    GET /api/v2/demons/{id}/                       + creators[], records[] (player, progress, status)
    GET /api/v1/players/ranking/?limit=N           rank, name, score, nationality
    GET /api/v1/players/{id}/                      records[], published[], created[]
    GET /api/v1/nationalities/ranking/?limit=N     rank, nation, score
* AREDL  https://api.aredl.net/v2/docs
    GET /v2/api/aredl/levels                       position, name, level_id, points, status, tags (ids), song, edel_enjoyment, gddl_tier
    GET /v2/api/aredl/levels/{id}                  + publisher, verifications[] (submitted_by, video_url, achieved_at)
    GET /v2/api/aredl/levels/{id}/creators         creators[] (global_name)
    GET /v2/api/aredl/tags                         tag id -> name, category, description
* GDHistory  https://history.geometrydash.eu/api/
    GET /api/v1/counts/                            level_count, song_count, gduser_count
    GET /api/v1/level/{id}/brief/                  cache_* fields (downloads, likes, object_count, song id, ...)
    GET /api/v1/date/level/{id}/                   approx.estimation (estimated upload date)
    GET /api/v1/daily/                             timely levels grouped by type/year (cache_daily_id)
* GDBrowser (optional)  https://gdbrowser.com/api  (classes/Level.js)
    GET /api/level/{id}                            name, author, downloads, likes, objects, songName, songAuthor, ...
    Behind a Cloudflare check from many servers (HTTP 403); failures are expected and harmless.
* Geometry Dash Wiki  https://geometrydash.wiki.gg/api.php  (MediaWiki; no TextExtracts)
    list=categorymembers, action=parse&prop=wikitext&section=0  -> infobox fields + lead text
"""

from __future__ import annotations

import asyncio
import datetime as dt
import logging
import re
from typing import Any, Awaitable, Callable

import aiohttp

from . import store

log = logging.getLogger(__name__)

USER_AGENT = "EpicBotDiscord-DailyGDFacts/1.0 (+https://github.com/glennputra04/epic-bot-discord)"
PC = "https://pointercrate.com"
AREDL = "https://api.aredl.net/v2/api/aredl"
GDH = "https://history.geometrydash.eu/api/v1"
GDB = "https://gdbrowser.com/api"
WIKI = "https://geometrydash.wiki.gg"

DETAIL_BUDGET = 6         # detail requests per source per run (the rest come from cache)
DETAIL_TTL_DAYS = 14
REQUEST_GAP = 0.4         # seconds between requests to the same host


class SourceError(Exception):
    pass


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def age_days(iso: str | None) -> float:
    try:
        return (dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(iso)).total_seconds() / 86400  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return float("inf")


class Http:
    """A tiny polite JSON client: one session, a gap between requests, one retry."""

    def __init__(self, session: aiohttp.ClientSession):
        self.session = session
        self._last = 0.0

    async def get(self, url: str, params: dict | None = None) -> Any:
        last_exc: Exception | None = None
        for attempt in range(2):
            wait = self._last + REQUEST_GAP - asyncio.get_running_loop().time()
            if wait > 0:
                await asyncio.sleep(wait)
            self._last = asyncio.get_running_loop().time()
            try:
                async with self.session.get(url, params=params, headers={"User-Agent": USER_AGENT}) as resp:
                    if resp.status == 404:
                        raise SourceError(f"HTTP 404 for {url}")
                    if resp.status in (401, 403):
                        raise SourceError(f"HTTP {resp.status} (access restricted) for {url}")
                    if resp.status != 200:
                        raise SourceError(f"HTTP {resp.status} for {url}")
                    return await resp.json(content_type=None)
            except SourceError as exc:
                if "HTTP 4" in str(exc):
                    raise  # client errors won't fix themselves
                last_exc = exc
            except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as exc:
                last_exc = exc
        raise SourceError(f"{url}: {last_exc}")


def _name(obj: Any) -> str | None:
    if isinstance(obj, dict):
        for key in ("name", "global_name", "username"):
            if isinstance(obj.get(key), str) and obj[key].strip():
                return obj[key].strip()
    return None


def _rotate(ids: list, cached: dict, budget: int = DETAIL_BUDGET) -> list:
    """Which ids to (re)fetch this run: missing ones first, then the stalest."""
    todo = [i for i in ids if str(i) not in cached]
    todo += sorted((i for i in ids if str(i) in cached and age_days(cached[str(i)].get("fetched_at")) > DETAIL_TTL_DAYS),
                   key=lambda i: cached[str(i)].get("fetched_at", ""))
    return todo[:budget]


# --------------------------------------------------------------------------- #
# Pointercrate
# --------------------------------------------------------------------------- #
def pc_demon_url(demon_id: int) -> str:
    return f"{PC}/demonlist/permalink/{demon_id}/"


def pc_player_url(player_id: int) -> str:
    return f"{PC}/demonlist/statsviewer/?player={player_id}"


def parse_pc_demon(d: dict) -> dict | None:
    if not isinstance(d, dict) or not isinstance(d.get("id"), int) or not isinstance(d.get("name"), str):
        return None
    return {
        "id": d["id"], "name": d["name"], "position": d.get("position"), "rated_position": d.get("rated_position"),
        "requirement": d.get("requirement"), "video": d.get("video"), "level_id": d.get("level_id"),
        "publisher": _name(d.get("publisher")), "verifier": _name(d.get("verifier")),
    }


async def collect_pointercrate(http: Http, old: dict) -> dict:
    demons: list[dict] = []
    for after in (0, 100):
        page = await http.get(f"{PC}/api/v2/demons/listed/", {"limit": 100, "after": after})
        if not isinstance(page, list):
            raise SourceError("demons list is not a list")
        demons += [p for p in map(parse_pc_demon, page) if p]
    if not demons:
        raise SourceError("no demons returned")

    details = dict(old.get("details", {}))
    for demon_id in _rotate([d["id"] for d in demons if (d["position"] or 999) <= 75], details):
        try:
            body = (await http.get(f"{PC}/api/v2/demons/{demon_id}/")).get("data") or {}
        except (SourceError, AttributeError) as exc:
            log.info("Pointercrate demon %s skipped: %s", demon_id, exc)
            continue
        records = [r for r in body.get("records") or [] if isinstance(r, dict) and r.get("status", "approved") == "approved"]
        details[str(demon_id)] = {
            "fetched_at": now_iso(),
            "creators": [n for n in map(_name, body.get("creators") or []) if n],
            "victors": [n for n in (_name(r.get("player")) for r in records if r.get("progress") == 100) if n],
            "records": len(records),
        }

    players = []
    ranking = await http.get(f"{PC}/api/v1/players/ranking/", {"limit": 25})
    for p in ranking if isinstance(ranking, list) else []:
        if isinstance(p, dict) and isinstance(p.get("id"), int) and p.get("name"):
            players.append({"id": p["id"], "name": p["name"], "rank": p.get("rank"),
                            "score": p.get("score"), "nation": (p.get("nationality") or {}).get("nation")})

    player_details = dict(old.get("player_details", {}))
    for pid in _rotate([p["id"] for p in players[:5]], player_details, budget=2):
        try:
            body = (await http.get(f"{PC}/api/v1/players/{pid}/")).get("data") or {}
        except (SourceError, AttributeError) as exc:
            log.info("Pointercrate player %s skipped: %s", pid, exc)
            continue
        beaten = [r for r in body.get("records") or [] if isinstance(r, dict) and r.get("progress") == 100]
        positions = [(r.get("demon") or {}).get("position") for r in beaten]
        hardest = min(((pos, (r.get("demon") or {}).get("name")) for pos, r in zip(positions, beaten) if isinstance(pos, int)),
                      default=None)
        player_details[str(pid)] = {
            "fetched_at": now_iso(),
            "completions": len(beaten),
            "hardest": {"position": hardest[0], "name": hardest[1]} if hardest else None,
            "published": [n for n in map(_name, body.get("published") or []) if n],
            "verified": [n for n in map(_name, body.get("verified") or []) if n],
        }

    nations = []
    ranking = await http.get(f"{PC}/api/v1/nationalities/ranking/", {"limit": 10})
    for n in ranking if isinstance(ranking, list) else []:
        if isinstance(n, dict) and n.get("nation"):
            nations.append({"rank": n.get("rank"), "nation": n["nation"], "score": n.get("score")})

    return {"demons": demons, "details": details, "players": players,
            "player_details": player_details, "nations": nations}


# --------------------------------------------------------------------------- #
# AREDL
# --------------------------------------------------------------------------- #
def aredl_level_url(uuid: str) -> str:
    return f"{AREDL}/levels/{uuid}"


def parse_aredl_level(lv: dict) -> dict | None:
    if not isinstance(lv, dict) or not isinstance(lv.get("id"), str) or not isinstance(lv.get("name"), str):
        return None
    tags = [t if isinstance(t, str) else (t or {}).get("id") for t in lv.get("tags") or []]
    return {
        "id": lv["id"], "name": lv["name"], "position": lv.get("position"), "status": lv.get("status"),
        "level_id": lv.get("level_id"), "points": lv.get("points"), "two_player": bool(lv.get("two_player")),
        "song": lv.get("song"), "edel_enjoyment": lv.get("edel_enjoyment"), "gddl_tier": lv.get("gddl_tier"),
        "nlw_tier": lv.get("nlw_tier"), "tags": [t for t in tags if t],
    }


async def collect_aredl(http: Http, old: dict) -> dict:
    raw = await http.get(f"{AREDL}/levels")
    if not isinstance(raw, list):
        raise SourceError("levels is not a list")
    levels = [p for p in map(parse_aredl_level, raw) if p]
    if not levels:
        raise SourceError("no levels returned")

    tags = dict(old.get("tags", {}))
    try:
        for t in await http.get(f"{AREDL}/tags") or []:
            if isinstance(t, dict) and t.get("id") and t.get("name"):
                tags[t["id"]] = {"name": t["name"], "category": t.get("category")}
    except SourceError as exc:
        log.info("AREDL tags skipped: %s", exc)

    details = dict(old.get("details", {}))
    top = [lv["id"] for lv in levels if isinstance(lv["position"], int) and lv["position"] <= 200]
    for uuid in _rotate(top, details):
        try:
            body = await http.get(f"{AREDL}/levels/{uuid}")
            creators = await http.get(f"{AREDL}/levels/{uuid}/creators")
        except SourceError as exc:
            log.info("AREDL level %s skipped: %s", uuid, exc)
            continue
        verifications = []
        for v in body.get("verifications") or [] if isinstance(body, dict) else []:
            if isinstance(v, dict):
                verifications.append({"player": _name(v.get("submitted_by")), "date": (v.get("achieved_at") or "")[:10] or None,
                                      "video": None if v.get("hide_video") else v.get("video_url")})
        details[uuid] = {
            "fetched_at": now_iso(),
            "publisher": _name(body.get("publisher")) if isinstance(body, dict) else None,
            "verifications": verifications,
            "creators": [n for n in map(_name, creators if isinstance(creators, list) else []) if n],
        }
    return {"levels": levels, "tags": tags, "details": details}


# --------------------------------------------------------------------------- #
# GDHistory
# --------------------------------------------------------------------------- #
def gdh_level_url(level_id: int) -> str:
    return f"{GDH}/level/{level_id}/brief/"


async def collect_gdhistory(http: Http, old: dict, level_ids: list[int]) -> dict:
    counts = await http.get(f"{GDH}/counts/")
    if not isinstance(counts, dict) or "level_count" not in counts:
        raise SourceError("unexpected counts response")

    levels = dict(old.get("levels", {}))
    for lid in _rotate(level_ids, levels, budget=8):
        try:
            b = await http.get(f"{GDH}/level/{lid}/brief/")
            est = await http.get(f"{GDH}/date/level/{lid}/")
        except SourceError as exc:
            log.info("GDHistory level %s skipped: %s", lid, exc)
            continue
        if not isinstance(b, dict) or b.get("success") is False or not b.get("cache_level_name"):
            continue
        approx = ((est or {}).get("approx") or {}).get("estimation") if isinstance(est, dict) else None
        levels[str(lid)] = {
            "fetched_at": now_iso(), "name": b.get("cache_level_name"), "creator": b.get("cache_username"),
            "downloads": b.get("cache_downloads"), "likes": b.get("cache_likes"),
            "objects": b.get("cache_object_count"), "song_id": b.get("cache_song_id"),
            "stars": b.get("cache_stars"), "estimated_upload": (approx or "")[:10] or None,
        }

    timely = old.get("timely", {})
    if age_days(old.get("timely_fetched_at")) > 7:
        try:
            groups = await http.get(f"{GDH}/daily/")
            timely = {}
            for group, items in (groups or {}).items() if isinstance(groups, dict) else []:
                ranked = sorted((i for i in items or [] if isinstance(i, dict) and i.get("cache_daily_id")),
                                key=lambda i: i["cache_daily_id"])
                timely[group] = [{"daily_id": i["cache_daily_id"], "name": i.get("cache_level_name"),
                                  "creator": i.get("cache_username"), "online_id": i.get("online_id"),
                                  "downloads": i.get("cache_downloads")} for i in ranked[:3]]
            old["timely_fetched_at"] = now_iso()
        except SourceError as exc:
            log.info("GDHistory daily list skipped: %s", exc)
    return {"counts": {k: counts.get(k) for k in ("level_count", "song_count", "gduser_count")},
            "levels": levels, "timely": timely, "timely_fetched_at": old.get("timely_fetched_at")}


# --------------------------------------------------------------------------- #
# GDBrowser (optional)
# --------------------------------------------------------------------------- #
async def collect_gdbrowser(http: Http, old: dict, level_ids: list[int]) -> dict:
    levels = dict(old.get("levels", {}))
    ids = _rotate(level_ids, levels, budget=3)
    if not ids:
        return {"levels": levels}
    first_error: SourceError | None = None
    for lid in ids:
        try:
            b = await http.get(f"{GDB}/level/{lid}")
        except SourceError as exc:
            first_error = first_error or exc
            if "403" in str(exc):
                break  # Cloudflare check: no point trying the others
            continue
        if isinstance(b, dict) and b.get("name"):
            levels[str(lid)] = {"fetched_at": now_iso(), **{k: b.get(k) for k in (
                "name", "author", "downloads", "likes", "objects", "length", "difficulty",
                "songName", "songAuthor", "gameVersion", "coins")}}
    if first_error and not any(str(i) in levels for i in ids):
        raise first_error
    return {"levels": levels}


# --------------------------------------------------------------------------- #
# Geometry Dash Wiki
# --------------------------------------------------------------------------- #
def wiki_url(title: str) -> str:
    return f"{WIKI}/wiki/{title.replace(' ', '_')}"


def _strip_templates(text: str) -> str:
    out, depth, i = [], 0, 0
    while i < len(text):
        if text.startswith("{{", i):
            depth, i = depth + 1, i + 2
        elif text.startswith("}}", i) and depth:
            depth, i = depth - 1, i + 2
        else:
            if not depth:
                out.append(text[i])
            i += 1
    return "".join(out)


def clean_wikitext(text: str) -> str:
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    text = re.sub(r"<ref[^>]*/>|<ref[^>]*>.*?</ref>", "", text, flags=re.S | re.I)
    text = _strip_templates(text)
    text = re.sub(r"\[\[(?:File|Image|Category):[^\]]*\]\]", "", text, flags=re.I)
    text = re.sub(r"\[\[[^\]|]*\|([^\]]*)\]\]", r"\1", text)
    text = re.sub(r"\[\[([^\]]*)\]\]", r"\1", text)
    text = re.sub(r"\[https?://\S+ ([^\]]*)\]", r"\1", text)
    text = re.sub(r"\[https?://\S+\]", "", text)
    text = re.sub(r"<br\s*/?>", ", ", text, flags=re.I)
    text = re.sub(r"<[^>]+>", "", text)
    text = text.replace("'''", "").replace("''", "")
    return re.sub(r"[ \t]+", " ", text).strip()


def parse_infobox(wikitext: str) -> dict[str, str]:
    m = re.search(r"\{\{\s*(IB-[^\n|]*|Infobox[^\n|]*)", wikitext)
    if not m:
        return {}
    depth, i = 0, m.start()
    while i < len(wikitext):
        if wikitext.startswith("{{", i):
            depth, i = depth + 1, i + 2
            continue
        if wikitext.startswith("}}", i):
            depth, i = depth - 1, i + 2
            if not depth:
                break
            continue
        i += 1
    body = wikitext[m.end():i - 2]
    fields = {}
    for part in re.split(r"\n\s*\|", "\n" + body):
        if "=" in part:
            key, _, value = part.partition("=")
            value = clean_wikitext(value.split("\n;")[0]).strip(" ,")
            if key.strip() and value:
                fields[key.strip().lower()] = value[:200]
    return fields


def parse_wiki_page(title: str, wikitext: str) -> dict:
    infobox = parse_infobox(wikitext)
    lead = clean_wikitext(wikitext)
    lead = "\n".join(p.strip() for p in lead.split("\n") if len(p.strip()) > 40 and not p.strip().startswith(("|", "!", "{", "=")))
    return {"title": title, "infobox": infobox, "lead": lead[:1500]}


async def collect_wiki(http: Http, old: dict, categories: list[str]) -> dict:
    members = dict(old.get("members", {}))
    if age_days(old.get("members_fetched_at")) > 7 or not members:
        for cat in categories:
            body = await http.get(f"{WIKI}/api.php", {"action": "query", "list": "categorymembers", "cmtitle": f"Category:{cat}",
                                                      "cmlimit": 200, "cmnamespace": 0, "format": "json"})
            members[cat] = [m["title"] for m in ((body or {}).get("query") or {}).get("categorymembers", []) if m.get("title")]
        old["members_fetched_at"] = now_iso()

    pages = dict(old.get("pages", {}))
    titles = [t for cat in categories for t in members.get(cat, [])]
    for title in _rotate(titles, pages, budget=8):
        try:
            body = await http.get(f"{WIKI}/api.php", {"action": "parse", "page": title, "prop": "wikitext",
                                                      "section": 0, "format": "json", "formatversion": 2, "redirects": 1})
        except SourceError as exc:
            log.info("Wiki page %s skipped: %s", title, exc)
            continue
        wikitext = ((body or {}).get("parse") or {}).get("wikitext")
        if isinstance(wikitext, str):
            cats = [c for c in categories if title in members.get(c, [])]
            pages[title] = {"fetched_at": now_iso(), "categories": cats, **parse_wiki_page(title, wikitext)}
    return {"members": members, "members_fetched_at": old.get("members_fetched_at"), "pages": pages}


# --------------------------------------------------------------------------- #
# Refreshing
# --------------------------------------------------------------------------- #
TTL_HOURS = {"pointercrate": 20, "aredl": 20, "gdhistory": 20, "gdbrowser": 20, "wiki": 20}


async def _refresh(name: str, fn: Callable[[dict], Awaitable[dict]], force: bool) -> dict:
    file = store.path("sources", f"{name}.json")
    cached = store.load(file, {})
    if not force and cached.get("ok") and age_days(cached.get("fetched_at")) * 24 < TTL_HOURS[name]:
        return cached
    try:
        data = await fn(dict(cached.get("data") or {}))
        payload = {"source": name, "ok": True, "fetched_at": now_iso(), "error": None, "data": data}
    except Exception as exc:  # one source failing must never stop the others
        log.warning("Source %s unavailable: %s", name, exc)
        payload = {**cached, "source": name, "ok": False, "stale": bool(cached.get("data")), "error": str(exc)[:300],
                   "last_attempt": now_iso()}
        payload.setdefault("data", {})
    store.save(file, payload)
    return payload


async def refresh_all(config: dict, force: bool = False) -> dict[str, dict]:
    """Refresh every source (each independently) and return {name: payload}."""
    timeout = aiohttp.ClientTimeout(total=60)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        http = Http(session)
        out = {"pointercrate": await _refresh("pointercrate", lambda o: collect_pointercrate(http, o), force),
               "aredl": await _refresh("aredl", lambda o: collect_aredl(http, o), force)}
        ids: list[int] = []
        for d in (out["pointercrate"].get("data") or {}).get("demons", [])[:150]:
            if isinstance(d.get("level_id"), int) and d["level_id"] not in ids:
                ids.append(d["level_id"])
        for lv in (out["aredl"].get("data") or {}).get("levels", [])[:150]:
            if isinstance(lv.get("level_id"), int) and lv["level_id"] not in ids:
                ids.append(lv["level_id"])
        out["gdhistory"] = await _refresh("gdhistory", lambda o: collect_gdhistory(http, o, ids), force)
        if config.get("sources", {}).get("gdbrowser", True):
            out["gdbrowser"] = await _refresh("gdbrowser", lambda o: collect_gdbrowser(http, o, ids[:30]), force)
        cats = list(config.get("wiki_categories", {}))
        out["wiki"] = await _refresh("wiki", lambda o: collect_wiki(http, o, cats), force)
    return out


def load_cached() -> dict[str, dict]:
    """Whatever is cached locally, without touching the network."""
    return {name: store.load(store.path("sources", f"{name}.json"), {}) for name in TTL_HOURS}
