---
name: wrapped
description: "Use when asked for a Hermes wrapped, recap or stats deck. Builds it and attaches the files."
---

# Hermes Wrapped: build and deliver

The hermes-wrapped-recap plugin is installed on the machine this agent runs on, so it reads the real history
(every profile's state.db) wherever the chat client is. Your job is to run it and hand the files back
as attachments, because the client may be on another computer and cannot open a backend path.

## Steps

1. Map the request to flags (all optional, combine freely):
   - a year such as "2026" -> `--period year --year 2026`
   - "this month" / "last 31 days" -> `--period month`; "this week" -> `--period week`; default is all time
   - "show names" / "real names" -> `--show-names` (names are hidden by default, keep it that way unless asked)
   - "as images" / "PNG cards" -> drop `--no-png` (needs Chrome, Chromium, Edge or Brave on this machine)
2. Run it in the terminal: `hermes wrapped-deck --no-png [flags]`
3. The output lists the files it wrote, one per line: `story     <path>  (14 cards)`, `calendar  <path>`,
   `json      <path>`, after a first summary line. Each path ends at `.html` / `.json`; ignore the card count.
   If it printed `hermes-wrapped-recap: ...` instead, relay that message and stop.
4. Reply with the summary line, then one `MEDIA:<absolute path>` line each for the story HTML and the calendar
   HTML (and the PNGs when you made them: they sit in the folder named like the story HTML without `.html`).
   Do not attach the JSON unless asked. Tell the user to open the story and tap through.

## Rules

- Never paste the JSON or other file contents into the chat; attach the files.
- Never pass `--show-names` unless the user asked for real names: they can reveal clients or private projects.
- Do not edit plugin settings to satisfy a one-off request; use flags.
