"""Daily GD Facts tests. Everything is mocked; nothing here touches the network.

Run with:  python -m unittest discover tests
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from gdfacts import discovery, duplicates, generation, pipeline, retrieval, sources, store, verification

TODAY = dt.date.today().isoformat()
NOW = sources.now_iso()


# --------------------------------------------------------------------------- #
# Mocked API responses (shapes copied from the live APIs)
# --------------------------------------------------------------------------- #
def pc_demon(i, name, verifier, publisher=None, requirement=60, level_id=None, rated=None):
    return {"id": 700 + i, "position": i, "rated_position": rated or i, "name": name, "requirement": requirement,
            "video": "https://youtu.be/x", "publisher": {"id": 1, "name": publisher or f"Pub{i}", "banned": False},
            "verifier": {"id": 2, "name": verifier, "banned": False}, "level_id": level_id or 1000 + i, "rated": True}


PC_LIST = [pc_demon(1, "GRIEF", "Doggie", "icedcave", 76, 149992717),
           pc_demon(2, "Artemis 13", "Zoink"), pc_demon(3, "Society", "Zoink"), pc_demon(4, "Tidal Wave", "Zoink"),
           pc_demon(5, "Flamewall", "Narwall", requirement=45, level_id=5555, rated=5)] + \
          [pc_demon(i, f"Demon {i}", f"Verifier {i}") for i in range(6, 40)]
PC_DETAIL = {"data": {"creators": [{"name": f"Creator {n}"} for n in range(12)],
                      "records": [{"progress": 100, "status": "approved", "player": {"name": "Zoink"}}]}}
PC_PLAYERS = [{"id": 53408, "name": "Zoink", "rank": 1, "score": 6500.0, "nationality": {"nation": "United States"}}]
PC_PLAYER = {"data": {"records": [{"progress": 100, "demon": {"name": "Society", "position": 3}},
                                  {"progress": 100, "demon": {"name": "Demon 9", "position": 9}}],
                      "published": [], "verified": [{"name": "Artemis 13"}]}}
PC_NATIONS = [{"rank": 1, "nation": "United States", "score": 1.0}, {"rank": 2, "nation": "Korea", "score": 1.0},
              {"rank": 3, "nation": "Spain", "score": 1.0}]
AREDL_LEVELS = [{"id": f"uuid-{i}", "name": n, "position": i, "status": "MainList", "level_id": lid, "points": 100,
                 "two_player": False, "tags": ["t-wave"] if i % 2 else ["t-memory"], "song": 467339 if i in (1, 3) else 9000 + i,
                 "edel_enjoyment": 5.0 + i / 10, "gddl_tier": 30.0}
                for i, (n, lid) in enumerate([("GRIEF", 149992717), ("Tidal Wave", 1004), ("Flamewall", 5555)], 1)]
AREDL_TAGS = [{"id": "t-wave", "name": "Wave", "category": "Gamemode"}, {"id": "t-memory", "name": "Memory", "category": "Gameplay"}]
AREDL_DETAIL = {"publisher": {"global_name": "icedcave"},
                "verifications": [{"submitted_by": {"global_name": "Doggie"}, "achieved_at": "2026-06-24T00:00:00Z",
                                   "video_url": "https://youtu.be/v", "hide_video": False}]}
GDH_BRIEF = {"cache_level_name": "Bloodbath", "cache_username": "Riot", "cache_downloads": 204175454,
             "cache_likes": 5733992, "cache_object_count": 24746, "cache_song_id": 467339, "cache_stars": 10}
GDH_DATE = {"approx": {"estimation": "2015-08-12T20:15:32.849Z", "online_id": 10565740}}
WIKITEXT = ("{{IB-Level\n |id = 10565740\n |creator = [[Riot]]\n |objects = 24,746\n |artist = [https://x.newgrounds.com/ Dimrain47]\n"
            " |music = [https://www.newgrounds.com/audio/listen/467339 At the Speed of Light]\n}}\n"
            "'''Bloodbath''' is a [[Update 1.9|1.9]] Extreme Demon mega-collaboration level hosted and verified by [[Riot]] "
            "on 12 August 2015.<ref>https://youtu.be/x</ref> It is a hell-themed level.")


class FakeHttp:
    """Answers by URL substring; raises SourceError for anything listed in ``fail``."""

    def __init__(self, fail: tuple[str, ...] = ()):
        self.fail = fail
        self.calls: list[str] = []

    async def get(self, url, params=None):
        self.calls.append(url)
        if any(f in url for f in self.fail):
            raise sources.SourceError(f"HTTP 503 for {url}")
        p = params or {}
        if "pointercrate.com/api/v2/demons/listed" in url:
            return PC_LIST if p.get("after", 0) == 0 else []
        if "pointercrate.com/api/v2/demons/" in url:
            return PC_DETAIL
        if "players/ranking" in url:
            return PC_PLAYERS
        if "pointercrate.com/api/v1/players/" in url:
            return PC_PLAYER
        if "nationalities" in url:
            return PC_NATIONS
        if url.endswith("/aredl/levels"):
            return AREDL_LEVELS
        if url.endswith("/aredl/tags"):
            return AREDL_TAGS
        if url.endswith("/creators"):
            return [{"global_name": f"Maker {n}"} for n in range(9)]
        if "/aredl/levels/" in url:
            return AREDL_DETAIL
        if url.endswith("/counts/"):
            return {"level_count": 44668368, "song_count": 259902, "gduser_count": 7816320}
        if "/date/level/" in url:
            return GDH_DATE
        if "/level/" in url and "history" in url:
            return GDH_BRIEF
        if url.endswith("/daily/"):
            return {"Weekly": [{"cache_daily_id": 100001, "cache_level_name": "Kitty", "cache_username": "f3lixsram",
                                "online_id": 35446873, "cache_downloads": 1}]}
        if "gdbrowser" in url:
            raise sources.SourceError("HTTP 403 (access restricted) for " + url)
        if "api.php" in url and p.get("list") == "categorymembers":
            return {"query": {"categorymembers": [{"title": "Bloodbath"}]}}
        if "api.php" in url and p.get("action") == "parse":
            return {"parse": {"wikitext": WIKITEXT}}
        raise sources.SourceError(f"HTTP 404 for {url}")


class TempStore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_root = store.ROOT
        store.ROOT = Path(self.tmp.name)

    def tearDown(self):
        store.ROOT = self.old_root
        self.tmp.cleanup()

    def collect(self, fail=()):
        http = FakeHttp(fail)

        async def go():
            cfg = pipeline.load_config()
            with mock.patch.object(sources, "Http", return_value=http):
                return await sources.refresh_all(cfg, force=True)

        return asyncio.run(go()), http


# --------------------------------------------------------------------------- #
class TestParsing(TempStore):
    def test_api_parsing(self):
        payloads, _ = self.collect()
        pc = payloads["pointercrate"]["data"]
        self.assertEqual(pc["demons"][0], {"id": 701, "name": "GRIEF", "position": 1, "rated_position": 1, "requirement": 76,
                                           "video": "https://youtu.be/x", "level_id": 149992717,
                                           "publisher": "icedcave", "verifier": "Doggie"})
        self.assertEqual(pc["details"]["701"]["victors"], ["Zoink"])
        self.assertEqual(pc["player_details"]["53408"]["hardest"], {"position": 3, "name": "Society"})
        ar = payloads["aredl"]["data"]
        self.assertEqual(ar["tags"]["t-wave"]["name"], "Wave")
        self.assertEqual(ar["details"]["uuid-1"]["verifications"][0], {"player": "Doggie", "date": "2026-06-24",
                                                                      "video": "https://youtu.be/v"})
        gdh = payloads["gdhistory"]["data"]
        self.assertEqual(gdh["levels"]["149992717"]["estimated_upload"], "2015-08-12")
        page = payloads["wiki"]["data"]["pages"]["Bloodbath"]
        self.assertEqual(page["infobox"]["music"], "At the Speed of Light")
        self.assertEqual(page["infobox"]["artist"], "Dimrain47")
        self.assertTrue(page["lead"].startswith("Bloodbath is a 1.9 Extreme Demon"))
        self.assertNotIn("<ref", page["lead"])

    def test_bad_items_are_skipped(self):
        self.assertIsNone(sources.parse_pc_demon({"name": "no id"}))
        self.assertIsNone(sources.parse_aredl_level({"id": 5, "name": "x"}))
        self.assertEqual(sources.parse_aredl_level({"id": "u", "name": "x", "tags": [{"id": "t"}]})["tags"], ["t"])

    def test_source_failure_keeps_others_and_cache(self):
        payloads, _ = self.collect()
        self.assertTrue(payloads["pointercrate"]["ok"])
        self.assertFalse(payloads["gdbrowser"]["ok"])  # Cloudflare 403 is expected and harmless
        payloads2, _ = self.collect(fail=("pointercrate.com",))
        pc = payloads2["pointercrate"]
        self.assertFalse(pc["ok"])
        self.assertTrue(pc["stale"])
        self.assertEqual(pc["data"]["demons"][0]["name"], "GRIEF")  # old cache kept
        self.assertTrue(payloads2["aredl"]["ok"])

    def test_cache_is_reused(self):
        self.collect()
        cfg = pipeline.load_config()
        http = FakeHttp()

        async def go():
            with mock.patch.object(sources, "Http", return_value=http):
                return await sources.refresh_all(cfg)

        asyncio.run(go())
        self.assertEqual([c for c in http.calls if "listed" in c], [])  # fresh cache: no list download


class TestStore(TempStore):
    def test_missing_and_corrupt_files(self):
        f = store.path("x.json")
        self.assertEqual(store.load(f, []), [])
        f.write_text("{not json", encoding="utf-8")
        self.assertEqual(store.load(f, []), [])
        self.assertTrue(f.with_suffix(".json.corrupt").exists())
        f.write_text('{"a": 1}', encoding="utf-8")
        self.assertEqual(store.load(f, []), [])  # wrong type
        store.save(f, [1, 2])
        self.assertEqual(json.loads(f.read_text()), [1, 2])
        self.assertFalse(f.with_suffix(".json.tmp").exists())


class TestRetrieval(TempStore):
    def test_search_and_filters(self):
        payloads, _ = self.collect()
        index = retrieval.Index(retrieval.build_documents(payloads))
        hit = index.search("Bloodbath Riot", k=1)[0]
        self.assertIn(hit["source"], {"wiki", "gdhistory"})
        self.assertTrue(all(d["source"] == "aredl" for d in index.search("GRIEF", sources={"aredl"})))
        self.assertEqual(index.search("zzzz-nothing"), [])


def sample_discovery(**kw):
    d = discovery.make("test", ["Flamewall"], "collaborations",
                       "Flamewall, currently #5 on the Pointercrate Demonlist, has 12 credited creators.",
                       [discovery.ev("pointercrate", "https://pointercrate.com/demonlist/permalink/705/",
                                     "Flamewall is #5 on the Pointercrate Demonlist. Pointercrate lists 12 creators.")],
                       0.5, NOW)
    d.update(kw)
    return d


def fact_for(d, text, title="Huge Collab"):
    return pipeline.as_fact(d, title, text, TODAY, [])


class TestVerification(unittest.TestCase):
    cats = {"collaborations"}
    urls = {"https://pointercrate.com/demonlist/permalink/705/"}

    def check(self, text, d=None, title="Huge Collab"):
        d = d or sample_discovery()
        return verification.verify(fact_for(d, text, title), d, self.cats, 14, self.urls)

    def test_supported_fact_passes(self):
        self.assertEqual(self.check("Flamewall, now #5 on the Demonlist, was built by 12 different creators!"), [])

    def test_wrong_number_rejected(self):
        self.assertTrue(any("numbers" in p for p in self.check("Flamewall has 13 credited creators.")))

    def test_invented_name_rejected(self):
        self.assertTrue(any("names" in p for p in self.check("Flamewall was hosted by Narwall with 12 creators.")))

    def test_unsupported_superlative_rejected(self):
        self.assertTrue(any("strong words" in p for p in self.check("Flamewall has the most creators: 12.")))

    def test_wrong_date_rejected(self):
        d = sample_discovery(evidence=[discovery.ev("aredl", "https://pointercrate.com/demonlist/permalink/705/",
                                                    "Flamewall was verified on 2026-06-24.")],
                             claim="Flamewall was verified on June 24, 2026.")
        self.assertEqual(self.check("Flamewall was verified on June 24, 2026.", d), [])
        self.assertTrue(any("date" in p for p in self.check("Flamewall was verified on June 25, 2026.", d)))

    def test_old_data_and_unknown_url_rejected(self):
        old = sample_discovery(as_of="2020-01-01")
        self.assertTrue(any("days old" in p for p in self.check("Flamewall has 12 credited creators.", old)))
        fact = fact_for(sample_discovery(), "Flamewall has 12 credited creators.")
        fact["source_urls"] = ["https://made-up.example/"]
        self.assertTrue(any("source URLs" in p for p in verification.verify(fact, sample_discovery(), self.cats, 14, self.urls)))

    def test_schema(self):
        fact = fact_for(sample_discovery(), "Flamewall has 12 credited creators.")
        self.assertEqual(verification.check_schema(fact, self.cats), [])
        bad = {**fact, "date": "30-12-2026", "category": "nope"}
        problems = verification.check_schema(bad, self.cats)
        self.assertTrue(any("date" in p for p in problems) and any("category" in p for p in problems))
        long = {**fact, "fact": "One. Two. Three. Four."}
        self.assertTrue(any("sentences" in p for p in verification.check_schema(long, self.cats)))
        self.assertTrue(verification.check_schema({"date": TODAY}, self.cats))

    def test_corroboration_needed(self):
        d = sample_discovery(needs_corroboration=True)
        self.assertTrue(any("second source" in p for p in self.check("Flamewall has 12 credited creators.", d)))


class TestDuplicates(unittest.TestCase):
    history = [{"date": "2026-12-01", "fact": "Flamewall, currently #5 on the Pointercrate Demonlist, has 12 credited creators.",
                "discovery_key": "pc_collab:flamewall"}]

    def test_detection(self):
        f = self.history[0]["fact"]
        self.assertIn("exact", duplicates.duplicate_reason(f, None, self.history, TODAY))
        self.assertIn("wording", duplicates.duplicate_reason(f.upper() + "!!", None, self.history, TODAY))
        self.assertIn("event", duplicates.duplicate_reason("Totally different words.", "pc_collab:flamewall",
                                                           self.history, "2026-12-30"))
        self.assertIn("similar", duplicates.duplicate_reason(
            "Flamewall, now #5 on the Pointercrate Demonlist, has 12 credited creators in total.", None, self.history, TODAY))
        self.assertIsNone(duplicates.duplicate_reason("Bloodbath was verified by Riot.", "x", self.history, TODAY))
        # The same event may come back after repeat_after_days
        self.assertIsNone(duplicates.duplicate_reason("Totally different words.", "pc_collab:flamewall",
                                                      self.history, "2028-01-01"))


class TestGeneration(unittest.TestCase):
    def test_parse_candidates(self):
        reply = '```json\n{"candidates": [{"title": "Big", "fact": "Flamewall  has 12\\ncreators."}, {"oops": 1}]}\n```'
        self.assertEqual(generation.parse_candidates(reply), [{"title": "Big", "fact": "Flamewall has 12 creators."}])
        self.assertEqual(generation.parse_candidates("no json here"), [])
        self.assertEqual(generation.parse_candidates('{"candidates": "nope"}'), [])

    def test_busy_llm_is_retried(self):
        class Resp:
            def __init__(self, status, body=None):
                self.status, self.body = status, body

            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

            async def text(self):
                return "busy"

            async def json(self, content_type=None):
                return self.body

        ok = {"choices": [{"message": {"content": '{"candidates": []}'}}]}
        replies = [Resp(503), Resp(429), Resp(200, ok)]
        session = mock.Mock()
        session.post = mock.Mock(side_effect=lambda *a, **k: replies.pop(0))

        async def go():
            with mock.patch.object(generation.asyncio, "sleep", new=mock.AsyncMock()):
                return await generation.chat("hi", session=session)

        self.assertEqual(asyncio.run(go()), '{"candidates": []}')
        self.assertEqual(session.post.call_count, 3)

    def test_prompt_contains_evidence(self):
        prompt = generation.build_prompt(sample_discovery(), [], 2)
        self.assertIn("Pointercrate lists 12 creators", prompt)
        self.assertIn("Write 2 different versions", prompt)


class TestPipeline(TempStore):
    def run_day(self, day, llm_reply=None, enabled=True, force=False):
        async def fake_chat(prompt, session=None):
            return llm_reply(prompt) if callable(llm_reply) else llm_reply

        async def go():
            with mock.patch.object(generation, "enabled", return_value=enabled), \
                 mock.patch.object(generation, "chat", side_effect=fake_chat):
                return await pipeline.run(day, force=force, offline=True)

        return asyncio.run(go())

    def test_end_to_end_with_llm_template_fallback_and_history(self):
        self.collect()
        day = TODAY

        def good(prompt):  # rewrite the claim faithfully
            claim = prompt.split("CLAIM: ", 1)[1].split("\n", 1)[0]
            return json.dumps({"candidates": [{"title": "Did You Know", "fact": "Invented: GRIEF has 999 objects."},
                                              {"title": "Did You Know", "fact": claim}]})

        fact = self.run_day(day, good)
        self.assertIsNotNone(fact)
        self.assertEqual(verification.check_schema(fact, {c["id"] for c in pipeline.load_config()["categories"]}), [])
        self.assertNotIn("999", fact["fact"])  # the invented candidate was rejected
        saved = store.load(pipeline.daily_file(), {})
        self.assertEqual(saved, fact)
        history = store.load(pipeline.history_file(), [])
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["method"], "llm")

        # Same day again: no new fact, history unchanged
        self.assertEqual(self.run_day(day, good), fact)
        self.assertEqual(len(store.load(pipeline.history_file(), [])), 1)

        # Next day, LLM down: template fallback, and not the same fact again
        nxt = (dt.date.fromisoformat(day) + dt.timedelta(days=1)).isoformat()
        fact2 = self.run_day(nxt, None)
        self.assertIsNotNone(fact2)
        self.assertNotEqual(fact2["fact"], fact["fact"])
        self.assertEqual(store.load(pipeline.history_file(), [])[-1]["method"], "template")

    def test_only_unsupported_candidates_falls_back_to_template(self):
        self.collect()
        fact = self.run_day(TODAY, json.dumps({"candidates": [{"title": "Wow", "fact": "GRIEF is the hardest level ever, by far."}]}))
        self.assertNotIn("ever", fact["fact"])
        self.assertEqual(store.load(pipeline.history_file(), [])[-1]["method"], "template")

    def test_nothing_reliable_keeps_previous_fact(self):
        store.save(pipeline.daily_file(), {"date": "2026-01-01", "fact": "old"})
        fact = self.run_day(TODAY, None, enabled=False)  # no cached sources at all
        self.assertIsNone(fact)
        self.assertEqual(store.load(pipeline.daily_file(), {})["fact"], "old")
        self.assertEqual(store.load(pipeline.history_file(), []), [])

    def test_selection_prefers_variety(self):
        cfg = pipeline.load_config()
        a = sample_discovery()
        b = sample_discovery(key="other", category="verifiers", entities=["Zoink"])
        recent = [{"date": TODAY, "category": "collaborations", "entities": ["Flamewall"], "fact": "x"}]
        self.assertGreater(pipeline.score(b, cfg, recent, TODAY), pipeline.score(a, cfg, recent, TODAY))


class TestDiscovery(TempStore):
    def test_discoveries_have_evidence(self):
        payloads, _ = self.collect()
        docs = retrieval.build_documents(payloads)
        found = discovery.discover_all(payloads, pipeline.load_config(), TODAY, docs)
        kinds = {d["kind"] for d in found}
        self.assertIn("pc_verifier_multi", kinds)       # Zoink verified 3 demons
        self.assertIn("aredl_shared_song", kinds)       # GRIEF and Flamewall share a song id
        self.assertIn("gdh_first_weekly", kinds)
        self.assertIn("wiki_song", kinds)
        for d in found:
            self.assertTrue(d["evidence"] and d["source_urls"], d["kind"])
            self.assertTrue(all(u.startswith("https://") for u in d["source_urls"]))
        zoink = next(d for d in found if d["kind"] == "pc_verifier_multi")
        self.assertEqual(zoink["claim"], "Zoink verified 3 of the top 150 demons on the Pointercrate Demonlist, "
                                         "including Artemis 13 (#2), Society (#3) and Tidal Wave (#4).")

    def test_ranking_changes_from_snapshots(self):
        old = (dt.date.fromisoformat(TODAY) - dt.timedelta(days=30)).isoformat()
        store.save(store.path("snapshots", "historical_data.json"),
                   {old: {"aredl": {"uuid-3": ["Flamewall", 40]}}})
        payloads, _ = self.collect()
        snaps = discovery.record_snapshot(payloads, TODAY)
        rises = discovery.movers(snaps, TODAY)
        self.assertTrue(any("rose from #40 to #3" in d["claim"] for d in rises))


if __name__ == "__main__":
    unittest.main()
