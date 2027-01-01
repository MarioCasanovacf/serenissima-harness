#!/usr/bin/env python3
"""Build the public page (hf-space/index.html) from two reduced snapshots.

Python 3.9, standard library only. Nothing needs installing.

    python3 hf-space/build_page.py             rebuild index.html from data/ only
    python3 hf-space/build_page.py --refresh   re-read the live .harness files, rewrite
                                               data/blackboard.json and data/state.json,
                                               then rebuild index.html

The snapshots are an allow-list, not a clean-up: the task board keeps only title, status,
role, epic, depends_on, created_at, completed_at, completed_by and handed_off_by for each
task. No notes, no artifacts, no other field ever enters a data file. The word "Mario"
becomes "operator" in every string that enters a snapshot.

Before anything is written, the leak gate runs operator_desk.scan_text over both data
files and over index.html, plus a check for a few path prefixes. On a hit it prints where
(never the match) and exits 1 without writing.

The build is deterministic: the same data files give a byte-identical index.html.
"""
import argparse
import datetime
import html
import json
import re
import struct
import subprocess
import sys
import textwrap
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
DATA = HERE / "data"
BB_FILE, ST_FILE, INDEX_FILE = DATA / "blackboard.json", DATA / "state.json", HERE / "index.html"
CONSOLE_PNG, CONSOLE_PHONE_PNG = HERE / "console.png", HERE / "console-phone.png"
# The date belongs to the two console pictures, not to the snapshot: they were taken on this day,
# while the agent that rebuilt this page was working.
CONSOLE_DATE = "26 December 2026"

# ----------------------------------------------------------------------------- tokens
PAPER, PAPER_DEEP, PAPER_HI = "#F4EFE6", "#EBE4D6", "#FAF6EE"
INK, INK_2, INK_3, INK_4 = "#1A1814", "#3C3833", "#6B655C", "#948D82"
OXBLOOD, OCHRE, FOREST = "#6E1F1F", "#A87333", "#2E4A3F"
# Lighter step of the INK_4 hue for the "failed or stopped" mark. INK_4 itself sits too
# close to OCHRE (normal-vision delta E 9.9, below the 15 floor); this step is 16.6.
GREY = "#B1AA9E"
RULE = "rgba(26,24,20,0.16)"

# ----------------------------------------------------------------------------- constants
# Full suite of the harness on a full fresh clone with Python 3.9, on TESTS_DATE, task T-550:
# 0 failed. Of the skips, 2 need the author's local (git-ignored) event log and 4 need Python
# 3.11 or newer to read TOML; a shallow clone skips 3 more, which read old commits. A fresh
# clone cannot give the harness count at build time, so it stays a constant, and the page
# prints it with its date, until someone repeats the run.
TESTS_DATE = "30 December 2026"
HARNESS_TESTS, HARNESS_SKIPPED, SKIPPED_LOG, SKIPPED_TOML = 1747, 6, 2, 4
# Fallbacks for the two shipped projects: last confirmed all-green counts (2026-12-26).
MDTOC_FALLBACK, CRONSPLAIN_FALLBACK = 74, 99

# Section 03, from ORCHESTRATION.md section 9 ("Measured 2026-12-24 on one small API"), in seconds.
# Each row: label, spans (fastest, slowest, text after the line) and the first sound.
# Row 2 has two spans on the same axis: the work (2:21 to 4:02) and the work plus the closing check,
# 214 = 141 + 73 (1:13) and 358 = 242 + 116 (1:56), the fastest and the slowest total.
SIZE_ROWS = [
    ("One agent", [(75, 145, "no check; sound only near the end")], None),
    ("One agent, audible part first, then a check",
     [(141, 242, "the work"), (214, 358, "with the closing check")], ("range", 24, 31)),
    ("Full harness", [(369, 641, "")], ("points", 90, 274)),
]
SIZE_AXIS_MAX_MIN = 12

EPIC_LABEL = {  # plain-language stream names; the month is computed from the first task
    "mdtoc": "mdtoc, a Markdown table-of-contents tool",
    "cronsplain": "cronsplain, a cron-expression explainer",
    "operator-taste-calibration": "A blind A/B test of a design-style profile",
    "precedent-layer": "Research and first build of the precedent layer",
    "precedent-layer-v1": "The precedent layer, second version",
    "addendum-ii": "Records, reputation and overruling for precedents",
    "codification": "Writing the existing rules down as precedent records",
    "gen-8-dispatch-consumer": "A first reader for the dispatch order",
    "gen-8-first-docket": "The first real case between agents",
    "gen-9-rehearsal": "Rehearsing every governance mechanism in a throwaway copy",
    "gen-10-identity": "Signed dispatch tokens and revoking a name",
    "gen-10-notary": "Retracting a false verdict, auditing against a fingerprint",
    "gen-10-courts": "Contracts and claims between agents",
    "harness-speed": "Making the test suite faster",
    "harness-console": "The local console",
}
DEFAULT_STREAM = "precedent-layer"

MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August",
          "September", "October", "November", "December"]

TASK_FIELDS = ("title", "status", "role", "epic", "depends_on", "created_at",
               "completed_at", "completed_by")

# The words of the front door: the same on every surface (README, plugin, card, thumbnail).
REPO_URL = "https://github.com/MarioCasanovacf/serenissima-harness"
TAGLINE = "Your agent says it\u2019s done. A different agent has to agree."
WHAT_IT_IS = ("Run several coding agents on one repository. A shared task board splits the work, file locks keep "
              "the agents off each other\u2019s files, and the command refuses to let an agent approve its own work.")
START_SAY = "Bring the harness from " + REPO_URL + " into this project, then: <your goal>"
START_PLUGIN = ("/plugin marketplace add MarioCasanovacf/serenissima-harness\n"
                "/plugin install serenissima-harness@serenissima-harness\n"
                "/serenissima-harness:start <your goal>")
START_HAND = ("git clone --depth 1 " + REPO_URL + "\n"
              "python3 serenissima-harness/.harness/bin/migrate_project.py <your-project> --dry-run\n"
              "python3 serenissima-harness/.harness/bin/migrate_project.py <your-project>")
CASE_URL = REPO_URL + "/blob/main/.harness/tasks/{}.json"
ISSUE_URL = (REPO_URL + "/issues/new?title=First%20run%3A%20&body=What%20I%20ran%3A%0A%0AWhat%20it%20printed%3A%0A%0A"
             "My%20system%20and%20Python%20version%3A%0A")
SPACE_URL = "https://huggingface.co/spaces/MarioCasanovaCF/serenissima-harness"
THUMB_URL = SPACE_URL + "/resolve/main/thumbnail.png"
LINKEDIN_URL, X_URL = "https://www.linkedin.com/in/mario-casanova/", "https://x.com/MarCasanov_"
META_DESCRIPTION = WHAT_IT_IS
THUMB_ALT = ("Serenissima Harness. Your agent says it\u2019s done. A different agent has to agree. "
             "For Claude Code. The board refuses: the agent that did the work cannot approve it.")
REFUSAL_SVG = HERE / "refusal.svg"
# The recorded run of three companies. One source: main() copies the picture next to the page.
RUN_FOLDER = REPO / "projects" / "three-companies"
RUN_SOURCE = RUN_FOLDER / "run.svg"
RUN_SVG = HERE / "three-companies.svg"
RUN_ALT = ("A timeline of 2 minutes and 15 seconds with three columns: Codex, Antigravity and Claude "
           "Code. Codex builds a CSV reader. Claude Code sends it back, because it blames line 1 for an "
           "error on line 3, and repairs it. Then Codex, not the agent that repaired it, checks the "
           "repair and approves it.")
# The notes of its task T-002, word for word; [...] marks a cut. record_lines() refuses a line
# that is not in the board of that run, or that leaves a cut unmarked at either end or inside.
RECORD = [("codex-1", "HANDOFF -> verifier: [...] test_ledger.py passed. [...]"),
          ("claude-1", "REJECTED: wrong line number. [...] raises 'line 1: utf-8 codec ...'; bad row is line 3 [...]"),
          ("claude-1", "HANDOFF -> verifier: [...] now decodes the whole file and names the bad line. [...]"),
          ("codex-1", "Verified claude-1's replacement handoff after rejection. All four ledger tests pass [...]")]
REFUSAL_ALT = ("A terminal. An agent called builder tries to mark its own task done, and the board refuses: the "
               "agent that did the work cannot approve it. Then an agent called checker finds that the login page "
               "accepts an empty password and sends the task back. builder fixes it, and checker approves it.")


def svg_size(path):
    """Width and height of an SVG, read from its own <svg> tag (the picture is redrawn by build_refusal.py;
    the page follows the file). Exits with one line if the file is missing or has no size."""
    try:
        head = Path(str(path)).read_text(encoding="utf-8")[:2000]
        tag = re.search(r"<svg\b[^>]*>", head).group(0)
        return int(float(re.search(r'\swidth="([0-9.]+)"', tag).group(1))), int(float(re.search(r'\sheight="([0-9.]+)"', tag).group(1)))
    except (OSError, AttributeError):
        sys.exit("hero picture: {} is missing or has no width and height in its <svg> tag".format(path))


PATH_FRAGMENTS = ("/Users/", "/home/", "/private/", "/var/folders")
EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}")


# ============================================================================ snapshots
_MARIO = re.compile(r"(?<![A-Za-z0-9])mario(?![A-Za-z0-9])", re.I)


def neutral(s):
    """Neutral words: the operator's first name becomes 'operator' (whole word or between hyphens).
    Em dashes are also flattened, so no data file or page text carries one."""
    s = _MARIO.sub(lambda m: "operator", s)
    return s.replace(" \u2014 ", " - ").replace("\u2014", "-")


def neutral_deep(o):
    if isinstance(o, str):
        return neutral(o)
    if isinstance(o, list):
        return [neutral_deep(x) for x in o]
    if isinstance(o, dict):
        return {k: neutral_deep(v) for k, v in o.items()}
    return o


# Three board titles were written in Spanish. The page is in English, so the snapshot carries a translation;
# the board itself is a dated record and keeps the original words.
TITLE_EN = {
    "T-408": "_match_intent ignores for_ref, so an intent does not pin the act's real target",
    "T-409": "The reconcile / delegations separation is held up only by the documentation",
    "T-410": "The KPI's AST guards go by name, not by meaning: a made-up figure passes",
}


def reduce_board(board):
    """Allow-list: only the nine fields the page draws, for every task, in board order."""
    out = {}
    for tid, t in board["tasks"].items():
        r = {}
        for k in TASK_FIELDS:
            v = t.get(k)
            if v in (None, "", []):
                continue
            r[k] = v
        h = t.get("handoff")
        frm = h.get("from") if isinstance(h, dict) else None
        if frm:
            r["handed_off_by"] = frm
        if tid in TITLE_EN and "title" in r:
            r["title"] = TITLE_EN[tid]
        out[tid] = neutral_deep(r)
    return out


def bin_cli_count(fallback=15):
    """Runnable stdlib-only CLIs in .harness/bin: files with an argparse or __main__ entrypoint."""
    binp = REPO / ".harness" / "bin"
    if not binp.exists():
        return fallback
    n = 0
    for f in sorted(binp.glob("*.py")):
        try:
            txt = f.read_text(encoding="utf-8")
        except Exception:
            continue
        if "argparse" in txt or "__main__" in txt:
            n += 1
    return n or fallback


def _suite_count(cmd, cwd, pattern, fallback, healthy):
    """Run a project's real suite and read the count, but trust it only if the run is green."""
    try:
        if not Path(cwd).exists():
            return fallback
        p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=180)
        out = (p.stdout or "") + (p.stderr or "")
        if not re.search(healthy, out):
            return fallback
        m = re.search(pattern, out)
        if m:
            return int(m.group(1))
    except Exception:
        pass
    return fallback


def mdtoc_test_count():
    return _suite_count(["python3", "-m", "unittest"], str(REPO / "projects" / "mdtoc"),
                        r"Ran (\d+) tests?", MDTOC_FALLBACK, healthy=r"(?m)^OK\b")


def cronsplain_test_count():
    cron = REPO / "projects" / "cronsplain"
    files = sorted(str(p) for p in (cron / "tests").glob("*.js")) if (cron / "tests").exists() else []
    if not files:
        return CRONSPLAIN_FALLBACK
    return _suite_count(["node", "--test"] + files, str(cron),
                        r"(?:#|\u2139)\s*tests\s+(\d+)", CRONSPLAIN_FALLBACK,
                        healthy=r"(?:#|\u2139)\s*fail\s+0\b")


