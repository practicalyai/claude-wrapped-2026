#!/usr/bin/env python3
"""Claude Wrapped collector.

Reads Claude Code session transcripts (~/.claude/projects/**/*.jsonl) and writes
two files:

  stats.json   every number the story shows. Counted, never estimated.
  digest.json  a compact, PRIVATE reading list of sessions and prompts that the
               analysis pass reads to find themes and struggles.

Standard library only. Nothing leaves the machine.

  python3 collect.py --out ./wrapped-2026 [--year 2026] [--claude-dir ~/.claude]
"""
import argparse
import collections
import datetime as dt
import glob
import json
import multiprocessing as mp
import os
import re
import sys

IDLE_CAP = 300  # seconds: a gap longer than this is "away", not "working"

UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")

# Prompts that push back on the previous answer. Heuristic, listed in receipts.
PUSH_START = re.compile(
    r"^(no[,.! ]|nope\b|not (what|quite|really|this|that)|wrong\b|still\b|again[,.! ]|"
    r"that'?s not|this is not|this isn'?t|it'?s not|it isn'?t|doesn'?t (work|look|feel)|"
    r"didn'?t work|not working|you (forgot|missed|didn'?t|ignored|keep|are still|still)|"
    r"i (said|told you|asked|already)|why (did|are|is|do|does|would|didn'?t) (you|it|this|the)|"
    r"undo\b|revert\b|stop\b|wait[,.! ]|ugh\b|bro\b|what\?)",
    re.I,
)
PUSH_ANY = re.compile(
    r"\b(still (not|wrong|broken|the same|doesn'?t|isn'?t|looks|feels|off|bad)|"
    r"does ?n[o']?t work|not working|same (issue|problem|error|thing)|try again|"
    r"you forgot|i already (said|told)|as i said|like i said|i told you|"
    r"not what i (asked|meant|wanted)|feels off|looks (bad|off|wrong|horrible|terrible)|"
    r"this is (bad|wrong|horrible|terrible|worse)|makes no sense|make no sense)\b",
    re.I,
)
SYS_PREFIX = ("<", "[Request interrupted", "Caveat:", "[Image:")
# Records that look like user turns but were not typed by the person.
NOT_TYPED = ("<scheduled-task", "<task-notification", "<system-reminder", "<artifact-view-context",
             "<command-", "<local-command", "This session is being continued",
             "[Request interrupted", "Caveat:")


def parse_ts(s):
    try:
        return dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except Exception:
        return None


def text_of(content):
    """Return (text, n_images, n_tool_results, n_tool_errors, interrupted)."""
    if isinstance(content, str):
        return content, 0, 0, 0, content.startswith("[Request interrupted")
    txt, img, res, err, intr = [], 0, 0, 0, False
    if isinstance(content, list):
        for b in content:
            if not isinstance(b, dict):
                continue
            t = b.get("type")
            if t == "text":
                s = b.get("text") or ""
                if s.startswith("[Request interrupted"):
                    intr = True
                else:
                    txt.append(s)
            elif t == "image":
                img += 1
            elif t == "tool_result":
                res += 1
                if b.get("is_error"):
                    err += 1
    return "\n".join(txt), img, res, err, intr


def lines(s):
    return (s.count("\n") + 1) if isinstance(s, str) and s else 0


SHELL_NOISE = {"cd", "echo", "export", "for", "do", "done", "if", "then", "fi", "else", "while",
               "in", "import", "from", "print", "set", "true", "false", "source", "test", "time",
               "EOF", "PY", "exit", "return", "local", "read", "sleep", "wait"}


def bash_words(cmd):
    out = []
    first = (cmd or "").split("\n", 1)[0]
    first = re.sub(r"\"[^\"]*\"|'[^']*'", "Q", first)  # drop quoted strings (paths with spaces)
    for seg in re.split(r"&&|\|\||;|\|", first)[:6]:
        toks = seg.strip().split()
        while toks and "=" in toks[0] and not toks[0].startswith(("/", ".")):
            toks = toks[1:]
        if toks:
            w = os.path.basename(toks[0].strip("()"))
            if w and w not in SHELL_NOISE and re.match(r"^[a-z][a-z0-9_.+-]{1,23}$", w):
                out.append(w)
    return out


