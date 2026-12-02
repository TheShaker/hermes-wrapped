#!/usr/bin/env python3
"""Build a synthetic Hermes home (state.db + profiles + git repos) for tests, screenshots and trying hermes-wrapped.

    python3 scripts/demo_home.py .demo            # then:
    python3 hermes_wrapped.py --home .demo/hermes --show-names --name Ada

Every number is random (seeded). Session titles and message text are the literal markers SECRET-TITLE and
SECRET-PROMPT so tests can prove neither ever reaches the output.
"""
import argparse
import datetime as dt
import os
import random
import sqlite3
import subprocess

SESSION_COLS = ["id", "source", "model", "started_at", "ended_at", "last_activity_at", "message_count",
                "tool_call_count", "api_call_count", "input_tokens", "output_tokens", "cache_read_tokens",
                "cache_write_tokens", "reasoning_tokens", "parent_session_id", "git_repo_root", "cwd",
                "profile_name", "title"]
MODELS = ["anthropic/claude-sonnet-4.5", "openai/gpt-5", "deepseek/deepseek-v4-flash", "qwen/qwen3-coder"]
TOOLS = ["terminal", "read_file", "patch", "search_files", "web_search", "browser_navigate", "write_file"]
SKILLS = ["github", "plan", "dogfood", "pdf"]
SOURCES = [("desktop", 5), ("cron", 6), ("kanban", 4), ("subagent", 1), ("oneshot", 1), ("telegram", 1)]
REPOS = ["rocket-blog", "drone-telemetry", "dotfiles"]


def schema(db):
    c = sqlite3.connect(db)
    c.execute(f"create table sessions ({', '.join(SESSION_COLS)})")
    c.execute("create table messages (id integer primary key, session_id, role, content, tool_call_id, tool_calls, "
              "tool_name, timestamp real)")
    return c


def pick(rng, weighted):
    return rng.choices([w[0] for w in weighted], [w[1] for w in weighted])[0]


def make_git(root, rng, start, days):
    paths = []
    for r_i, name in enumerate(REPOS):
        path = os.path.join(root, name)
        os.makedirs(path, exist_ok=True)
        subprocess.run(["git", "init", "-q", path], check=True)
        subprocess.run(["git", "-C", path, "config", "user.email", "Ada@Example.com"], check=True)
        stream, mark = [], 0
        commits = []
        for d in range(days):
            for _ in range(rng.choice([0, 0, 1, 2, 4, 7]) if r_i < 2 else rng.choice([0, 0, 0, 1])):
                commits.append(start + dt.timedelta(days=d, hours=rng.randint(8, 23), minutes=rng.randint(0, 59)))
        commits.sort()
        for i, when in enumerate(commits):
            mark += 1
            ts = int(when.timestamp())
            author = rng.choice(["Ada Demo <Ada@Example.com>", "Agent Bot <bot@example.com>"])
            lines = 25_000 if (r_i == 0 and i == 3) else rng.randint(3, 180)  # one bulk import per demo
            body = "".join(f"line {k}\n" for k in range(lines))
            msg = f"change {i}\n"
            stream.append(f"commit refs/heads/main\nmark :{mark}\nauthor {author} {ts} +0000\n"
                          f"committer {author} {ts} +0000\ndata {len(msg)}\n{msg}")
            if mark > 1:
                stream.append(f"from :{mark - 1}\n")
            stream.append(f"M 644 inline f{i}.txt\ndata {len(body.encode())}\n{body}\n")
        subprocess.run(["git", "-C", path, "fast-import", "--quiet"], input="".join(stream).encode(), check=True)
        subprocess.run(["git", "-C", path, "symbolic-ref", "HEAD", "refs/heads/main"], check=True)
        paths.append(path)
    return paths