def wave_close_handoffs():
    """handoffs and sent_back from close_checks.py wave-close (read-only report). The event log behind them is
    local, so a clone has none, or a young one: refuse rather than publish a count that went down."""
    cp = subprocess.run([sys.executable, str(REPO / ".harness" / "bin" / "close_checks.py"),
                         "--json", "wave-close"], capture_output=True, text=True, cwd=str(REPO))
    h = json.loads(cp.stdout)["signals"]["handoffs"]
    handoffs, sent_back = int(h.get("handoffs", 0)), int(h.get("sent_back", 0))
    before = int(json.loads(ST_FILE.read_text(encoding="utf-8"))["counts"]["handoffs"])
    if handoffs < before:
        print("refresh refused: the event log here has {} handoffs and the last snapshot had {}. The log "
              "(.harness/logs/events.jsonl) is local and not in the repository, so refresh where the harness "
              "works; nothing written".format(handoffs, before))
        sys.exit(1)
    return handoffs, sent_back


def take_snapshots():
    board = json.loads((REPO / ".harness" / "blackboard.json").read_text(encoding="utf-8"))
    state = json.loads((REPO / ".harness" / "state.json").read_text(encoding="utf-8"))
    today = datetime.date.today().isoformat()
    ev = state.get("evolution", {})
    handoffs, sent_back = wave_close_handoffs()
    bb = {
        "snapshot_at": today,
        "source": "A reduced copy of the harness task board: nine fields per task, and no notes, artifacts or claim state.",
        "tasks": reduce_board(board),
    }
    st = {
        "snapshot_at": today,
        "source": ("Evolution ledger from the harness state file; counts from the tool directory, the "
                   "precedent files, the epic-close report and the two shipped projects' own test runs."),
        "evolution": neutral_deep({
            "generation": ev.get("generation"),
            "accepted_mutations": [{"id": m.get("id"), "target": m.get("target"), "summary": m.get("summary")}
                                   for m in ev.get("accepted_mutations", [])],
            "pending_proposals": [{"id": p.get("id"), "status": p.get("status"), "target": p.get("target"),
                                   "summary": p.get("summary")} for p in ev.get("pending_proposals", [])],
        }),
        "counts": {
            "clis": bin_cli_count(),
            "precedents": len(list((REPO / ".harness" / "precedents").glob("PR-*.json"))),
            "handoffs": handoffs,
            "sent_back": sent_back,
            "mdtoc_tests": mdtoc_test_count(),
            "cronsplain_tests": cronsplain_test_count(),
        },
    }
    return bb, st


def dump_json(obj):
    return json.dumps(obj, ensure_ascii=False, indent=1) + "\n"


# ============================================================================ leak gate
def leak_gate(named_texts):
    sys.path.insert(0, str(REPO / ".harness" / "bin"))
    try:
        import operator_desk
    except Exception:
        print("leak gate unavailable: cannot import operator_desk from .harness/bin; nothing written")
        sys.exit(1)
    hits = []
    for where, text in named_texts:
        hits += operator_desk.scan_text(text, where)
        for i, line in enumerate(text.splitlines(), 1):
            for frag in PATH_FRAGMENTS:
                if frag in line:
                    hits.append({"where": where, "line": i, "rule": "path-prefix"})
            if EMAIL.search(line):
                hits.append({"where": where, "line": i, "rule": "email-address"})
    if hits:
        print("leak gate: {} hit(s); nothing written".format(len(hits)))
        for h in hits:
            print("  {} line {} rule {}".format(h["where"], h["line"], h["rule"]))
        sys.exit(1)


# ============================================================================ helpers
def esc(s):
    return html.escape(str(s), quote=True)


def plain(s):
    """No em dashes anywhere on the page, including the task titles and ledger text."""
    return str(s).replace(" \u2014 ", " - ").replace("\u2014", "-")


def long_date(iso):
    y, m, d = (int(x) for x in iso[:10].split("-"))
    return "{} {} {}".format(d, MONTHS[m - 1], y)


def mon_year(iso):
    y, m = int(iso[:4]), int(iso[5:7])
    return "{} {}".format(MONTHS[m - 1][:3], y)