def scan(path):
    """Worker: one transcript file -> compact events."""
    ev = []
    meta = {"titles": {}, "cost": {}}
    sub = "subagents" in os.path.normpath(path).split(os.sep)
    try:
        fh = open(path, "r", encoding="utf-8", errors="replace")
    except OSError:
        return ev, meta
    with fh:
        for line in fh:
            if len(line) < 20:
                continue
            try:
                d = json.loads(line)
            except Exception:
                continue
            t = d.get("type")
            sid = d.get("sessionId") or os.path.basename(path)[:-6]
            if t == "custom-title":
                meta["titles"][sid] = d.get("customTitle")
                continue
            if t == "cost-state":
                try:
                    c = float(d.get("totalCostUSD") or 0)
                except Exception:
                    c = 0.0
                prev = meta["cost"].get(sid)
                if not prev or c >= prev[0]:
                    meta["cost"][sid] = (
                        c,
                        int(d.get("totalLinesAdded") or 0),
                        int(d.get("totalLinesRemoved") or 0),
                    )
                continue
            ts = parse_ts(d.get("timestamp") or "")
            if ts is None:
                continue
            side = bool(d.get("isSidechain")) or sub
            uid = d.get("uuid")
            if t == "user":
                msg = d.get("message") or {}
                text, img, res, err, intr = text_of(msg.get("content"))
                origin = d.get("origin")
                okind = origin.get("kind") if isinstance(origin, dict) else None
                turn = d.get("turnOrigin")
                human = False
                if not side and not d.get("isMeta") and res == 0 and not intr:
                    if okind is not None:
                        human = okind == "human"
                    elif turn is not None:
                        human = turn == "human"
                    else:
                        human = bool(text.strip()) and not text.lstrip().startswith(SYS_PREFIX)
                if human and text.lstrip().startswith(NOT_TYPED):
                    human = False
                if human and (text.strip() or img):
                    ev.append(("H", ts, sid, uid, d.get("cwd"), text[:4000], len(text), img,
                               d.get("permissionMode")))
                elif turn == "scheduled" or text.lstrip().startswith("<scheduled-task"):
                    ev.append(("S", ts, sid, uid))
                elif intr and not side:
                    ev.append(("I", ts, sid, uid))
                elif err:
                    ev.append(("R", ts, sid, uid, err, side))
                else:
                    ev.append(("t", ts, sid, uid))
            elif t == "assistant":
                msg = d.get("message") or {}
                u = msg.get("usage") or {}
                usage = (
                    int(u.get("input_tokens") or 0),
                    int(u.get("cache_creation_input_tokens") or 0),
                    int(u.get("cache_read_input_tokens") or 0),
                    int(u.get("output_tokens") or 0),
                )
                blocks = []
                for b in msg.get("content") or []:
                    if not isinstance(b, dict):
                        continue
                    bt = b.get("type")
                    if bt == "text":
                        blocks.append(("x", len((b.get("text") or "").split())))
                    elif bt == "thinking":
                        blocks.append(("k", 1))
                    elif bt == "tool_use":
                        name = b.get("name") or "?"
                        inp = b.get("input") if isinstance(b.get("input"), dict) else {}
                        det = None
                        if name == "Skill":
                            det = inp.get("skill")
                        elif name == "Bash":
                            det = bash_words(inp.get("command"))
                        elif name in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
                            fp = inp.get("file_path") or inp.get("notebook_path") or ""
                            if name == "Write":
                                a, r = lines(inp.get("content")), 0
                            elif name == "MultiEdit":
                                a = sum(lines(e.get("new_string")) for e in inp.get("edits") or [] if isinstance(e, dict))
                                r = sum(lines(e.get("old_string")) for e in inp.get("edits") or [] if isinstance(e, dict))
                            else:
                                a, r = lines(inp.get("new_string")), lines(inp.get("old_string"))
                            det = (fp, a, r, d.get("cwd"))
                        blocks.append(("u", name, det))
                ev.append(("A", ts, sid, uid, msg.get("id"), msg.get("model"), usage, blocks,
                           side, d.get("effort"), d.get("attributionSkill"),
                           int(d.get("thinkingDurationMs") or 0)))
            elif t == "system":
                st = d.get("subtype")
                if st in ("api_error", "compact_boundary"):
                    ev.append(("E", ts, sid, uid, st))
                else:
                    ev.append(("t", ts, sid, uid))
            else:
                ev.append(("t", ts, sid, uid))
    return ev, meta


