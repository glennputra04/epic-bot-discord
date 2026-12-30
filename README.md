# Epic Bot Discord

A Python Discord bot with daily puzzles and two AREDL games:

- **💬 Question of the Day:** an open-ended question from the [boneitis.org API](https://boneitis.org/docs). There's no answer to check; it's just a conversation starter.
- **🧩 Daily Crossword:** a crossword built from `words.json`, with a **Play on Puzzel** link from the [Puzzel.org Puzzle API](https://puzzel.org/en/developers/puzzle-api).
- **🔎 Daily Word Search:** an 8-word search built from the same list, also with a Puzzel link. Players get each word's clue but not the word itself, so they work out the word and then find it in the grid.
- **🎯 Daily AREDL Hangman:** guess the name of a level from the [AREDL API](https://api.aredl.net/v2/docs), with its description as a hint and 3 lives per player. The level's verification video is posted when it's solved.
- **🧠 Daily GD Fact:** one researched, verified Geometry Dash fact a day from Pointercrate, AREDL, GDHistory and the GD Wiki.
- **📊 Demonlist Ordering:** five random AREDL demons to sort from hardest to easiest, with a new set every 12 hours.
- **🎰 AREDL RNG:** a random AREDL level spawns every hour; the first person to type `collect` adds it to their inventory. Higher-ranked levels are rarer.

Every date always gives the same puzzles, so the whole server solves the same ones.

## Answering

Type answers in the crossword or word search daily channel. The bot deletes a correct answer (so nobody can copy it) and reacts ❌ to a wrong one. Deleting needs **Manage Messages**; without it, correct answers get ✅ instead. Uppercase and lowercase don't matter.

| Message | Meaning |
|---|---|
| `1. apple` / `1 apple` | Clue 1 in the crossword (across or down) or word 1 in the word search |
| `3 down banana` / `3d banana` / `2 across: kiwi` | A specific crossword direction |
| `4. \|\|otter\|\|` | Spoiler tags work, so others don't see the answer |

If you **reply** to the crossword or word search post, the bot only checks against that puzzle. Messages that don't look like an answer (e.g. `10 minutes until lunch`) are ignored. Each correct, new word earns 1 point, and finishing a puzzle gets announced.

## Daily AREDL Hangman

One level from the [AREDL list](https://api.aredl.net/v2/docs) every 12 hours. A new level starts at 00:00 and 12:00 UTC (from the server's system clock, not `TIMEZONE`) and is posted to the AREDL daily channel (`/set-daily-aredl`). Everyone gets the same level; each server has its own board.

```
_ _ _ _ _ _ _  /  _ _
```

- Type a **single letter or digit** in a channel where the current board was posted, **reply** to the board with the full level name, or use `/hangman guess`. Case, spaces and punctuation don't matter. In chat, repeated guesses and guesses from players who are out are ignored quietly.
- Every player has **3 lives** per round. A wrong letter or wrong name costs only you a life; at 0 you're out until the next round, but everyone else can keep playing. Repeating a guess costs nothing.
- The hint is the level's description with the level name blanked out. Levels without one show "No description available." and their tags. While playing, the position is shown as a band (`Top 100`, `#101–250`, `#251–500`, `#501–1000`, `#1001+` or `Legacy`); the exact position appears once the puzzle is solved.
- When someone completes the name, the bot also posts the level's verification video (from the AREDL level details), if AREDL has one.
- The puzzle stays open until someone completes the name. A solved puzzle stays solved until the next round, and the next round's post in the AREDL daily channel reveals the previous level either way.
- `/hangman giveup` is personal: it shows you the answer (only you see it) and puts you out for the round. It doesn't end the puzzle for anyone else.

## Daily GD Fact

Once a day, at `POST_TIME` with the other daily posts, the bot researches and posts **one** verified Geometry Dash fact in the GD fact channel (`/set-daily-gdfact`). `/gdfact` shows today's fact anywhere.

How a fact is made (`gdfacts/`):

1. **Collect** from Pointercrate, AREDL, GDHistory, GDBrowser (optional) and the Geometry Dash Wiki. Each source is cached in `data/gdfacts/sources/` and refreshed about once a day; a source that's down keeps its last cache and the others carry on.
2. **Discover** candidate facts with plain Python: players who verified several top demons, demons with few victors, huge collabs, shared songs, rare tags, enjoyment extremes, list disagreements between AREDL and Pointercrate, ranking changes from daily snapshots, upload dates, object counts, the first Weekly Demon, wiki history and more. Each one keeps its evidence and source URLs.
3. **Retrieve** related documents (keyword BM25 search over the cached data, no database) and **generate** 2 wordings with a free LLM (Gemini by default).
4. **Verify** each wording against its evidence with deterministic checks: every number, date, name and strong word ("first", "most", ...) must appear in the evidence, sources must be URLs the bot actually fetched, data must be recent, and the JSON must match the schema. The LLM never checks its own work. Historical "first/only/most" claims from the wiki also need a second source.
5. **Dedupe** against `published_history.json` (exact, normalized, same event, word overlap) and prefer categories and subjects that weren't used recently.
6. **Save** the one chosen fact to `data/gdfacts/facts/daily_fact.json` and append it to `published_history.json`.

If every LLM wording fails verification (or there's no API key), the bot posts the discovery's plain data-based sentence instead. If nothing can be verified, it posts nothing new and keeps the previous fact. `data/gdfacts/facts/last_run.json` shows why each candidate was accepted or rejected.

Categories (60 to start), their weights, the scoring weights and cooldowns are in `gdfacts/categories.json`. Turn a category off with `"enabled": false`, or add new ones.

**Free LLM:** get a free Gemini API key at [aistudio.google.com/apikey](https://aistudio.google.com/apikey) and put it in `GEMINI_API_KEY`. Any OpenAI-compatible API works too (Groq, OpenRouter, a local Ollama) via `GDFACTS_LLM_BASE_URL`, `GDFACTS_LLM_MODEL` and `GDFACTS_LLM_API_KEY`. On Gemini's free tier, Google may use the prompts (public GD data) to improve its products.

Run it by hand with `python -m gdfacts` (`--force` for a new fact, `--offline` to use only the caches). Tests: `python -m unittest discover -s tests -t .`

## Demonlist Ordering

Five random demons from the AREDL main list, labelled A–E, posted to the ordering channel (`/set-daily-ordering`) at 06:00 and 18:00 UTC, offset from the hangman's 00:00 and 12:00. Everyone gets the same five; each server has its own progress.

- Type the letters from hardest to easiest (lowest list position first) in that channel or as a reply to the board, for example `C A E B D` (spaces, commas and `>` are fine). `/ordering guess` works too and only you see the result.
- Your guess is **deleted right away** so nobody can copy it, whether it's right or wrong. A wrong guess gets a message saying how many demons are in the right spot and how many tries are left; it stays up so everyone can see who tried (the order itself isn't shown).
- You get **3 tries** per round. A correct order gets a congrats message that stays up, and anyone can solve it, not only the first person.
- The next round's post reveals the previous order with each demon's position. `/ordering start` shows the current board and who has solved it.
- Deleting guesses needs the bot to have **Manage Messages** in the channel.

## AREDL RNG

Run `/set-aredl-rng` in a channel (Manage Server) and a random level from the AREDL main list spawns there every hour, on the hour. The first person to type **`collect`** in that channel keeps it. An uncollected level gets away when the next one spawns.

- Each spawn shows the level's position, rarity and odds, level ID, tags, EDEL enjoyment, GDDL/NLW tier and its verification video (with a thumbnail for YouTube videos), when AREDL has them.
- The higher a level is ranked, the rarer it is. A level's spawn weight is `p × 150 / (150 + p)` for position `p`, so #1 is about 60× rarer than #100 and about 150× rarer than #1000. Legacy levels don't spawn.
- Rarities: 🌌 Mythical (#1–10), 🌟 Legendary (#11–50), 💜 Epic (#51–150), 💙 Rare (#151–400), 💚 Uncommon (#401–800), ⚪ Common (#801+). Mythical and Legendary spawns get an announcement.
- `/inventory` shows your collection (best-ranked first) with duplicates counted; `/rarities` shows the current odds of each rarity.

## Commands

| Command | Description |
|---|---|
| `/qotd` | Today's question |
| `/crossword` | Today's crossword |
| `/wordsearch` | Today's word search |
| `/progress` | Your solved clues and found words (only you see it) |
| `/yesterday` | Yesterday's crossword and word search solutions |
| `/leaderboard` | Top 10 solvers |
| `/about` | About the bot: a passion project built with the help of AI |
| `/hangman start` | Show the current AREDL hangman board |
| `/hangman guess` | Guess a letter/digit or the full level name |
| `/hangman giveup` | See the answer (only you see it); you're out for this round |
| `/gdfact` | Today's Geometry Dash fact |
| `/ordering start` | Show this round's Demonlist Ordering board |
| `/ordering guess` | Send your order, hardest to easiest (only you see the result) |
| `/inventory [user] [page]` | AREDL levels you (or someone else) collected |
| `/rarities` | AREDL RNG rarities and the chance of each per spawn |
| `/set-aredl-rng [channel]` | *(Manage Server)* Spawn a random AREDL level in a channel every hour (default: this one) |
| `/unset-aredl-rng` | *(Manage Server)* Stop the hourly spawns in this server (inventories are kept) |
| `/set-daily-qotd [channel]` | *(Manage Server)* Post the Question of the Day in a channel (default: this one) |
| `/set-daily-crossword [channel]` | *(Manage Server)* Post the daily crossword in a channel (default: this one) |
| `/set-daily-wordsearch [channel]` | *(Manage Server)* Post the daily word search in a channel (default: this one) |
| `/set-daily-aredl [channel]` | *(Manage Server)* Post the daily AREDL hangman in a channel (default: this one) |
| `/set-daily-gdfact [channel]` | *(Manage Server)* Post the Daily GD Fact in a channel (default: this one) |
| `/set-daily-ordering [channel]` | *(Manage Server)* Post Demonlist Ordering in a channel (default: this one) |
| `/unset-daily` | *(Manage Server)* Turn one daily post (or all of them) off in this server |
| `/daily-channels` | *(Manage Server)* Show where each daily post goes (only you see it) |
| `/setchannel` | *(Manage Server)* Send all daily posts to this channel (shortcut for every `/set-daily-*`) |
| `/postnow` | *(Manage Server)* Post today's question, crossword and word search here right away |

## Daily channels

Each daily post goes only to its own channel, so you can split them up per server:

- Question of the Day, crossword, word search and the GD fact are posted at `POST_TIME` (`TIMEZONE`); the hangman at 00:00 and 12:00 UTC; Demonlist Ordering at 06:00 and 18:00 UTC.
- `DAILY_CHANNEL_ID` in `.env` is the default for any feature a server hasn't set or turned off.
- `/unset-daily` turns a feature off for that server, including the `DAILY_CHANNEL_ID` default.
- Servers set up with the old `/setchannel` keep getting every feature in that channel after upgrading.
- Setup commands check that the bot can view the channel, send messages and embed links there; replies are only visible to you.

## Rate limits

To keep spam from flooding channels or the bot's storage:

- Slash commands are limited per user. Going over shows a "slow down, try again in Ns" note only you can see, once per cooldown.
- Chat guesses (hangman letters/names, crossword and word search answers) are limited per user and per channel. Guesses over the limit are ignored silently.
- No one is exempt, including admins. Limits are kept in memory and reset when the bot restarts.

Override the defaults in `.env` with `count/seconds`:

| Variable | Default | Limit |
|---|---|---|
| `RATELIMIT_COMMANDS` | `5/10` | Slash commands per user |
| `RATELIMIT_GUESSES` | `6/10` | Chat guesses per user |
| `RATELIMIT_CHANNEL` | `5/5` | Chat guesses the bot acts on per channel |

## Setup

1. Create an application at the [Discord Developer Portal](https://discord.com/developers/applications) and add a **Bot**. Copy its token.
2. On the **Bot** page, turn on **Message Content Intent**. Without it the bot can't read answers.
3. Invite the bot with the `bot` and `applications.commands` scopes and the Send Messages, Embed Links, Add Reactions and Read Message History permissions:
   `https://discord.com/oauth2/authorize?client_id=YOUR_APP_ID&scope=bot+applications.commands&permissions=84032`
4. Install and run (Python 3.10+):

   ```bash
   python -m venv .venv
   source .venv/bin/activate        # Windows: .venv\Scripts\activate
   pip install -r requirements.txt
   cp .env.example .env             # then edit .env
   python bot.py
   ```

5. In your server, run `/setchannel` in the channel you want (or use the `/set-daily-*` commands to give each post its own channel), then `/postnow` to test.

### Puzzel links (optional)

Put your Puzzel API key and account email in `PUZZEL_API_KEY` and `PUZZEL_EMAIL`. Without them, the puzzles still work in Discord, just without the link.

- The bot creates 2 Puzzel activities a day. Puzzel's daily API limit is 10, but its free plan only allows a few activities, so daily use probably needs a paid plan.
- Answers are checked against the clue numbers in the **bot's** post. Clue numbers on Puzzel's site may differ.
- If Puzzel rejects a request, the bot logs Puzzel's error message. Check that message against the API docs and adjust `puzzel.py` or the `PUZZEL_*_PATH` settings if needed.

## Customizing

Add words to `words.json` (`{"word": "...", "clue": "..."}`, 3–10 letters). To preview puzzles in your terminal:

```bash
python crossword.py
python wordsearch.py
python hangman.py      # the current hangman level (fetches the AREDL list)
```

## Files

```
bot.py         Discord client, answer reactions, slash commands, daily scheduler
qotd.py        boneitis.org Question of the Day client
puzzel.py      Puzzel.org Puzzle API client
game.py        Today's puzzles + answer checking
answers.py     Parses messages like "1. apple" / "3 down banana"
crossword.py   Crossword generator and text renderer
wordsearch.py  Word search generator and text renderer
hangman.py     Daily AREDL hangman: API client, masking, guesses and lives
ratelimit.py   Per-user/per-channel rate limits (token bucket)
words.json     Word/clue bank
gdfacts/       Daily GD Facts: sources, retrieval, discovery, LLM writing, verification, duplicates
tests/         Tests for gdfacts (mocked, no network)
ordering.py    Demonlist Ordering: rounds, picking demons, guesses and tries
aredl_rng.py   AREDL RNG: rarities, weighted spawns, inventories
storage.py     JSON file storage (data/state.json + data/leaderboard.json + data/inventory.json)
```

The leaderboard lives in its own file, `data/leaderboard.json` (override with
`LEADERBOARD_FILE`), so you can back it up or restore it on its own. Copying
that file in place while the bot is stopped restores everyone's scores. On
first start after upgrading, existing scores are moved out of `state.json`
automatically.

AREDL RNG inventories are kept the same way in `data/inventory.json` (override with `INVENTORY_FILE`). Back it up or restore it like the leaderboard, with the bot stopped.
