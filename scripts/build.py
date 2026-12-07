#!/usr/bin/env python3
"""Claude Wrapped builder.

Merges stats.json (+ digest.json, labels.json, insights.json when present) into
the story template and writes one self-contained index.html. With --cards it
also renders a 1080x1920 PNG for every shareable slide using headless Chrome.

  python3 build.py --dir ./claude-wrapped/2026 [--cards]
"""
import argparse
import base64
import collections
from pathlib import Path
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ASSETS = os.path.join(HERE, "..", "assets")
FONTS = [
    ("Archivo", "Archivo-VF.ttf", "truetype", "100 900", "normal"),
    ("Instrument Serif", "InstrumentSerif-Regular.ttf", "truetype", "400", "normal"),
    ("Instrument Serif", "InstrumentSerif-Italic.ttf", "truetype", "400", "italic"),
    ("Schibsted Grotesk", "SchibstedGrotesk-VF.woff2", "woff2", "400 900", "normal"),
    ("JetBrains Mono", "JetBrainsMono-400.woff2", "woff2", "400", "normal"),
    ("JetBrains Mono", "JetBrainsMono-700.woff2", "woff2", "700", "normal"),
]
CHROMES = [
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "msedge",
]


def font_css():
    out = []
    for fam, fn, fmt, wt, style in FONTS:
        p = os.path.join(ASSETS, "fonts", fn)
        if not os.path.isfile(p):
            continue
        b64 = base64.b64encode(open(p, "rb").read()).decode()
        mime = "font/woff2" if fmt == "woff2" else "font/ttf"
        out.append("@font-face{font-family:'%s';src:url(data:%s;base64,%s) format('%s');"
                   "font-weight:%s;font-style:%s;font-display:block}" % (fam, mime, b64, fmt, wt, style))
    return "\n".join(out)


def load(d, name, default=None):
    p = os.path.join(d, name)
    if os.path.isfile(p):
        with open(p) as f:
            return json.load(f)
    return default


def find_chrome():
    for c in CHROMES:
        if os.path.isfile(c):
            return c
        w = shutil.which(c)
        if w:
            return w
    return None


def chrome(binary, profile, url, *extra):
    cmd = [binary, "--headless=new", "--no-first-run", "--no-default-browser-check", "--hide-scrollbars",
           "--user-data-dir=" + profile, "--use-angle=swiftshader", "--enable-unsafe-swiftshader",
           "--force-device-scale-factor=1", "--window-size=1080,1920"] + list(extra) + [url]
    return subprocess.run(cmd, capture_output=True, text=True, timeout=120)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", required=True, help="folder holding stats.json; index.html is written here")
    ap.add_argument("--cards", action="store_true", help="render share-card PNGs with headless Chrome")
    a = ap.parse_args()
    d = os.path.abspath(a.dir)

    stats = load(d, "stats.json")
    if not stats:
        sys.exit("stats.json not found in %s. Run collect.py first." % d)
    digest = load(d, "digest.json", {"sessions": []})
    labels = load(d, "labels.json", {})
    insights = load(d, "insights.json", {})

    # Hours per use: labels are Claude's judgement, the hours under them are counted.
    uses, note = [], ""
    if labels:
        agg = collections.defaultdict(lambda: [0, 0, 0])
        seen = 0
        for s in digest["sessions"]:
            lab = labels.get(s["id"])
            if not lab:
                continue
            seen += 1
            g = agg[lab]
            g[0] += 1
            g[1] += s["min"]
            g[2] += s["prompts"]
        blurbs = insights.get("use_blurbs", {})
        skip = set(insights.get("uses_exclude", []))
        uses = [{"name": k, "sessions": v[0], "hours": round(v[1] / 60, 1), "prompts": v[2], "blurb": blurbs.get(k, "")}
                for k, v in sorted(agg.items(), key=lambda kv: -kv[1][1]) if k not in skip]
        note = "%d sessions sorted by what they were for. Hours are counted, the sorting is Claude's reading." % seen

    stats.pop("top_sessions", None)  # titles are not needed in the page
    data = {"stats": stats, "uses": uses, "uses_note": note, "insights": insights, "cards": False}

    binary = find_chrome() if a.cards else None
    if a.cards and not binary:
        print("No Chrome/Chromium/Edge found: skipping share cards.", file=sys.stderr)
    data["cards"] = bool(binary)

    tpl = open(os.path.join(ASSETS, "template.html"), encoding="utf-8").read()
    html = tpl.replace("/*__FONTS__*/", font_css()).replace(
        "__DATA__", json.dumps(data, ensure_ascii=False).replace("</", "<\\/"))
    out = os.path.join(d, "index.html")
    with open(out, "w", encoding="utf-8") as f:
        f.write(html)
    print("Wrote %s (%.0f KB)" % (out, os.path.getsize(out) / 1024))

    if binary:
        cards = os.path.join(d, "cards")
        if os.path.exists(cards) and os.listdir(cards):
            sys.exit("Use a fresh output directory for cards; this one already contains files.")
        os.makedirs(cards, exist_ok=True)
        base = Path(out).as_uri()
        with tempfile.TemporaryDirectory() as prof:
            r = chrome(binary, prof, base + "?manifest=1", "--dump-dom", "--virtual-time-budget=3000")
            m = re.search(r'<pre id="manifest">(.*?)</pre>', r.stdout, re.S)
            if not m:
                sys.exit("Could not read the slide list from Chrome.\n" + r.stderr[-400:])
            slides = json.loads(m.group(1).replace("&quot;", '"').replace("&amp;", "&"))
            n = 0
            for i, s in enumerate(slides):
                if not s["share"]:
                    continue
                png = os.path.join(cards, "%02d-%s.png" % (i + 1, s["id"]))
                render = chrome(binary, prof, "%s?slide=%d&export=1" % (base, i), "--screenshot=" + png,
                       "--virtual-time-budget=4000")
                if render.returncode or not os.path.isfile(png):
                    sys.exit("Card export failed for " + s["id"])
                n += 1
            print("Rendered %d share cards into %s" % (n, cards))


if __name__ == "__main__":
    main()
