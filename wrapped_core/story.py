"""Story mode: the wrapped stats as a deck of 9:16 cards (tap to advance), plus per-card PNG export."""
import datetime as dt, html, json, math, os, re, subprocess, tempfile

e = html.escape


def fmt_n(n):
    n = float(n)
    for unit, div in (("T", 1e12), ("B", 1e9), ("M", 1e6), ("K", 1e3)):
        if abs(n) >= div:
            v = n / div
            return f"{v:.1f}{unit}" if v < 100 else f"{v:.0f}{unit}"
    return f"{n:.0f}"


def num(v, kind="short", suffix=""):
    """server-rendered final value; JS counts up to data-to when the card opens"""
    shown = fmt_n(v) if kind == "short" else f"{v:,.0f}" if kind == "int" else f"{v:.1f}"
    return f'<span class="num" data-to="{v}" data-fmt="{kind}" data-suf="{e(suffix)}">{shown}{e(suffix)}</span>'


def day_name(d, fmt="md"):
    """fmt: md = 'Nov 16', month = 'Nov', my = 'Nov 2026', long = 'Monday, Nov 16' (no non-portable %-d)"""
    if not d:
        return "n/a"
    x = dt.date.fromisoformat(d[:10])
    return {"md": f"{x:%b} {x.day}", "month": f"{x:%b}", "my": f"{x:%b} {x.year}",
            "long": f"{x:%A}, {x:%b} {x.day}"}[fmt]


def quantile_levels(vals):
    logs = sorted(math.log(v) for v in vals if v > 0)
    if not logs:
        return lambda v: 0
    q = lambda p: logs[min(len(logs) - 1, int(p * len(logs)))]
    cut = [q(.25), q(.5), q(.75), q(.93)]
    return lambda v: 0 if v <= 0 else 1 + sum(math.log(v) > c for c in cut)


def hour_flavour(h):
    if h is None:
        return "Mysterious."
    if 5 <= h < 9:
        return "Early bird energy."
    if 9 <= h < 12:
        return "Morning person, apparently."
    if 12 <= h < 14:
        return "Lunch-break hacker."
    if 14 <= h < 18:
        return "Afternoon builder."
    if 18 <= h < 22:
        return "After-hours tinkerer."
    return "Certified night owl."


def bars(items, fmt=fmt_n, cls=""):
    mx = max((v for _, v in items), default=1) or 1
    return "".join(f'<div class="bar rise {cls}" style="--i:{i + 3};--w:{max(3, 100 * v / mx):.1f}%">'
                   f'<span class="bn">{e(str(n))}</span><span class="bt"><i></i></span><span class="bv">{fmt(v)}</span></div>'
                   for i, (n, v) in enumerate(items))


def card(slug, a, b, kicker, body, foot_year):
    return (f'<section class="card" data-slug="{slug}" style="--a:{a};--b:{b}"><div class="blob b1"></div><div class="blob b2"></div>'
            f'<div class="inner"><div class="kick rise" style="--i:0">{kicker}</div>{body}</div>'
            f'<div class="brand">HERMES WRAPPED <b>{foot_year}</b></div></section>')


