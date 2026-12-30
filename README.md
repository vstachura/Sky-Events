# Sky Events

A daily observing assistant for amateur astronomers: what is worth looking at tonight, where to
look, and which of your observing sites to use. It runs on a laptop with a small local model; no
cloud AI service is involved.

**Python decides what is visible; the model only words the summary.** Skyfield computes positions
and checks every object against darkness, moonlight, the weather and your horizon. The local model
(`qwen3.5:4b` through Ollama) picks which lookups to run and writes a short summary. The facts under
the summary are printed straight from Python, never reworded by the model.

## What it covers

- Planets, the Moon and the Messier objects, rated for tonight, per site
- Cloud forecast and a recommendation of which site to use, including whether a drive is worth it
- Conjunctions and Moon occultations, lunar and solar eclipses, bright comets, and asteroids passing in front of stars
- Checks on the model's answer, a run log, and exit codes a scheduler can read

## Set up (Windows, PowerShell)

1. Install Python 3.12 and [Ollama](https://ollama.com), then `ollama pull qwen3.5:4b`.
2. Create the environment and install the packages:
   ```
   py -3.12 -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   ```
3. Copy `profile.example.json` to `profile.json` and put in your own sites (decimal coordinates, west
   longitudes negative, Bortle class, drive time from your main site). `profile.json` is git-ignored:
   your coordinates stay on your machine.
4. Run it:
   ```
   .\.venv\Scripts\python.exe -X utf8 sky_digest.py --no-model       # plain digest, no model
   .\.venv\Scripts\python.exe -X utf8 sky_agent.py                   # tonight's report (about 4 minutes)
   .\.venv\Scripts\python.exe -X utf8 sky_agent.py "Is Saturn visible tonight?"
   ```
   It was built for a laptop with 8 GB of RAM and no GPU, so a run is slow but fits.

## What leaves your machine

- Open-Meteo gets each site's coordinates, rounded to 2 decimals (about 1 km), for cloud forecasts.
- JPL Horizons gets a comet name and a time for comet brightness. Never a location.
- Minor Planet Center and IOTA files are downloaded and cached; nothing about you is sent.

## More

- Plan: [docs/PRD.md](docs/PRD.md)
- How to measure your horizon mask: [docs/horizon-mask-guide.md](docs/horizon-mask-guide.md)
- Project notes and design rules: [CLAUDE.md](CLAUDE.md)
- Tests for the site-recommendation rule: `.\.venv\Scripts\python.exe test_sky_sites.py`

## Known limits

- The horizon masks in the example profile are a 20-degree placeholder; measure yours for honest "blocked" verdicts.
- Asteroid-occultation lists for 2027 are incomplete until IOTA publishes more.
- A 4B model sometimes words things loosely; that is why the facts are printed separately underneath.

## License and data credits

- Code: [MIT](LICENSE).
- `catalog/messier.json` is derived from [OpenNGC](https://github.com/mattiaverga/OpenNGC) (Mattia Verga and
  contributors) and is licensed [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/).
- Weather data by [Open-Meteo.com](https://open-meteo.com/) (CC BY 4.0). Comet orbits from the Minor
  Planet Center, comet brightness from NASA/JPL Horizons, occultation predictions from IOTA, planetary
  positions from the JPL DE421 ephemeris via Skyfield.
