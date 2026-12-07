#!/usr/bin/env python3
"""Claude Wrapped: reading aid for the analysis pass.

Prints the private digest in a form that is quick to read and label, and counts
how many prompts contain a phrase so every number on an Unwrapped slide is
counted, not guessed.

  python3 overview.py --dir DIR                    # sessions to label + the evidence
  python3 overview.py --dir DIR --min 10           # only sessions of 10+ minutes
  python3 overview.py --dir DIR --phrase "feels off" --phrase "review"
  python3 overview.py --dir DIR --regex "\\breviews?\\b" --regex "feels? (off|flat|cheap)"
  python3 overview.py --dir DIR --session SESSION_ID # every prompt of one session

Output contains prompt text. Keep it in the terminal; do not paste it into
share cards or send it anywhere.
"""
import argparse
import json
import os
import re
import sys


def load(d, name):
    p = os.path.join(d, name)
    if not os.path.isfile(p):
        sys.exit("%s not found in %s. Run collect.py first." % (name, d))
    with open(p) as f:
        return json.load(f)


def clip(s, n):
    s = " ".join(str(s).split())
    return s if len(s) <= n else s[: n - 1] + "…"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", required=True)
    ap.add_argument("--min", type=float, default=3, help="hide sessions shorter than this many minutes")
    ap.add_argument("--phrase", action="append", default=[], help="count prompts containing this phrase")
    ap.add_argument("--regex", action="append", default=[], help="count prompts matching this pattern (case-insensitive)")
    ap.add_argument("--session", help="print every recorded prompt of one session id")
    a = ap.parse_args()
    stats, digest = load(a.dir, "stats.json"), load(a.dir, "digest.json")
    sessions = digest["sessions"]

    if a.session:
        for s in sessions:
            if s["id"] == a.session:
                print("%s  %s  %s  %d min  %d prompts" % (s["id"], s["date"], s.get("title") or "", s["min"], s["prompts"]))
                for p in [s["first"]] + s["more"]:
                    print("  - " + clip(p, 400))
                return
        sys.exit("No session %s" % a.session)

    if a.phrase or a.regex:
        pats = [('"%s"' % ph, re.compile(re.escape(ph), re.I)) for ph in a.phrase]
        pats += [("/%s/" % rx, re.compile(rx, re.I)) for rx in a.regex]
        for name, rx in pats:
            prompts = sess = push = 0
            for s in sessions:
                hit = sum(1 for p in [s["first"]] + s["more"] if rx.search(str(p)))
                prompts += hit
                sess += 1 if hit else 0
                push += sum(1 for p in s["pushback"] if rx.search(str(p)))
            print("%-44s %5d prompts  %4d sessions  %4d pushback prompts" % (name, prompts, sess, push))
        print("\nCounts cover the prompts kept in digest.json (up to 200 per session, 260 characters each).")
        return

    t = stats["totals"]
    print("# %s  %s to %s  |  %d sessions, %d prompts, %.1f active hours, %d pushback prompts, %d interrupts\n" % (
        stats["year"], stats["range"]["first"], stats["range"]["last"], t["sessions"], t["prompts"],
        t["active_hours"], t["pushback_prompts"], t["interrupts"]))

    keep = [s for s in sessions if s["min"] >= a.min]
    print("## Sessions to label (%d of %d, %g+ minutes). id | date | min | prompts | pushback | project | title | first prompt" % (
        len(keep), len(sessions), a.min))
    for s in sorted(keep, key=lambda s: s["date"]):
        print("%s | %s | %4d | %3d | %2d | %s | %s | %s" % (
            s["id"], s["date"], s["min"], s["prompts"], s["push"], clip(s.get("project") or "", 22),
            clip(s.get("title") or "", 44), clip(s["first"], 150)))

    print("\n## Hardest sessions (fight score = pushback x2 + interrupts x1.5 + capped tool errors + compactions)")
    for s in sorted(sessions, key=lambda s: -s["fight"])[:10]:
        print("%s | %s | fight %.1f | %d prompts, %d min, %d pushback, %d interrupts | %s" % (
            s["id"], s["date"], s["fight"], s["prompts"], s["min"], s["push"], s["intr"], clip(s.get("title") or s["first"], 60)))
        for p in s["pushback"][:4]:
            print("      > " + clip(p, 200))

    print("\n## Openers that came back (first words of a session's first prompt)")
    for r in digest.get("repeated_openers", [])[:25]:
        print("%4d sessions | %s" % (r["sessions"], r["opener"]))

    print("\n## Work areas by last activity (candidates for the Went Quiet slide)")
    for w in sorted(stats.get("work_areas", []), key=lambda w: -w.get("quiet_days", 0))[:25]:
        print("%4d days quiet | %3d edits | %s to %s | %s" % (w["quiet_days"], w["count"], w["first"], w["last"], w["name"]))

    sh = stats.get("skill_shelf") or {}
    if sh:
        print("\n## Skill shelf: %d installed, %d ran, %d never ran" % (sh["installed"], sh["ran"], len(sh["never_ran"])))
        print("never ran: " + ", ".join(sh["never_ran"]))
    print("\n## Skills by runs: " + ", ".join("%s %d" % (k["name"], k["count"]) for k in stats.get("skills", [])[:15]))
    print("\n## Style numbers: " + json.dumps(stats.get("style", {})))
    print("peak parallel sessions %s, scheduled runs %s, subagents %s, night prompts %s" % (
        stats["peak_parallel"]["sessions"], t["scheduled_runs"], t["agents_spawned"], t["night_prompts"]))
    unnamed = [c for c in stats.get("connectors", []) if not c.get("named")]
    if unnamed:
        print("\n## Connectors with no readable name (give each a name in insights.connector_names, or leave it out)")
        for c in unnamed:
            print("%s | %d calls | tools: %s" % (c["id"], c["calls"], ", ".join(x if isinstance(x, str) else str(x[0]) for x in c.get("top_tools", [])[:5])))


if __name__ == "__main__":
    main()