def build_cards(S):
    T, P, M = S["totals"], S["peaks"], S["meta"]
    days = S["days"]
    yr = days[-1]["d"][:4] if days else M["until"][:4]
    span = f'{day_name(days[0]["d"], "my")} to {day_name(days[-1]["d"])}' if days else ""
    who = e(M["who"] or "")
    kinds = {k["k"]: k for k in S["kinds"]}
    total_k = sum(k["n"] for k in S["kinds"]) or 1
    cards = []

    # 1 intro
    cards.append(card("intro", "#1a2350", "#5b2a86", "Your year with your agents", f"""
      <div class="hello rise" style="--i:1">Hey {who or "there"}.</div>
      <div class="hero rise" style="--i:2">{num(T["sessions"], "int")}</div>
      <div class="line rise" style="--i:3">sessions across <b>{S["n_profiles"]}</b> agent profiles, {span}.</div>
      <div class="line dim rise" style="--i:5">Tap to see what they got up to. &rarr;</div>""", yr))

    # 2 calendar heatmap strip
    lv = quantile_levels([d["tokens"] for d in days])
    first = dt.date.fromisoformat(days[0]["d"]) if days else dt.date.today()
    pad = first.weekday()
    cells = ['<i class="l0 pad"></i>'] * pad + [f'<i class="l{lv(d["tokens"])}"></i>' for d in days]
    weeks = math.ceil(len(cells) / 7)
    months = []
    for i, d in enumerate(days):
        if d["d"].endswith("-01") or i == 0:
            months.append(f'<span style="grid-column:{(i + pad) // 7 + 1}">{day_name(d["d"], "month")}</span>')
    cards.append(card("calendar", "#0d2a3a", "#14485e", "The calendar", f"""
      <div class="hero rise" style="--i:1">{num(T["active_days"], "int")}<small> days</small></div>
      <div class="line rise" style="--i:2">with agents at work. Your best streak ran <b>{T["streak"]} days</b> straight.</div>
      <div class="heat rise" style="--i:3;--w:{weeks}"><div class="hm">{''.join(months)}</div><div class="hg">{''.join(cells)}</div></div>
      <div class="legend rise" style="--i:4">less <i class="l1"></i><i class="l2"></i><i class="l3"></i><i class="l4"></i><i class="l5"></i> more tokens</div>""", yr))

    # 3 tokens
    cards.append(card("tokens", "#2a1458", "#6b2fb3", "Tokens processed", f"""
      <div class="hero rise" style="--i:1">{num(T["tokens"])}</div>
      <div class="line rise" style="--i:2">That is <b>{T["war_and_peace"]:,.0f}</b> readings of <i>War and Peace</i>.</div>
      <div class="stack rise" style="--i:3">
        <div><b>{fmt_n(T["cache_read"])}</b><span>re-read from cache</span></div>
        <div><b>{fmt_n(T["fresh"])}</b><span>fresh</span></div>
        <div><b>{fmt_n(T["output"])}</b><span>written by agents</span></div></div>
      <div class="line dim rise" style="--i:5">{T["cache_rate"] * 100:.0f}% cache hits. Memory is cheaper than thinking.</div>""", yr))

    # 4 throughput
    cards.append(card("throughput", "#062f2a", "#0f6b57", "Throughput", f"""
      <div class="hero rise" style="--i:1">{num(T["tok_per_agent_hour"])}</div>
      <div class="line rise" style="--i:2">tokens per agent-hour.</div>
      <div class="vs rise" style="--i:3"><div><b>{num(T["agent_hours"], "int", "h")}</b><span>agents busy</span></div>
        <div class="x">vs</div><div><b>{num(T["you_hours"], "int", "h")}</b><span>you hands-on</span></div></div>
      <div class="line dim rise" style="--i:5">Roughly <b>{T["novels"]:,.0f} novels</b> of output. Nobody will read them.</div>""", yr))

    # 5 session types
    colours = {"chat": "#6aa8ff", "kanban": "#a98bff", "cron": "#e6b872", "subagent": "#78d0a4", "oneshot": "#ff9f96", "other": "#8e98b0"}
    ring, acc = [], 0.0
    for k in S["kinds"]:
        share = 100 * k["n"] / total_k
        ring.append(f'{colours[k["k"]]} {acc:.2f}% {acc + share:.2f}%'); acc += share
    you_share = 100 * kinds.get("chat", {"n": 0})["n"] / total_k
    legend = "".join(f'<div class="kv rise" style="--i:{i + 3}"><span><i style="background:{colours[k["k"]]}"></i>{e(k["label"])}</span><b>{k["n"]:,}</b></div>'
                     for i, k in enumerate(S["kinds"]))
    cards.append(card("types", "#33210a", "#7a4a12", "Type of session", f"""
      <div class="donut rise" style="--i:1;--ring:conic-gradient({', '.join(ring)})"><div><b>{you_share:.0f}%</b><span>were you</span></div></div>
      <div class="line rise" style="--i:2">The rest was your crew working without you.</div>{legend}""", yr))

    # 6 record day: mini month with the day glowing
    pk = P.get("tokens") or {}
    rec = ""
    if pk.get("d"):
        mon = [d for d in days if d["d"][:7] == pk["d"][:7]]
        mlv = quantile_levels([d["tokens"] for d in mon])
        off = dt.date.fromisoformat(mon[0]["d"]).weekday()
        grid = "".join('<i class="pad"></i>' for _ in range(off)) + "".join(
            f'<i class="l{mlv(d["tokens"])}{" peak" if d["d"] == pk["d"] else ""}">{int(d["d"][8:])}</i>' for d in mon)
        pd = next((d for d in days if d["d"] == pk["d"]), {})
        sess = pd.get("sessions", 0)
        rec = card("record", "#3b0d1f", "#8a1f43", "Your biggest day", f"""
          <div class="hero sm rise" style="--i:1">{day_name(pk["d"], "long")}</div>
          <div class="mini rise" style="--i:2"><div class="dw">M</div><div class="dw">T</div><div class="dw">W</div><div class="dw">T</div><div class="dw">F</div><div class="dw">S</div><div class="dw">S</div>{grid}</div>
          <div class="stack two rise" style="--i:3"><div><b>{fmt_n(pk["v"])}</b><span>tokens</span></div><div><b>{sess}</b><span>sessions</span></div>
          <div><b>{pd.get("commits", 0)}</b><span>commits</span></div><div><b>{pd.get("you", 0)}</b><span>msgs from you</span></div></div>""", yr)
        cards.append(rec)

    # 7 hours
    hrs = S["hours"]; hmax = max(hrs) or 1
    hb = "".join(f'<i class="{"n" if (h >= 22 or h < 5) else ""}{" pk" if h == P.get("peak_hour") else ""}" style="--h:{max(3, 100 * v / hmax):.0f}%;--i:{h}"></i>'
                 for h, v in enumerate(hrs))
    cards.append(card("hours", "#0f1840", "#283d9e", "When you talk to it", f"""
      <div class="hero rise" style="--i:1">{P.get("peak_hour") if P.get("peak_hour") is not None else "--"}:00</div>
      <div class="line rise" style="--i:2">is your peak hour. {hour_flavour(P.get("peak_hour"))}</div>
      <div class="hours rise" style="--i:3">{hb}</div><div class="hl rise" style="--i:3"><span>12a</span><span>6a</span><span>12p</span><span>6p</span><span>11p</span></div>
      <div class="line dim rise" style="--i:5">Favourite day: <b>{P.get("peak_weekday") or "n/a"}</b> · {S["night_share"] * 100:.0f}% of messages after 10pm.</div>""", yr))

    # 8 crew
    top_p = S["profiles"][:6]
    cards.append(card("crew", "#1c1047", "#4c2a9a", "The crew", f"""
      <div class="hero sm rise" style="--i:1">{e(top_p[0][0]) if top_p else "n/a"}</div>
      <div class="line rise" style="--i:2">led the crew of <b>{S["n_profiles"]}</b> profiles.</div>{bars(top_p, lambda v: f"{v:,}")}""", yr))

    # 9 models
    mods = [(m, t) for m, n, t in S["models"]][:5]
    tot_t = sum(t for _, t in mods) or 1
    cards.append(card("models", "#05263f", "#0c5f8f", "Main model", f"""
      <div class="hero sm rise" style="--i:1">{e(mods[0][0]) if mods else "n/a"}</div>
      <div class="line rise" style="--i:2">carried <b>{100 * mods[0][1] / tot_t:.0f}%</b> of tokens among your top models.</div>{bars(mods)}""", yr))

    # 10 tools + skill
    tools = S["tools"][:6]
    sk = S["skills"][0] if S["skills"] else None
    cards.append(card("tools", "#3a2606", "#94600f", "Top tools", f"""
      <div class="hero sm rise" style="--i:1">{e(tools[0][0]) if tools else "n/a"}</div>
      <div class="line rise" style="--i:2">was called <b>{fmt_n(tools[0][1]) if tools else 0}</b> times. {fmt_n(T["tool_calls"])} tool calls in all.</div>{bars(tools)}
      {f'<div class="line dim rise" style="--i:9">Most loaded skill: <b>{e(sk[0])}</b> ({sk[1]}x)</div>' if sk else ''}""", yr))

    # 11 git
    if T["commits"]:
        repos = S["repos"][:5]
        top_a = S["authors"][0] if S["authors"] else ("?", 0)
        cards.append(card("git", "#06301c", "#137a45", "Shipped", f"""
          <div class="hero rise" style="--i:1">{num(T["commits"], "int")}</div>
          <div class="line rise" style="--i:2">commits in <b>{T["repos"]}</b> repos. <b>+{fmt_n(T["adds"])}</b> / <b>-{fmt_n(T["dels"])}</b> lines.</div>
          {bars(repos, lambda v: f"{v:,}")}
          {f'<div class="line dim rise" style="--i:9">{e(top_a[0])} wrote {100 * top_a[1] / T["commits"]:.0f}% of them.</div>' if S.get("names_shown") else ''}""", yr))

    # 12 marathon
    L = P.get("longest") or {}
    if L:
        cards.append(card("marathon", "#2d0f0f", "#8c2b1c", "The marathon", f"""
          <div class="hero rise" style="--i:1">{num(L["hours"], "dec", "h")}</div>
          <div class="line rise" style="--i:2">of active time in one session{f', stretched over <b>{L["days"]:.0f} days</b>' if L.get("days", 0) >= 1.5 else ''}.</div>
          <div class="stack rise" style="--i:3"><div><b>{L["messages"]:,}</b><span>messages</span></div><div><b>{e(L["model"])}</b><span>{e(L["kind"]).lower()}</span></div></div>
          {f'<div class="line rise" style="--i:5">Latest night: a message at <b>{P["latest_night"][11:]}</b> on {day_name(P["latest_night"][:10])}. Go to bed.</div>' if P.get("latest_night") else ''}""", yr))

    # 13 persona
    deleg = 100 - you_share
    why = [("Night Owl" if S["night_share"] > .2 else "Early Bird" if S["persona"][0] == "Early Bird" else "Daylighter",
            f'{S["night_share"] * 100:.0f}% of your messages after 10pm'),
           (S["persona"][1], f'{deleg:.0f}% of sessions ran without you'),
           (S["persona"][2], f'{S["n_profiles"]} agent profiles on duty'),
           (S["persona"][3], f'{T["commits"] / max(1, T["active_days"]):.1f} commits per active day')]
    cards.append(card("persona", "#120c2e", "#7a1f8f", "Your agent persona", f"""
      <div class="hero sm rise" style="--i:1">The {e(S["persona"][2])}</div>
      <div class="traits">{''.join(f'<div class="rise" style="--i:{i + 2}"><b>{e(t)}</b><span>{e(w)}</span></div>' for i, (t, w) in enumerate(why))}</div>""", yr))

    # 14 summary
    cards.append(card("summary", "#0a0d16", "#1b2236", f"{who}'s Hermes Wrapped" if who else "Your Hermes Wrapped", f"""
      <div class="sum">
        <div class="rise" style="--i:1"><span>Sessions</span><b>{T["sessions"]:,}</b></div>
        <div class="rise" style="--i:2"><span>Tokens</span><b>{fmt_n(T["tokens"])}</b></div>
        <div class="rise" style="--i:3"><span>Active days</span><b>{T["active_days"]}</b></div>
        <div class="rise" style="--i:4"><span>Commits</span><b>{T["commits"]:,}</b></div>
        <div class="rise" style="--i:5"><span>Top model</span><b class="t">{e(mods[0][0]) if mods else "n/a"}</b></div>
        <div class="rise" style="--i:6"><span>Top profile</span><b class="t">{e(top_p[0][0]) if top_p else "n/a"}</b></div>
        <div class="rise" style="--i:7"><span>Biggest day</span><b class="t">{day_name(pk.get("d"))}</b></div>
        <div class="rise" style="--i:8"><span>Persona</span><b class="t">{e(S["persona"][2])}</b></div>
      </div><div class="line dim rise" style="--i:9">{span}. Counts only, no prompts.</div>""", yr))
    return cards