def project_of(cwd, home):
    if not cwd:
        return "unknown", False
    temp = cwd.startswith(("/private/tmp", "/tmp", "/var/folders")) or "/scratch-workspaces/" in cwd
    if temp:
        return "scratch", True
    rel = cwd[len(home):].strip("/") if cwd.startswith(home) else cwd.strip("/")
    parts = [p for p in rel.split("/") if p]
    return (parts[0] if parts else "home"), False


def clean(s, n):
    s = re.sub(r"\s+", " ", s or "").strip()
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--claude-dir", default=os.getenv("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude"))
    ap.add_argument("--year", type=int, default=2026)
    ap.add_argument("--out", default="./claude-wrapped")
    ap.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 4) - 1))
    a = ap.parse_args()

    root = os.path.join(os.path.expanduser(a.claude_dir), "projects")
    files = glob.glob(os.path.join(root, "**", "*.jsonl"), recursive=True)
    if not files:
        sys.exit("No transcripts found under %s" % root)
    os.makedirs(a.out, exist_ok=True)
    home = os.path.expanduser("~")
    total_bytes = sum(os.path.getsize(f) for f in files)
    print("Reading %d transcript files (%.1f GB)…" % (len(files), total_bytes / 1e9), file=sys.stderr)

    events, titles, cost = [], {}, {}
    with mp.Pool(max(1, min(len(files), a.workers))) as pool:
        for i, (ev, meta) in enumerate(pool.imap_unordered(scan, files, chunksize=4)):
            events.extend(ev)
            titles.update({k: v for k, v in meta["titles"].items() if v})
            for k, v in meta["cost"].items():
                if k not in cost or v[0] >= cost[k][0]:
                    cost[k] = v
            if (i + 1) % 100 == 0:
                print("  %d/%d" % (i + 1, len(files)), file=sys.stderr)

    # De-duplicate (resumed and forked sessions repeat earlier records).
    seen, uniq = set(), []
    for e in events:
        uid = e[3]
        if uid:
            if uid in seen:
                continue
            seen.add(uid)
        uniq.append(e)
    events = uniq
    del uniq, seen

    def local(ts):
        return dt.datetime.fromtimestamp(ts)

    y0 = dt.datetime(a.year, 1, 1).timestamp()
    y1 = dt.datetime(a.year + 1, 1, 1).timestamp()
    events = [e for e in events if y0 <= e[1] < y1]
    events.sort(key=lambda e: (e[2], e[1]))
    if not events:
        sys.exit("No activity found in %d." % a.year)

    C = collections.Counter
    tot = C()
    day = collections.defaultdict(C)       # date -> prompts, active_s, tools, out_tokens
    hour_prompts, hour_active, wday_prompts = [0] * 24, [0.0] * 24, [0] * 7
    month = collections.defaultdict(C)
    month_skills = collections.defaultdict(C)
    month_areas = collections.defaultdict(C)
    models = collections.defaultdict(C)
    model_first, model_last = {}, {}
    tools, skills, skill_work, bash, exts, areas = C(), C(), C(), C(), C(), C()
    area_span = {}
    servers = collections.defaultdict(C)
    efforts, perms, projects = C(), C(), C()
    proj_active = C()
    seen_msg = set()
    buckets = collections.defaultdict(set)
    sessions = {}
    runs = []          # (tool_calls, active_s, start_ts, sid)
    first_prompt = None
    longest_prompt = None
    openers = collections.defaultdict(set)
    prompt_days = set()

    cur = None
    S = None
    prev_ts = None
    cur_model = None
    run = None

    def close_run():
        if run and (run[0] or run[1]):
            runs.append((run[0], run[1], run[2], cur))

    for e in events:
        k, ts, sid = e[0], e[1], e[2]
        if sid != cur:
            close_run()
            cur, prev_ts, cur_model, run = sid, None, None, None
            S = sessions.setdefault(sid, {
                "id": sid, "start": ts, "end": ts, "prompts": 0, "tools": 0, "active_s": 0.0,
                "pushback": 0, "interrupts": 0, "tool_errors": 0, "api_errors": 0,
                "compactions": 0, "out_tokens": 0, "project": None, "cwd": None,
                "p": [], "push": [], "skills": C(), "models": C(), "scheduled": 0,
            })
        S["end"] = max(S["end"], ts)
        lt = local(ts)
        if prev_ts is not None:
            gap = ts - prev_ts
            if 0 < gap <= IDLE_CAP:
                pl = local(prev_ts)
                dkey = pl.strftime("%Y-%m-%d")
                S["active_s"] += gap
                tot["active_s"] += gap
                day[dkey]["active_s"] += gap
                hour_active[pl.hour] += gap
                month[pl.strftime("%Y-%m")]["active_s"] += gap
                if cur_model:
                    models[cur_model]["active_s"] += gap
                if run:
                    run[1] += gap
        prev_ts = ts
        buckets[int(ts // 300)].add(sid)
        dkey = lt.strftime("%Y-%m-%d")
        mkey = lt.strftime("%Y-%m")

        if k == "H":
            _, _, _, _, cwd, text, tlen, img, perm = e
            close_run()
            run = [0, 0.0, ts]
            words = len(text.split())
            S["prompts"] += 1
            if S["cwd"] is None and cwd:
                S["cwd"] = cwd
                S["project"], S["temp"] = project_of(cwd, home)
            tot["prompts"] += 1
            tot["prompt_words"] += words
            tot["prompt_chars"] += tlen
            tot["images_sent"] += img
            day[dkey]["prompts"] += 1
            month[mkey]["prompts"] += 1
            hour_prompts[lt.hour] += 1
            wday_prompts[lt.weekday()] += 1
            prompt_days.add(dkey)
            if perm:
                perms[perm] += 1
            c = clean(text, 400)
            if c and (first_prompt is None or ts < first_prompt["ts"]):
                first_prompt = {"ts": ts, "text": clean(text, 280), "session": sid}
            if longest_prompt is None or tlen > longest_prompt["chars"]:
                longest_prompt = {"chars": tlen, "words": words, "ts": ts, "session": sid,
                                  "text": clean(text, 200)}
            head = text.lstrip()[:240]
            is_push = bool(PUSH_START.match(head) or PUSH_ANY.search(head))
            if is_push and S["prompts"] > 1:
                S["pushback"] += 1
                tot["pushback"] += 1
                if len(S["push"]) < 12:
                    S["push"].append(clean(text, 200))
            if len(S["p"]) < 200:
                S["p"].append(clean(text, 260))
            ws = re.findall(r"[a-z0-9']+", text.lower())[:5]
            if S["prompts"] == 1 and len(ws) == 5:
                openers[" ".join(ws)].add(sid)
        elif k == "S":
            S["scheduled"] += 1
            tot["scheduled_runs"] += 1
        elif k == "I":
            S["interrupts"] += 1
            tot["interrupts"] += 1
        elif k == "R":
            S["tool_errors"] += e[4]
            tot["tool_errors"] += e[4]
        elif k == "E":
            if e[4] == "api_error":
                S["api_errors"] += 1
                tot["api_errors"] += 1
            else:
                S["compactions"] += 1
                tot["compactions"] += 1
        elif k == "A":
            _, _, _, _, mid, model, usage, blocks, side, effort, askill, think_ms = e
            if model and not model.startswith("<"):
                cur_model = model
                if model not in model_first or ts < model_first[model]:
                    model_first[model] = ts
                if model not in model_last or ts > model_last[model]:
                    model_last[model] = ts
            fresh = True
            if mid:
                if mid in seen_msg:
                    fresh = False
                else:
                    seen_msg.add(mid)
            if fresh:
                i, cc, cr, o = usage
                tot["in_tokens"] += i
                tot["cache_write_tokens"] += cc
                tot["cache_read_tokens"] += cr
                tot["out_tokens"] += o
                S["out_tokens"] += o
                day[dkey]["out_tokens"] += o
                month[mkey]["out_tokens"] += o
                if cur_model:
                    models[cur_model]["messages"] += 1
                    models[cur_model]["out_tokens"] += o
                    S["models"][cur_model] += 1
                tot["sub_messages" if side else "messages"] += 1
                if effort:
                    efforts[effort] += 1
            tot["thinking_ms"] += think_ms
            if askill:
                skill_work[askill] += 1
            for b in blocks:
                if b[0] == "x":
                    tot["sub_words" if side else "words_written"] += b[1]
                elif b[0] == "k":
                    tot["thinking_blocks"] += 1
                elif b[0] == "u":
                    name, det = b[1], b[2]
                    tot["tool_calls"] += 1
                    S["tools"] += 1
                    day[dkey]["tools"] += 1
                    month[mkey]["tools"] += 1
                    if run:
                        run[0] += 1
                    if name.startswith("mcp__"):
                        parts = name.split("__")
                        srv = parts[1] if len(parts) > 2 else "?"
                        servers[srv][parts[-1]] += 1
                        tools["mcp:" + srv] += 1
                    else:
                        tools[name] += 1
                    if name == "Skill" and det:
                        skills[det] += 1
                        S["skills"][det] += 1
                        month_skills[mkey][det] += 1
                    elif name == "Bash" and det:
                        for w in det:
                            bash[w] += 1
                    elif name == "Agent":
                        tot["agents_spawned"] += 1
                    elif det and name in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
                        fp, add, rem, cwd = det
                        tot["lines_added_calc"] += add
                        tot["lines_removed_calc"] += rem
                        tot["file_edits"] += 1
                        ext = os.path.splitext(fp)[1].lower() or "(none)"
                        exts[ext] += 1
                        base = cwd or home
                        if fp.startswith(base):
                            rel = fp[len(base):].strip("/").split("/")
                            if len(rel) > 1:
                                areas[rel[0]] += 1
                                sp = area_span.setdefault(rel[0], [dkey, dkey])
                                sp[0], sp[1] = min(sp[0], dkey), max(sp[1], dkey)
                                month_areas[mkey][rel[0]] += 1
    close_run()

    # ---- session roll-up -------------------------------------------------
    human = [s for s in sessions.values() if s["prompts"] > 0]
    if not human:
        sys.exit("No sessions with a typed prompt in %d." % a.year)
    background = [s for s in sessions.values() if s["prompts"] == 0]
    for s in human:
        projects[s["project"] or "unknown"] += 1
        proj_active[s["project"] or "unknown"] += s["active_s"]
        c = cost.get(s["id"])
        s["cost"] = round(c[0], 2) if c else 0.0
        s["title"] = titles.get(s["id"])
        s["fight"] = round(s["pushback"] * 2 + s["interrupts"] * 1.5
                           + min(s["tool_errors"], 40) * 0.1 + s["compactions"] * 0.5, 1)
    api_cost = sum(v[0] for k, v in cost.items() if k in sessions)
    la = sum(v[1] for k, v in cost.items() if k in sessions)
    lr = sum(v[2] for k, v in cost.items() if k in sessions)

    # streaks
    days_sorted = sorted(prompt_days)
    best = cur_len = 0
    best_end = None
    prev_d = None
    for ds in days_sorted:
        d0 = dt.date.fromisoformat(ds)
        cur_len = cur_len + 1 if prev_d and (d0 - prev_d).days == 1 else 1
        if cur_len > best:
            best, best_end = cur_len, d0
        prev_d = d0
    streak = {"days": best,
              "start": (best_end - dt.timedelta(days=best - 1)).isoformat() if best_end else None,
              "end": best_end.isoformat() if best_end else None}

    def top(counter, n=10):
        return [{"name": k, "count": v} for k, v in counter.most_common(n)]

    busiest_p = max(day.items(), key=lambda kv: kv[1]["prompts"])
    busiest_a = max(day.items(), key=lambda kv: kv[1]["active_s"])
    peak_bucket = max(buckets.items(), key=lambda kv: len(kv[1]))
    best_run_tools = max(runs, key=lambda r: r[0]) if runs else None
    best_run_time = max(runs, key=lambda r: r[1]) if runs else None
    night = sum(hour_prompts[0:5])

    def run_obj(r):
        if not r:
            return None
        return {"tool_calls": r[0], "minutes": round(r[1] / 60, 1),
                "date": local(r[2]).strftime("%Y-%m-%d"), "session": r[3],
                "title": titles.get(r[3])}

    def sess_obj(s):
        return {"id": s["id"], "title": s.get("title"), "date": local(s["start"]).strftime("%Y-%m-%d"),
                "project": s["project"], "prompts": s["prompts"], "tool_calls": s["tools"],
                "active_min": round(s["active_s"] / 60), "pushback": s["pushback"],
                "interrupts": s["interrupts"], "tool_errors": s["tool_errors"],
                "compactions": s["compactions"], "cost": s.get("cost", 0.0), "fight": s.get("fight", 0)}

    first_d = dt.date.fromisoformat(min(day))
    last_d = dt.date.fromisoformat(max(day))
    calendar = []
    d = dt.date(a.year, 1, 1)
    while d.year == a.year:
        v = day.get(d.isoformat())
        calendar.append([v["prompts"], round(v["active_s"] / 60), v["tools"]] if v else [0, 0, 0])
        d += dt.timedelta(days=1)

    months = []
    for mk in sorted(month):
        v = month[mk]
        months.append({"month": mk, "prompts": v["prompts"], "active_hours": round(v["active_s"] / 3600, 1),
                       "tool_calls": v["tools"], "out_tokens": v["out_tokens"],
                       "top_skills": [k for k, _ in month_skills[mk].most_common(3)],
                       "top_areas": [k for k, _ in month_areas[mk].most_common(3)]})

    model_list = []
    for m, v in sorted(models.items(), key=lambda kv: -kv[1]["messages"]):
        model_list.append({"model": m, "messages": v["messages"], "out_tokens": v["out_tokens"],
                           "active_hours": round(v["active_s"] / 3600, 1),
                           "first": local(model_first[m]).strftime("%Y-%m-%d"),
                           "last": local(model_last[m]).strftime("%Y-%m-%d")})

    server_list = []
    for srv, c in sorted(servers.items(), key=lambda kv: -sum(kv[1].values())):
        server_list.append({"id": srv, "named": not UUID_RE.match(srv), "calls": sum(c.values()),
                            "top_tools": [k for k, _ in c.most_common(6)]})

    # Skills on the shelf vs skills that actually ran this year.
    shelf = []
    sdir = os.path.join(os.path.expanduser(a.claude_dir), "skills")
    if os.path.isdir(sdir):
        shelf = sorted(n for n in os.listdir(sdir)
                       if os.path.isfile(os.path.join(sdir, n, "SKILL.md")))
    ran = set(skills) | set(skill_work)
    ran_short = {r.split(":")[-1] for r in ran}
    unused = [n for n in shelf if n not in ran_short]

    stats = {
        "schema": 1,
        "year": a.year,
        "generated": dt.datetime.now().isoformat(timespec="seconds"),
        "source": {"kind": "claude-code-transcripts", "files": len(files),
                   "gb": round(total_bytes / 1e9, 2), "idle_cap_s": IDLE_CAP},
        "range": {"first": first_d.isoformat(), "last": last_d.isoformat(),
                  "days_span": (last_d - first_d).days + 1, "days_active": len(prompt_days)},
        "totals": {
            "sessions": len(human),
            "background_sessions": len(background),
            "scheduled_runs": tot["scheduled_runs"],
            "prompts": tot["prompts"],
            "prompt_words": tot["prompt_words"],
            "avg_prompt_words": round(tot["prompt_words"] / max(1, tot["prompts"]), 1),
            "images_sent": tot["images_sent"],
            "active_hours": round(tot["active_s"] / 3600, 1),
            "messages": tot["messages"],
            "subagent_messages": tot["sub_messages"],
            "words_written": tot["words_written"],
            "subagent_words": tot["sub_words"],
            "tool_calls": tot["tool_calls"],
            "agents_spawned": tot["agents_spawned"],
            "file_edits": tot["file_edits"],
            "lines_added": la or tot["lines_added_calc"],
            "lines_removed": lr or tot["lines_removed_calc"],
            "thinking_hours": round(tot["thinking_ms"] / 3.6e6, 1),
            "in_tokens": tot["in_tokens"],
            "out_tokens": tot["out_tokens"],
            "cache_read_tokens": tot["cache_read_tokens"],
            "cache_write_tokens": tot["cache_write_tokens"],
            "all_tokens": tot["in_tokens"] + tot["out_tokens"] + tot["cache_read_tokens"] + tot["cache_write_tokens"],
            "api_equivalent_usd": round(api_cost, 2),
            "api_cost_sessions": sum(1 for k, v in cost.items() if k in sessions and v[0] > 0),
            "pushback_prompts": tot["pushback"],
            "interrupts": tot["interrupts"],
            "tool_errors": tot["tool_errors"],
            "api_errors": tot["api_errors"],
            "compactions": tot["compactions"],
            "night_prompts": night,
        },
        "first_prompt": first_prompt and {
            "text": first_prompt["text"], "date": local(first_prompt["ts"]).strftime("%Y-%m-%d"),
            "time": local(first_prompt["ts"]).strftime("%H:%M")},
        "longest_prompt": longest_prompt and {
            "words": longest_prompt["words"], "date": local(longest_prompt["ts"]).strftime("%Y-%m-%d")},
        "streak": streak,
        "busiest_day": {"by_prompts": {"date": busiest_p[0], "prompts": busiest_p[1]["prompts"]},
                        "by_time": {"date": busiest_a[0], "hours": round(busiest_a[1]["active_s"] / 3600, 1)}},
        "peak_parallel": {"sessions": len(peak_bucket[1]),
                          "when": local(peak_bucket[0] * 300).strftime("%Y-%m-%d %H:%M")},
        "longest_run": {"by_tool_calls": run_obj(best_run_tools), "by_time": run_obj(best_run_time)},
        "hour_prompts": hour_prompts,
        "hour_active_min": [round(x / 60) for x in hour_active],
        "weekday_prompts": wday_prompts,
        "calendar": {"start": "%d-01-01" % a.year, "cols": ["prompts", "active_min", "tool_calls"], "days": calendar},
        "months": months,
        "models": model_list,
        "tools": top(tools, 25),
        "connectors": server_list[:25],
        "skills": top(skills, 25),
        "skill_work": top(skill_work, 25),
        "skill_shelf": {"installed": len(shelf), "ran": len([n for n in shelf if n in ran_short]),
                        "never_ran": unused},
        "bash": top(bash, 20),
        "file_types": top(exts, 15),
        "work_areas": [{"name": k, "count": v, "first": area_span[k][0], "last": area_span[k][1],
                        "quiet_days": (last_d - dt.date.fromisoformat(area_span[k][1])).days}
                       for k, v in areas.most_common(30)],
        "projects": [{"name": k, "sessions": v, "active_hours": round(proj_active[k] / 3600, 1)}
                     for k, v in projects.most_common(12)],
        "effort": dict(efforts),
        "permission_modes": dict(perms),
        "style": {
            "avg_prompt_words": round(tot["prompt_words"] / max(1, tot["prompts"]), 1),
            "tool_calls_per_prompt": round(tot["tool_calls"] / max(1, tot["prompts"]), 1),
            "interrupts_per_100_prompts": round(100 * tot["interrupts"] / max(1, tot["prompts"]), 1),
            "pushback_per_100_prompts": round(100 * tot["pushback"] / max(1, tot["prompts"]), 1),
            "auto_share": round(sum(v for k, v in perms.items() if k in ("auto", "acceptEdits", "bypassPermissions", "dontAsk"))
                                / max(1, sum(perms.values())), 2),
            "median_run_tool_calls": sorted(r[0] for r in runs)[len(runs) // 2] if runs else 0,
        },
        "top_sessions": {
            "by_time": [sess_obj(s) for s in sorted(human, key=lambda s: -s["active_s"])[:8]],
            "by_fight": [sess_obj(s) for s in sorted(human, key=lambda s: -s["fight"])[:10]],
            "by_cost": [sess_obj(s) for s in sorted(human, key=lambda s: -s.get("cost", 0))[:5]],
        },
    }
    with open(os.path.join(a.out, "stats.json"), "w") as f:
        json.dump(stats, f, indent=1)

    repeated = sorted(((k, len(v)) for k, v in openers.items() if len(v) >= 3), key=lambda kv: -kv[1])[:40]
    digest = {
        "note": "PRIVATE. Prompt text for the analysis pass. Never copy into share cards.",
        "year": a.year,
        "repeated_openers": [{"opener": k, "sessions": n} for k, n in repeated],
        "sessions": [
            {"id": s["id"][:8], "date": local(s["start"]).strftime("%Y-%m-%d"), "title": s.get("title"),
             "project": s["project"], "prompts": s["prompts"], "tools": s["tools"],
             "min": round(s["active_s"] / 60), "push": s["pushback"], "intr": s["interrupts"],
             "fight": s.get("fight", 0), "skills": [k for k, _ in s["skills"].most_common(4)],
             "first": s["p"][0] if s["p"] else "", "more": s["p"][1:], "pushback": s["push"]}
            for s in sorted(human, key=lambda s: s["start"])
        ],
    }
    with open(os.path.join(a.out, "digest.json"), "w") as f:
        json.dump(digest, f, indent=1)

    t = stats["totals"]
    print("Wrote %s/stats.json and digest.json" % a.out)
    print("%s → %s · %d sessions · %d prompts · %.0f active hours · %d tool calls" % (
        stats["range"]["first"], stats["range"]["last"], t["sessions"], t["prompts"],
        t["active_hours"], t["tool_calls"]))


if __name__ == "__main__":
    main()
