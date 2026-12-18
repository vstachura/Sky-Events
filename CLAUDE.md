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
- `docs/PRD.md`: the plan. `sky_digest.py` is planned but does **not exist in this repo yet**; the PRD checklist marks it written, but it was not found on this machine.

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