CSS = r"""
*{box-sizing:border-box}
html,body{margin:0;background:#06080f;color:#f3f5fb;font-family:system-ui,-apple-system,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif}
body{display:flex;justify-content:center;align-items:center;min-height:100dvh;padding:12px}
body.embed{min-height:0;background:transparent;padding:0;justify-content:flex-start}
/* No script (a sanitized preview, a reader view): every card stacked, scroll through them. */
.deck{position:relative;width:min(100%,440px);display:flex;flex-direction:column;gap:14px}
.card{position:relative;aspect-ratio:9/16;overflow:hidden;border-radius:22px;container-type:size;
 background:linear-gradient(165deg,var(--a),var(--b));box-shadow:0 0 0 1px rgba(255,255,255,.06)}
html:not(.js) body{align-items:flex-start}
html:not(.js) .bars,html:not(.js) .hint{display:none}
/* With script (html.js, set by the first script): one card at a time, tap through. Never write a tag in this CSS:
   DOMPurify drops a whole style block whose text looks like markup, and the Desktop preview runs it. */
.js .deck{display:block;width:min(100%,440px,calc((100dvh - 24px) * 9 / 16));aspect-ratio:9/16;border-radius:22px;overflow:hidden;
 box-shadow:0 30px 80px -20px rgba(0,0,0,.8),0 0 0 1px rgba(255,255,255,.06);user-select:none;-webkit-user-select:none;touch-action:manipulation;cursor:pointer}
.js body.embed .deck{width:min(100%,400px)}
.js .card{position:absolute;inset:0;border-radius:0;box-shadow:none;opacity:0;visibility:hidden;transition:opacity .35s}
.js .card.on{opacity:1;visibility:visible}
.card::before,.card::after{content:"";position:absolute;width:12cqw;height:12cqw;z-index:2;opacity:.6}
.card::before{top:3.2cqw;left:3.2cqw;border-top:2px solid #fff;border-left:2px solid #fff;border-top-left-radius:4cqw}
.card::after{bottom:3.2cqw;right:3.2cqw;border-bottom:2px solid #fff;border-right:2px solid #fff;border-bottom-right-radius:4cqw}
.blob{position:absolute;border-radius:50%;filter:blur(10cqw);opacity:.55;mix-blend-mode:screen}
.b1{width:80cqw;height:80cqw;left:-25cqw;top:-20cqw;background:color-mix(in srgb,var(--b) 70%,#fff)}
.b2{width:70cqw;height:70cqw;right:-30cqw;bottom:-10cqw;background:color-mix(in srgb,var(--a) 40%,#ff6bd5)}
.on .b1{animation:drift 9s ease-in-out infinite alternate}.on .b2{animation:drift 11s ease-in-out infinite alternate-reverse}
@keyframes drift{to{transform:translate(12cqw,10cqw) scale(1.15)}}
.inner{position:relative;z-index:1;height:100%;padding:17cqw 8cqw 14cqw;display:flex;flex-direction:column;justify-content:center;gap:3.2cqw}
.kick{font-size:4cqw;letter-spacing:.18em;text-transform:uppercase;opacity:.8;font-weight:600}
.hello{font-size:7cqw;font-weight:700}
.hero{font-size:19cqw;font-weight:800;letter-spacing:-.04em;line-height:.95;font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace}
.hero.sm{font-size:10cqw;letter-spacing:-.02em;font-family:inherit;word-break:break-word}
.hero small{font-size:7cqw;letter-spacing:0;font-weight:600;opacity:.75}
.line{font-size:5cqw;line-height:1.35}.line.dim{opacity:.72;font-size:4.2cqw}.line b{color:#fff}
.stack{display:grid;grid-template-columns:repeat(auto-fit,minmax(0,1fr));gap:2.5cqw;margin:2cqw 0}.stack.two{grid-template-columns:1fr 1fr}
.stack div,.vs div{background:rgba(255,255,255,.08);border:1px solid rgba(255,255,255,.12);border-radius:3.5cqw;padding:3cqw}
.stack b,.vs b{display:block;font-size:6.2cqw;font-family:ui-monospace,Menlo,Consolas,monospace;word-break:break-word}
.stack span,.vs span{font-size:3.3cqw;opacity:.75}
.vs{display:flex;align-items:center;gap:3cqw}.vs div{flex:1}.vs .x{flex:0;background:none;border:0;opacity:.6;font-size:4cqw}
.heat{margin:3cqw 0}.hm{display:grid;grid-template-columns:repeat(var(--w),1fr);font-size:3cqw;opacity:.7;margin-bottom:1cqw}
.hg{display:grid;grid-template-rows:repeat(7,1fr);grid-auto-flow:column;grid-auto-columns:1fr;gap:.9cqw}
.hg i,.legend i{aspect-ratio:1;border-radius:1cqw;background:rgba(255,255,255,.07);display:block}
.hg i.pad{visibility:hidden}
.l1{background:#1f5f7a!important}.l2{background:#2a8fb0!important}.l3{background:#3fc3d8!important}.l4{background:#8ff0ea!important}
.l5{background:#fff6a8!important;box-shadow:0 0 2.5cqw #fff6a8}
.legend{display:flex;align-items:center;gap:1.2cqw;font-size:3.2cqw;opacity:.75}.legend i{width:3.4cqw}
.donut{width:52cqw;aspect-ratio:1;border-radius:50%;background:var(--ring);display:grid;place-items:center;align-self:center;margin:1cqw 0 2cqw;
 -webkit-mask:radial-gradient(circle,transparent 0 0,#000 0);box-shadow:0 0 8cqw -2cqw rgba(0,0,0,.5)}
.donut div{width:68%;aspect-ratio:1;border-radius:50%;background:color-mix(in srgb,var(--b) 70%,#000);display:grid;place-content:center;text-align:center}
.donut b{font-size:11cqw;font-family:ui-monospace,Menlo,Consolas,monospace}.donut span{font-size:3.4cqw;opacity:.8}
.on .donut{animation:spin 1.1s cubic-bezier(.16,1,.3,1) both}@keyframes spin{from{transform:rotate(-120deg) scale(.6);opacity:0}}
.kv{display:flex;justify-content:space-between;font-size:4cqw}.kv i{display:inline-block;width:2.6cqw;height:2.6cqw;border-radius:50%;margin-right:2cqw}
.kv b{font-family:ui-monospace,Menlo,Consolas,monospace}
.mini{display:grid;grid-template-columns:repeat(7,1fr);gap:1.4cqw;margin:2cqw 0}
.mini i,.mini .dw{aspect-ratio:1;border-radius:1.6cqw;font-style:normal;font-size:3cqw;display:grid;place-items:center;background:rgba(255,255,255,.07);font-family:ui-monospace,Menlo,monospace}
.mini .dw{background:none;opacity:.6;aspect-ratio:auto}.mini i.pad{visibility:hidden}
.mini i.l1{background:rgba(255,255,255,.16)!important}.mini i.l2{background:rgba(255,255,255,.26)!important}.mini i.l3{background:rgba(255,180,200,.45)!important}
.mini i.l4,.mini i.l5{background:rgba(255,150,180,.7)!important;box-shadow:none}
.mini i.peak{background:#fff!important;color:#8a1f43;font-weight:800;box-shadow:0 0 5cqw #ff9fc0}
.on .mini i.peak{animation:pulse 1.6s ease-in-out infinite}@keyframes pulse{50%{transform:scale(1.18)}}
.hours{display:flex;align-items:flex-end;gap:.8cqw;height:34cqw;margin-top:3cqw}
.hours i{flex:1;height:var(--h);border-radius:1cqw 1cqw 0 0;background:linear-gradient(180deg,#b9a5ff,#5d8dff);transform-origin:bottom}
.hours i.n{background:linear-gradient(180deg,#ff9fc0,#8b6bff)}.hours i.pk{background:linear-gradient(180deg,#fff,#ffd36b);box-shadow:0 0 4cqw #ffd36b}
.on .hours i{animation:grow .7s cubic-bezier(.16,1,.3,1) both;animation-delay:calc(.35s + var(--i) * 25ms)}@keyframes grow{from{transform:scaleY(0)}}
.hl{display:flex;justify-content:space-between;font-size:3cqw;opacity:.65;font-family:ui-monospace,Menlo,monospace}
.bar{display:flex;align-items:center;gap:2.5cqw;font-size:3.8cqw}
.bn{width:30cqw;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.bt{flex:1;height:2.6cqw;border-radius:2cqw;background:rgba(255,255,255,.1);overflow:hidden}
.bt i{display:block;height:100%;width:var(--w);border-radius:2cqw;background:linear-gradient(90deg,#fff,rgba(255,255,255,.55));transform-origin:left}
.on .bt i{animation:fill .9s cubic-bezier(.16,1,.3,1) both;animation-delay:calc(var(--i) * 90ms + .2s)}@keyframes fill{from{transform:scaleX(0)}}
.bv{width:13cqw;text-align:right;font-family:ui-monospace,Menlo,Consolas,monospace;opacity:.85;font-size:3.5cqw}
.traits{display:grid;gap:2.6cqw;margin-top:2cqw}
.traits div{background:rgba(255,255,255,.09);border:1px solid rgba(255,255,255,.14);border-radius:3.5cqw;padding:3cqw 3.6cqw}
.traits b{display:block;font-size:5.6cqw}.traits span{font-size:3.6cqw;opacity:.78}
.sum{display:grid;grid-template-columns:1fr 1fr;gap:2.6cqw}
.sum div{background:linear-gradient(135deg,rgba(106,168,255,.14),rgba(169,139,255,.1));border:1px solid rgba(255,255,255,.12);border-radius:3.5cqw;padding:3.2cqw}
.sum span{display:block;font-size:3cqw;letter-spacing:.12em;text-transform:uppercase;opacity:.65}
.sum b{display:block;font-size:7.4cqw;font-family:ui-monospace,Menlo,Consolas,monospace;margin-top:1cqw}
.sum b.t{font-size:4.6cqw;font-family:inherit;word-break:break-word}
[data-slug=summary] .kick{background:linear-gradient(90deg,#94bfff,#a98bff,#ff9f96);-webkit-background-clip:text;background-clip:text;color:transparent;opacity:1;font-size:4.6cqw}
.brand{position:absolute;z-index:2;left:8cqw;bottom:6.5cqw;font-size:2.9cqw;letter-spacing:.25em;opacity:.55}
.js .rise{opacity:0}.js .on .rise{animation:rise .6s cubic-bezier(.16,1,.3,1) both;animation-delay:calc(var(--i,0) * 110ms + 80ms)}
@keyframes rise{from{opacity:0;transform:translateY(5cqw)}to{opacity:1;transform:none}}
.bars{position:absolute;z-index:5;top:3.5%;left:4%;right:4%;display:flex;gap:4px}
.bars span{flex:1;height:3px;border-radius:2px;background:rgba(255,255,255,.28);overflow:hidden}
.bars i{display:block;height:100%;width:0;background:#fff}
.hint{position:absolute;z-index:5;top:6%;right:4%;font-size:11px;opacity:.6;letter-spacing:.08em}
.still .bars,.still .hint{display:none}
.still .rise,.still .card *{animation:none!important;opacity:1!important}
body.still{padding:0;display:block;min-height:0}.still .deck{width:100vw;height:100vh;border-radius:0;box-shadow:none;aspect-ratio:auto}
@media (prefers-reduced-motion:reduce){.card *{animation:none!important}.js .rise{opacity:1}}
"""

