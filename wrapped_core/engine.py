#!/usr/bin/env python3
"""hermes-wrapped engine: collect counts from local Hermes session stores and git, render the calendar page.

Reads every Hermes session store read-only (default + all profiles, deduped by session id) and, optionally, git
history. Standard library only. No network, no model calls. Never outputs session titles, prompts or message text.
"""
import argparse, collections, datetime as dt, glob, html, json, os, re, shutil, sqlite3, subprocess, sys, tempfile


def resolve_home():
    """HERMES_HOME env, then Hermes's own resolver (when loaded as a plugin), then the platform default."""
    if os.environ.get("HERMES_HOME"):
        return os.path.expanduser(os.environ["HERMES_HOME"])
    try:
        from hermes_constants import get_hermes_home  # only importable inside a Hermes install
        return str(get_hermes_home())
    except Exception:
        pass
    if os.name == "nt" and os.environ.get("LOCALAPPDATA"):
        win = os.path.join(os.environ["LOCALAPPDATA"], "hermes")
        if os.path.isdir(win):
            return win
    return os.path.expanduser("~/.hermes")


HOME = resolve_home()
TZ = None  # set from --tz; None = this machine's local time

SOURCE_KIND = {  # raw sessions.source -> friendly bucket
    "desktop": "chat", "tui": "chat", "webui": "chat", "cli": "chat", "gui": "chat", "local": "chat",
    "telegram": "chat", "retro": "chat",
    "kanban": "kanban", "cron": "cron", "subagent": "subagent", "oneshot": "oneshot",
}
KIND_LABEL = {
    "chat": ("Chats with you", "desktop, terminal, web and Telegram"),
    "kanban": ("Kanban workers", "cards picked up by the dispatcher"),
    "cron": ("Night crew", "scheduled cron runs"),
    "subagent": ("Subagents", "delegated children"),
    "oneshot": ("One-shots", "fire-and-forget runs"),
    "other": ("Other", "everything else"),
}
INTERACTIVE = {"chat"}
WAR_AND_PEACE = 780_000      # ~587k words, rough token count
NOVEL = 120_000              # ~90k-word novel
BULK_LINES = 20_000          # commits bigger than this are imports, excluded from line totals


def local(ts):
    if TZ is not None:
        return dt.datetime.fromtimestamp(ts, TZ).replace(tzinfo=None)
    return dt.datetime.fromtimestamp(ts)


def md(d, year=False, month_only=False):
    """'Nov 16' / 'Nov 16, 2026' / 'Nov 2026' without the non-portable %-d"""
    d = dt.date.fromisoformat(d) if isinstance(d, str) else d
    if month_only:
        return f"{d:%b} {d.year}"
    return f"{d:%b} {d.day}" + (f", {d.year}" if year else "")


def make_redactor(words):
    pats = [re.compile(re.escape(w), re.I) for w in words if w]
    def red(s):
        s = str(s)
        for p in pats:
            s = p.sub("***", s)
        return s
    return red


def fmt_n(n):
    n = float(n)
    for unit, div in (("T", 1e12), ("B", 1e9), ("M", 1e6), ("K", 1e3)):
        if abs(n) >= div:
            v = n / div
            return f"{v:.1f}{unit}" if v < 100 else f"{v:.0f}{unit}"
    return f"{n:.0f}"


def ro(path):
    from pathlib import Path
    return sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=5)


# ----------------------------------------------------------------------------- hermes data
def collect_sessions(since, until, profiles_glob):
    dbs = [os.path.join(HOME, "state.db")] + sorted(glob.glob(profiles_glob))
    seen, sessions, msgs = set(), [], []
    for db in dbs:
        if not os.path.exists(db):
            continue
        profile = "default" if os.path.dirname(db) == HOME else os.path.basename(os.path.dirname(db))
        try:
            c = ro(db)
            cols = {r[1] for r in c.execute("pragma table_info(sessions)")}
            want = ["id", "source", "model", "started_at", "ended_at", "last_activity_at", "message_count",
                    "tool_call_count", "api_call_count", "input_tokens", "output_tokens", "cache_read_tokens",
                    "cache_write_tokens", "reasoning_tokens", "parent_session_id", "git_repo_root", "cwd", "profile_name"]
            sel = ", ".join(x if x in cols else f"NULL as {x}" for x in want)
            mine = set()
            for row in c.execute(f"select {sel} from sessions where started_at between ? and ?", (since, until)):
                r = dict(zip(want, row))
                if r["id"] in seen:
                    continue
                seen.add(r["id"]); mine.add(r["id"])
                r["profile"] = r.get("profile_name") or profile
                sessions.append(r)
            if not mine:
                c.close()
                continue
            mcols = {r[1] for r in c.execute("pragma table_info(messages)")}
            tc = "tool_calls" if "tool_calls" in mcols else "NULL"
            for sid, ts, role, tool, calls in c.execute(
                    f"select session_id, timestamp, role, tool_name, {tc} from messages where timestamp between ? and ?",
                    (since, until + 86400 * 2)):
                if sid in mine:
                    skill = None
                    if calls and role == "assistant" and "skill_view" in calls:
                        skill = calls
                    msgs.append((sid, ts, role, tool, skill))
            c.close()
        except sqlite3.Error as e:
            print(f"warn: {db}: {e}", file=sys.stderr)
    return sessions, msgs


REMOTE_HINT = ("If your Hermes app connects to a remote backend (a VM, server or cloud), your history lives on that "
               "machine: install hermes-wrapped-recap as a plugin there and run /wrapped-deck, or copy its state.db here "
               "and pass --home.")


def history_span(profiles_glob):
    """(state.db files found, total sessions, first started_at, last started_at) across every profile."""
    dbs = [db for db in [os.path.join(HOME, "state.db")] + sorted(glob.glob(profiles_glob)) if os.path.exists(db)]
    starts = {}
    for db in dbs:
        try:
            c = ro(db)
            starts.update(c.execute("select id, started_at from sessions where started_at is not null").fetchall())
            c.close()
        except sqlite3.Error:
            continue
    vals = starts.values()
    return len(dbs), len(starts), (min(vals) if starts else None), (max(vals) if starts else None)