def mmss(sec):
    return "{}:{:02d}".format(sec // 60, sec % 60)


def json_script(obj):
    s = json.dumps(obj, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return (s.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
             .replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))


def png_size(path):
    with open(str(path), "rb") as fh:
        head = fh.read(24)
    if head[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG")
    return struct.unpack(">II", head[16:24])


def console_pictures():
    """Sizes of the two console pictures, or None (one line printed) if either is missing or not a PNG."""
    sizes = []
    for p in (CONSOLE_PNG, CONSOLE_PHONE_PNG):
        try:
            sizes.append(png_size(p))
        except (OSError, ValueError):
            print("console picture skipped: {} is missing or is not a PNG; built without Fig. 4".format(p.name))
            return None
    return sizes


# ============================================================================ SVG helpers
def txt(x, y, s, size=11, fill=INK_3, anchor="middle", weight=None, mono=False, extra=""):
    w = ' font-weight="{}"'.format(weight) if weight else ""
    cls = ' class="mono"' if mono else ""
    return ('<text x="{}" y="{}" text-anchor="{}" font-size="{}" fill="{}"{}{}{}>{}</text>'
            .format(_n(x), _n(y), anchor, size, fill, w, cls, extra, esc(s)))


def _n(v):
    if isinstance(v, float):
        v = round(v, 2)
        if v == int(v):
            v = int(v)
    return v


def box(x, y, w, h, lines, accent=False):
    """lines: [(text, is_sub)]. Text is centered, never touching the edges."""
    stroke = OXBLOOD if accent else INK
    s = ('<rect x="{}" y="{}" width="{}" height="{}" fill="{}" stroke="{}" stroke-width="1"/>'
         .format(_n(x), _n(y), _n(w), _n(h), PAPER_HI, stroke))
    n = len(lines)
    mid = y + h / 2.0
    for i, (t, sub) in enumerate(lines):
        yy = mid + (i - (n - 1) / 2.0) * 17
        size = 11 if sub else 13
        fill = INK_3 if sub else (OXBLOOD if accent and i == 0 else INK)
        s += ('<text x="{}" y="{}" text-anchor="middle" dominant-baseline="central" font-size="{}" '
              'fill="{}">{}</text>'.format(_n(x + w / 2.0), _n(yy), size, fill, esc(t)))
    return s


def line(x1, y1, x2, y2, uid, dashed=False, arrow=True):
    d = ' stroke-dasharray="4 3"' if dashed else ""
    m = ' marker-end="url(#ah-{})"'.format(uid) if arrow else ""
    return ('<line x1="{}" y1="{}" x2="{}" y2="{}" stroke="{}" stroke-width="1"{}{}/>'
            .format(_n(x1), _n(y1), _n(x2), _n(y2), INK, d, m))


def path(d, uid, dashed=False, arrow=True, color=INK):
    da = ' stroke-dasharray="4 3"' if dashed else ""
    m = ' marker-end="url(#ah-{})"'.format(uid) if arrow else ""
    return '<path d="{}" fill="none" stroke="{}" stroke-width="1"{}{}/>'.format(d, color, da, m)


def defs(uid, color=INK):
    return ('<defs><marker id="ah-{}" markerWidth="9" markerHeight="9" refX="7.5" refY="4" orient="auto">'
            '<path d="M0,0 L9,4 L0,8 z" fill="{}"/></marker></defs>'.format(uid, color))


def svg(w, h, body, uid, label, extra_cls=""):
    cls = ' class="{}"'.format(extra_cls) if extra_cls else ""
    return ('<svg{} viewBox="0 0 {} {}" role="img" aria-label="{}" xmlns="http://www.w3.org/2000/svg">{}{}</svg>'
            .format(cls, w, h, esc(label), defs(uid), body))


def pair(wide, narrow):
    return '<div class="v-wide">{}</div><div class="v-narrow">{}</div>'.format(wide, narrow)


HINT = "Scroll sideways to see all of it."


def hint(always_on_phone=True):
    """The scroll hint. The inline script shows it whenever the box before it is wider than its frame; without
    JavaScript, boxes that always overflow on a phone show it on phones only (class ph)."""
    return '<p class="hint{}">{}</p>'.format(" ph" if always_on_phone else "", HINT)


def legend_html():
    return ('<div class="legend" role="list">'
            '<span class="item" role="listitem"><i class="sw sw-cross"></i>closed by a different agent</span>'
            '<span class="item" role="listitem"><i class="sw sw-solo"></i>closed, no second agent on record</span>'
            '<span class="item" role="listitem"><i class="sw sw-fail"></i>failed or stopped</span>'
            '<span class="item" role="listitem"><i class="sw sw-open"></i>still open</span></div>')


# ============================================================================ Fig: topology
TOPO_LABEL = ("A human states a goal, the coordinator dispatches a planner, workers and verifiers, "
              "and all of them coordinate through one shared board on disk.")


def topology(narrow):
    u = "topn" if narrow else "topw"
    b = ""
    if not narrow:
        b += box(250, 10, 140, 38, [("You (human)", False)])
        b += line(320, 48, 320, 92, u) + txt(330, 74, "goal", anchor="start")
        b += box(225, 92, 190, 50, [("Coordinator", False), ("the main Claude session", True)], accent=True)
        for cx in (115, 320, 525):
            b += line(320, 142, cx, 198, u)
        b += box(20, 198, 190, 52, [("Planner", False), ("plans the task graph", True)])
        b += box(225, 198, 190, 52, [("Workers x N", False), ("claim, lock, build", True)])
        b += box(430, 198, 190, 52, [("Verifiers", False), ("replay, verdict", True)])
        for cx, tx in ((115, 170), (320, 320), (525, 470)):
            b += line(cx, 250, tx, 300, u)
        b += box(20, 300, 600, 52, [(".harness/  \u00b7  blackboard.json \u00b7 locks \u00b7 logs \u00b7 state.json", False),
                                    ("the shared board, the only source of truth", True)])
        return svg(640, 366, b, u, TOPO_LABEL)
    b += box(110, 8, 120, 34, [("You (human)", False)])
    b += line(170, 42, 170, 74, u) + txt(180, 62, "goal", anchor="start")
    b += box(60, 74, 220, 48, [("Coordinator", False), ("the main Claude session", True)], accent=True)
    # left spine: coordinator dispatches to three roles
    ys = (156, 214, 272)
    b += path("M60 98 H22 V{}".format(ys[-1]), u, arrow=False)
    roles = [("Planner", "plans the task graph"), ("Workers x N", "claim, lock, build"),
             ("Verifiers", "replay, verdict")]
    for y, (n1, n2) in zip(ys, roles):
        b += box(60, y - 24, 220, 48, [(n1, False), (n2, True)])
        b += line(22, y, 60, y, u)
        b += path("M280 {} H318".format(y), u, arrow=False)
    b += path("M318 {} V350 H300".format(ys[0]), u)
    b += box(24, 322, 276, 56, [(".harness/", False),
                                ("blackboard.json \u00b7 locks \u00b7 logs \u00b7 state.json", True),
                                ("the shared board, the only source of truth", True)])
    return svg(340, 392, b, u, TOPO_LABEL)


# ============================================================================ Fig: lifecycle
LIFE_LABEL = ("The task lifecycle: open, claimed, in progress, review, done. Lease expiry or a rejected "
              "verdict returns the task to the pool, and the verdict comes from a different agent.")


def lifecycle(narrow):
    u = "lifn" if narrow else "lifw"
    labels = ["open", "claimed", "in_progress", "review", "done"]
    verbs = ["claim", "update", "handoff", "verdict"]
    b = ""
    if not narrow:
        W, G, X0, Y, H = 84, 54, 2, 18, 40
        xs = [X0 + i * (W + G) for i in range(5)]
        for x, lab in zip(xs, labels):
            b += box(x, Y, W, H, [(lab, False)], accent=(lab == "done"))
        for i, v in enumerate(verbs):
            x1, x2 = xs[i] + W, xs[i + 1]
            b += line(x1, Y + H / 2, x2, Y + H / 2, u)
            b += txt((x1 + x2) / 2, Y + H / 2 - 7, v, size=11)
        x_from, x_to = xs[3] + W / 2, xs[0] + W / 2
        b += path("M {} {} C {} {}, {} {}, {} {}".format(_n(x_from), Y + H, _n(x_from), Y + H + 48,
                                                         _n(x_to), Y + H + 48, _n(x_to), Y + H + 6), u, dashed=True)
        b += txt((x_from + x_to) / 2, Y + H + 62, "lease expiry or a rejected verdict returns the task to the pool")
        b += txt(xs[4] + W / 2, Y + H + 90, "the verdict comes from a different agent: producer \u2260 approver",
                 fill=OXBLOOD, anchor="end")
        return svg(640, 160, b, u, LIFE_LABEL)
    W, H, X, G = 100, 32, 20, 34
    ys = [8 + i * (H + G) for i in range(5)]
    cx = X + W / 2
    for y, lab in zip(ys, labels):
        b += box(X, y, W, H, [(lab, False)], accent=(lab == "done"))
    for i, v in enumerate(verbs):
        y1, y2 = ys[i] + H, ys[i + 1]
        b += line(cx, y1, cx, y2, u)
        b += txt(cx + 9, (y1 + y2) / 2 + 4, v, anchor="start")
    yo, yr = ys[0] + H / 2, ys[3] + H / 2
    b += path("M {} {} H 172 V {} H {}".format(X + W, _n(yr), _n(yo), X + W + 6), u, dashed=True)
    for i, t in enumerate(["lease expiry or a", "rejected verdict", "returns the task", "to the pool"]):
        b += txt(184, (yo + yr) / 2 - 24 + i * 16, t, anchor="start")
    yd = ys[4] + H / 2
    for i, t in enumerate(["the verdict comes from", "a different agent:", "producer \u2260 approver"]):
        b += txt(136, yd - 16 + i * 16, t, fill=OXBLOOD, anchor="start")
    return svg(340, ys[4] + H + 10, b, u, LIFE_LABEL)


# ============================================================================ Fig: evolution loop
EVO_LABEL = ("The evolution loop: logs, proposals that cite evidence, an adversarial verification, a human "
             "gate and a generation bump, then back to the logs.")


def evolution(narrow):
    u = "evon" if narrow else "evow"
    nodes = [[("logs", False)], [("proposals", False), ("evidence-cited", True)],
             [("verification", False), ("adversarial", True)], [("human gate", False)],
             [("generation", False), ("bump", False)]]
    accents = [False, False, False, True, False]
    b = ""
    if not narrow:
        W, G, X0, Y, H = 110, 21, 3, 66, 48
        xs = [X0 + i * (W + G) for i in range(5)]
        for x, n, a in zip(xs, nodes, accents):
            b += box(x, Y, W, H, n, accent=a)
        for i in range(4):
            b += line(xs[i] + W, Y + H / 2, xs[i + 1], Y + H / 2, u)
        x_from, x_to = xs[4] + W / 2, xs[0] + W / 2
        b += path("M {} {} C {} 22, {} 22, {} {}".format(_n(x_from), Y, _n(x_from), _n(x_to), _n(x_to), Y - 6),
                  u, dashed=True)
        b += txt(320, 14, "the harness rewrites its own spec, one generation at a time")
        return svg(640, 126, b, u, EVO_LABEL)
    W, H, X, G = 150, 46, 20, 28
    ys = [6 + i * (H + G) for i in range(5)]
    cx = X + W / 2
    for y, n, a in zip(ys, nodes, accents):
        b += box(X, y, W, H, n, accent=a)
    for i in range(4):
        b += line(cx, ys[i] + H, cx, ys[i + 1], u)
    yt, yb = ys[0] + H / 2, ys[4] + H / 2
    b += path("M {} {} H 196 V {} H {}".format(X + W, _n(yb), _n(yt), X + W + 6), u, dashed=True)
    for i, t in enumerate(["the harness rewrites", "its own spec, one", "generation at a time"]):
        b += txt(206, (yt + yb) / 2 - 16 + i * 16, t, anchor="start")
    return svg(340, ys[4] + H + 8, b, u, EVO_LABEL)


# ============================================================================ Fig: size first (range chart)
def size_chart(narrow):
    W = 340 if narrow else 640
    u = "sizn" if narrow else "sizw"
    x0, x1 = 16, W - 24
    pm = (x1 - x0) / float(SIZE_AXIS_MAX_MIN)
    wrap_w = int((W - 32) / 5.8)

    def X(sec):
        return x0 + sec / 60.0 * pm

    layout, y = [], 8
    for label, spans, first in SIZE_ROWS:
        lys = [y + 36 + 40 * i for i in range(len(spans))]
        parts = []
        if first:
            word = "to" if first[0] == "range" else "and"
            parts = textwrap.wrap("first sound at {} {} {}".format(mmss(first[1]), word, mmss(first[2])), wrap_w)
        last = lys[-1]
        bottom = last + (44 + 15 * (len(parts) - 1) + 6 if parts else 30)
        layout.append((y, label, spans, first, lys, parts))
        y = bottom + 14
    axis_y = y
    grid = ""
    for m in range(0, SIZE_AXIS_MAX_MIN + 1, 2):
        gx = x0 + m * pm
        grid += '<line x1="{}" y1="{}" x2="{}" y2="{}" stroke="{}" stroke-width="1"/>'.format(
            _n(gx), axis_y, _n(gx), axis_y + 5, INK_3)
        grid += txt(gx, axis_y + 20, str(m), size=11)
        for (ry, _l, _s, _f, lys, _p) in layout:
            for ly in lys:
                grid += '<line x1="{}" y1="{}" x2="{}" y2="{}" stroke="{}" stroke-width="1"/>'.format(
                    _n(gx), ly - 10, _n(gx), ly + 10, RULE)
    grid += '<line x1="{}" y1="{}" x2="{}" y2="{}" stroke="{}" stroke-width="1"/>'.format(
        x0, axis_y, _n(x1), axis_y, INK_3)
    grid += txt((x0 + x1) / 2.0, axis_y + 38, "minutes", size=11)
    body = grid
    for (ry, label, spans, first, lys, parts) in layout:
        body += txt(x0, ry + 14, label, size=13, fill=INK, anchor="start")
        ly0 = lys[0]
        if first:
            if first[0] == "range":
                body += ('<line x1="{}" y1="{}" x2="{}" y2="{}" stroke="{}" stroke-width="10" '
                         'stroke-linecap="round"/>'.format(_n(X(first[1])), ly0, _n(X(first[2])), ly0, OXBLOOD))
            else:
                for sec in first[1:]:
                    body += '<circle cx="{}" cy="{}" r="5.5" fill="{}"/>'.format(_n(X(sec)), ly0, OXBLOOD)
        for (lo, hi, desc), ly in zip(spans, lys):
            body += ('<line x1="{}" y1="{}" x2="{}" y2="{}" stroke="{}" stroke-width="3"/>'
                     .format(_n(X(lo)), ly, _n(X(hi)), ly, INK))
            for sec in (lo, hi):
                body += '<circle cx="{}" cy="{}" r="4.5" fill="{}"/>'.format(_n(X(sec)), ly, INK)
            body += txt(X(lo) + 3, ly + 24, mmss(lo), size=11, fill=INK_2, anchor="end")
            body += txt(X(hi) - 3, ly + 24, mmss(hi), size=11, fill=INK_2, anchor="start")
            if desc:
                body += txt(X(hi) + 11, ly + 4, desc, size=11, fill=INK_3, anchor="start",
                            extra=' stroke="{}" stroke-width="4" stroke-linejoin="round" paint-order="stroke"'.format(PAPER))
        for i, t in enumerate(parts):
            body += txt(x0, lys[-1] + 44 + 15 * i, t, size=11, fill=OXBLOOD, anchor="start")
    label = ("Minutes to finish the same small job, on a scale from 0 to 12: one agent alone took 1 to 2.5, with "
             "no check; one agent plus one closing check by a different agent took 3.5 to 6; the full board took "
             "6 to 11. A few runs of one small job.")
    return svg(W, axis_y + 48, body, u, label)


# ============================================================================ Fig: tests (bars)
def tests_chart(narrow, counts):
    W = 340 if narrow else 640
    u = "tstn" if narrow else "tstw"
    x0 = 16
    x1 = W - 104
    top = max(v for _, v in counts)
    body, y = "", 8
    body += '<line x1="{}" y1="{}" x2="{}" y2="{}" stroke="{}" stroke-width="1"/>'.format(
        x0, y, x0, y + 62 * len(counts) - 14, INK_3)
    for label, v in counts:
        body += txt(x0 + 8, y + 14, label, size=13, fill=INK, anchor="start")
        w = max(2.0, (x1 - x0) * v / float(top))
        body += '<rect x="{}" y="{}" width="{}" height="18" fill="{}"/>'.format(x0, y + 24, _n(w), INK)
        body += txt(x0 + w + 8, y + 38, "{:,} tests".format(v), size=13, fill=INK, anchor="start")
        y += 62
    lab = "Tests that passed on {}: ".format(TESTS_DATE) + ", ".join("{} {:,}".format(l, v) for l, v in counts) + "."
    return svg(W, y - 6, body, u, lab)


# ============================================================================ weekly unit chart
STATE_ORDER = ("cross", "solo", "fail", "open")
STATE_TEXT = {"cross": "closed by a different agent", "solo": "closed, no second agent on record",
              "fail": "failed or stopped", "open": "still open"}


def state_of(t):
    s = t.get("status")
    if s == "done":
        frm = t.get("handed_off_by")
        return "cross" if frm and frm != t.get("completed_by") else "solo"
    if s == "failed":
        return "fail"
    return "open"


def monday(iso):
    d = datetime.date(int(iso[:4]), int(iso[5:7]), int(iso[8:10]))
    return d - datetime.timedelta(days=d.weekday())


def weekly(tasks, snap_at):
    closes = [t["completed_at"] for t in tasks.values() if t.get("completed_at")]
    first = monday(min(closes))
    last = monday(max(closes + [snap_at]))
    weeks = []
    d = first
    while d <= last:
        weeks.append(d)
        d += datetime.timedelta(days=7)
    idx = {w: i for i, w in enumerate(weeks)}
    cols = [dict((s, []) for s in STATE_ORDER) for _ in weeks]
    for tid, t in tasks.items():
        st = state_of(t)
        src = t.get("completed_at") if st != "open" else None
        w = idx[monday(src)] if src else len(weeks) - 1
        cols[w][st].append(tid)
    return weeks, cols


PITCH, SQ, GUT = 10, 8.4, 6


def unit_chart(weeks, cols, tasks):
    n = len(weeks)
    heights = [sum(len(c[s]) for s in STATE_ORDER) for c in cols]
    rows = (max(heights) + 3) // 4
    colw = 4 * PITCH + GUT
    W, H = n * colw - GUT, rows * PITCH + 2
    body = ""
    for w, c in enumerate(cols):
        k = 0
        for s in STATE_ORDER:
            for tid in c[s]:
                x = w * colw + (k % 4) * PITCH
                y = H - 2 - (k // 4 + 1) * PITCH
                if s == "solo":
                    body += '<rect class="sq-solo" data-id="{}" x="{}" y="{}" width="7.2" height="7.2"/>'.format(
                        tid, _n(x + 0.6 + 0.6), _n(y + 0.6 + 0.6))
                else:
                    body += '<rect class="sq-{}" data-id="{}" x="{}" y="{}" width="{}" height="{}"/>'.format(
                        s, tid, _n(x + 0.8), _n(y + 0.8), SQ, SQ)
                k += 1
    body += '<line x1="0" y1="{}" x2="{}" y2="{}" stroke="{}" stroke-width="1"/>'.format(H - 0.5, W, H - 0.5, INK_3)
    counts = dict((s, sum(len(c[s]) for c in cols)) for s in STATE_ORDER)
    label = ("A unit chart of {} tasks, one square per task, one column per week from {} to {}: {} closed by "
             "a different agent, {} closed with no second agent on record, {} failed or stopped and {} still open."
             .format(sum(counts.values()), long_date(weeks[0].isoformat()), long_date(weeks[-1].isoformat()),
                     counts["cross"], counts["solo"], counts["fail"], counts["open"]))
    s = ('<svg class="unit-svg" viewBox="0 0 {} {}" role="img" aria-label="{}" xmlns="http://www.w3.org/2000/svg">{}</svg>'
         .format(W, H, esc(label), body))
    months, prev = "", None
    for i, wk in enumerate(weeks):
        thu = wk + datetime.timedelta(days=3)
        if (thu.year, thu.month) != prev:
            months += '<span style="left:{:.3f}%">{}</span>'.format(100.0 * (i * colw) / W, MONTHS[thu.month - 1][:3])
            prev = (thu.year, thu.month)
    return ('<div class="scrollbox" tabindex="0" role="region" aria-label="Weekly chart of every task, scrolls sideways">'
            '<div class="unit">{}<div class="months" aria-hidden="true">{}</div></div></div>{}'
            .format(s, months, hint())), counts


def unit_table(weeks, cols):
    rows = ""
    for wk, c in zip(weeks, cols):
        tot = sum(len(c[s]) for s in STATE_ORDER)
        rows += ("<tr><td>{}</td><td>{}</td><td>{}</td><td>{}</td><td>{}</td><td>{}</td></tr>"
                 .format(wk.isoformat(), tot, len(c["cross"]), len(c["solo"]), len(c["fail"]), len(c["open"])))
    head = "<tr><th>Week of</th><th>Tasks</th>"
    for k in STATE_ORDER:
        head += '<th title="{0}"><i class="sw sw-{1}"></i><span class="sr">{0}</span></th>'.format(STATE_TEXT[k], k)
    head += "</tr>"
    return ('<details class="tabledet"><summary>The same numbers as a table</summary>'
            '<div class="tbl-scroll" tabindex="0" role="region" aria-label="Tasks by week, in a table">'
            '<table class="num">{}{}</table></div>{}</details>'.format(head, rows, hint(False)))


# ============================================================================ dependency graph
def streams_of(tasks):
    """Epics with at least 3 dependencies inside the epic, in order of first task."""
    order, members = [], {}
    for tid, t in tasks.items():
        e = t.get("epic")
        if not e:
            continue
        if e not in members:
            members[e] = []
            order.append(e)
        members[e].append(tid)
    out = []
    for e in order:
        ids = set(members[e])
        deps = sum(1 for i in members[e] for d in (tasks[i].get("depends_on") or []) if d in ids)
        if deps >= 3:
            out.append((e, members[e], deps))
    return out


NODE_W, NODE_H, COL_GAP, ROW_PITCH, PAD = 54, 26, 36, 36, 8


def layout_graph(ids, tasks):
    idset = set(ids)
    preds = dict((i, [d for d in (tasks[i].get("depends_on") or []) if d in idset]) for i in ids)
    succs = dict((i, []) for i in ids)
    for i in ids:
        for d in preds[i]:
            succs[d].append(i)
    level = {}

    def lvl(i, seen=()):
        if i in level:
            return level[i]
        if i in seen:
            return 0
        v = 0 if not preds[i] else 1 + max(lvl(p, seen + (i,)) for p in preds[i])
        level[i] = v
        return v

    for i in ids:
        lvl(i)
    nl = max(level.values()) + 1
    layers = [[i for i in ids if level[i] == l] for l in range(nl)]
    ypos = {}

    def settle():
        top = max(len(l) for l in layers)
        for l in layers:
            off = (top - len(l)) / 2.0
            for k, i in enumerate(l):
                ypos[i] = off + k

    settle()
    for _ in range(6):
        for l in range(1, nl):
            layers[l].sort(key=lambda i: ((sum(ypos[p] for p in preds[i]) / len(preds[i])) if preds[i] else ypos[i],
                                          ids.index(i)))
            settle()
        for l in range(nl - 2, -1, -1):
            layers[l].sort(key=lambda i: ((sum(ypos[s] for s in succs[i]) / len(succs[i])) if succs[i] else ypos[i],
                                          ids.index(i)))
            settle()
    return level, ypos, nl, max(len(l) for l in layers), preds


def graph_svg(k, epic, ids, tasks, label_text):
    level, ypos, nl, top, preds = layout_graph(ids, tasks)
    u = "g{}".format(k)
    W = PAD * 2 + nl * NODE_W + (nl - 1) * COL_GAP
    H = PAD * 2 + (top - 1) * ROW_PITCH + NODE_H
    pos = {}
    for i in ids:
        pos[i] = (PAD + level[i] * (NODE_W + COL_GAP), PAD + ypos[i] * ROW_PITCH)
    edges = ""
    ndeps = 0
    for i in ids:
        for d in preds[i]:
            ndeps += 1
            x1, y1 = pos[d][0] + NODE_W, pos[d][1] + NODE_H / 2.0
            x2, y2 = pos[i][0], pos[i][1] + NODE_H / 2.0
            mx = (x1 + x2) / 2.0
            edges += ('<path d="M {} {} C {} {}, {} {}, {} {}" fill="none" stroke="{}" stroke-width="1" '
                      'stroke-opacity="0.7" marker-end="url(#ah-{})"/>'
                      .format(_n(x1), _n(y1), _n(mx), _n(y1), _n(mx), _n(y2), _n(x2), _n(y2), INK_3, u))
    nodes = ""
    for i in ids:
        x, y = pos[i]
        st = state_of(tasks[i])
        nodes += ('<g class="nd nd-{}" data-id="{}" tabindex="0"><rect x="{}" y="{}" width="{}" height="{}"/>'
                  '<text x="{}" y="{}" text-anchor="middle" dominant-baseline="central" class="mono" '
                  'font-size="11">{}</text></g>'
                  .format(st, i, _n(x), _n(y), NODE_W, NODE_H, _n(x + NODE_W / 2.0), _n(y + NODE_H / 2.0 + 0.5), i))
    cnt = dict((s, sum(1 for i in ids if state_of(tasks[i]) == s)) for s in STATE_ORDER)
    lab = ("Dependency graph of the stream {}: {} tasks and {} dependencies, read from left to right; "
           "{} closed by a different agent.".format(label_text, len(ids), ndeps, cnt["cross"]))
    s = ('<svg class="graph-svg" viewBox="0 0 {} {}" width="{}" height="{}" role="img" aria-label="{}" '
         'xmlns="http://www.w3.org/2000/svg">{}{}{}</svg>'
         .format(W, H, W, H, esc(lab), defs(u, INK_3), edges, nodes))
    return s, ndeps, cnt


# ============================================================================ ledger
def ledger_rows(ev):
    out = []
    for m in ev.get("accepted_mutations", []):
        out.append((m.get("id", ""), "applied", m.get("target"), m.get("summary", "")))
    for p in ev.get("pending_proposals", []):
        st = "declined" if "reject" in (p.get("status") or "") else (p.get("status") or "pending")
        out.append((p.get("id", ""), st, p.get("target"), p.get("summary", "")))

    def key(r):
        digits = re.sub(r"\D", "", r[0])
        return (int(digits) if digits else 0, r[0])

    out.sort(key=key)
    rows = []
    for pid, st, tgt, summ in out:
        tl = tgt if isinstance(tgt, list) else [tgt]
        tcell = "<br>".join("<code>{}</code>".format(esc(plain(t)).replace("/", "/<wbr>")) for t in tl if t)
        cls = "st-rej" if st == "declined" else "st-ok"
        rows.append('<tr><td data-label="ID"><code>{}</code></td><td data-label="Status"><span class="pill {}">{}</span></td>'
                    '<td data-label="Target">{}</td><td data-label="Summary">{}</td></tr>'
                    .format(esc(pid), cls, esc(st), tcell, esc(plain(summ))))
    return "\n".join(rows), len(out)


# ============================================================================ CSS and script
FONTS_URL = ("https://fonts.googleapis.com/css2?family=GFS+Didot&family=EB+Garamond:ital,wght@0,400;0,500;0,600;1,400"
             "&family=IBM+Plex+Sans:wght@400;500;600&family=IBM+Plex+Mono:wght@400;500&display=swap")

CSS = """
:root {
  --paper:#F4EFE6; --paper-deep:#EBE4D6; --paper-hi:#FAF6EE;
  --ink:#1A1814; --ink-2:#3C3833; --ink-3:#6B655C; --ink-4:#948D82;
  --forest:#2E4A3F; --oxblood:#6E1F1F; --oxblood-2:#8A2B2B; --oxblood-tint:rgba(110,31,31,0.08);
  --ochre:#A87333; --grey:#B1AA9E; --rule-soft:rgba(26,24,20,0.16);
  --font-display:'GFS Didot','Didot',Georgia,serif;
  --font-serif:'EB Garamond','Garamond',Georgia,serif;
  --font-sans:'IBM Plex Sans','Helvetica Neue',Arial,sans-serif;
  --font-mono:'IBM Plex Mono','SF Mono',Menlo,monospace;
  --measure:32rem; --wide:44rem; --full:min(1008px,100vw);
}
* { box-sizing:border-box; }
html,body { margin:0; background:var(--paper); color:var(--ink);
  font-family:var(--font-serif); font-size:16px; line-height:24px;
  -webkit-font-smoothing:antialiased; text-rendering:optimizeLegibility; }
body { overflow-x:hidden; }
::selection { background:var(--oxblood-tint); }
.col { max-width:var(--measure); margin:0 auto; padding:0 24px; }
.col--wide { max-width:var(--wide); }
.col--full { max-width:var(--full); }
.eyebrow { font-family:var(--font-sans); font-size:11px; font-weight:600;
  letter-spacing:.18em; text-transform:uppercase; color:var(--ink-3); }
.hero { padding:36px 24px 64px; border-bottom:1px solid var(--rule-soft); }
.hero-inner { max-width:1008px; margin:0 auto; display:grid; grid-template-columns:minmax(0,1fr) 400px;
  column-gap:44px; align-items:start; }
.hero p { max-width:none; text-align:left; hyphens:none; -webkit-hyphens:none; }
.hero h1.name { font-family:var(--font-display); font-weight:400; font-size:28px; line-height:1.1;
  letter-spacing:-.01em; margin:0 0 20px; color:var(--ink); }
.hero h1.name em { font-style:italic; }
.hero .tagline { font-family:var(--font-display); font-size:44px; line-height:1.08; letter-spacing:-.015em;
  margin:0; color:var(--ink); max-width:11em; }
.hero .what { font-family:var(--font-serif); font-size:20px; line-height:1.5; color:var(--ink-2); margin:24px 0 0;
  max-width:34rem; }
.hero .needs { font-family:var(--font-serif); font-size:17px; line-height:24px; color:var(--ink-2); margin:12px 0 0;
  max-width:34rem; }
.hero .needs b { color:var(--ink); }
.start { margin:24px 0 0; background:var(--paper-deep); border-top:1px solid var(--oxblood); padding:16px 20px 14px; }
.start .label { font-family:var(--font-sans); font-size:11px; line-height:16px; font-weight:600; letter-spacing:.16em;
  text-transform:uppercase; color:var(--oxblood); margin:0 0 10px; }
.say-row { display:flex; flex-wrap:wrap; gap:10px; align-items:flex-start; }
pre.say { flex:1 1 240px; min-width:0; margin:0; background:var(--paper-hi); border:1px solid var(--rule-soft);
  padding:10px 12px; font-family:var(--font-mono); font-size:13px; line-height:20px; color:var(--ink);
  white-space:pre-wrap; overflow-wrap:anywhere; border-radius:2px; }
button.copy { display:none; align-items:center; justify-content:center; min-height:44px; min-width:76px; padding:0 16px;
  font-family:var(--font-sans); font-size:14px; font-weight:600; color:var(--paper-hi); background:var(--oxblood);
  border:1px solid var(--oxblood); border-radius:2px; cursor:pointer; }
.js button.copy { display:inline-flex; }
button.copy:hover { background:var(--oxblood-2); border-color:var(--oxblood-2); }
button.copy:focus-visible { outline:2px solid var(--ink); outline-offset:2px; }
.start .note { font-family:var(--font-sans); font-size:13px; line-height:20px; color:var(--ink-2); margin:10px 0 0; }
.start .note code { font-size:12px; }
.copy-msg { color:var(--forest); font-weight:500; }
.copy-msg.warn { color:var(--oxblood); }
details.alt { margin:12px 0 0; padding-top:10px; border-top:1px solid var(--rule-soft); }
details.alt summary { cursor:pointer; font-family:var(--font-sans); font-size:13px; font-weight:500; line-height:24px;
  color:var(--oxblood); }
details.alt[open] summary { margin-bottom:10px; }
.hero .adds { font-family:var(--font-sans); font-size:13px; line-height:20px; color:var(--ink-2); margin:10px 0 0; }
.hero .adds code { font-size:12px; }
.hero .adds a, code.nw { white-space:nowrap; }
.hero .hero-links { font-family:var(--font-sans); font-size:14px; line-height:24px; margin:20px 0 0;
  display:flex; flex-wrap:wrap; gap:4px 24px; }
.hero-pic { margin:0; padding-top:4px; }
.hero-pic img { display:block; width:100%; height:auto; }
@media (max-width:860px) { .hero-inner { display:block; } .hero-pic { margin-top:32px; } }
@media (max-width:760px) { .hero { padding:28px 20px 40px; } .hero h1.name { font-size:22px; margin-bottom:14px; }
  .hero .tagline { font-size:32px; line-height:1.1; } .hero .what { font-size:17px; margin-top:16px; }
  .hero .needs { font-size:15px; line-height:22px; margin-top:8px; }
  .start { margin-top:18px; padding:14px 14px 12px; } .hero .hero-links { margin-top:16px; } }
.cases { list-style:none; margin:24px 0; padding:0; border-top:1px solid var(--ink); }
.cases li { display:grid; grid-template-columns:64px minmax(0,1fr); gap:0 16px; padding:16px 0; border-bottom:1px solid var(--rule-soft); }
.cases .case-id { font-family:var(--font-mono); font-size:13px; line-height:24px; color:var(--ink-3); }
.cases p { margin:0 0 6px; max-width:none; text-align:left; hyphens:none; -webkit-hyphens:none; }
.cases a { font-family:var(--font-sans); font-size:13px; line-height:20px; overflow-wrap:anywhere; }
#caught p, #limits p, #start p { text-align:left; hyphens:none; -webkit-hyphens:none; }
.answer { max-width:980px; margin:24px auto; padding:0 24px; display:grid; grid-template-columns:minmax(0,420px) minmax(0,1fr); gap:32px 48px; align-items:start; }
.answer .run-pic { margin:0; }
.answer .run-pic img { display:block; width:100%; height:auto; }
.answer ul { margin:20px 0 0; }
.record { list-style:none; margin:0 0 8px; padding:12px 16px; background:var(--paper-hi); border:1px solid var(--rule-soft); font-family:var(--font-mono); font-size:12.5px; line-height:1.55; }
.record li { display:grid; grid-template-columns:72px minmax(0,1fr); gap:0 10px; padding:5px 0; overflow-wrap:anywhere; }
.record li + li { border-top:1px solid var(--rule-soft); }
.record b { font-weight:500; color:var(--ink-3); }
@media (max-width:820px) { .answer { grid-template-columns:minmax(0,1fr); } }
@media (max-width:480px) { .cases li { grid-template-columns:52px minmax(0,1fr); gap:0 12px; } }
ul.limits { margin:0 0 16px; padding-left:20px; max-width:var(--measure); }
ul.limits li { font-family:var(--font-serif); font-size:16px; line-height:24px; margin-bottom:12px; text-align:left; }
.col p.small { font-family:var(--font-sans); font-size:13px; line-height:20px; color:var(--ink-2); text-align:left; }
h3.sub { font-family:var(--font-sans); font-size:11px; line-height:16px; font-weight:600; letter-spacing:.16em;
  text-transform:uppercase; color:var(--ink-3); margin:32px 0 8px; }
.sec-head { margin:80px auto 16px; max-width:var(--measure); padding:0 24px; }
.sec-head h2 { font-family:var(--font-sans); font-weight:500; font-size:22px;
  line-height:32px; color:var(--ink); margin:0; }
.sec-num { font-family:var(--font-mono); color:var(--ink-3); margin-right:12px; }
p { font-family:var(--font-serif); font-size:16px; line-height:24px; margin:0 0 16px;
  max-width:var(--measure); text-align:justify; hyphens:auto; -webkit-hyphens:auto; }
b, strong { font-weight:600; } em { font-style:italic; }
a { color:var(--oxblood); text-decoration:underline; text-decoration-thickness:1px; text-underline-offset:3px; }
a:hover { color:var(--oxblood-2); text-decoration-thickness:2px; }
code { font-family:var(--font-mono); font-size:13px; background:var(--paper-deep); padding:2px 6px; border-radius:2px;
  overflow-wrap:anywhere; }
table { border-collapse:collapse; width:100%; margin:16px 0; }
th,td { border:1px solid var(--rule-soft); padding:8px 10px; text-align:left; vertical-align:top; }
th { background:var(--paper-deep); font-family:var(--font-sans); font-size:11px; font-weight:600;
  letter-spacing:.08em; text-transform:uppercase; color:var(--ink-2); }
td { font-family:var(--font-sans); font-size:13px; line-height:20px; color:var(--ink-2); }
table.rules { table-layout:fixed; }
.callout { max-width:var(--measure); margin:40px auto; padding:24px; background:var(--paper-deep); border-top:1px solid var(--ink); }
.callout--limits { border-top-color:var(--oxblood); }
.callout .head { font-family:var(--font-sans); font-size:11px; font-weight:600; letter-spacing:.18em;
  text-transform:uppercase; color:var(--ink-2); margin-bottom:12px; }
.callout--limits .head { color:var(--oxblood); }
.callout .body { font-family:var(--font-serif); font-size:14px; line-height:21px; color:var(--ink-2); }
.callout .body p { text-align:justify; margin-bottom:0; font-size:14px; line-height:21px; }
@media (max-width:600px) { .callout { margin-left:24px; margin-right:24px; } }
pre.code.snug { font-size:11.5px; }
pre.code { margin:24px 0; background:var(--paper-deep); padding:16px 20px; border-radius:2px; overflow-x:auto;
  font-family:var(--font-mono); font-size:12.5px; line-height:20px; color:var(--ink); }
.col > .hint { margin:-16px 0 24px; }
[tabindex="0"]:focus-visible { outline:2px solid var(--oxblood); outline-offset:2px; }
.sr { position:absolute; width:1px; height:1px; margin:-1px; padding:0; overflow:hidden; clip:rect(0,0,0,0);
  white-space:nowrap; border:0; }
.ledger { max-width:var(--full); margin:16px auto; padding:0 24px; }
.ledger details.tabledet { margin:0; }
.ledger-wrap { border:1px solid var(--rule-soft); background:var(--paper-hi); }
.ledger-wrap table { margin:0; table-layout:fixed; }
.ledger-wrap td code { white-space:normal; overflow-wrap:break-word; font-size:12px; }
.ledger-wrap td { overflow-wrap:anywhere; }
.pill { font-family:var(--font-sans); font-size:11px; font-weight:600; letter-spacing:.08em; text-transform:uppercase; padding:2px 7px; }
.st-ok { color:var(--ink-3); } .st-rej { color:var(--oxblood); background:var(--oxblood-tint); }
@media (max-width:700px) {
  .ledger-wrap table, .ledger-wrap tbody, .ledger-wrap tr, .ledger-wrap td { display:block; width:100%; }
  .ledger-wrap colgroup, .ledger-wrap thead { display:none; }
  .ledger-wrap tr { border-bottom:1px solid var(--ink-4); padding:10px 0; }
  .ledger-wrap td { border:0; padding:4px 12px; }
  .ledger-wrap td::before { content:attr(data-label); display:block; font-size:11px; font-weight:600;
    letter-spacing:.08em; text-transform:uppercase; color:var(--ink-3); }
}
.figure { max-width:var(--full); margin:40px auto; padding:0 24px; }
.figure--wide { max-width:var(--wide); }
.figure .rule { border-top:1px solid var(--ink); border-bottom:1px solid var(--ink); height:4px; margin-bottom:24px; }
.figure .canvas { background:var(--paper); }
.figure .canvas svg { display:block; width:100%; height:auto; }
.figure .canvas svg text { font-family:var(--font-sans); }
.figure .canvas svg text.mono { font-family:var(--font-mono); }
.figure .caption { margin-top:16px; display:flex; gap:12px; align-items:baseline; max-width:var(--measure);
  font-family:var(--font-sans); font-size:13px; line-height:20px; }
.figure .label { font-weight:600; letter-spacing:.04em; color:var(--ink); flex:none; white-space:nowrap; }
.figure .desc { color:var(--ink-2); }
.figure img { display:block; max-width:100%; height:auto; border:1px solid var(--rule-soft); }
a.full { display:block; width:fit-content; max-width:100%; margin:0 auto; }
.v-narrow { display:none; }
@media (max-width:687px) { .v-wide { display:none; } .v-narrow { display:block; max-width:480px; margin:0 auto; } }
.legend { margin:0 0 16px; padding:0; display:flex; flex-wrap:wrap; gap:6px 22px;
  font-family:var(--font-sans); font-size:13px; line-height:20px; color:var(--ink-2); }
.legend span.item { display:inline-flex; align-items:center; gap:8px; }
.sw { display:inline-block; width:12px; height:12px; flex:none; }
.sw-cross { background:var(--ink); } .sw-solo { background:var(--paper-hi); border:1.5px solid var(--ink); }
.sw-fail { background:var(--grey); border:1px solid var(--ink-4); } .sw-open { background:var(--ochre); }
.sq-cross { fill:#1A1814; } .sq-solo { fill:#FAF6EE; stroke:#1A1814; stroke-width:1.2; }
.sq-fail { fill:#B1AA9E; stroke:#948D82; stroke-width:.6; } .sq-open { fill:#A87333; }
.scrollbox { overflow-x:auto; max-width:100%; }
.unit { position:relative; width:100%; min-width:0; padding-bottom:34px; }
.unit-svg { display:block; width:100%; height:auto; }
.months { position:absolute; left:0; right:0; bottom:0; height:30px; font-family:var(--font-sans); font-size:12px; color:var(--ink-3); }
.months span { position:absolute; top:6px; white-space:nowrap; }
.hint { display:none; font-family:var(--font-sans); font-size:12px; line-height:18px; color:var(--ink-3); margin:8px 0 0;
  text-align:left; max-width:none; }
@media (max-width:760px) { .hint.ph { display:block; } }
.js .hint { display:none; } .js .hint.on { display:block; }
details.tabledet { margin:12px 0 0; }
details.tabledet summary { cursor:pointer; font-family:var(--font-sans); font-size:13px; color:var(--oxblood); padding:8px 0; }
.tbl-scroll { max-height:360px; overflow:auto; border:1px solid var(--rule-soft); background:var(--paper-hi); }
code.cmd { white-space:nowrap; display:inline-block; }
table.num { margin:0; } table.num td, table.num th { padding:5px 10px; text-align:right; }
table.num td:first-child, table.num th:first-child { text-align:left; }
table.num th { position:sticky; top:0; }
table.num th .sw { vertical-align:middle; }
@media (max-width:480px) { table.num td, table.num th { padding:5px 6px; } table.num th { letter-spacing:.04em; } }
.stream-bar { display:flex; flex-wrap:wrap; gap:8px 12px; align-items:center; margin-bottom:12px;
  font-family:var(--font-sans); font-size:13px; color:var(--ink-2); }
.stream-bar select { font-family:var(--font-sans); font-size:14px; color:var(--ink); background:var(--paper-hi);
  border:1px solid var(--ink-3); border-radius:2px; padding:8px 10px; min-height:40px; max-width:100%; }
.js-only { display:none; } .js .js-only { display:flex; }
.stream-meta { font-family:var(--font-sans); font-size:13px; line-height:20px; color:var(--ink-2); margin:0 0 8px; text-align:left; max-width:none; }
.stream[hidden] { display:none; }
.graph-svg { display:block; width:auto; max-width:none; height:auto; }
.figure .canvas svg.graph-svg { width:auto; }
g.nd rect { stroke:#1A1814; stroke-width:1; }
g.nd-cross rect { fill:#1A1814; } g.nd-cross text { fill:#FAF6EE; }
g.nd-solo rect { fill:#FAF6EE; } g.nd-solo text { fill:#1A1814; }
g.nd-fail rect { fill:#B1AA9E; stroke:#948D82; } g.nd-fail text { fill:#1A1814; }
g.nd-open rect { fill:#A87333; } g.nd-open text { fill:#1A1814; }
g.nd { cursor:pointer; outline:none; } g.nd:focus rect { stroke:#6E1F1F; stroke-width:3; }
.tip { position:fixed; z-index:20; max-width:280px; background:var(--ink); color:var(--paper-hi); padding:8px 10px;
  font-family:var(--font-sans); font-size:12px; line-height:17px; border-radius:2px; pointer-events:none; }
.tip[hidden] { display:none; }
.tip b { display:block; font-weight:600; } .tip span { display:block; } .tip i { display:block; font-style:normal; color:#D8D0C0; }
.stats { max-width:calc(var(--full) - 48px); margin:24px auto; padding:20px 0; border-top:1px solid var(--rule-soft);
  border-bottom:1px solid var(--rule-soft); display:flex; flex-wrap:wrap; gap:20px 28px; }
.stat { flex:1 1 120px; }
.stat b { display:block; font-family:var(--font-display); font-weight:400; font-size:40px; line-height:1; color:var(--ink); margin-bottom:6px; }
.stat span { font-family:var(--font-sans); font-size:11px; line-height:15px; font-weight:600; letter-spacing:.1em; text-transform:uppercase; color:var(--ink-3); }
footer.col { max-width:var(--measure); margin:80px auto 0; padding:24px 24px 48px; border-top:1px solid var(--rule-soft); }
footer.col p { font-family:var(--font-sans); font-size:13px; line-height:20px; color:var(--ink-3); text-align:left; max-width:none; }
@media (max-width:600px) { table.rules td, table.rules th { padding:8px 8px; } }
"""

SCRIPT = """
(function () {
  document.documentElement.className += ' js';
  function selectText(n) {
    var r = document.createRange(); r.selectNodeContents(n);
    var s = window.getSelection(); s.removeAllRanges(); s.addRange(r);
  }
  function wireCopy(b) {
    var src = document.getElementById(b.getAttribute('data-copy'));
    var msg = document.getElementById(b.getAttribute('data-msg'));
    var timer = null;
    if (!src) { return; }
    function say(text, warn) {
      if (msg) { msg.textContent = text; msg.className = 'copy-msg' + (warn ? ' warn' : ''); }
    }
    function done(ok) {
      clearTimeout(timer);
      if (ok) {
        b.textContent = 'Copied';
        say(b.getAttribute('data-ok') || 'Copied.', false);
        timer = setTimeout(function () { b.textContent = 'Copy'; say('', false); }, 3000);
      } else {
        selectText(src);
        say('Your browser did not allow the copy. The text is selected: press Ctrl+C, or Cmd+C on a Mac.', true);
      }
    }
    function fallback() {
      selectText(src);
      var ok = false;
      try { ok = document.execCommand('copy'); } catch (e) { ok = false; }
      done(ok);
    }
    b.addEventListener('click', function () {
      var text = src.textContent;
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text).then(function () { done(true); }, fallback);
      } else {
        fallback();
      }
    });
  }
  var copyBtns = document.querySelectorAll('button.copy');
  for (var c = 0; c < copyBtns.length; c++) { wireCopy(copyBtns[c]); }
  var el = document.getElementById('task-data');
  if (!el) { return; }
  var D = JSON.parse(el.textContent), T = D.tasks, S = D.states;
  var tip = document.getElementById('tip');
  function hide() { tip.hidden = true; }
  function show(n) {
    var id = n.getAttribute('data-id'), t = T[id];
    if (!t) { hide(); return; }
    tip.textContent = '';
    var h = document.createElement('b'); h.textContent = id + ', ' + S[t[1]]; tip.appendChild(h);
    var p = document.createElement('span'); p.textContent = t[0]; tip.appendChild(p);
    var c = document.createElement('i'); c.textContent = t[2] ? 'closed by ' + t[2] : 'not closed'; tip.appendChild(c);
    tip.hidden = false;
    var r = n.getBoundingClientRect(), w = tip.offsetWidth, hh = tip.offsetHeight;
    var x = Math.min(Math.max(8, r.left + r.width / 2 - w / 2), window.innerWidth - w - 8);
    var y = r.top - hh - 8; if (y < 8) { y = r.bottom + 8; }
    tip.style.left = x + 'px'; tip.style.top = y + 'px';
  }
  function hit(e) { var t = e.target; return t && t.closest ? t.closest('[data-id]') : null; }
  document.addEventListener('mouseover', function (e) { var n = hit(e); if (n) { show(n); } else { hide(); } });
  document.addEventListener('focusin', function (e) { var n = hit(e); if (n) { show(n); } else { hide(); } });
  document.addEventListener('click', function (e) { var n = hit(e); if (n) { show(n); } else { hide(); } });
  window.addEventListener('scroll', hide, true);
  var sel = document.getElementById('stream-select');
  if (sel) {
    sel.addEventListener('change', function () {
      var all = document.querySelectorAll('.stream');
      for (var i = 0; i < all.length; i++) { all[i].hidden = (all[i].getAttribute('data-stream') !== sel.value); }
      hide();
      hints();
    });
  }
  function hints() {
    var boxes = document.querySelectorAll('.scrollbox, pre.code, .tbl-scroll');
    for (var i = 0; i < boxes.length; i++) {
      var b = boxes[i], h = b.nextElementSibling;
      if (!h || h.className.indexOf('hint') < 0) { continue; }
      var wider = b.offsetParent !== null && b.scrollWidth > b.clientWidth + 8;
      h.classList.toggle('on', wider);
    }
  }
  hints();
  window.addEventListener('resize', hints);
  window.addEventListener('load', hints);
  document.addEventListener('toggle', hints, true);
})();
"""


# ============================================================================ the page
def render(bb, st):
    tasks = bb["tasks"]
    snap = bb["snapshot_at"]
    ev, C = st["evolution"], st["counts"]
    gen, accepted = ev["generation"], len(ev["accepted_mutations"])
    n_tasks = len(tasks)
    sts = dict((s, 0) for s in STATE_ORDER)
    for t in tasks.values():
        sts[state_of(t)] += 1
    cross = sts["cross"]
    done = sum(1 for t in tasks.values() if t.get("status") == "done")
    failed = sum(1 for t in tasks.values() if t.get("status") == "failed")
    probes = sum(1 for t in tasks.values()
                 if t.get("status") == "failed" and t.get("title", "").lower().startswith("scratch"))
    one_in = int(round(C["handoffs"] / float(C["sent_back"])))
    clis, prec = C["clis"], C["precedents"]
    proj = [t for t in tasks.values() if t.get("epic") in ("mdtoc", "cronsplain")]
    proj_n = len(proj)
    proj_cross = sum(1 for t in proj if state_of(t) == "cross")
    n_fig = [0]

    def fig_label():
        n_fig[0] += 1
        return "Fig. {}".format(n_fig[0])

    def caption(text):
        return ('<div class="caption"><span class="label">{}</span><span class="desc">{}</span></div>'
                .format(fig_label(), text))

    weeks, cols = weekly(tasks, snap)
    unit_html, unit_counts = unit_chart(weeks, cols, tasks)
    streams = streams_of(tasks)

    # ---- tooltip data, once
    tmap = {}
    for tid, t in tasks.items():
        tmap[tid] = [plain(t.get("title", "")), state_of(t), t.get("completed_by") or ""]
    tooltip_json = json_script({"tasks": tmap, "states": STATE_TEXT})

    # ---- streams
    def stream_label(e, ids):
        base = EPIC_LABEL.get(e) or e.replace("-", " ")
        first = next((tasks[i].get("created_at") for i in ids if tasks[i].get("created_at")), snap)
        return "{} ({})".format(base, mon_year(first))

    opts, blocks = "", ""
    default_key = DEFAULT_STREAM if any(e == DEFAULT_STREAM for e, _, _ in streams) else streams[0][0]
    for k, (e, ids, ndeps_decl) in enumerate(streams):
        lab = stream_label(e, ids)
        svg_html, ndeps, cnt = graph_svg(k, e, ids, tasks, lab)
        sel = " selected" if e == default_key else ""
        opts += '<option value="{}"{}>{}</option>'.format(esc(e), sel, esc(lab))
        hid = "" if e == default_key else " hidden"
        meta = ("{}: {} tasks and {} dependencies; {} closed by a different agent, {} closed with no second agent "
                "on record, {} failed or stopped, {} still open.".format(lab, len(ids), ndeps, cnt["cross"],
                                                                         cnt["solo"], cnt["fail"], cnt["open"]))
        blocks += ('<div class="stream" data-stream="{}"{}><p class="stream-meta">{}</p>'
                   '<div class="scrollbox" tabindex="0" role="region" aria-label="Dependency graph of {}, scrolls '
                   'sideways">{}</div>{}</div>'.format(esc(e), hid, esc(meta), esc(lab), svg_html, hint()))

    legend = legend_html()

    tests_counts = [("The harness, on a fresh clone", HARNESS_TESTS),
                    ("cronsplain (Node.js)", C["cronsplain_tests"]),
                    ("mdtoc (Python)", C["mdtoc_tests"])]

    tree = (".harness/\n"
            " \u251c\u2500\u2500 blackboard.json   the task graph; only blackboard.py may write it\n"
            " \u251c\u2500\u2500 tasks/            one file per task: goal, notes, evidence, verdict\n"
            " \u251c\u2500\u2500 bin/              {clis} stdlib-only tools: blackboard, lock, console,\n"
            " \u2502                     flow_runner, fast_tests, close_checks, migrate_project...\n"
            " \u251c\u2500\u2500 precedents/       {prec} rules on record, with the evidence each one rests on\n"
            " \u251c\u2500\u2500 locks/  logs/     locks that expire; an append-only event log, kept local\n"
            " \u2514\u2500\u2500 state.json        limits, human gates, agent registry, evolution memory\n"
            ".claude/agents/        the bench: planner, worker, verifier, analyst,\n"
            "                       scout, librarian\n"
            "ORCHESTRATION.md       the contract: task graph, lifecycle, review by risk\n"
            "SOCIETY.md             names and signed acts, and what each one does not prove"
            ).format(clis=clis, prec=prec)

    # Section numbers follow the page; the anchors (caught, size, limits, start) stay put when the order changes.
    order = ["caught", "answer", "layer", "why", "size", "layers", "rules", "console", "evolution", "board", "proof",
             "limits", "start"]
    N = dict((k, "{:02d}".format(i)) for i, k in enumerate(order, 1))

    def sec_head(key, title):
        return '<div class="sec-head"><h2><span class="sec-num">{}</span>{}</h2></div>'.format(N[key], title)

    # ---- sections, in order, so the figure counter follows the page
    s01 = f"""
<section>
  {sec_head('layer', 'The load-bearing layer')}
  <div class="col">
    <p>There is no database, no hosted service and no framework to buy into. There are plain files, {clis}
    Python command-line tools that use only the standard library, and a set of rules written as programs.
    An agent can&rsquo;t claim a task out of turn, or lock a file someone else is holding, because the
    command refuses.</p>
    <p>It was built for Claude Code, but nothing in the contract is specific to Claude. Adapters for Gemini
    CLI and Codex ship in the repository, and any agent or human that can run a command can join the board,
    the file that lists every task, who holds it and what it waits for. This is the boring layer underneath:
    it decides who does what, who is allowed to say it is done, and how you would reconstruct what
    happened.</p>
  </div>
</section>"""

    f_topology = caption("A human states a goal; the coordinator decomposes it and dispatches a planner, a "
                         "pool of workers, and verifiers, all coordinating through one shared board on disk.")
    s02 = f"""
<section>
  {sec_head('why', 'Why it exists, and who does the work')}
  <div class="col">
    <p>Two failures show up the moment you run more than one coding agent at once. The first is
    <b>unmanaged parallelism</b>: with no shared index and no ownership, agents duplicate work and overwrite
    each other. The second is <b>the giant cascade</b>: one long A&rarr;B&rarr;C chain where every hop loses
    context and one stalled link freezes the rest. The answer is a simple idea: <b>delegation is a property
    of the task graph.</b> A cascade exists only where one task consumes another&rsquo;s output. Everything
    else runs in parallel: an agent claims a task and locks its files, and both expire if it goes silent.</p>
    <p>The name comes from how I pictured it: the whole city of Venice in the Renaissance working toward your
    goal, a society of agents coordinated by institutions instead of a single brain. Venice lasted roughly
    eleven centuries because its procedures governed it. The intelligence lives in the agents. The substrate
    that coordinates them is deliberately dumb, deterministic and auditable.</p>
  </div>
  <div class="figure figure--wide">
    <div class="canvas">{pair(topology(False), topology(True))}</div>
    {f_topology}
  </div>
</section>"""

    f_size = caption("Minutes to finish the same small job. Each line spans the fastest and the slowest of two "
                     "or three runs; red marks the first moment a person could hear something. These are few runs of one "
                     "small job, so read them as a direction.")
    s03 = f"""
<section>
  <div class="sec-head" id="size"><h2><span class="sec-num">{N['size']}</span>When not to use it: size first</h2></div>
  <div class="col">
    <p>For a small job, do not open the board. A board costs time, so the first rule is to ask whether you
    need one. If one agent can finish the job in one sitting, it works alone, builds first the part a person can see, and a different agent makes one
    closing check. The board opens when at least two parts touch different files and each is more than a
    sitting of work, or when the job outlives the session.</p>
    <p>We timed it on one small API that reads text aloud: same model, same 20 hidden checks, and every run
    came out complete. One agent alone took 1 to 2.5 minutes. One agent plus one closing check by a different
    agent took 3.5 to 6. The full board, with a plan and a reviewer per task, took 6 to 11. These
    are a few runs of one small job: a direction, not a constant.</p>
  </div>
  <div class="figure figure--wide">
    <div class="canvas">{pair(size_chart(False), size_chart(True))}</div>
    {f_size}
  </div>
</section>"""

    f_life = caption("The task lifecycle. A worker claims, works, and hands off; a different agent gives the "
                     "verdict. Stalled or rejected work returns to the pool automatically.")
    s04 = f"""
<section>
  {sec_head('layers', 'Three layers on plain files')}
  <div class="col">
    <p>The design has three layers. <b>Control</b> is the rules and personas, written as documents an agent
    reads. <b>Agency</b> is the command-line tools that enforce those rules. <b>Runtime</b> is the files that
    hold all shared state. Nothing lives in a hidden service: every layer is a file you can open, diff and
    version.</p>
  </div>
  <div class="col col--wide"><pre class="code" tabindex="0" role="region" aria-label="The .harness folder and what each part holds">{esc(tree)}</pre>{hint()}</div>
</section>

<section>
  {sec_head('rules', 'The rules, and what enforces them')}
  <div class="col">
    <p>An agent claims a task, does the work and hands it off; a different agent reads the evidence and gives
    the verdict. Where a rule can be a refusal, it is one. The rule that matters most, that nobody approves
    their own work, is enforced at the step into <code>done</code>.</p>
  </div>
  <div class="col col--wide">
    <table class="rules">
      <colgroup><col style="width:32%"><col style="width:68%"></colgroup>
      <tr><th>Rule</th><th>What enforces it</th></tr>
      <tr><td>No task out of turn</td><td><code>blackboard.py claim</code> refuses a task whose
        <code>depends_on</code> are not done. One exception is on trial: a task may begin once the work it
        waits for has been handed off, before that review ends. It still can&rsquo;t close first
        (ORCHESTRATION.md section 10).</td></tr>
      <tr><td>No editing a file someone else holds</td><td>Claiming a task locks every file it declares, all
        or none, and handing it off releases them. A hook blocks an edit to a locked file before it
        lands.</td></tr>
      <tr><td>No agent can freeze the rest</td><td>Claims and locks expire. The work of a crashed agent
        returns to the pool.</td></tr>
      <tr><td>No one approves their own work</td><td><code>--status done</code> is refused when the agent
        closing the task is the one that produced it. The only override demands a written reason and is
        logged.</td></tr>
      <tr><td>Review follows the risk</td><td>Tests get a sampled audit, code gets one reviewer, and design,
        identity or the spec itself gets two. The coordinator applies this one; no command enforces
        it.</td></tr>
      <tr><td>No silent self-modification</td><td>The harness changes its own rules only through a proposal,
        a review and a person&rsquo;s approval. The coordinator applies this one; no command enforces it. Git
        is the undo button.</td></tr>
    </table>
  </div>
  <div class="figure figure--wide">
    <div class="canvas">{pair(lifecycle(False), lifecycle(True))}</div>
    {f_life}
  </div>
</section>"""

    pics = console_pictures()
    console_fig = ""
    if pics:
        (desk_w, desk_h), (ph_w, ph_h) = pics
        f_console = caption("The console on {}, while an agent was rebuilding this page.".format(CONSOLE_DATE))
        alt = ("Screenshot of the local console while one agent is at work on task T-528: the list of working "
               "agents, the minutes each wave of work took, the latest events as they happen, and the decisions "
               "that wait on a person.")
        pic = ('<a class="full" href="{}" target="_blank" rel="noopener"><picture>'
               '<source media="(max-width: 687px)" srcset="{}" width="{}" height="{}">'
               '<img src="{}" width="{}" height="{}" decoding="async" alt="{}"></picture></a>'
               .format(CONSOLE_PNG.name, CONSOLE_PHONE_PNG.name, ph_w, ph_h, CONSOLE_PNG.name, desk_w, desk_h,
                       esc(alt)))
        console_fig = ('<div class="figure"><div class="rule"></div><div class="canvas">{}</div>{}</div>'
                       .format(pic, f_console))
    s06 = f"""
<section>
  {sec_head('console', 'What you see while it runs')}
  <div class="col">
    <p><code class="cmd">python3 .harness/bin/console.py --open</code>, run from your project&rsquo;s root, serves a
    page on your own machine and nowhere else. It shows which agents are working and on what, the events as they happen, and how long each wave of
    work took. Everything that waits on a person is in one place: decisions, reviews, and commit and push
    behind a scan for leaked names and paths.</p>
    <p>It can also launch a wave, a group of agents working at the same time, from a saved recipe. Those
    agents are Claude Code sessions on your own subscription, and a recipe can make the wave stop and wait for
    your approval. The interface is in English and Spanish.</p>
  </div>
  {console_fig}
</section>"""

    ledger_html, ledger_n = ledger_rows(ev)
    f_evo = caption("The evolution loop. Frictions become audit inputs; audits become generations. Every "
                    "change is gated by a human and reversible through git.")
    s07 = f"""
<section>
  {sec_head('evolution', 'The evolution ledger')}
  <div class="col">
    <p>The harness rewrites its own rules through an audit loop: logs, then proposals that cite their
    evidence, a review that tries to break them, a person&rsquo;s approval, and a new generation. There are
    <b>{gen} generations</b> so far, with <b>{accepted} accepted changes</b>. Reviews have
    also caught the harness&rsquo;s own mistakes: one proposal was sent back because its evidence was
    miscounted, and one review found an arithmetic error by the coordinator.</p>
    <p>Since August 2026 rules are also kept as precedents: {prec} records, each with the rule, the evidence
    it rests on and the limits of where it applies. A later one can replace an earlier one, and the old text
    stays on file.</p>
  </div>
  <div class="figure figure--wide">
    <div class="canvas">{pair(evolution(False), evolution(True))}</div>
    {f_evo}
  </div>
  <aside class="callout">
    <div class="head">Declined</div>
    <div class="body"><p>Two ideas from outside were declined: automatic git checkpoints inside the
    test-and-fix loop, and a loop that turns each fixed failure into a permanent test. The failures they solve
    had not happened here, so each one was written down with the condition that would reopen it.</p></div>
  </aside>
  <div class="ledger"><details class="tabledet"><summary>All {ledger_n} proposals, with the files each one changes</summary>
  <div class="ledger-wrap"><table>
    <colgroup><col style="width:8%"><col style="width:12%"><col style="width:29%"><col style="width:51%"></colgroup>
    <thead><tr><th>ID</th><th>Status</th><th>Target</th><th>Summary</th></tr></thead>
    <tbody>
    {ledger_html}
    </tbody>
  </table></div></details></div>
</section>"""

    f_unit = caption("The board on {}. One square per task, in the week it closed. A task that was not "
                     "closed sits in the last week.".format(long_date(snap)))
    f_graph = caption("The dependency graph of one group of tasks. Each box is a task; an arrow runs from a "
                      "task to the one that consumes its output. A box with no arrows has no dependency inside "
                      "this group.")
    s08 = f"""
<section>
  {sec_head('board', 'The board, six months of it')}
  <div class="col">
    <p>Every unit of work is a task on a shared board. Each square below is one task, in the week it closed.
    On {long_date(snap)}, {cross} of the {done} finished tasks had been closed by a different agent than the one
    that did the work. Of the {failed} that failed, {probes} are disposable probes, created to exercise the board
    and to check that the refusals really fire.</p>
  </div>
  <div class="figure">
    <div class="rule"></div>
    {legend}
    <div class="canvas">{unit_html}</div>
    {f_unit}
    {unit_table(weeks, cols)}
  </div>
  <div class="col">
    <p>A dependency is declared only where one task consumes another&rsquo;s output. Choose a group of related
    tasks to see its real graph. Left to right follows the dependencies; point at a task to see its title and
    who closed it.</p>
  </div>
  <div class="figure">
    <div class="rule"></div>
    {legend}
    <div class="stream-bar js-only"><label for="stream-select">Group of tasks</label>
      <select id="stream-select">{opts}</select></div>
    <noscript><p class="stream-meta">JavaScript is off, so only one group is shown.</p></noscript>
    <div class="canvas">{blocks}</div>
    {f_graph}
  </div>
</section>"""

    f_tests = caption("Tests that passed on {}, with Python 3.9. On a fresh clone the harness suite also skips "
                      "{}: {} need the author&rsquo;s local event log and {} need Python 3.11 or newer to read "
                      "TOML. A shallow clone skips 3 more, which read old commits."
                      .format(TESTS_DATE, HARNESS_SKIPPED, SKIPPED_LOG, SKIPPED_TOML))
    s09 = f"""
<section>
  {sec_head('proof', 'Proof, and what it doesn&rsquo;t prove')}
  <div class="stats">
    <div class="stat"><b>{cross}</b><span>tasks closed by a different agent, to {long_date(snap)}</span></div>
    <div class="stat"><b>{HARNESS_TESTS:,}</b><span>tests passed on a fresh clone, {TESTS_DATE}</span></div>
    <div class="stat"><b>2</b><span>small projects shipped</span></div>
    <div class="stat"><b>{gen}</b><span>generations of its own rules</span></div>
  </div>
  <div class="col">
    <p>The harness helped build itself and shipped two small projects under its own rules.
    <code>mdtoc</code> (a Markdown table-of-contents generator, Python) and <code>cronsplain</code> (a
    cron-expression explainer, Node.js with no dependencies) were planned, built and tested on the board, and
    a different agent closed {proj_cross} of their {proj_n} tasks. In each project the central
    piece came out of a tournament: two or three agents built it separately, another agent scored the
    versions, and the winning algorithm went in unchanged.</p>
  </div>
  <div class="figure figure--wide">
    <div class="canvas">{pair(tests_chart(False, tests_counts), tests_chart(True, tests_counts))}</div>
    {f_tests}
  </div>
  <aside class="callout">
    <div class="head">How to check this</div>
    <div class="body"><p>You can replay the tests and read the tasks, notes and verdicts in the repository. The
    run times in section {N['size']} are a few measured runs, written down in ORCHESTRATION.md, and not a log you
    can recount.</p></div>
  </aside>
</section>"""

    def copy_box(src_id, msg_id, text, label, ok):
        return ('<div class="say-row"><pre class="say" id="{}" tabindex="0">{}</pre>'
                '<button type="button" class="copy" data-copy="{}" data-msg="{}" data-ok="{}" aria-label="{}">Copy'
                '</button></div>'.format(src_id, esc(text), src_id, msg_id, esc(ok), esc(label)))

    say_label, say_ok = "Copy the sentence to say to your agent", "Copied. Paste it into your agent."
    plug_label = "Copy the three plugin commands"
    plug_ok = "Copied. Paste the lines into Claude Code one at a time."

    svg_w, svg_h = svg_size(REFUSAL_SVG)
    hero = f"""
<header class="hero"><div class="hero-inner">
  <div class="hero-text">
    <h1 class="name">Serenissima <em>Harness</em></h1>
    <p class="tagline">{esc(TAGLINE)}</p>
    <p class="what">{esc(WHAT_IT_IS)}</p>
    <p class="needs"><b>Made for Claude Code.</b> One message sets it up and starts on your goal, in Claude Code,
    Codex and Antigravity (tested on macOS, 30 December 2026). The automatic guards (hooks) are for Claude Code; in
    any agent, the board command itself refuses. Plain files and Python&rsquo;s standard library: no hosted
    service, no extra API keys.</p>
    <div class="start" id="start-box">
      <p class="label">Start: say this to your agent</p>
      {copy_box('say-hero', 'msg-hero', START_SAY, say_label, say_ok)}
      <p class="note">Say it inside your project. Replace <code>&lt;your goal&gt;</code> with what you want done.
      <span class="copy-msg" id="msg-hero"
      role="status" aria-live="polite"></span></p>
      <details class="alt"><summary>Or install it as a Claude Code plugin</summary>
        {copy_box('plug-hero', 'msg-plug-hero', START_PLUGIN, plug_label, plug_ok)}
        <p class="note"><span class="copy-msg" id="msg-plug-hero" role="status" aria-live="polite"></span></p>
      </details>
    </div>
    <p class="adds">It adds a <code>.harness</code> folder, a few files, three lines in your <code>CLAUDE.md</code> and a short
    block of work rules in your <code>AGENTS.md</code>. The same message is enough: no second chat and nothing to reopen.
    Nothing of yours is overwritten.
    <a href="#undo">How to undo it</a></p>
    <p class="hero-links"><a href="{REPO_URL}" target="_blank" rel="noopener">Source on GitHub</a><a
    href="#size">When not to use it</a></p>
  </div>
  <figure class="hero-pic"><img src="{REFUSAL_SVG.name}" width="{svg_w}" height="{svg_h}" style="max-width:{svg_w}px" alt="{esc(REFUSAL_ALT)}"></figure>
</div></header>"""

    def case(tid, text):
        return ('<li><span class="case-id">{tid}</span><div><p>{text}</p><a href="{url}" target="_blank" '
                'rel="noopener">.harness/tasks/{tid}.json</a></div></li>'.format(tid=tid, text=text,
                                                                               url=CASE_URL.format(tid)))

    s_caught = f"""
<section id="caught">
  {sec_head('caught', 'What the second agent caught')}
  <div class="col">
    <p>Three real cases, taken from the notes kept on each task. In each one, a different agent ran the work
    again before it was approved, and found a problem.</p>
  </div>
  <div class="col">
    <ol class="cases">
      {case('T-044', 'A new <code>npm test</code> passed. It had run zero tests. Its maker had noted the doubt and handed the work over anyway. The checker ran it, saw &ldquo;tests 0&rdquo;, and sent it back.')}
      {case('T-310', 'A guard against deletion let the deletion of the very folder it protected go through. The checker ran that exact command. The fix came back and was approved the same day.')}
      {case('T-392', 'A report asked for approval and said the tests were green. One was failing.')}
    </ol>
  </div>
  <div class="stats">
    <div class="stat"><b>{C['handoffs']}</b><span>handoffs to a checker</span></div>
    <div class="stat"><b>{C['sent_back']}</b><span>sent back</span></div>
    <div class="stat"><b>1 in {one_in}</b><span>about one handoff in {one_in} came back</span></div>
  </div>
  <div class="col">
    <p class="small">Snapshot of {long_date(snap)}, from a local log that is not in the repository, so you cannot
    recount it. It is one person&rsquo;s repository, and most of that work was the harness working on itself.</p>
  </div>
</section>"""

    run_w, run_h = svg_size(RUN_SOURCE)
    record = "".join("<li><b>{}</b><span>{}</span></li>".format(esc(a), esc(t)) for a, t in record_lines())
    s_answer = f"""
<section id="answer">
  {sec_head('answer', 'If you have to answer for the code')}
  <div class="col">
    <p>Whoever prepares a paycheck should not also authorize it. That rule for people is old and has a name,
    <a href="https://csrc.nist.gov/glossary/term/separation_of_duty" target="_blank" rel="noopener">separation of duty</a>. This applies it to coding
    agents, and leaves the record in your repository.</p>
  </div>
  <div class="answer">
    <figure class="run-pic"><img src="{RUN_SVG.name}" width="{run_w}" height="{run_h}" style="max-width:min({run_w}px,100%)" alt="{esc(RUN_ALT)}"></figure>
    <div>
      <ol class="record" aria-label="The notes of one real task, in order">{record}</ol>
      <p class="small">The record of one real task, word for word. <code>[...]</code> marks a cut.</p>
      <ul class="limits">
        <li><b>You can ask who approved it.</b> Each task keeps who built it, who checked it and what the checker
        wrote, in files that you commit with the code.</li>
        <li><b>The checker can come from another company.</b> On 30 December 2026 Codex called a CSV reader finished,
        with its own tests passing. Claude Code ran them again, tried a file they did not cover, and sent it back:
        for an error on line 3, the reader blamed line 1. Claude Code repaired it. No agent approves its own repair,
        so Codex checked that one.
        <a href="{REPO_URL}/tree/main/projects/three-companies" target="_blank" rel="noopener">The run, second by second</a></li>
        <li><b>A forced approval shows.</b> It needs a written reason, and the task file marks it as forced.</li>
        <li><b>You decide what goes out.</b> Every agent is told to push or publish only when you asked for it or
        said yes.</li>
      </ul>
    </div>
  </div>
  <div class="col">
    <p class="small">It is a control, not a certificate: names are labels, and the rule about pushing is text, not a
    lock. Read the <a href="#limits">limits</a>.</p>
  </div>
</section>"""

    s_limits = f"""
<section id="limits">
  {sec_head('limits', 'Limits')}
  <div class="col">
    <p>Said in plain words, once.</p>
    <ul class="limits">
      <li>Agent names are labels. An agent that lies about its name can approve itself. The rule stops
      accidents, not cheating.</li>
      <li>The second agent is also a model. It can miss things.</li>
      <li>Two agents cost more tokens than one.</li>
      <li>It is not a sandbox. Your agents keep the permissions you gave them.</li>
      <li>The automatic guards (hooks) exist only in Claude Code, and they do not stop a normal push. In other
      agents the rules are text that the agent reads, and only the board command refuses.</li>
      <li>Every pull request runs the test suite on Linux, and on macOS when GitHub has a free machine. The code has
      paths for Windows, with no test run on record yet.</li>
    </ul>
  </div>
</section>"""

    s_start = f"""
<section id="start">
  {sec_head('start', 'Start')}
  <div class="col">
    <p><b>What it needs:</b> Python 3.9 or newer, git, and Claude Code or another agent that can run commands.
    There is nothing to install. Pick one of three ways.</p>
    <h3 class="sub">Say it to your agent</h3>
    <p class="small">Inside your project, say this. Replace <code>&lt;your goal&gt;</code> with what you want done.</p>
    {copy_box('say-end', 'msg-end', START_SAY, say_label, say_ok)}
    <p class="small"><span class="copy-msg" id="msg-end" role="status" aria-live="polite"></span></p>
    <h3 class="sub">As a Claude Code plugin</h3>
    {copy_box('plug-end', 'msg-plug-end', START_PLUGIN, plug_label, plug_ok)}
    <p class="small"><span class="copy-msg" id="msg-plug-end" role="status" aria-live="polite"></span></p>
  </div>
  <div class="col">
    <h3 class="sub">By hand</h3>
  </div>
  <div class="col col--wide"><pre class="code snug" tabindex="0" role="region" aria-label="Commands to install the harness into a project by hand">{esc(START_HAND)}</pre>{hint()}</div>
  <div class="col">
    <h3 class="sub">What it adds to your project</h3>
    <p>The installer is <code>migrate_project.py</code>; the plugin and the by-hand way both run it. Its preview,
    <code>--dry-run</code>, writes nothing. These are the changes it makes:</p>
    <ul class="limits">
      <li>a <code>.harness/</code> folder: the tools, the task board and the file locks with an empty board and no
      task history, the pages of the console, and an empty folder for saved recipes;</li>
      <li>in <code>.claude/</code>: the agents and two skills;</li>
      <li>hooks in <code>.claude/settings.json</code>, only if the project has no such file. They keep agents off
      each other&rsquo;s files, keep a local log of what your agents run, and refuse commands that destroy work, such
      as <code class="nw">rm -rf</code>, <code class="nw">git reset --hard</code> or a force push. If the project has its own settings
      file, yours stays as it is and the hooks stay off until you add them by hand;</li>
      <li><code>ORCHESTRATION.md</code>, <code>SOCIETY.md</code> and <code>USAGE.md</code> at the root;</li>
      <li>three lines at the end of <code>CLAUDE.md</code>, between two markers, that load
      <code>.harness/harness-rules.md</code>. Claude Code reads that file, and the four work rules are at the top of it.
      The file is created if it is missing;</li>
      <li>a block with the same four work rules at the end of <code>AGENTS.md</code>, between the same two markers. Codex and
      Antigravity read that file when a session starts. If <code>CLAUDE.md</code> and <code>AGENTS.md</code> are
      one file, it gets one block, with the line that loads the rules file;</li>
      <li>three lines at the end of <code>GEMINI.md</code> that load <code>AGENTS.md</code>, only if the project
      already has a <code>GEMINI.md</code> or a <code>.gemini/</code> folder, or you run Gemini CLI;</li>
      <li>if the project is a git repository, about ten lines in <code>.gitignore</code> for the board&rsquo;s
      runtime files;</li>
      <li>in an empty folder with no git, a local git repository with one first commit that holds only what the
      install added. Nothing is sent anywhere, and <code>--no-git</code> skips it. If the folder already has files
      and no git, no repository is made: the agent asks you once.</li>
    </ul>
    <p>A file with the same name that you already have is left as it is, and the installer says so. Fetching
    the harness the first time needs git and a network connection.</p>
    <h3 class="sub" id="undo">How to undo it</h3>
    <p>There is no uninstall command. Undo it by hand, and delete only what the install added. If you already
    had a file with one of these names, the installer left yours alone and said so: keep it. This is all that it
    can add:</p>
    <ul class="limits">
      <li>the <code>.harness/</code> folder, which holds <code>harness-rules.md</code>;</li>
      <li>the new guide files at the root, and in <code>.claude/</code> the new agents, the new skills
      (<code>harness-status</code> and <code>live-lane</code>) and the new <code>settings.json</code>;</li>
      <li>in <code>CLAUDE.md</code> and <code>AGENTS.md</code>, and in <code>GEMINI.md</code> if it applies, the block from
      <code>BEGIN UNIVERSAL-HARNESS</code> to <code>END UNIVERSAL-HARNESS</code>, and the blank line before it;</li>
      <li>in <code>.gitignore</code>, the lines under the comment <code>Universal Agent Harness</code>;</li>
      <li>if the install also started the git repository, the <code>.git</code> folder is new too. Delete it only if
      you have made no commits of your own: it holds the history of your project.</li>
    </ul>
    <p>In a git repository, commit your work before you install. Then <code>git status</code> lists every file it
    added.</p>
    <h3 class="sub">Watch it work</h3>
    <p>From your project&rsquo;s root, run <code class="cmd">python3 .harness/bin/console.py --open</code>. It serves the
    console on your own machine and nowhere else.</p>
    <p>Did it fail on your machine? <a href="{esc(ISSUE_URL)}" target="_blank" rel="noopener">Open an issue</a>
    with what you ran and what it printed. That helps more than a star.</p>
  </div>
</section>"""

    page = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Serenissima Harness: your agent says it&rsquo;s done, a different agent has to agree</title>
<meta name="description" content="{esc(META_DESCRIPTION)}">
<meta property="og:type" content="website">
<meta property="og:site_name" content="Serenissima Harness">
<meta property="og:title" content="Serenissima Harness">
<meta property="og:description" content="{esc(TAGLINE)} {esc(WHAT_IT_IS)}">
<meta property="og:url" content="{SPACE_URL}">
<meta property="og:image" content="{THUMB_URL}">
<meta property="og:image:type" content="image/png">
<meta property="og:image:width" content="1200">
<meta property="og:image:height" content="630">
<meta property="og:image:alt" content="{esc(THUMB_ALT)}">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="Serenissima Harness">
<meta name="twitter:description" content="{esc(TAGLINE)} Made for Claude Code.">
<meta name="twitter:image" content="{THUMB_URL}">
<meta name="twitter:image:alt" content="{esc(THUMB_ALT)}">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link rel="stylesheet" href="{esc(FONTS_URL)}">
<style>{CSS}</style>
</head>
<body>
{hero}

<main>
{s_caught}
{s_answer}
{s01}
{s02}
{s03}
{s04}
{s06}
{s07}
{s08}
{s09}
{s_limits}
{s_start}
</main>

<footer class="col">
  <p>Source, full spec and evidence trail on
  <a href="{REPO_URL}" target="_blank" rel="noopener">GitHub</a>. MIT
  license, built to be forked: drop it into your own repository and let it evolve under your goals. Reach me
  on <a href="{LINKEDIN_URL}" target="_blank" rel="noopener">LinkedIn</a> or
  <a href="{X_URL}" target="_blank" rel="noopener">X</a>.</p>
</footer>
<div class="tip" id="tip" hidden></div>
<script type="application/json" id="task-data">{tooltip_json}</script>
<script>{SCRIPT}</script>
</body>
</html>
"""
    return page, dict(tasks=n_tasks, done=done, cross=cross, failed=failed, probes=probes, one_in=one_in,
                      gen=gen, accepted=accepted, clis=clis, precedents=prec, weeks=len(weeks),
                      streams=len(streams), states=sts)


# ============================================================================ main
def record_lines():
    """RECORD, checked against the notes of T-002 in the recorded run's board."""
    board = json.loads((RUN_FOLDER / "board.json").read_text(encoding="utf-8"))
    notes = next(t for t in board["tasks"] if t["id"] == "T-002")["notes"]
    for agent, quote in RECORD:
        # a [...] stands for at least one word; everything else must be the whole note
        whole = r"(?:\A|\s).*?\S.*?".join(re.escape(part.strip()) for part in quote.split("[...]"))
        if not any(n["agent"] == agent and re.fullmatch(whole, n["note"].strip(), re.S) for n in notes):
            sys.exit("RECORD: not in the notes of T-002, or a cut is not marked: {}: {}".format(agent, quote))
    return RECORD


def main(argv=None):
    ap = argparse.ArgumentParser(description="Build hf-space/index.html from the reduced snapshots.")
    ap.add_argument("--refresh", action="store_true",
                    help="re-read the live .harness files and rewrite the two data files first")
    args = ap.parse_args(argv)
    if args.refresh:
        bb, st = take_snapshots()
        bb_text, st_text = dump_json(bb), dump_json(st)
    else:
        bb_text = BB_FILE.read_text(encoding="utf-8")
        st_text = ST_FILE.read_text(encoding="utf-8")
        bb, st = json.loads(bb_text), json.loads(st_text)
    page, nums = render(bb, st)
    leak_gate([("data/blackboard.json", bb_text), ("data/state.json", st_text), ("index.html", page)])
    if args.refresh:
        DATA.mkdir(exist_ok=True)
        with open(str(BB_FILE), "w", encoding="utf-8", newline="\n") as fh:
            fh.write(bb_text)
        with open(str(ST_FILE), "w", encoding="utf-8", newline="\n") as fh:
            fh.write(st_text)
    with open(str(INDEX_FILE), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(page)
    RUN_SVG.write_bytes(RUN_SOURCE.read_bytes())
    print("wrote index.html, {} bytes; {}".format(len(page.encode("utf-8")), json.dumps(nums, sort_keys=True)))


if __name__ == "__main__":
    main()