JS = r"""
const q=new URLSearchParams(location.search);const still=q.has('still');
if(window.self!==window.top)document.body.classList.add('embed');if(still)document.body.classList.add('still');
const cards=[...document.querySelectorAll('.card')];const deck=document.querySelector('.deck');
const bars=document.querySelector('.bars');bars.innerHTML=cards.map(()=>'<span><i></i></span>').join('');
const fills=[...bars.querySelectorAll('i')];const DUR=6500;let idx=Math.min(cards.length-1,+(q.get('card')||1)-1),t0=0,paused=false,acc=0;
const short=n=>{const u=[[1e12,'T'],[1e9,'B'],[1e6,'M'],[1e3,'K']];for(const[d,s]of u)if(n>=d){const v=n/d;return(v<100?v.toFixed(1):v.toFixed(0))+s}return Math.round(n)+''};
const F={short,int:n=>Math.round(n).toLocaleString('en-US'),dec:n=>n.toFixed(1)};
function count(c){c.querySelectorAll('.num').forEach(el=>{const to=+el.dataset.to,f=F[el.dataset.fmt],suf=el.dataset.suf||'',st=performance.now();
 const tick=now=>{const p=Math.min(1,(now-st)/1100),k=1-Math.pow(1-p,3);el.textContent=f(to*k)+suf;if(p<1&&cards[idx]===c)requestAnimationFrame(tick)};requestAnimationFrame(tick)})}
function show(i){idx=(i+cards.length)%cards.length;cards.forEach((c,j)=>c.classList.toggle('on',j===idx));
 fills.forEach((f,j)=>f.style.width=j<idx?'100%':'0');acc=0;t0=performance.now();if(!still)count(cards[idx])}
function loop(now){if(!paused){const p=Math.min(1,(acc+now-t0)/DUR);fills[idx].style.width=(p*100)+'%';if(p>=1){if(idx<cards.length-1)show(idx+1);else{paused=true}}}requestAnimationFrame(loop)}
function pause(v){if(v===paused)return;if(v){acc+=performance.now()-t0}else{t0=performance.now()}paused=v}
let downAt=0;deck.addEventListener('pointerdown',()=>{downAt=performance.now();pause(true)});
deck.addEventListener('pointerup',ev=>{const held=performance.now()-downAt>250;pause(false);if(held)return;
 const r=deck.getBoundingClientRect();(ev.clientX-r.left<r.width*.3)?show(idx-1):show(idx+1)});
document.addEventListener('keydown',ev=>{if(ev.key==='ArrowRight')show(idx+1);if(ev.key==='ArrowLeft')show(idx-1);if(ev.key===' '){ev.preventDefault();pause(!paused)}});
show(idx);if(!still)requestAnimationFrame(loop);document.body.dataset.ready=cards.length;
"""