def no_sessions_message(since, until, profiles_glob):
    """Say which of three cases it is: no history here at all, an empty history, or nothing in the chosen window."""
    n_dbs, total, first, last = history_span(profiles_glob)
    if not n_dbs:
        return f"no Hermes history found in {HOME} (no state.db there). {REMOTE_HINT}"
    if not total:
        return f"found {n_dbs} state.db file(s) in {HOME} but no sessions in them. {REMOTE_HINT}"
    span = f"{md(local(first).date(), year=True)} to {md(local(last).date(), year=True)}"
    window = f"{md(local(max(since, 0)).date(), year=True)} to {md(local(until).date(), year=True)}"
    return (f"no Hermes sessions from {window}; {HOME} has {total:,} sessions from {span}. "
            f"Try --period all, or a window inside that range. If you mostly use Hermes on another machine, "
            f"run it there (or install it as a plugin there and use /wrapped-deck).")


def skill_names(blob):
    try:
        calls = json.loads(blob)
    except Exception:
        return []
    out = []
    for call in calls if isinstance(calls, list) else []:
        fn = (call or {}).get("function") or call or {}
        if fn.get("name") != "skill_view":
            continue
        args = fn.get("arguments")
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except Exception:
                args = {}
        if isinstance(args, dict) and args.get("name") and not args.get("file_path"):
            out.append(str(args["name"]))
    return out


# ----------------------------------------------------------------------------- git data
def candidate_dirs(sessions, roots):
    """Repos to scan: every git_repo_root / cwd your sessions ran in, plus the children of each --git-root."""
    dirs = set()
    for s in sessions:
        for d in (s.get("git_repo_root"), s.get("cwd")):
            if d and os.path.isdir(d) and os.path.realpath(d) not in ("/", os.path.realpath(os.path.expanduser("~"))):
                dirs.add(d)
    for root in roots or []:
        root = os.path.expanduser(root)
        dirs.add(root)
        dirs.update(x for x in glob.glob(os.path.join(root, "*")) if os.path.isdir(x))
    return sorted(dirs)


def git_identities(dirs, extra=()):
    """Your commit emails: global git config, each scanned repo's local config, plus --author."""
    ids = {e.strip().lower() for e in extra if e.strip()}
    for args in [["config", "--global", "user.email"]] + [["-C", d, "config", "user.email"] for d in dirs]:
        try:
            r = subprocess.run(["git"] + args, capture_output=True, text=True, timeout=10)
        except Exception:
            continue
        if r.returncode == 0 and r.stdout.strip():
            ids.add(r.stdout.strip().lower())
    return ids


def collect_git(dirs, since, until, exclude=(), authors=None, log=print):
    """authors: set of emails to keep (None = everyone). Repos that time out are skipped, not fatal."""
    repos = {}
    for d in dirs:
        if not os.path.isdir(d):
            continue
        try:
            common = subprocess.run(["git", "-C", d, "rev-parse", "--path-format=absolute", "--git-common-dir"],
                                    capture_output=True, text=True, timeout=10)
        except Exception:
            continue
        if common.returncode != 0:
            continue
        key = os.path.realpath(common.stdout.strip())
        if key in repos:
            continue
        name = os.path.basename(os.path.dirname(key)) if key.endswith(".git") else os.path.basename(key)
        if any(x.lower() in name.lower() for x in exclude):
            repos[key] = None  # remembered so a worktree of it is skipped too
            continue
        repos[key] = (d, name)
    repos = {k: v for k, v in repos.items() if v}
    commits, seen = [], set()
    for i, (key, (d, name)) in enumerate(sorted(repos.items(), key=lambda kv: kv[1][1].lower())):
        cmd = ["git", "-C", d, "log", "--all", "--no-merges", f"--since=@{int(since)}", f"--until=@{int(until)}",
               "--format=\x1e%H\x1f%at\x1f%an", "--shortstat"]
        cmd += [f"--author={re.escape(a)}" for a in sorted(authors or [])]
        if authors:
            cmd.append("--regexp-ignore-case")  # emails are compared lowercased
        try:
            out = subprocess.run(cmd, capture_output=True, text=True, timeout=120).stdout
        except subprocess.TimeoutExpired:
            log(f"warn: git log timed out in {name}, skipped (use --exclude-repo {name} to silence)")
            continue
        for chunk in out.split("\x1e")[1:]:
            head, _, rest = chunk.partition("\n")
            h, at, author = head.split("\x1f")
            if h in seen:
                continue
            seen.add(h)
            add = sum(int(x) for x in re.findall(r"(\d+) insertion", rest))
            dele = sum(int(x) for x in re.findall(r"(\d+) deletion", rest))
            commits.append({"repo": name, "ts": int(at), "author": author, "add": add, "del": dele})
    return commits, len(repos)


def alias_map(counter, label, keep=()):
    return {n: (n if n in keep else f"{label} #{i + 1}") for i, (n, _) in enumerate(counter.most_common())}


