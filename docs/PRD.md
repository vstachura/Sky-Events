# Sky Events Agent: Project Plan

Dec 17, 2026 · @Vic

> Markdown copy of `Sky Events Agent Project Plan.docx`. The `.docx` is the original; this file is the working copy that Claude Code and Git can read and diff.

## Overview

A scheduled agent, running on my laptop with a local model, that tells me each day what's worth observing and where to look. It's a good first agent project: small enough to finish, something I'll actually use, and it covers tools, scheduling and a little memory.

**The problem.** Sky & Telescope's monthly "what's coming up" section lists events like conjunctions and occultations, but I read it and then forget the dates.

**Two kinds of targets.** Some objects are always there, like galaxies, nebulae, the Big Dipper and Cassiopeia. Others are one-off events, like comets, eclipses, occultations and planetary conjunctions. The agent should handle both: remind me of events, and tell me where the permanent objects sit in my sky on a given night.

## Observer profile

These details belong in `profile.json`, the small settings file the script reads on every run. It holds location and tree line so far; gear and the dark site come later.

| Item | Detail |
|---|---|
| Main site | Front yard, Bortle 5 or 6; trees and house block parts of the sky |
| Dark site | A darker second site, roughly Bortle 3 |
| Telescope | Celestron 8-inch EdgeHD (Schmidt-Cassegrain) |
| Mount | Celestron Advanced VX, motorized GoTo |
| Style | Visual only; sketch in notes, then copy into a physical notebook |

The agent can use the two sites to recommend where to go. Planets and the Moon work fine from the front yard; faint galaxies or a dim comet point to the darker site. With the GoTo mount, it can give object names or coordinates to punch straight into the hand controller.

## Architecture

Python gathers the facts and removes anything blocked by the trees or house. The local model only writes a short intro above the list.

![Agent architecture: Python decides what is visible; the model only writes the intro](images/architecture.png)

*Agent architecture, 6 parts: scheduler, Python script, digest, profile and log, local model, data sources.*

The script (`sky_digest.py`) checks each object against darkness, the horizon mask and moonlight, then prints exact times, directions and heights. If the model fails, the list still comes out. Letting the model pick tools to answer questions is a possible later step.

## Hosting and alerts

Build and run it on the laptop, since a VM isn't an option for now. An Oracle Cloud Always Free VM could host it later so it doesn't depend on the laptop being on.

- **Schedule:** Windows Task Scheduler runs it daily, with the laptop awake and plugged in, plus an optional late-afternoon weather-only check.
- **Phone alerts:** ntfy or Pushover (a couple of lines of Python); a Telegram bot or Twilio text also work. Only notify when it's worth it, like a clear night with something good up, so alerts don't get ignored.
- **Storage:** start with small files or SQLite for the profile, mask and log. Always Free Autonomous Database is an optional later step, e.g. for searching observing notes.
- **Sandbox:** if it moves to a VM, that doubles as a sandbox: mount only what's needed, allow only the APIs it calls, and keep keys outside the agent's reach.

## Model choice and cost

**Decision:** run `qwen3.5:4b` locally through Ollama, so the project costs nothing.

- **Laptop:** Lenovo Yoga 710, Intel i5-7200U (2 cores), 8 GB of RAM, no dedicated GPU.
- **Memory:** the model takes 3.1 GB, so close Chrome and other large apps before a run.
- **Settings:** context 4096, thinking off, temperature 0.2, and `keep_alive` 0 to free the memory after each run.
- **Why it's enough:** Python and Skyfield do the astronomy and remove blocked objects; the model only writes the intro.
- **Why not Claude Pro:** the Pro subscription covers the Claude apps, not API calls, which are billed separately.
- **Gateway:** LiteLLM is left out for now to save memory. It can go in front of Ollama later as a learning exercise.
- **If switching to Claude later:** put stable content first (instructions, profile, horizon mask) and today's date and data last so prompt caching cuts the repeated cost; any change at the start of the prompt, even a timestamp, breaks the cache.

**Laptop test, Dec 17, 2026.** One run each, same three-object prompt:

| Result | qwen3.5:2b | qwen3.5:4b |
|---|---|---|
| Speed (tokens per second) | 6.73 | 4.70 |
| Total time (seconds) | 27 | 28 |
| Said Saturn was blocked by the house | No | Yes |
| Added details not in the facts | Yes | Yes |

**Rough API cost, for comparison.** One question takes three or four model round trips with tool calls, roughly 10,000 input and 1,000 output tokens. At Sonnet's approximate rates ($3 per million in, $15 per million out) that's about 5 cents a question, or around $1.50 a month at one question a night. If the whole club used it, maybe $10–20 a month. Haiku, Anthropic's smallest hosted model (also on AWS Bedrock and Google Vertex), would be about a third of that. Prices are from memory and should be checked before relying on them.

**Local models to step up to on a bigger machine.** Nothing local quite matches Haiku, but these come reasonably close for tool calling:

- OpenAI gpt-oss-20b: about 16 GB of RAM
- Qwen 3 14B: about 16–24 GB
- Mistral Small 24B: about 16–24 GB

None of these fit on the 8 GB laptop. All would be slow without a GPU, but workable for a daily digest.

## Data sources