def render_story(S):
    cards = build_cards(S)
    slugs = [re.search(r'data-slug="(\w+)"', c).group(1) for c in cards]  # type: ignore[union-attr]
    title = "Hermes Wrapped" + (": " + e(S["meta"]["who"]) if S["meta"]["who"] else "")
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{title}</title><script>document.documentElement.classList.add("js")</script>'
            f'<style>{CSS}</style></head><body>'
            f'<div class="deck"><div class="bars"></div><div class="hint">TAP &rarr;</div>{"".join(cards)}</div>'
            f'<script>{JS}</script></body></html>'), slugs


def export_pngs(browser, html_path, slugs, out_dir, file_url):
    os.makedirs(out_dir, exist_ok=True)
    done = []
    with tempfile.TemporaryDirectory() as prof:
        for i, slug in enumerate(slugs, 1):
            png = os.path.join(out_dir, f"{i:02d}-{slug}.png")
            subprocess.run([browser, "--headless=new", "--no-sandbox", "--disable-gpu", "--hide-scrollbars",
                            "--force-device-scale-factor=2", f"--user-data-dir={prof}", "--window-size=540,960",
                            "--virtual-time-budget=1500", f"--screenshot={png}", file_url(html_path, f"still&card={i}")],
                           capture_output=True, timeout=90)
            if os.path.exists(png):
                done.append(png)
    return done