# ----------------------------------------------------------------------------- stats
def build(sessions, msgs, commits, since, until, args):
    day = lambda ts: local(ts).strftime("%Y-%m-%d")
    D = collections.defaultdict(lambda: collections.Counter())
    kinds, profiles, models = collections.Counter(), collections.Counter(), collections.Counter()
    model_tok = collections.Counter()
    T = collections.Counter()
    by_id = {}
    for s in sessions:
        k = SOURCE_KIND.get(s["source"] or "", "other")
        s["kind"] = k
        by_id[s["id"]] = s
        fresh = (s["input_tokens"] or 0) + (s["output_tokens"] or 0)
        total = fresh + (s["cache_read_tokens"] or 0) + (s["cache_write_tokens"] or 0)
        d = day(s["started_at"])
        D[d]["sessions"] += 1; D[d]["tokens"] += total; D[d]["fresh"] += fresh; D[d][f"k_{k}"] += 1
        kinds[k] += 1; profiles[s["profile"]] += 1
        m = (s["model"] or "unknown").split("/")[-1]
        models[m] += 1; model_tok[m] += total
        for f in ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens", "reasoning_tokens",
                  "tool_call_count", "api_call_count", "message_count"):
            T[f] += s[f] or 0
        T["total"] += total

    # activity from messages
    buckets, you_buckets = set(), set()
    hours_you, punch = collections.Counter(), collections.Counter()
    tools, skills = collections.Counter(), collections.Counter()
    sess_span = {}
    you_days = set()
    latest_you = None
    for sid, ts, role, tool, skill in msgs:
        s = by_id.get(sid)
        if not s or ts is None:
            continue
        b = int(ts // 300)
        buckets.add(b)
        sess_span.setdefault(sid, set()).add(b)
        if role == "tool" and tool:
            tools[tool] += 1
        if skill:
            for n in skill_names(skill):
                skills[n] += 1
        if role == "user" and s["kind"] in INTERACTIVE:
            t = local(ts)
            you_buckets.add(b); hours_you[t.hour] += 1; punch[(t.weekday(), t.hour)] += 1
            you_days.add(t.strftime("%Y-%m-%d")); D[t.strftime("%Y-%m-%d")]["you"] += 1
            # "latest night": the 00:00-05:00 message closest to dawn
            score = t.hour * 60 + t.minute if t.hour < 5 else -1
            if score >= 0 and (latest_you is None or score > latest_you[0]):
                latest_you = (score, t)
    agent_hours = len(buckets) * 5 / 60
    you_hours = len(you_buckets) * 5 / 60

    # git
    repo_c, authors = collections.Counter(), collections.Counter()
    adds = dels = bulk = 0
    for c in commits:
        d = day(c["ts"]); D[d]["commits"] += 1
        repo_c[c["repo"]] += 1; authors[c["author"]] += 1
        if c["add"] + c["del"] > BULK_LINES:  # vendored deps, lockfiles, data dumps: not authored lines
            bulk += 1
            continue
        adds += c["add"]; dels += c["del"]

    # calendar days + streaks
    start, end = local(since).date(), local(until).date()
    days, cur, best, run = [], start, 0, 0
    best_end = None
    while cur <= end:
        k = cur.isoformat(); c = D.get(k, {})
        days.append({"d": k, "sessions": c.get("sessions", 0), "tokens": c.get("tokens", 0),
                     "commits": c.get("commits", 0), "you": c.get("you", 0),
                     "mix": {kk: c.get(f"k_{kk}", 0) for kk in KIND_LABEL}})
        if c.get("sessions", 0) or c.get("commits", 0):
            run += 1
            if run > best:
                best, best_end = run, cur
        else:
            run = 0
        cur += dt.timedelta(days=1)
    first_active = next((x["d"] for x in days if x["sessions"]), None)
    if first_active:
        days = [x for x in days if x["d"] >= first_active[:8] + "01"]  # trim to the month you started
    active_days = sum(1 for x in days if x["sessions"])
    peak_tok = max(days, key=lambda x: x["tokens"]) if days else None
    peak_ses = max(days, key=lambda x: x["sessions"]) if days else None
    peak_com = max(days, key=lambda x: x["commits"]) if days else None

    longest = None
    if sess_span:
        sid, bs = max(sess_span.items(), key=lambda kv: len(kv[1]))
        s = by_id[sid]
        longest = {"hours": len(bs) * 5 / 60, "days": (max(bs) - min(bs)) * 300 / 86400, "kind": KIND_LABEL[s["kind"]][0], "model": (s["model"] or "?").split("/")[-1],
                   "messages": s["message_count"] or 0, "day": day(min(bs) * 300)}
    most_msgs = max(sessions, key=lambda s: s["message_count"] or 0) if sessions else None

    you_msgs = sum(hours_you.values())
    night = sum(v for h, v in hours_you.items() if h >= 22 or h < 5)
    early = sum(v for h, v in hours_you.items() if 5 <= h < 9)
    peak_hour = max(hours_you, key=hours_you.get) if hours_you else None
    wd_names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    wd = collections.Counter()
    for (w, h), v in punch.items():
        wd[w] += v
    cache_rate = T["cache_read_tokens"] / max(1, T["cache_read_tokens"] + T["input_tokens"] + T["cache_write_tokens"])

    show = bool(getattr(args, "show_names", False))
    red = make_redactor(getattr(args, "redact", []) or [])
    pa = {} if show else alias_map(profiles, "agent", keep=("default",))
    ra = {} if show else alias_map(repo_c, "project")
    aa = {} if show else alias_map(authors, "author")
    persona = []
    persona.append("Night Owl" if you_msgs and night / you_msgs > 0.2 else "Early Bird" if you_msgs and early / you_msgs > 0.2 else "Daylighter")
    persona.append("Delegator" if (kinds["kanban"] + kinds["subagent"]) > kinds["chat"] else "Hands-On")
    persona.append("Fleet Admiral" if len(profiles) >= 5 else "Solo Pilot")
    persona.append("Shipper" if len(commits) > active_days * 3 else "Thinker")

    return {
        "meta": {"since": start.isoformat(), "until": end.isoformat(), "generated": dt.datetime.now().isoformat(timespec="minutes"),
                 "who": args.name or "", "title": args.title},
        "days": days,
        "totals": {
            "sessions": len(sessions), "active_days": active_days, "span_days": len(days), "streak": best,
            "streak_end": best_end.isoformat() if best_end else None,
            "tokens": T["total"], "fresh": T["input_tokens"] + T["output_tokens"], "output": T["output_tokens"],
            "cache_read": T["cache_read_tokens"], "reasoning": T["reasoning_tokens"], "cache_rate": cache_rate,
            "api_calls": T["api_call_count"], "tool_calls": T["tool_call_count"] or sum(tools.values()),
            "messages": T["message_count"], "agent_hours": agent_hours, "you_hours": you_hours, "you_msgs": you_msgs,
            "tok_per_agent_hour": T["total"] / agent_hours if agent_hours else 0,
            "tok_per_day": T["total"] / active_days if active_days else 0,
            "war_and_peace": T["total"] / WAR_AND_PEACE, "novels": T["output_tokens"] / NOVEL,
            "commits": len(commits), "repos": len(repo_c), "adds": adds, "dels": dels, "bulk": bulk,
        },
        "peaks": {
            "tokens": peak_tok and {"d": peak_tok["d"], "v": peak_tok["tokens"]},
            "sessions": peak_ses and {"d": peak_ses["d"], "v": peak_ses["sessions"]},
            "commits": peak_com and {"d": peak_com["d"], "v": peak_com["commits"]},
            "latest_night": latest_you and latest_you[1].strftime("%Y-%m-%d %H:%M"),
            "longest": longest,
            "most_msgs": most_msgs and {"n": most_msgs["message_count"], "kind": KIND_LABEL[most_msgs["kind"]][0]},
            "peak_hour": peak_hour, "peak_weekday": wd_names[max(wd, key=wd.get)] if wd else None,
        },
        "kinds": [{"k": k, "label": KIND_LABEL[k][0], "sub": KIND_LABEL[k][1], "n": n} for k, n in kinds.most_common()],
        "profiles": [(red(pa.get(n, n)), v) for n, v in profiles.most_common(8)], "n_profiles": len(profiles),
        "models": [(red(m), n, model_tok[m]) for m, n in models.most_common(6)],
        "tools": [(red(n), v) for n, v in tools.most_common(8)],
        "skills": [(red(n), v) for n, v in skills.most_common(6)] if show else [],
        "repos": [(red(ra.get(n, n)), v) for n, v in repo_c.most_common(8)],
        "authors": [(red(aa.get(n, n)), v) for n, v in authors.most_common(4)],
        "names_shown": show,
        "hours": [hours_you.get(h, 0) for h in range(24)],
        "persona": persona,
        "night_share": night / you_msgs if you_msgs else 0,
    }


# ----------------------------------------------------------------------------- render
CSS = """
:root{--bg-0:#0a0d16;--bg-1:#121829;--surf-1a:#161c2e;--surf-1b:#10141f;--surf-2:#1b2236;--surf-3:#232b42;
--line:#252c40;--line-2:#343d56;--wire:#626b82;--text:#e8ecf5;--muted:#9aa3b8;--faint:#6c7489;
--ok:#2fb673;--warn:#d99226;--bad:#ff6b5e;--info:#6aa8ff;--ok-hi:#78d0a4;--warn-hi:#e6b872;--bad-hi:#ff9f96;--info-hi:#94bfff;
--vio:#a98bff;--r-card:16px;--r-chip:6px;--sheen:inset 0 1px 0 rgba(255,255,255,.05);
--elev:0 2px 6px rgba(0,0,0,.35),0 18px 40px -16px rgba(0,0,0,.7);
--font-ui:system-ui,-apple-system,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif;
--font-data:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;color-scheme:dark}
*{box-sizing:border-box}html,body{margin:0;background:var(--bg-0);color:var(--text);font-family:var(--font-ui)}
body{background:radial-gradient(120% 50% at 50% -5%,var(--bg-1),var(--bg-0) 60%) fixed}
.wrap{width:1200px;margin:0 auto;padding:40px 40px 32px}
.card{position:relative;background:linear-gradient(127deg,var(--surf-1a) 20%,var(--surf-1b) 78%);border:1px solid var(--line);
border-radius:var(--r-card);box-shadow:var(--sheen),var(--elev);padding:20px 22px;overflow:hidden}
.card::before,.card::after{content:"";position:absolute;width:22px;height:22px;pointer-events:none;opacity:.55}
.card::before{top:-1px;left:-1px;border-top:2px solid var(--c,var(--info));border-left:2px solid var(--c,var(--info));border-top-left-radius:var(--r-card)}
.card::after{bottom:-1px;right:-1px;border-bottom:2px solid var(--c,var(--info));border-right:2px solid var(--c,var(--info));border-bottom-right-radius:var(--r-card)}
h1{margin:0;font-size:56px;letter-spacing:-.03em;line-height:1}
h1 b{background:linear-gradient(90deg,var(--info-hi),var(--vio),var(--bad-hi));-webkit-background-clip:text;background-clip:text;color:transparent}
.sub{color:var(--muted);margin-top:10px;font-size:17px}
.head{display:flex;justify-content:space-between;align-items:flex-end;gap:24px;margin-bottom:24px}
.chips{display:flex;gap:8px;flex-wrap:wrap;justify-content:flex-end;max-width:520px}
.chip{font-size:13px;padding:6px 12px;border-radius:999px;background:var(--surf-2);border:1px solid var(--line-2);box-shadow:var(--sheen)}
.chip.p{border-color:color-mix(in srgb,var(--vio) 60%,var(--line-2));color:#d9ccff}
.grid{display:grid;gap:16px}.g4{grid-template-columns:repeat(4,1fr)}.g3{grid-template-columns:repeat(3,1fr)}.g2{grid-template-columns:1fr 1fr}
.big{font-family:var(--font-data);font-size:40px;font-weight:700;letter-spacing:-.02em;line-height:1.05}
.lbl{color:var(--muted);font-size:12px;text-transform:uppercase;letter-spacing:.09em;margin-bottom:8px}
.note{color:var(--faint);font-size:13px;margin-top:6px}
.sec{margin:26px 0 12px;display:flex;align-items:center;justify-content:space-between}
.sec h2{margin:0;font-size:20px;letter-spacing:-.01em}
.tog{display:flex;gap:4px;background:var(--surf-1b);border:1px solid var(--line);border-radius:10px;padding:3px}
.tog button{all:unset;cursor:pointer;font-size:13px;padding:6px 12px;border-radius:8px;color:var(--muted)}
.tog button[aria-pressed=true]{background:var(--surf-3);color:var(--text);box-shadow:var(--sheen)}
.months{display:grid;grid-template-columns:repeat(var(--cols,4),1fr);gap:14px}
.month h3{margin:0 0 8px;font-size:14px;color:var(--muted);font-weight:600;display:flex;justify-content:space-between}
.month h3 span{font-family:var(--font-data);color:var(--faint);font-weight:400}
.cal{display:grid;grid-template-columns:repeat(7,1fr);gap:4px}
.dow{font-size:10px;color:var(--faint);text-align:center}
.day{aspect-ratio:1;border-radius:6px;background:var(--surf-1b);border:1px solid var(--line);position:relative;font-size:10px;
color:var(--faint);display:flex;align-items:flex-start;justify-content:flex-start;padding:3px 4px;font-family:var(--font-data)}
.day.blank{visibility:hidden}.day.l1,.day.l2,.day.l3,.day.l4{color:rgba(255,255,255,.85);border-color:transparent}
.day .em{position:absolute;right:2px;bottom:1px;font-size:12px}
.legend{display:flex;gap:6px;align-items:center;color:var(--faint);font-size:12px}
.legend i{width:14px;height:14px;border-radius:4px;display:inline-block;border:1px solid var(--line)}
.bar{display:flex;align-items:center;gap:10px;margin:7px 0;font-size:14px}
.bar .n{width:150px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.bar .t{flex:1;height:10px;background:var(--surf-1b);border-radius:6px;overflow:hidden}
.bar .t i{display:block;height:100%;border-radius:6px;background:linear-gradient(90deg,var(--c,var(--info)),color-mix(in srgb,var(--c,var(--info)) 55%,#fff))}
.bar .v{width:64px;text-align:right;font-family:var(--font-data);color:var(--muted);font-size:13px}
.hours{display:flex;align-items:flex-end;gap:3px;height:90px;margin-top:6px}
.hours i{flex:1;background:linear-gradient(180deg,var(--vio),var(--info));border-radius:3px 3px 0 0;min-height:2px}
.hours i.n{background:linear-gradient(180deg,var(--bad-hi),var(--vio))}
.hl{display:flex;justify-content:space-between;color:var(--faint);font-size:10px;font-family:var(--font-data);margin-top:4px}
.mix{display:flex;height:18px;border-radius:9px;overflow:hidden;margin:10px 0 12px}
.mix i{display:block;height:100%}
.kv{display:flex;justify-content:space-between;font-size:14px;margin:6px 0}.kv b{font-family:var(--font-data);font-weight:600}
.dot{display:inline-block;width:9px;height:9px;border-radius:50%;margin-right:7px}
.fun{font-size:15px;line-height:1.5;margin:4px 0}.fun b{color:var(--info-hi)}
.foot{color:var(--faint);font-size:12px;margin-top:22px;display:flex;justify-content:space-between}
#tip{position:fixed;pointer-events:none;background:var(--surf-3);border:1px solid var(--line-2);border-radius:8px;padding:6px 9px;
font-size:12px;font-family:var(--font-data);display:none;z-index:9;box-shadow:var(--elev)}
"""

KIND_COLOR = {"chat": "var(--info)", "kanban": "var(--vio)", "cron": "var(--warn)", "subagent": "var(--ok)",
              "oneshot": "var(--bad)", "other": "var(--wire)"}

JS = r"""
const D=JSON.parse(document.getElementById('data').textContent);
const RAMP={tokens:['#1b2a4a','#2a4f8f','#4f7fe0','#8f8bff','#e7a6ff'],sessions:['#3a2a14','#6b4a17','#b07722','#e6a33b','#ffd27a'],
commits:['#123326','#17603f','#23935d','#3fca82','#a6f0c6'],you:['#2b1630','#5a2463','#9a3aa8','#d66ad8','#ffb3f2']};
const NAME={tokens:'tokens',sessions:'sessions',commits:'commits',you:'your messages'};
let metric=new URLSearchParams(location.search).get('m')||'tokens';
const fmt=n=>n>=1e9?(n/1e9).toFixed(1)+'B':n>=1e6?(n/1e6).toFixed(1)+'M':n>=1e3?(n/1e3).toFixed(1)+'K':String(n);
function levels(vals){const v=vals.filter(x=>x>0).map(x=>Math.log(x)).sort((a,b)=>a-b);
 if(!v.length)return x=>0;const q=p=>v[Math.min(v.length-1,Math.floor(p*v.length))];const c=[q(.25),q(.5),q(.75),q(.93)];
 return x=>{if(!x)return 0;const l=Math.log(x);return l<=c[0]?1:l<=c[1]?2:l<=c[2]?3:l<=c[3]?4:5}}
function draw(){
 const box=document.getElementById('months');box.innerHTML='';
 const lv=levels(D.days.map(d=>d[metric]));const ramp=RAMP[metric];
 const P=D.peaks;const marks={};const add=(d,e)=>{if(d)marks[d]=(marks[d]||'')+e};
 if(P.tokens&&P.tokens.v)add(P.tokens.d,'🔥');if(P.sessions&&P.sessions.v)add(P.sessions.d,'🚀');
 if(P.commits&&P.commits.v)add(P.commits.d,'🛠');if(P.latest_night)add(P.latest_night.slice(0,10),'🌙');
 const byMonth={};D.days.forEach(d=>{(byMonth[d.d.slice(0,7)]=byMonth[d.d.slice(0,7)]||[]).push(d)});
 const keys=Object.keys(byMonth);document.documentElement.style.setProperty('--cols',keys.length<=6?Math.max(2,keys.length):4);
 keys.forEach(k=>{const days=byMonth[k];const m=document.createElement('div');m.className='card month';
  const tot=days.reduce((a,d)=>a+d[metric],0);
  const name=new Date(k+'-15T12:00').toLocaleString('en-US',{month:'long',year:'numeric'});
  m.innerHTML=`<h3>${name}<span>${fmt(tot)}</span></h3>`;const cal=document.createElement('div');cal.className='cal';
  'MTWTFSS'.split('').forEach(x=>cal.insertAdjacentHTML('beforeend',`<div class=dow>${x}</div>`));
  const off=(new Date(days[0].d+'T12:00').getDay()+6)%7;for(let i=0;i<off;i++)cal.insertAdjacentHTML('beforeend','<div class="day blank"></div>');
  days.forEach(d=>{const l=lv(d[metric]);const el=document.createElement('div');el.className='day l'+Math.min(l,4);
   if(l)el.style.background=ramp[l-1];if(l>=5)el.style.boxShadow='0 0 12px '+ramp[4];
   el.innerHTML=+d.d.slice(8)+(marks[d.d]?`<span class=em>${marks[d.d]}</span>`:'');
   el.dataset.tip=`${d.d}  ${fmt(d.tokens)} tok · ${d.sessions} sess · ${d.commits} commits · ${d.you} msgs`;cal.appendChild(el)});
  m.appendChild(cal);box.appendChild(m)});
 document.querySelectorAll('.tog button').forEach(b=>b.setAttribute('aria-pressed',b.dataset.m===metric));
 document.getElementById('legend').innerHTML=`less <i></i>${ramp.map(c=>`<i style="background:${c};border-color:transparent"></i>`).join('')} more ${NAME[metric]} &nbsp; 🔥 peak tokens &nbsp;🚀 most sessions &nbsp;🛠 most commits &nbsp;🌙 latest night`;
}
document.querySelectorAll('.tog button').forEach(b=>b.onclick=()=>{metric=b.dataset.m;draw()});
const tip=document.getElementById('tip');
document.addEventListener('mousemove',e=>{const t=e.target.closest('[data-tip]');if(!t){tip.style.display='none';return}
 tip.textContent=t.dataset.tip;tip.style.display='block';tip.style.left=e.clientX+14+'px';tip.style.top=e.clientY+14+'px'});
draw();document.body.dataset.h=document.documentElement.scrollHeight;
"""


def bars(items, color="var(--info)", fmt=str, top=None):
    if not items:
        return '<div class="note">nothing yet</div>'
    mx = max(v for _, v in items) or 1
    e = html.escape
    return "".join(f'<div class="bar" style="--c:{color}"><span class="n">{e(str(n))}</span><span class="t">'
                   f'<i style="width:{max(2, 100 * v / mx):.1f}%"></i></span><span class="v">{fmt(v)}</span></div>'
                   for n, v in items[:top or len(items)])


def nice_day(d):
    return md(d) if d else "n/a"


def render(S):
    e = html.escape
    T, P = S["totals"], S["peaks"]
    who = e(S["meta"]["who"] or "you")
    span = f'{md(S["meta"]["since"], year=True)} to {md(S["meta"]["until"], year=True)}'
    if S["days"]:
        span = f'{md(S["days"][0]["d"], month_only=True)} to {md(S["days"][-1]["d"], year=True)}'
    total_k = sum(k["n"] for k in S["kinds"]) or 1
    mix = "".join(f'<i title="{e(k["label"])}" style="width:{100 * k["n"] / total_k:.2f}%;background:{KIND_COLOR[k["k"]]}"></i>' for k in S["kinds"])
    kind_rows = "".join(f'<div class="kv" title="{e(k["sub"])}"><span><span class="dot" style="background:{KIND_COLOR[k["k"]]}"></span>'
                        f'{e(k["label"])}</span><b>{k["n"]:,}</b></div>' for k in S["kinds"])
    hrs = S["hours"]; hmax = max(hrs) or 1
    hours = "".join(f'<i class="{"n" if (h >= 22 or h < 5) else ""}" style="height:{max(2, 100 * v / hmax):.0f}%" data-tip="{h:02d}:00  {v} msgs"></i>'
                    for h, v in enumerate(hrs))
    L = P.get("longest") or {}
    over = " over {:.0f} days".format(L["days"]) if L.get("days", 0) >= 1.5 else ""
    fun = [
        f'Your fleet processed <b>{fmt_n(T["tokens"])}</b> tokens: that is <b>{T["war_and_peace"]:,.0f}</b> readings of <i>War and Peace</i>.',
        f'Agents wrote <b>{fmt_n(T["output"])}</b> tokens of output, roughly <b>{T["novels"]:,.0f}</b> novels.',
        f'<b>{T["cache_rate"] * 100:.0f}%</b> of input came from prompt cache. Memory is cheaper than thinking.',
        f'Throughput: <b>{fmt_n(T["tok_per_agent_hour"])}</b> tokens per agent-hour across <b>{T["agent_hours"]:,.0f}</b> agent-hours.',
    ]
    if P.get("latest_night"):
        fun.append(f'Latest night: a message at <b>{P["latest_night"][11:]}</b> on {nice_day(P["latest_night"][:10])}. Go to bed.')
    if L:
        fun.append(f'Longest session: <b>{L["hours"]:.1f}h</b> of active time{over} ({e(L["kind"])}, {e(L["model"])}, {L["messages"]:,} messages).')
    if T["commits"]:
        fun.append(f'Git: <b>{T["commits"]:,}</b> commits across <b>{T["repos"]}</b> repos, <b>+{fmt_n(T["adds"])}</b> / <b>-{fmt_n(T["dels"])}</b> lines'
                   + (f' (skipping {T["bulk"]} bulk-import commits).' if T["bulk"] else '.'))
    stat = lambda lbl, big, note, c="var(--info)": (f'<div class="card" style="--c:{c}"><div class="lbl">{lbl}</div>'
                                                   f'<div class="big">{big}</div><div class="note">{note}</div></div>')
    models = [(m, t) for m, n, t in S["models"]]
    git_block = ""
    if T["commits"]:
        git_block = (f'<div class="card" style="--c:var(--ok)"><div class="lbl">Most committed repos</div>'
                     f'{bars(S["repos"], "var(--ok)", fmt=lambda v: f"{v:,}")}'
                     f'<div class="note">by author: {", ".join(f"{e(a)} {n:,}" for a, n in S["authors"])}</div></div>')
    data = json.dumps({"days": S["days"], "peaks": P}).replace("</", "<\\/")
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=1200">
<title>{e(S["meta"]["title"])}: {who}</title><style>{CSS}</style></head><body><div class="wrap">
<div class="head"><div><h1>{e(S["meta"]["title"]).replace("Wrapped", "<b>Wrapped</b>")}</h1>
<div class="sub">{who} · {span} · {S["n_profiles"]} agent profiles</div></div>
<div class="chips">{"".join(f'<span class="chip p">{e(p)}</span>' for p in S["persona"])}</div></div>

<div class="grid g4">
{stat("Sessions", f'{T["sessions"]:,}', f'{T["active_days"]} active days · {T["streak"]}-day best streak')}
{stat("Tokens processed", fmt_n(T["tokens"]), f'{fmt_n(T["fresh"])} fresh · {fmt_n(T["cache_read"])} from cache', "var(--vio)")}
{stat("Tool calls", fmt_n(T["tool_calls"]), f'{fmt_n(T["api_calls"])} model calls · {fmt_n(T["messages"])} messages', "var(--warn)")}
{stat("Git commits", f'{T["commits"]:,}' if T["commits"] else "n/a", f'+{fmt_n(T["adds"])} / -{fmt_n(T["dels"])} lines' if T["commits"] else "no repos scanned", "var(--ok)")}
</div>

<div class="sec"><h2>The calendar</h2><div class="tog">
<button data-m="tokens">Tokens</button><button data-m="sessions">Sessions</button><button data-m="commits">Commits</button><button data-m="you">You</button></div></div>
<div id="months" class="months"></div>
<div class="sec"><div id="legend" class="legend"></div></div>

<div class="grid g3">
<div class="card" style="--c:var(--vio)"><div class="lbl">Type of session</div><div class="mix">{mix}</div>{kind_rows}</div>
<div class="card"><div class="lbl">Record days</div>
<div class="kv"><span>🔥 Most tokens</span><b>{nice_day((P.get("tokens") or {}).get("d"))} · {fmt_n((P.get("tokens") or {}).get("v", 0))}</b></div>
<div class="kv"><span>🚀 Most sessions</span><b>{nice_day((P.get("sessions") or {}).get("d"))} · {(P.get("sessions") or {}).get("v", 0):,}</b></div>
<div class="kv"><span>🛠 Most commits</span><b>{nice_day((P.get("commits") or {}).get("d")) if T["commits"] else "n/a"} · {(P.get("commits") or {}).get("v", 0):,}</b></div>
<div class="kv"><span>📈 Avg per active day</span><b>{fmt_n(T["tok_per_day"])} tok</b></div>
<div class="kv"><span>⏱ Agent-hours</span><b>{T["agent_hours"]:,.0f}h</b></div>
<div class="kv"><span>🧑‍💻 Your hands-on hours</span><b>{T["you_hours"]:,.0f}h</b></div>
<div class="kv"><span>📅 Favourite day</span><b>{P.get("peak_weekday") or "n/a"}</b></div></div>
<div class="card" style="--c:var(--bad)"><div class="lbl">When you talk to it</div><div class="hours">{hours}</div>
<div class="hl"><span>00</span><span>06</span><span>12</span><span>18</span><span>23</span></div>
<div class="note">peak hour {P.get("peak_hour") if P.get("peak_hour") is not None else "n/a"}:00 · {S["night_share"] * 100:.0f}% after 10pm</div></div>
</div>

<div class="grid g3" style="margin-top:16px">
<div class="card" style="--c:var(--vio)"><div class="lbl">The crew (profiles)</div>{bars(S["profiles"], "var(--vio)", fmt=lambda v: f"{v:,}")}</div>
<div class="card"><div class="lbl">Models by tokens</div>{bars(models, "var(--info)", fmt=fmt_n)}</div>
<div class="card" style="--c:var(--warn)"><div class="lbl">Top tools</div>{bars(S["tools"], "var(--warn)", fmt=fmt_n)}</div>
</div>

<div class="grid {"g2" if git_block else ""}" style="margin-top:16px">
<div class="card" style="--c:var(--bad)"><div class="lbl">Fun facts</div>{"".join(f'<p class="fun">{f}</p>' for f in fun)}
{('<div class="note">most loaded skill: ' + e(S["skills"][0][0]) + f' ({S["skills"][0][1]}x)</div>') if S["skills"] else ""}</div>
{git_block}
</div>
<div class="foot"><span>made with hermes wrapped · counts only, no prompts or titles</span><span>generated {S["meta"]["generated"]}</span></div>
</div><div id="tip"></div><script type="application/json" id="data">{data}</script><script>{JS}</script></body></html>"""


BROWSER_PATHS = [
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
    r"%PROGRAMFILES%\Google\Chrome\Application\chrome.exe",
    r"%PROGRAMFILES(X86)%\Google\Chrome\Application\chrome.exe",
    r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe",
    r"%PROGRAMFILES(X86)%\Microsoft\Edge\Application\msedge.exe",
    r"%PROGRAMFILES%\Microsoft\Edge\Application\msedge.exe",
    r"%PROGRAMFILES%\BraveSoftware\Brave-Browser\Application\brave.exe",
]


def find_browser(explicit=None):
    """--browser / HERMES_WRAPPED_BROWSER, then PATH, then the usual macOS/Windows install paths, then Playwright."""
    for p in (explicit, os.environ.get("HERMES_WRAPPED_BROWSER")):
        if p and os.path.exists(p):
            return p
    for b in ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable", "chrome", "microsoft-edge",
              "msedge", "brave-browser", "brave"):
        p = shutil.which(b)
        if p:
            return p
    for p in BROWSER_PATHS:
        p = os.path.expandvars(p)
        if os.path.exists(p):
            return p
    pw = sorted(glob.glob(os.path.expanduser("~/.cache/ms-playwright/chromium*/chrome-*/chrome*")))
    return pw[-1] if pw else None


def file_url(path, query=""):
    from pathlib import Path
    return Path(path).resolve().as_uri() + (("?" + query) if query else "")


def screenshot(html_path, png_path, metric, browser=None):
    b = browser or find_browser()
    if not b:
        return False
    url = file_url(html_path, f"m={metric}" if metric else "")
    common = [b, "--headless=new", "--no-sandbox", "--disable-gpu", "--hide-scrollbars", "--force-device-scale-factor=2"]
    with tempfile.TemporaryDirectory() as prof:
        dom = subprocess.run(common + [f"--user-data-dir={prof}", "--window-size=1200,1000", "--virtual-time-budget=3000",
                                       "--dump-dom", url], capture_output=True, text=True, timeout=90).stdout
        m = re.search(r'data-h="(\d+)"', dom)
        h = int(m.group(1)) if m else 2400
        subprocess.run(common + [f"--user-data-dir={prof}", f"--window-size=1200,{h}", "--virtual-time-budget=3000",
                                 f"--screenshot={png_path}", url], capture_output=True, timeout=90)
    return os.path.exists(png_path)


def parse_period(a):
    now = dt.datetime.now()
    if a.since:
        since = dt.datetime.fromisoformat(a.since)
    elif a.period == "week":
        since = now - dt.timedelta(days=7)
    elif a.period == "month":
        since = now - dt.timedelta(days=31)
    elif a.period == "year":
        since = dt.datetime(int(a.year or now.year), 1, 1)
    else:  # all
        since = dt.datetime(2000, 1, 1)
    until = dt.datetime.fromisoformat(a.until) if a.until else (
        dt.datetime(int(a.year), 12, 31, 23, 59, 59) if a.period == "year" and a.year else now)
    return since.timestamp(), until.timestamp()


def add_args(ap):
    g = ap.add_argument_group("period")
    g.add_argument("--period", choices=["all", "year", "month", "week"], default="all")
    g.add_argument("--year", help="with --period year, e.g. 2026")
    g.add_argument("--since", help="ISO date, overrides --period")
    g.add_argument("--until", help="ISO date")
    g.add_argument("--tz", default="", help="IANA timezone for days and hours, e.g. America/New_York (default: local)")
    g = ap.add_argument_group("privacy")
    g.add_argument("--name", default="", help="name shown on the cards (default: none)")
    g.add_argument("--show-names", action="store_true",
                   help="show real profile, repo, author and skill names (default: 'agent #1', 'project #1', ...)")
    g.add_argument("--redact", action="append", default=[], metavar="WORD",
                   help="mask this word wherever a name is shown, e.g. a client or org name (repeatable)")
    g = ap.add_argument_group("git")
    g.add_argument("--git-root", action="append", default=[], metavar="DIR",
                   help="also scan this dir and its child repos (repeatable). Repos your sessions ran in are always scanned")
    g.add_argument("--no-git", action="store_true", help="skip git entirely")
    g.add_argument("--exclude-repo", action="append", default=[], metavar="TEXT",
                   help="skip repos whose name contains this (repeatable)")
    g.add_argument("--author", action="append", default=[], metavar="EMAIL",
                   help="also count commits by this email (repeatable). Default: your git config user.email(s)")
    g.add_argument("--all-authors", action="store_true",
                   help="count everyone's commits, not just yours (cloned upstream repos will inflate this)")
    g = ap.add_argument_group("output")
    g.add_argument("--format", choices=["both", "story", "calendar"], default="both",
                   help="story = tap-through 9:16 cards, calendar = one dashboard page")
    g.add_argument("--out", default=None, help="output dir (default: HERMES_HOME/plugin-data/hermes-wrapped-recap)")
    g.add_argument("--metric", choices=["tokens", "sessions", "commits", "you"], default="tokens",
                   help="calendar metric used for the calendar PNG")
    g.add_argument("--no-png", action="store_true", help="HTML only, never start a headless browser")
    g.add_argument("--browser", default=None, help="path to Chrome/Chromium/Edge/Brave for PNG export")
    g.add_argument("--title", default="Hermes Wrapped")
    g.add_argument("--home", default=None, help="Hermes home to read (default: HERMES_HOME or ~/.hermes)")
    g.add_argument("--from-json", help="re-render from a stats JSON written by an earlier run (no DB/git scan)")
    return ap


def run(a, log=print):
    """Returns a dict of written paths plus the stats; raises SystemExit with a message when there is nothing to show."""
    global HOME, TZ
    from . import story
    HOME = os.path.expanduser(a.home) if a.home else resolve_home()
    TZ = None
    if a.tz:
        try:
            from zoneinfo import ZoneInfo
            TZ = ZoneInfo(a.tz)
        except Exception:
            log(f"warn: unknown timezone {a.tz!r}, using local time")
    if a.from_json:
        with open(a.from_json, encoding="utf-8") as f:
            S = json.load(f)
        base = os.path.splitext(os.path.abspath(a.from_json))[0]
    else:
        since, until = parse_period(a)
        profiles_glob = os.path.join(HOME, "profiles", "*", "state.db")
        sessions, msgs = collect_sessions(since, until, profiles_glob)
        if not sessions:
            raise SystemExit(no_sessions_message(since, until, profiles_glob))
        since = max(since, min(s["started_at"] for s in sessions))
        commits = []
        if not a.no_git and shutil.which("git"):
            dirs = candidate_dirs(sessions, a.git_root)
            authors = None if a.all_authors else (git_identities(dirs, a.author) or None)
            commits, _ = collect_git(dirs, since, until, a.exclude_repo, authors, log)
        S = build(sessions, msgs, commits, since, until, a)
        out = os.path.abspath(os.path.expanduser(a.out or os.path.join(HOME, "plugin-data", "hermes-wrapped-recap")))
        os.makedirs(out, exist_ok=True)
        base = os.path.join(out, f"wrapped-{a.period}-{dt.datetime.now():%Y%m%d}")
        with open(base + ".json", "w", encoding="utf-8") as f:
            json.dump(S, f, indent=1, default=str)
    res = {"json": base + ".json", "stats": S, "png": []}
    browser = None if a.no_png else find_browser(a.browser)
    if a.format in ("both", "calendar"):
        with open(base + ".html", "w", encoding="utf-8") as f:
            f.write(render(S))
        res["calendar"] = base + ".html"
        if browser and screenshot(base + ".html", base + ".png", a.metric, browser):
            res["png"].append(base + ".png")
    if a.format in ("both", "story"):
        page, slugs = story.render_story(S)
        with open(base + "-story.html", "w", encoding="utf-8") as f:
            f.write(page)
        res["story"], res["cards"] = base + "-story.html", len(slugs)
        if browser:
            res["png"] += story.export_pngs(browser, base + "-story.html", slugs, base + "-story", file_url)
    res["browser"] = browser
    return res


def summary_line(S):
    T = S["totals"]
    return (f"{T['sessions']:,} sessions · {fmt_n(T['tokens'])} tokens · {T['commits']:,} commits in {T['repos']} repos · "
            f"{T['active_days']} active days · persona: {' / '.join(S['persona'])}")


def report(res):
    lines = [summary_line(res["stats"]), f"json      {res['json']}"]
    if res.get("calendar"):
        lines.append(f"calendar  {res['calendar']}")
    if res.get("story"):
        lines.append(f"story     {res['story']}  ({res['cards']} cards)")
    if res["png"]:
        lines.append(f"png       {len(res['png'])} images via {os.path.basename(res['browser'])}")
    elif res.get("browser") is None:
        lines.append("png       skipped (no Chrome/Chromium/Edge/Brave found; pass --browser PATH, or open the HTML)")
    if not res["stats"].get("names_shown"):
        lines.append("names     hidden (agent #N / project #N); pass --show-names to show them")
    return "\n".join(lines)


def main(argv=None):
    ap = add_args(argparse.ArgumentParser(prog="hermes-wrapped",
                                          description="Your Hermes agent fleet as a calendar page and a tap-through story."))
    a = ap.parse_args(argv)
    try:
        print(report(run(a)))
    except SystemExit as e:
        if e.code not in (None, 0):
            print(e.code, file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
