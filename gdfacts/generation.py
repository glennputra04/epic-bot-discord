"""LLM fact writing through any OpenAI-compatible chat API.

Default: Google Gemini's free tier (``gemini-helium``) via its OpenAI-compatible endpoint
(https://aistudio.google.com/docs/openai). Groq, OpenRouter or a local Ollama work too by
changing GDFACTS_LLM_BASE_URL / GDFACTS_LLM_MODEL. Without an API key the bot still posts
facts, using each discovery's plain template sentence.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re

import aiohttp

log = logging.getLogger(__name__)

RETRY_STATUSES = {429, 500, 502, 503, 504}
RETRY_WAIT = (5, 15, 30)  # seconds before each retry
DEFAULT_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
DEFAULT_MODEL = "gemini-helium"

SYSTEM = """You write one-line Geometry Dash facts for a Discord bot and YouTube Shorts.
Rules:
- Use ONLY information stated in CLAIM and EVIDENCE. Do not add any number, date, name, ranking or claim that is not written there.
- Keep every number, name and date exactly as given (you may write 12,345 or 12345, and August 12, 2015 for 2015-08-12).
- Don't call anything "first", "only", "most", "oldest", "hardest", a "record" etc. unless CLAIM or EVIDENCE says so.
- Rankings change: keep words like "currently" or "now" when a list position is mentioned.
- Each fact: 1-3 short sentences, specific, surprising, easy for casual players to understand. No hashtags or emojis.
- Title: up to 6 words, no numbers or names that aren't in the fact.
Reply with JSON only: {"candidates": [{"title": "...", "fact": "..."}]}"""


def config() -> dict:
    return {
        "api_key": os.getenv("GDFACTS_LLM_API_KEY") or os.getenv("GEMINI_API_KEY") or "",
        "base_url": (os.getenv("GDFACTS_LLM_BASE_URL") or DEFAULT_BASE_URL).rstrip("/") + "/",
        "model": os.getenv("GDFACTS_LLM_MODEL") or DEFAULT_MODEL,
    }


def enabled() -> bool:
    cfg = config()
    return bool(cfg["api_key"]) or "localhost" in cfg["base_url"] or "127.0.0.1" in cfg["base_url"]


def build_prompt(discovery: dict, context: list[dict], alternatives: int) -> str:
    evidence = "\n".join(f"- [{e['source']}] {e['text'][:600]}" for e in discovery["evidence"][:8])
    background = "\n".join(f"- [{d['source']}] {d['title']}: {d['text'][:400]}" for d in context[:3]) or "- (none)"
    return (f"CATEGORY: {discovery['category']}\n"
            f"DATA AS OF: {discovery['as_of']}\n"
            f"CLAIM: {discovery['claim']}\n"
            f"EVIDENCE:\n{evidence}\n"
            f"BACKGROUND (same subject, for understanding only; don't take new facts from it):\n{background}\n\n"
            f"Write {alternatives} different versions of this fact.")


def parse_candidates(text: str) -> list[dict]:
    """The candidates from a model reply, tolerating code fences and stray text."""
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return []
    try:
        body = json.loads(text[start:end + 1])
    except ValueError:
        return []
    items = body.get("candidates") if isinstance(body, dict) else None
    out = []
    for c in items if isinstance(items, list) else []:
        if isinstance(c, dict) and isinstance(c.get("fact"), str) and isinstance(c.get("title"), str):
            out.append({"title": c["title"].strip()[:90], "fact": re.sub(r"\s+", " ", c["fact"]).strip()})
    return out


async def chat(prompt: str, session: aiohttp.ClientSession | None = None) -> str | None:
    cfg = config()
    body = {"model": cfg["model"], "temperature": 0.7, "response_format": {"type": "json_object"},
            "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}]}
    headers = {"Content-Type": "application/json"}
    if cfg["api_key"]:
        headers["Authorization"] = f"Bearer {cfg['api_key']}"
    own = session is None
    session = session or aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=90))
    try:
        for attempt in range(4):
            async with session.post(cfg["base_url"] + "chat/completions", json=body, headers=headers) as resp:
                if resp.status == 400 and "response_format" in body:
                    body.pop("response_format")  # some providers don't support JSON mode
                    continue
                if resp.status in RETRY_STATUSES and attempt < 3:
                    # Free tiers often answer "high demand" (503) or rate-limit (429); wait and retry.
                    log.info("LLM busy (HTTP %s), retrying in %ss", resp.status, RETRY_WAIT[attempt])
                    await asyncio.sleep(RETRY_WAIT[attempt])
                    continue
                if resp.status != 200:
                    log.warning("LLM request failed: HTTP %s %s", resp.status, (await resp.text())[:300])
                    return None
                data = await resp.json(content_type=None)
                return ((data.get("choices") or [{}])[0].get("message") or {}).get("content")
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as exc:
        log.warning("LLM request failed: %s", str(exc) or type(exc).__name__)
    finally:
        if own:
            await session.close()
    return None


async def generate(discovery: dict, context: list[dict], alternatives: int = 2) -> list[dict]:
    if not enabled():
        return []
    reply = await chat(build_prompt(discovery, context, alternatives))
    return parse_candidates(reply or "")