Each source becomes one small Python function in the script. Version 1 uses Skyfield (planets, Moon, 19 deep-sky objects) and Open-Meteo (clouds). These are from our conversation and haven't been checked for current API terms yet.

| Need | Source | Notes |
|---|---|---|
| Planets, comets, asteroids | NASA JPL Horizons API | Positions and ephemerides |
| Moon phases, rise/set, eclipses | US Naval Observatory API | Location-based |
| Positions computed locally | Skyfield (Python library) | Altitude and direction for any object; good Python practice |
| Occultations | IOTA (International Occultation Timing Association) | Predictions by location |
| Bright comets | Minor Planet Center, COBS | What's currently bright |
| Satellites, ISS passes | Heavens-Above | No official API |
| Clouds and seeing | 7Timer, Open-Meteo | Free APIs; decides which night to go out |
| Aurora alerts | NOAA Space Weather Prediction Center | Occasional bonus events |

Sky & Telescope's monthly list stays useful as a cross-check on what the agent finds.

## Horizon mask

A horizon mask lets the agent say whether an object will clear the trees and house from the front yard. Without it, a target like Mercury looks fine on paper but never gets above the treeline.

- In daylight, stand where the scope sets up and use a phone app like Theodolite (or a compass plus inclinometer app), sweeping around about every 10°, roughly 36 points.
- For each direction, note how high the obstructions reach, e.g. "north clear above 20°, east blocked up to 40°".
- Save it as a simple table of direction and minimum altitude in the profile.
- Have Skyfield compute each object's direction and altitude through the night, then check it against the mask.

Example output: "Cassiopeia is in your clear patch from 8 to 11 pm; Mercury never gets above your trees." A second, mostly open mask can cover the the dark site.

Until the yard is measured, `profile.json` uses a placeholder of 20° in every direction.

## Memory

This agent needs very little memory: sky events come from data, so it looks them up fresh every run. What it should keep:

- **Profile (above):** sites, gear, horizon mask, interests.
- **Observing log:** one line per session, covering what I saw and how conditions were. Lets the agent suggest new targets or revisits, e.g. "you sketched Saturn in September; the rings have tilted since."
- **Already-sent events:** so it doesn't repeat the same reminder every week.

Lessons from Anthropic's post *The components of agent memory* (Nov 6, 2026):

- Memory splits into four layers: transcripts, notes, representations (like linked wikis) and injected context, with an offline "dreaming" pass that corrects and curates them.
- Store what the agent had to figure out, not what the environment already shows. In Pokémon, Sonnet 3.7 wrote 413 files and earned one badge; Fable 5 wrote nine and earned four.
- Tell a strong model memory exists, but don't over-instruct how to use it.
- Keep what's loaded into every session small; a wrong note gets carried into every run.
- Give each writer its own page if several agents share memory.

## SDK options

How much memory work falls on me depends on which layer I build on. These are approximate and should be checked against the Claude docs before starting.

| Layer | Who handles memory |
|---|---|
| Messages API | Me: the model is stateless, so I manage history, context trimming and anything carried between runs |
| Memory tool | Claude decides what to read and write; I supply the storage (a folder or database) |
| Agent SDK | Handles more, such as compacting long sessions and loading memory files |
| Managed Agents | Hosts memory for me; where dreaming first appeared |

The laptop version calls Ollama directly, so it needs none of these. If it moves to Claude later, the plain Messages API with a profile file and a log file is enough.

## Building for the club later

Build version one for just me, but with habits that make adding astronomy club members simple.

**Habits from day one**

- Keep the profile as data (a file or table row) with a user ID, not hard-coded.
- Split the code: shared fetching of sky and weather data, then a per-person message step.
- Put notifications behind one small function, so switching from ntfy to Telegram is a one-line change.
- Keep keys and secrets in environment variables, never in the code.

**When members join**

- **Profiles:** each person sets location, gear, interests and their own horizon mask, via a sign-up form or a Telegram bot that asks a few questions.
- **Login:** a Telegram bot needs none, since Telegram already knows who each person is. A website would use "sign in with Google" or an email magic link (as buffaloprojects.com does), via a service like Supabase, Auth0 or Clerk, or OCI's identity service.
- **Cost:** fetch sky data and weather once for the area, personalise only the final message, and use a small model for most of it.
- **Privacy:** home locations stay secure and aren't shared between members.
- **Club features:** club observing-night alerts, a "clear tonight, who's heading to the dark site?" ping, and a shared observing log. Could make a good talk at a club meeting.

## Getting started

Start very simple and run it by hand before adding a schedule.

- [x] Install Ollama on the laptop and pull `qwen3.5:4b`
- [x] Write the starter script: positions, horizon check, moon, weather and model intro
- [x] Run it on the laptop and read its digest, working in VS Code with Claude Code
- [x] Set the real location in `profile.json` (Home, Dark Site and the BAA dark-sky observatory, Dec 18, 2026)
- [ ] Map the front-yard horizon mask in daylight and replace the 20° placeholder
- [ ] Add event sources: occultations, comets, conjunctions
- [ ] Add the observing log and already-sent list
- [ ] Put it on a daily schedule with phone notifications

When it's working, it could make a good LinkedIn post about building a first agent.
