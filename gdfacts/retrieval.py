"""Lightweight RAG: turn cached source data into text documents and search them with BM25.

No vector database: documents are plain dicts built from the JSON caches on every run.
"""

from __future__ import annotations

import math
import re
from collections import Counter

from . import sources as src


def tokenize(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


def _doc(source: str, doc_id: str, url: str, title: str, text: str, entities: list, tags: list, as_of: str | None) -> dict:
    return {"id": f"{source}:{doc_id}", "source": source, "url": url, "title": title, "text": text,
            "entities": [e for e in entities if e], "tags": tags, "as_of": as_of}


def build_documents(payloads: dict[str, dict]) -> list[dict]:
    docs: list[dict] = []

    pc = payloads.get("pointercrate") or {}
    data = pc.get("data") or {}
    for d in data.get("demons", []):
        det = data.get("details", {}).get(str(d["id"]), {})
        parts = [f"{d['name']} is #{d['position']} on the Pointercrate Demonlist."]
        if d.get("verifier"):
            parts.append(f"It was verified by {d['verifier']}.")
        if d.get("publisher"):
            parts.append(f"It was published by {d['publisher']}.")
        if d.get("requirement") is not None:
            parts.append(f"Pointercrate accepts records from {d['requirement']}% on this demon.")
        if det.get("creators"):
            parts.append(f"Pointercrate lists {len(det['creators'])} creators: {', '.join(det['creators'])}.")
        if "victors" in det:
            parts.append(f"Pointercrate lists {len(det['victors'])} approved 100% records.")
        docs.append(_doc("pointercrate", f"demon-{d['id']}", src.pc_demon_url(d["id"]), d["name"], " ".join(parts),
                         [d["name"], d.get("verifier"), d.get("publisher"), *det.get("creators", [])],
                         ["demonlist", "pointercrate"], det.get("fetched_at") or pc.get("fetched_at")))
    for p in data.get("players", []):
        det = data.get("player_details", {}).get(str(p["id"]), {})
        text = f"{p['name']} is ranked #{p['rank']} on the Pointercrate player ranking"
        text += f" ({p['nation']})." if p.get("nation") else "."
        if det.get("completions") is not None:
            text += f" Pointercrate lists {det['completions']} approved 100% records for {p['name']}."
        if det.get("hardest"):
            text += f" The highest-placed of them is {det['hardest']['name']} (#{det['hardest']['position']})."
        docs.append(_doc("pointercrate", f"player-{p['id']}", src.pc_player_url(p["id"]), p["name"], text,
                         [p["name"]], ["players", "pointercrate"], det.get("fetched_at") or pc.get("fetched_at")))

    ar = payloads.get("aredl") or {}
    data = ar.get("data") or {}
    tag_names = data.get("tags", {})
    for lv in data.get("levels", []):
        if not isinstance(lv.get("position"), int):
            continue
        det = data.get("details", {}).get(lv["id"], {})
        tags = [tag_names[t]["name"] for t in lv.get("tags", []) if t in tag_names]
        parts = [f"{lv['name']} is #{lv['position']} on the All Rated Extreme Demons List (AREDL)."]
        if tags:
            parts.append(f"AREDL tags: {', '.join(tags)}.")
        if isinstance(lv.get("edel_enjoyment"), (int, float)):
            parts.append(f"EDEL enjoyment rating: {lv['edel_enjoyment']:.2f}.")
        if isinstance(lv.get("gddl_tier"), (int, float)):
            parts.append(f"GDDL tier: {lv['gddl_tier']:g}.")
        if lv.get("song"):
            parts.append(f"Newgrounds song ID: {lv['song']}.")
        if det.get("publisher"):
            parts.append(f"Published by {det['publisher']}.")
        for v in det.get("verifications", []):
            parts.append(f"Verified by {v['player']}" + (f" on {v['date']}." if v.get("date") else "."))
        if det.get("creators"):
            parts.append(f"AREDL lists {len(det['creators'])} creators: {', '.join(det['creators'])}.")
        docs.append(_doc("aredl", lv["id"], src.aredl_level_url(lv["id"]), lv["name"], " ".join(parts),
                         [lv["name"], det.get("publisher"), *(v.get("player") for v in det.get("verifications", [])),
                          *det.get("creators", [])], ["aredl", *[t.lower() for t in tags]],
                         det.get("fetched_at") or ar.get("fetched_at")))

    for name, label in (("gdhistory", "GDHistory"), ("gdbrowser", "GDBrowser")):
        pl = payloads.get(name) or {}
        for lid, lv in ((pl.get("data") or {}).get("levels") or {}).items():
            creator = lv.get("creator") or lv.get("author")
            parts = [f"{lv.get('name')} (level ID {lid})" + (f" by {creator}" if creator else "") + f", according to {label}:"]
            for key, words in (("downloads", "downloads"), ("likes", "likes"), ("objects", "objects")):
                if isinstance(lv.get(key), int):
                    parts.append(f"{lv[key]:,} {words}.")
            if lv.get("estimated_upload"):
                parts.append(f"Estimated upload date: {lv['estimated_upload']}.")
            if lv.get("songName"):
                parts.append(f"Song: {lv['songName']} by {lv.get('songAuthor')}.")
            url = src.gdh_level_url(int(lid)) if name == "gdhistory" else f"https://gdbrowser.com/{lid}"
            docs.append(_doc(name, lid, url, lv.get("name") or lid, " ".join(parts), [lv.get("name"), creator],
                             ["levels", name], lv.get("fetched_at") or pl.get("fetched_at")))

    wk = payloads.get("wiki") or {}
    for title, page in ((wk.get("data") or {}).get("pages") or {}).items():
        box = "; ".join(f"{k}: {v}" for k, v in page.get("infobox", {}).items())
        text = (page.get("lead") or "") + (f"\nInfobox: {box}" if box else "")
        if text.strip():
            docs.append(_doc("wiki", title, src.wiki_url(title), title, text, [title],
                             ["wiki", *[c.lower() for c in page.get("categories", [])]], page.get("fetched_at")))
    return docs


class Index:
    """BM25 over documents, with optional metadata filters."""

    def __init__(self, docs: list[dict]):
        self.docs = docs
        self.tokens = [Counter(tokenize(d["title"] + " " + d["text"])) for d in docs]
        self.lengths = [sum(t.values()) for t in self.tokens]
        self.avg = sum(self.lengths) / len(self.lengths) if docs else 1.0
        df: Counter = Counter()
        for t in self.tokens:
            df.update(t.keys())
        n = len(docs)
        self.idf = {w: math.log(1 + (n - c + 0.5) / (c + 0.5)) for w, c in df.items()}

    def search(self, query: str, k: int = 5, sources: set[str] | None = None, tags: set[str] | None = None,
               exclude: set[str] | None = None) -> list[dict]:
        terms = tokenize(query)
        scored = []
        for i, d in enumerate(self.docs):
            if sources and d["source"] not in sources:
                continue
            if tags and not tags & set(d["tags"]):
                continue
            if exclude and d["id"] in exclude:
                continue
            tf, length = self.tokens[i], self.lengths[i]
            score = 0.0
            for w in terms:
                if w in tf:
                    f = tf[w]
                    score += self.idf.get(w, 0) * f * 2.5 / (f + 1.5 * (0.25 + 0.75 * length / self.avg))
            if score > 0:
                scored.append((score, i))
        scored.sort(reverse=True)
        return [self.docs[i] for _, i in scored[:k]]
