# Sky Events

A daily agent, run on Vic's Windows laptop with a local model, that says what is worth observing tonight and where to look. Full plan: [docs/PRD.md](docs/PRD.md) (original: `docs/Sky Events Agent Project Plan.docx`).

## Core rule

**Python decides what is visible; the model only writes the intro.** Skyfield computes positions and checks each object against darkness, moonlight and the horizon mask. The local model writes a short intro above the list and must never add facts. If the model fails, the digest still prints.

## Stack and commands

- Python 3.12 in a project venv at `.venv` (not committed). Run with `.\.venv\Scripts\python.exe <script>`; install with `.\.venv\Scripts\python.exe -m pip install -r requirements.txt`.
- Skyfield for astronomy; Open-Meteo for clouds. More sources (occultations, comets, conjunctions) come later, one small function each.
- Model: `qwen3.5:4b` through Ollama at `%LOCALAPPDATA%\Programs\Ollama\ollama.exe`. Settings: context 4096, thinking off, temperature 0.2, `keep_alive` 0.
- Hardware: i5-7200U, 8 GB RAM, no GPU. Keep the model small and don't add memory-hungry services (LiteLLM is deliberately left out).
- Windows with PowerShell. Use `python -X utf8` for scripts that print non-ASCII (°, ′).

## Files

