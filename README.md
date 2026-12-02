# hermes-wrapped-recap

**Your [Hermes Agent](https://github.com/NousResearch/hermes-agent) fleet, wrapped.** A tap-through story deck (14 cards,
YouTube/Spotify-recap style) and a month-by-month calendar page, built from your own local history.

**[▶ Live demo (synthetic data)](https://theshaker.github.io/hermes-wrapped/)** · [calendar view](https://theshaker.github.io/hermes-wrapped/calendar.html)

![story cards](docs/cards.png)

- **Story deck:** intro, calendar heatmap, tokens, throughput, session types, your biggest day, when you talk to it,
  the crew (profiles), main model, top tools, git, the marathon, persona, summary. Tap or use arrow keys, hold to
  pause, auto-advances. Every card also exports as a 1080x1920 PNG ready to post.
- **Calendar page:** every month as a heatmap you can switch between tokens, sessions, commits and your own
  messages, with record days marked 🔥 🚀 🛠 🌙.
- **Fleet-wide:** reads the default profile **and every profile** under `profiles/`, counting each session once.
- **Git:** counts your commits in the repos your sessions ran in, plus any folders you point it at.

## Quick start (Hermes plugin, recommended)

Install it where Hermes runs. If you use the Desktop app against a remote backend (a VM, server or cloud), that
means the backend machine, not your laptop: the history (`state.db`) lives with the backend.

```bash
hermes plugins install TheShaker/hermes-wrapped
hermes plugins enable hermes-wrapped-recap
```

It installs as `hermes-wrapped-recap` (folder, settings and output all use that name), so it sits happily next to
[devpras22/hermes-wrapped](https://github.com/devpras22/hermes-wrapped), the weekly-video plugin.

Then, from any chat (Desktop, TUI, Telegram, ...):

| Command | What you get |
|---|---|
| `/hermes-wrapped-recap:wrapped` | the agent builds the deck and **attaches the files to the chat**, so it works from any device |
| `/wrapped-deck` | builds it instantly and replies with the file paths on the Hermes machine (no model call) |
| `hermes wrapped-deck --name "Your Name"` | in a terminal on the Hermes machine, with PNGs |

Both chat commands take `2026` (a year), `month`, `week`, `all` (default) and `names`; with the agent version you can
also just ask in words ("my wrapped for 2026, as PNG cards"). The plugin settings (`name`, `show_names`, `redact`,
`git_roots`, `exclude_repos`, `timezone`, `browser_path`) mirror the flags below.

The commands are called `wrapped-deck` so they do not collide with devpras22's `/wrapped`. Settings live under
`plugins.entries.hermes-wrapped-recap` in `config.yaml`.

Outputs go to `~/.hermes/plugin-data/hermes-wrapped-recap/`:

| File | What |
|---|---|
| `wrapped-all-<date>-story.html` | the tap-through deck: open it in any browser, or on your phone |
| `wrapped-all-<date>-story/NN-*.png` | one 1080x1920 image per card |
| `wrapped-all-<date>.html` / `.png` | the calendar page |
| `wrapped-all-<date>.json` | the numbers, if you want to build your own |

PNGs need a Chrome, Chromium, Edge or Brave on the Hermes machine. It is found automatically on Linux, macOS and
Windows, or you can set `browser_path` / pass `--browser PATH`. Without one you still get the HTML.

## Run it standalone (no install, or offline)

The same code runs as a plain script. Python 3.9+, standard library only:

```bash
git clone https://github.com/TheShaker/hermes-wrapped
cd hermes-wrapped
python3 hermes_wrapped.py --name "Your Name"
```

It reads the Hermes home on **this** machine (`HERMES_HOME`, else `%LOCALAPPDATA%\hermes` on Windows, else
`~/.hermes`). If your history lives on a remote backend, either run it there or copy the backend's `state.db`
(plus `profiles/<name>/state.db` for other profiles, same layout) into a folder and point at it:

```bash
scp you@backend:~/.hermes/state.db ./hermes-copy/state.db
python3 hermes_wrapped.py --home ./hermes-copy --period year --year 2026
```

Git stats only cover repos on the machine you run it on. When nothing is found, the message says whether there was
no `state.db`, an empty one, or just nothing in the period you picked.

No Hermes history handy? Try it on fake data:

```bash
python3 scripts/demo_home.py .demo
python3 hermes_wrapped.py --home .demo/hermes --show-names --name Ada
```

## Flags worth knowing

The same flags work for `hermes wrapped-deck` and `python3 hermes_wrapped.py`.

```bash
python3 hermes_wrapped.py --period year --year 2026      # also: --period month | week | all (default)
python3 hermes_wrapped.py --since 2026-09-01 --until 2026-11-30
python3 hermes_wrapped.py --format story                 # or: calendar | both (default)
python3 hermes_wrapped.py --metric commits               # which calendar the calendar PNG shows
python3 hermes_wrapped.py --tz America/New_York          # days and hours in this timezone
python3 hermes_wrapped.py --git-root ~/code              # also scan repos under ~/code
python3 hermes_wrapped.py --author me@work.com           # also count this email's commits
python3 hermes_wrapped.py --from-json <file>.json        # re-render without rescanning
python3 hermes_wrapped.py --help                         # everything else
```

## Privacy

Built to be shared, so the defaults are conservative:

- **Counts only.** No prompts, no message text, no session titles, no dollar figures, ever. The test suite plants
  marker strings in titles and messages and fails if they reach any output.
- **Names hidden by default.** Profiles show as `agent #1`, repos as `project #1`, git authors as `author #1`, and
  skill names are left out. Add `--show-names` when you are happy to share them.
- `--redact WORD` masks a word anywhere a name appears (client, employer, codename). `--exclude-repo TEXT` skips
  a repo entirely.
- **Only your commits.** Git stats count commits whose author email matches your `git config user.email` (global or
  per repo) plus any `--author`, so a cloned upstream project does not count as your work. `--all-authors` turns
  this off. Commits over 20K changed lines (vendored deps, lockfiles, data dumps) are counted but kept out of the
  line totals.

**Disclosure:** reads `state.db` files read-only (`mode=ro`) and never writes to them. Runs `git log` and
`git config` locally. Starts a local headless browser only to make PNGs (`--no-png` to skip). No network calls, no
model calls, no telemetry. Writes only to the output folder. `/hermes-wrapped-recap:wrapped` is an ordinary turn of your own agent: it runs
the same local command and attaches the HTML files it wrote, so your model sees only the command's short report (one summary line and the
file paths), never your sessions or messages.

## How the numbers work

- **Tokens processed** = input + output + cache read + cache write, summed per session. Cache reads usually dominate
  agent workloads, so "fresh" (input + output) is shown alongside.
- **Agent-hours** = distinct 5-minute windows with any message, across the fleet. **Your hands-on hours** = the same,
  counting only your own messages in interactive sessions.
- **Longest session** is active time, not wall clock, because resumed chats can span months.
- **Session types:** desktop/TUI/web/CLI/Telegram are "chats with you", plus kanban workers, cron ("night crew"),
  subagents and one-shots.

## Development

```bash
python3 -m unittest discover -s tests -v    # synthetic Hermes home, no real data touched
```

CI runs on Linux, macOS and Windows with Python 3.9 (3.10 on Linux) and 3.13. Related projects:
[year-wrapped](https://github.com/MadeByBrain/hermes-extensions/tree/main/plugins/year-wrapped) (story cards with
personas and word of the year) and devpras22's [hermes-wrapped](https://github.com/devpras22/hermes-wrapped) (a weekly
video).

MIT licensed.