def make(out, days=120, seed=7, now=None, git=True):
    rng = random.Random(seed)
    now = now or dt.datetime.now().replace(minute=0, second=0, microsecond=0)
    start = (now - dt.timedelta(days=days)).replace(hour=0)
    home = os.path.join(out, "hermes")
    os.makedirs(os.path.join(home, "profiles", "alphabot"), exist_ok=True)
    os.makedirs(os.path.join(home, "profiles", "nightwatch"), exist_ok=True)
    repos = make_git(os.path.join(out, "projects"), rng, start, days) if git else []
    dbs = {"default": schema(os.path.join(home, "state.db")),
           "alphabot": schema(os.path.join(home, "profiles", "alphabot", "state.db")),
           "nightwatch": schema(os.path.join(home, "profiles", "nightwatch", "state.db"))}
    mid = 0
    n_sessions = 0
    first_row = None
    for d in range(days):
        day = start + dt.timedelta(days=d)
        busy = rng.random() ** 2 * 30 + (4 if day.weekday() < 5 else 0)
        for _ in range(int(busy)):
            n_sessions += 1
            src = pick(rng, SOURCES)
            prof = "nightwatch" if src == "cron" else rng.choice(["default", "default", "alphabot"])
            hour = rng.choice([9, 10, 11, 12, 12, 13, 14, 15, 16, 20, 21, 22, 23, 1]) if src != "cron" else rng.choice([3, 6, 18])
            t0 = (day + dt.timedelta(hours=hour, minutes=rng.randint(0, 59))).timestamp()
            n_msgs = rng.randint(4, 60 if src in ("desktop", "kanban") else 14)
            inp = rng.randint(2_000, 90_000)
            sid = f"demo-{n_sessions:05d}"
            row = {"id": sid, "source": src, "model": rng.choice(MODELS), "started_at": t0, "ended_at": None,
                   "last_activity_at": None, "message_count": n_msgs, "tool_call_count": n_msgs // 2,
                   "api_call_count": n_msgs // 2 + 1, "input_tokens": inp, "output_tokens": rng.randint(400, 9_000),
                   "cache_read_tokens": inp * rng.randint(4, 30), "cache_write_tokens": inp // 3,
                   "reasoning_tokens": rng.randint(0, 3_000), "parent_session_id": None,
                   "git_repo_root": None, "cwd": rng.choice(repos) if repos and src in ("desktop", "kanban") else None,
                   "profile_name": prof, "title": "SECRET-TITLE"}
            db = dbs[prof]
            db.execute(f"insert into sessions values ({','.join('?' * len(SESSION_COLS))})", [row[c] for c in SESSION_COLS])
            first_row = first_row or (row, prof)
            t = t0
            for m in range(n_msgs):
                mid += 1
                t += rng.randint(20, 360)
                role = "user" if m % 4 == 0 else ("tool" if m % 4 == 2 else "assistant")
                tool = rng.choice(TOOLS) if role == "tool" else None
                calls = None
                if role == "assistant" and rng.random() < 0.15:
                    calls = ('[{"function": {"name": "skill_view", "arguments": "{\\"name\\": \\"%s\\"}"}}]'
                             % rng.choice(SKILLS))
                db.execute("insert into messages (id, session_id, role, content, tool_name, tool_calls, timestamp) "
                           "values (?,?,?,?,?,?,?)", (mid, sid, role, "SECRET-PROMPT", tool, calls, t))
            row["last_activity_at"] = row["ended_at"] = t
            db.execute("update sessions set ended_at=?, last_activity_at=? where id=?", (t, t, sid))
    # a profile clone keeps the same session ids: copy one into another DB to exercise de-duplication
    row, prof = first_row
    other = "alphabot" if prof != "alphabot" else "default"
    dbs[other].execute(f"insert into sessions values ({','.join('?' * len(SESSION_COLS))})",
                       [row[c] for c in SESSION_COLS])
    for db in dbs.values():
        db.commit()
        db.close()
    return {"home": home, "projects": os.path.join(out, "projects"), "sessions": n_sessions, "repos": repos}


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out", help="folder to create (holds hermes/ and projects/)")
    ap.add_argument("--days", type=int, default=120)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--no-git", action="store_true")
    a = ap.parse_args()
    info = make(a.out, a.days, a.seed, git=not a.no_git)
    print(f"demo home: {info['home']}  ({info['sessions']} sessions, {len(info['repos'])} repos)")
    print(f"try:       python3 hermes_wrapped.py --home {info['home']} --show-names --name Ada")