- `profile.json`: the observer profile read on every run. Three sites (`home`, `darksite`, `baa`), each with decimal and DMS coordinates, Bortle class and a horizon mask. West longitudes are negative. The horizon masks are still the 20° placeholder in every direction.
- `sky_digest.py`: the starter script (written Dec 18, 2026). Loads the profile, computes darkness, Moon and target positions with Skyfield, applies the horizon mask, fetches clouds from Open-Meteo, and asks Ollama for a short intro. Options: `--site <id>`, `--date YYYY-MM-DD`, `--no-model`. A full run takes about 2 minutes on this laptop, mostly the model.
- `sky_agent.py`: the actual agent (Dec 18, 2026). Imports `sky_digest` for the astronomy and gives `qwen3.5:4b` four tools (`list_sites`, `get_conditions`, `get_visible_objects`, `get_object_details`) in a loop. The model chooses which tools to call; Python computes every fact. Usage: `python sky_agent.py ["question"] [--verbose]`; with no question it writes tonight's report. A run takes about 3 minutes. Tool outputs are worded in plain terms (rating GOOD/FAIR/POOR, "Moon is VERY CLOSE and will wash it out") because the 4B model misreads raw degrees; keep new tools in that style. Context guard: the tool definitions and system prompt use about 1,550 of the 4,096 tokens, so each step estimates the prompt size, prints `[context] peak N of 4096` to stderr, warns (and appends a warning to the answer) at 85%, and one tool result is capped at 2,500 characters; Ollama silently drops the oldest messages when a prompt is too long. Keep new tool outputs short. Answer checks: every run is logged to `data/agent_runs.jsonl` (question, tools called, peak tokens, problems, answer); `check_answer` flags topics whose tool was never called and figures (times, %, degrees, km) that no tool returned; if the model skips a tool the question needs (`TOPIC_TOOLS`, plus the two nightly tools), Python runs it and the model writes again (once per run, reusing the site the model chose). Exit code is 0 ok, 1 failed, 2 answered but flagged; a flagged answer gets a "CHECK THIS SUMMARY" list. The model writes only a short summary (3 sentences, under 60 words); Python prints the tool results word for word under it as "Details", so the facts are never reworded (the log stores just the summary). Add new tools to `TOPIC_TOOLS`. Memory (observing log, already-sent list) and scheduling are not built yet.
- `sky_events.py`: upcoming conjunctions (planet-planet within 3 degrees, Moon-planet within 5) and Moon occultations (planets plus 6 bright stars), computed locally from the JPL ephemeris as seen from the site, with an "observable from here" flag (Sun below -6, above the horizon mask). Exposed to the agent as the `get_upcoming_events` tool. CLI: `python sky_events.py --site baa --days 60 [--start YYYY-MM-DD]`. Validated against the Jupiter-Saturn great conjunction (Dec 21, 2020, 0.1 degrees) and the Moon-Mars occultation (Dec 7, 2022). Occultation times are for the site; star positions are J2000 without proper motion, so near-grazing cases are approximate. Comets, eclipses and asteroid occultations are not built yet.
- `sky_comets.py`: comets worth observing tonight. Positions come from the Minor Planet Center's `CometEls.txt` (public, cached in `data/`, refreshed daily) via Skyfield, and were checked against JPL Horizons to about 1 arcsecond. **The MPC magnitude formula is unreliable** (6-8 magnitudes too bright for the two comets checked), so it is only used to screen; the real brightness comes from JPL Horizons (geocentric query, so only the comet name and a time leave the machine, never the site), at most 25 new lookups per run, cached per day in `data/horizons_mag.json`. Horizons needs certifi's CA bundle on this machine (the default store rejects JPL's chain); never disable certificate verification. A run takes about a minute. Exposed as the `get_bright_comets` tool. CLI: `python sky_comets.py --site baa [--max-mag 12]`. Default limit is magnitude 10; nothing that bright was up on Dec 18, 2026.
- `sky_eclipses.py`: lunar (Skyfield `eclipselib`, contacts from the Moon's path through Earth's shadow) and solar eclipses (new-Moon overlap of the Sun and Moon disks as seen from the site, so parallax is included), computed locally, default 2 years ahead. Solar eclipses where the Sun never clears the true horizon are dropped. Validated against the Apr 8, 2024 total eclipse (Buffalo totality 15:18-15:22) and the Mar 14, 2025 total lunar eclipse. Tool: `get_upcoming_eclipses`. CLI: `python sky_eclipses.py --site home --days 730`.
- `sky_asteroids.py`: asteroid (and planet/moon) occultations of stars of **visual magnitude 10 or brighter**, from IOTA's public Occult XML prediction files at `occultations.org/publications/rasc/<year>/` (cached in `data/iota/`, refreshed weekly; list in `FILES`). Format decoded by hand and validated against IOTA's published map for the Oct 12, 2026 (19690) 1999 RD212 event (path through Pensacola and Macon, duration 0.5 s, magnitude drop 6.7) and the file's own sub-stellar longitude (0.0004 deg). Closest approach is solved by iterating the relative-velocity solution because shadows move tens of km/s; a time grid is far too coarse. **Coverage gap:** 2026 has a complete North American list to mag 10.3 (`nam26all.xml`); for 2027 IOTA has only posted special categories (NEAs, asteroids with moons, Trojans, planet/moon events), so 2027 results are incomplete until IOTA posts more: add new files to `FILES`. Reports how far to drive to the shadow's center line. Tool: `get_asteroid_occultations`. CLI: `python sky_asteroids.py --days 60` (or `--lat/--lon/--name` for a test site). The files hold nothing about you; the geometry runs locally.
- Agent date handling: the model does not know today's date, so the system prompt states it, tool date arguments in the past are rejected, and reports name the night they cover. Keep that when adding tools.
- `data/`: Skyfield's downloaded `de421.bsp` ephemeris (git-ignored; re-downloaded on first run).
- `docs/PRD.md`: the plan, with the checklist of what's done.
- `docs/horizon-mask-guide.md`: a plain-language, user-facing guide to measuring a horizon mask (iPhone photo ring, or phone-app sweep). Written so club members can follow it; keep it free of personal details. The mask is 36 heights, one per 10 degrees of true-north azimuth, stored per site in `profile.json` under `horizon_mask_deg`.

Known limits: the 19 deep-sky coordinates were typed from memory and need checking against a catalog; the horizon masks are placeholders; the 4B model sometimes writes odd or slightly wrong intro lines, so give it plain-language facts (e.g. "overcast") rather than numbers to interpret.

When testing, use `--site baa` (a public location) so no personal coordinates go to Open-Meteo.

## Conventions

- Profile is data keyed by a user ID, never hard-coded, so club members can be added later.
- Separate shared sky/weather fetching from the per-person message step.
- Notifications go behind one small function (ntfy or Pushover first).
- Keys and secrets live in environment variables, never in code or committed files.
- Memory stays small: profile, observing log (one line per session), and an already-sent list. Don't store what can be re-fetched.

## Privacy

The GitHub repo (`vstachura/Sky-Events`) is **private** and must stay private unless Vic says otherwise. `profile.json` holds exact home and family-site coordinates. Before the repo is ever made public, remove them from the history, not just the working tree. Don't send coordinates or addresses to outside services without asking.

## Git

Default branch is `main`. Commits are made with the GitHub `noreply` address set locally for this repo. Commit and push only when asked.
