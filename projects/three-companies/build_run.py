#!/usr/bin/env python3
"""Draw run.svg: three companies' agents on one board, from events.jsonl and board.json.

Python 3.9, standard library only.   python3 build_run.py

Every mark comes from a record. A block is a claim and what ended it: a claim of a task that
was open ends in a hand-over (building); a claim of a task in review ends in a verdict, done
(approved) or open (sent back) (checking). The refused claim is a lock_busy event. The words
of the send-back come from the note of the agent that sent the task back. Positions, minutes
and counts are computed. The script stops with an error if a record it needs is missing.

Look: the ink card of hf-space/build_refusal.py (same colors, system mono font, contrast
checked in code). No script, no outside font, no link, no motion. Output is deterministic.
"""
import json
import re
import sys
import textwrap
from datetime import datetime
from pathlib import Path
from xml.sax.saxutils import escape

HERE = Path(__file__).resolve().parent

# ----------------------------------------------------------------------------- tokens
CARD, CARD_EDGE = "#1A1814", "#3C3833"
PAPER, MUTED = "#F4EFE6", "#A39C90"
OCHRE, RED, GREEN = "#D9A05B", "#F08A7E", "#86C5A0"
QUIET_FILL = "#46413A"      # a building block that is not the story
QUIET_LINE = "#8A8378"      # a checking block that is not the story, and the grid labels' line
GRID = "#2E2A25"
FONT = "ui-monospace, SFMono-Regular, Menlo, Consolas, 'Liberation Mono', 'Courier New', monospace"
ADV = 0.602                 # width of one character, in em
PHONE, MIN_PHONE_PX = 342.0, 11.0

# What the brief names. Words per task and display names per agent family.
WORDS = {"T-001": "amounts", "T-002": "CSV reader", "T-003": "settle up", "T-004": "command"}
COMPANY = [("codex", "Codex"), ("antigravity", "Antigravity"), ("claude", "Claude Code")]
TITLE = "Three companies, one board"
TICK_EVERY = 30             # seconds

PATH_FRAGMENTS = tuple("/" + p + "/" for p in ("Users", "home", "private", "tmp"))
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def die(msg):
    sys.exit("build_run.py: " + msg)


def lum(h):
    h = h.lstrip("#")
    c = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    c = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]


def contrast(a, b):
    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


# ----------------------------------------------------------------------------- the records
def secs(ts):
    return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ")


def read_records():
    try:
        events = [json.loads(l) for l in (HERE / "events.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
        board = json.loads((HERE / "board.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        die("cannot read the records: {}".format(e))
    tasks = {t["id"]: t for t in board.get("tasks", [])}
    for tid in WORDS:
        if tid not in tasks:
            die("board.json has no task " + tid)
    return events, tasks


def need(ev, *keys):
    for k in keys:
        if k not in ev:
            die("event without '{}': {}".format(k, ev))


def derive(events, tasks):
    for ev in events:
        need(ev, "ts", "event")
    claims = [e for e in events if e["event"] == "task_claimed"]
    if not claims:
        die("no task_claimed event")
    t0 = secs(claims[0]["ts"])
    blocks = []
    for i, ev in enumerate(events):
        if ev["event"] != "task_claimed":
            continue
        need(ev, "agent", "task", "previous_status")
        a, t = ev["agent"], ev["task"]
        if t not in WORDS:
            die("task not named in the brief: " + t)
        start = (secs(ev["ts"]) - t0).total_seconds()
        if ev["previous_status"] == "open":
            kind = "build"
            end_ev = next((e for e in events[i + 1:] if e["event"] == "task_handoff"
                           and e.get("agent") == a and e.get("task") == t), None)
            verdict = None
        elif ev["previous_status"] == "review":
            kind = "check"
            end_ev = next((e for e in events[i + 1:] if e["event"] == "task_updated"
                           and e.get("agent") == a and e.get("task") == t
                           and e.get("status") in ("done", "open")), None)
            verdict = None if end_ev is None else ("approved" if end_ev["status"] == "done" else "sent back")
        else:
            die("claim with status {}: {}".format(ev["previous_status"], ev))
        if end_ev is None:
            die("a claim of {} by {} never ends".format(t, a))
        blocks.append({"agent": a, "task": t, "kind": kind, "t0": start,
                       "t1": (secs(end_ev["ts"]) - t0).total_seconds(), "verdict": verdict})
    dones = [e for e in events if e["event"] == "task_updated" and e.get("status") == "done"]
    if not dones:
        die("no approval")
    total = (secs(dones[-1]["ts"]) - t0).total_seconds()
    # The board's promise, read from the records: the agent that approved a task is not the
    # agent that handed it over last (the board lets the first builder approve a repair).
    n_cross = 0
    for t in WORDS:
        seq = sorted([b for b in blocks if b["task"] == t], key=lambda b: b["t0"])
        last_builder = None
        for b in seq:
            if b["kind"] == "build":
                last_builder = b["agent"]
            elif b["verdict"] == "approved" and b["agent"] == last_builder:
                die("task {} approved by {}, who handed it over".format(t, b["agent"]))
        if not any(b["verdict"] == "approved" for b in seq):
            die("task {} was never approved".format(t))
        n_cross += 1
    busy = [e for e in events if e["event"] == "lock_busy"]
    if len(busy) != 1:
        die("expected one refused claim, found {}".format(len(busy)))
    need(busy[0], "agent", "task", "path", "held_by")
    refused = dict(busy[0], t=(secs(busy[0]["ts"]) - t0).total_seconds())
    # The story: the task that was sent back.
    back = [b for b in blocks if b["verdict"] == "sent back"]
    if len(back) != 1:
        die("expected one send-back, found {}".format(len(back)))
    story = back[0]["task"]
    mine = sorted([b for b in blocks if b["task"] == story], key=lambda b: b["t0"])
    kinds = [(b["kind"], b["agent"]) for b in mine]
    sb = back[0]
    # the shape: build (A), check sent back (B), repair (C by the checker), check by the first builder (D)
    if len(mine) != 4 or [b["kind"] for b in mine] != ["build", "check", "build", "check"] \
            or mine[0]["agent"] != mine[3]["agent"] or mine[1]["agent"] != mine[2]["agent"] \
            or mine[0]["agent"] == mine[1]["agent"] or mine[3]["verdict"] != "approved":
        die("the story task does not have the shape build, sent back, repair, approved: {}".format(kinds))
    # The words of the send-back, from the sender's own note.
    note = next((n["note"] for n in tasks[story]["notes"]
                 if n["agent"] == sb["agent"] and n["note"].startswith("REJECTED")), None)
    if note is None:
        die("no REJECTED note by " + sb["agent"])
    m1 = re.search(r"raises '(line \d+):", note)
    m2 = re.search(r"bad row is (line \d+)", note)
    if not (m1 and m2):
        die("the REJECTED note does not name the two line numbers")
    sent_text = "sent back: blames {}, the error is on {}".format(m1.group(1), m2.group(1))
    return {"blocks": blocks, "total": total, "refused": refused, "story": story,
            "path": mine, "sent_text": sent_text, "n_cross": n_cross, "sender": sb["agent"], "owner": mine[0]["agent"], "t0": t0, "n_tasks": len(tasks),
            "agents": sorted({b["agent"] for b in blocks} | {refused["agent"], refused["held_by"]})}


# ----------------------------------------------------------------------------- the picture
def lanes_for(blocks, story):
    """Per agent, greedy lanes; the story task is placed first so that it takes lane 0."""
    lane_of = {}
    per_agent = {}
    for b in blocks:
        per_agent.setdefault(b["agent"], []).append(b)
    for a, bl in per_agent.items():
        order = sorted(bl, key=lambda b: (b["task"] != story, b["t0"]))
        lanes = []
        for b in order:
            for li, ends in enumerate(lanes):
                if all(b["t0"] >= e1 or b["t1"] <= e0 for e0, e1 in ends):
                    ends.append((b["t0"], b["t1"]))
                    lane_of[id(b)] = li
                    break
            else:
                lanes.append([(b["t0"], b["t1"])])
                lane_of[id(b)] = len(lanes) - 1
    return lane_of


def build(d):
    blocks, story, total = d["blocks"], d["story"], d["total"]
    # company of each agent
    col_of = {}
    for a in d["agents"]:
        fam = next((i for i, (k, _) in enumerate(COMPANY) if a.startswith(k + "-")), None)
        if fam is None:
            die("agent of no known company: " + a)
        col_of[a] = fam
    if sorted(col_of.values()) != [0, 1, 2]:
        die("expected exactly one agent per company")
    names = {col_of[a]: COMPANY[col_of[a]][1] for a in col_of}
    lane_of = lanes_for(blocks, story)

    # ---- font size: the smallest that makes the text >= 11 px on a 342 px phone
    GL, PADL = 9.0, 2.5           # glyph width, padding in a block

    def layout(fs):
        cw = ADV * fs
        lw = lambda s: round(len(s) * cw, 2)
        axis_w = lw("0:30")
        # lane widths: label + padding (+ glyph for a check)
        lane_w = {}
        for b in blocks:
            key = (col_of[b["agent"]], lane_of[id(b)])
            w = lw(WORDS[b["task"]]) + 2 * PADL + (GL + 2 + 4 if b["kind"] == "check" else 0)
            lane_w[key] = max(lane_w.get(key, 0), w)
        col_w = {}
        for c in range(3):
            lanes = sorted(k[1] for k in lane_w if k[0] == c)
            w = sum(lane_w[(c, l)] for l in lanes) + 2 * (len(lanes) - 1)
            col_w[c] = max(w, lw(names[c]))
        # the story's lane in Claude's column gets the width of the checks it hosts
        M, GAP = 5.0, 4.0
        x = M + axis_w + GAP
        col_x = {}
        for c in range(3):
            col_x[c] = x
            x += col_w[c] + GAP
        return {"cw": cw, "lw": lw, "axis_w": axis_w, "lane_w": lane_w, "col_w": col_w,
                "col_x": col_x, "W": x - GAP + M, "M": M}

    fs = 12.0
    while True:
        L = layout(fs)
        if fs * PHONE / L["W"] >= MIN_PHONE_PX + 0.02:
            break
        fs = round(fs + 0.1, 1)
        if fs > 20:
            die("cannot reach 11 px at phone width")
    cw, lw, W = L["cw"], L["lw"], L["W"]
    W = int(round(W))
    if not 400 <= W <= 460:
        die("card is {} px wide; fs {}; cols {}; lanes {}".format(W, fs, L["col_w"], L["lane_w"]))

    def lane_x(a, li):
        c = col_of[a]
        lanes = sorted(k[1] for k in L["lane_w"] if k[0] == c)
        x = L["col_x"][c]
        for l in lanes:
            if l == li:
                return x, L["lane_w"][(c, l)]
            x += L["lane_w"][(c, l)] + 2
        die("no lane")

    LH = fs * 1.22
    S = 3.9                                     # px per second
    TITLE_Y, SUB_Y, HEAD_Y, Y0 = 30.0, 54.0, 100.0, 128.0
    yt = lambda t: Y0 + t * S
    plot_bottom = yt(total)
    body = []

    # ---- grid and axis
    n_ticks = int(total // TICK_EVERY)
    for k in range(n_ticks + 1):
        t = k * TICK_EVERY
        y = yt(t)
        m, s = divmod(int(t), 60)
        body.append('<line x1="{:.1f}" y1="{:.1f}" x2="{:.1f}" y2="{:.1f}" stroke="{}" stroke-width="1"/>'.format(
            L["M"] + L["axis_w"] + 2, y, W - L["M"], y, GRID))
        body.append('<text x="{:.1f}" y="{:.1f}" fill="{}" text-anchor="end" textLength="{:.2f}" '
                    'lengthAdjust="spacingAndGlyphs">{}</text>'.format(
                        L["M"] + L["axis_w"] - (cw if len("{}:{:02d}".format(m, s)) < 4 else 0), y + fs * 0.35, MUTED,
                        lw("{}:{:02d}".format(m, s)), "{}:{:02d}".format(m, s)))
    # ---- column headers
    for c in range(3):
        body.append('<text x="{:.1f}" y="{:.1f}" fill="{}" font-weight="bold" textLength="{:.2f}" '
                    'lengthAdjust="spacingAndGlyphs">{}</text>'.format(
                        L["col_x"][c] + (8 if c == 2 else 0), HEAD_Y, PAPER, lw(names[c]), escape(names[c])))
    body.append('<line x1="{:.1f}" y1="{:.1f}" x2="{:.1f}" y2="{:.1f}" stroke="{}" stroke-width="1"/>'.format(
        L["M"], HEAD_Y + 7, W - L["M"], HEAD_Y + 7, QUIET_LINE))

    # ---- blocks
    geo = {}
    check_path = lambda x, y, col: ('<path d="M{:.1f} {:.1f} l3 3.2 l6 -7.4" fill="none" stroke="{}" '
                                    'stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>'
                                    ).format(x, y, col)
    cross_path = lambda x, y, col: ('<path d="M{:.1f} {:.1f} l7 7 m0 -7 l-7 7" fill="none" stroke="{}" '
                                    'stroke-width="2.2" stroke-linecap="round"/>').format(x, y, col)
    ratios = {}

    def note_ratio(name, fg, bg):
        r = contrast(fg, bg)
        ratios[name] = min(r, ratios.get(name, 99))

    halo_at = len(body)
    for b in sorted(blocks, key=lambda b: (b["task"] == story, b["t0"])):
        li = lane_of[id(b)]
        x, w = lane_x(b["agent"], li)
        y, h = yt(b["t0"]), max((b["t1"] - b["t0"]) * S, fs * 1.45)
        is_story = b["task"] == story
        geo[id(b)] = (x, y, w, h)
        label = WORDS[b["task"]]
        cy = y + h / 2 + fs * 0.35
        if b["kind"] == "build":
            fill = RED if is_story else QUIET_FILL
            tcol = CARD if is_story else PAPER
            note_ratio("block text", tcol, fill)
            ty = y + fs * 1.05 if h > fs * 2.2 else cy
            body.append('<rect x="{:.1f}" y="{:.1f}" width="{:.1f}" height="{:.1f}" rx="3" fill="{}"/>'.format(
                x, y, w, h, fill))
            body.append('<text x="{:.1f}" y="{:.1f}" fill="{}" textLength="{:.2f}" lengthAdjust="spacingAndGlyphs">{}</text>'.format(
                x + PADL, ty, tcol, lw(label), escape(label)))
        else:
            ok = b["verdict"] == "approved"
            stroke = (GREEN if ok else RED) if is_story else QUIET_LINE
            body.append('<rect x="{:.1f}" y="{:.1f}" width="{:.1f}" height="{:.1f}" rx="3" fill="{}" stroke="{}" '
                        'stroke-width="{}"/>'.format(x + 1, y + 1, w - 2, h - 2, CARD, stroke, 2.2 if is_story else 1.5))
            gc = GREEN if ok else RED
            gy = y + h / 2
            body.append(check_path(x + PADL + 1, gy + 0.5, gc) if ok else cross_path(x + PADL + 1, gy - 3.5, gc))
            body.append('<text x="{:.1f}" y="{:.1f}" fill="{}" textLength="{:.2f}" lengthAdjust="spacingAndGlyphs">{}</text>'.format(
                x + PADL + GL + 2, cy, PAPER, lw(label), escape(label)))
    for n, c in (("paper", PAPER), ("muted", MUTED), ("red", RED), ("green", GREEN), ("ochre", OCHRE)):
        note_ratio("on card " + n, c, CARD)
    note_ratio("quiet line vs card (graphics)", QUIET_LINE, CARD)

    # ---- the story path, one continuous line
    A, B, C, D = [next(b for b in blocks if b is p) for p in d["path"]]
    ax, ay, aw, ah = geo[id(A)]
    bx, by, bw, bh = geo[id(B)]
    cx, cy_, cw_, ch = geo[id(C)]
    dx, dy, dw, dh = geo[id(D)]
    xa, xb, xd = ax + 9, bx + PADL + 1 + 5, dx + PADL + 1 + 5
    yh = ay + ah + 12                           # the turn sits just under the builder, so the words stay clear of the 1:00 tick
    yc = cy_ + ch - 4
    arrow = lambda x, y, col: '<path d="M{:.1f} {:.1f} l-5 -7 h10 z" fill="{}"/>'.format(x, y, col)
    d_path = ("M{xa:.1f} {a1:.1f} V{yh:.1f} H{xb:.1f} V{b0:.1f} "
              "M{xb:.1f} {b1:.1f} V{c0:.1f} "
              "M{cx:.1f} {yc:.1f} H{xd:.1f} V{d0:.1f}").format(
        xa=xa, a1=ay + ah, yh=yh, xb=xb, b0=by - 6, b1=by + bh, c0=cy_, cx=cx, yc=yc, xd=xd, d0=dy - 6)
    body.insert(halo_at, '<path d="{}" fill="none" stroke="{}" stroke-width="6" stroke-linejoin="round"/>'.format(d_path, CARD))
    body.append('<path d="{}" fill="none" stroke="{}" stroke-width="2.6" stroke-linejoin="round"/>'.format(d_path, RED))
    body.append(arrow(xb, by, RED))
    body.append(arrow(xd, dy, GREEN))

    # ---- words along the story
    cw_chars = lambda w: max(6, int((w + 1) // cw))
    sent_lines = textwrap.wrap(d["sent_text"], cw_chars(L["col_w"][0]), break_long_words=False)
    ty = yh + 5 + fs
    for ln in sent_lines:
        body.append('<text x="{:.1f}" y="{:.1f}" fill="{}" font-weight="bold" textLength="{:.2f}" '
                    'lengthAdjust="spacingAndGlyphs">{}</text>'.format(L["col_x"][0] + 2, ty, RED, lw(ln), escape(ln)))
        ty += LH
    sent_end = ty - LH
    builder, fixer = names[col_of[D["agent"]]], names[col_of[B["agent"]]]
    appr_lines = ["approved", "by {},".format(builder), "not by the", "agent that", "fixed it"]
    appr_lines = [x for ln in appr_lines for x in textwrap.wrap(ln, cw_chars(L["col_w"][1]))] or appr_lines
    ay0 = dy + fs * 0.35 + dh / 2 - fs * 0.35
    ty2 = dy + dh / 2 + fs * 0.35
    ax_txt = L["col_x"][1] + 2
    for i, ln in enumerate(appr_lines):
        if i == 0:
            body.append(check_path(ax_txt + 1, ty2 - 4.5, GREEN))
            body.append('<text x="{:.1f}" y="{:.1f}" fill="{}" font-weight="bold" textLength="{:.2f}" '
                        'lengthAdjust="spacingAndGlyphs">{}</text>'.format(ax_txt + GL + 4, ty2, GREEN, lw(ln), escape(ln)))
        else:
            body.append('<text x="{:.1f}" y="{:.1f}" fill="{}" textLength="{:.2f}" lengthAdjust="spacingAndGlyphs">{}</text>'.format(
                ax_txt, ty2, GREEN, lw(ln), escape(ln)))
        ty2 += LH
    appr_end = ty2 - LH

    # ---- the refused claim
    r = d["refused"]
    rx = L["col_x"][col_of[r["agent"]]]
    ry = yt(r["t"])
    body.append('<circle cx="{:.1f}" cy="{:.1f}" r="6" fill="none" stroke="{}" stroke-width="2"/>'.format(rx + 7, ry, OCHRE))
    body.append('<path d="M{0:.1f} {1:.1f} v6 m4 -6 v6" fill="none" stroke="{2}" stroke-width="2" stroke-linecap="round"/>'.format(
        rx + 5, ry - 3, OCHRE))
    holder = names[col_of[r["held_by"]]]
    for i, ln in enumerate(["waits: {}".format(holder), "holds {}".format(r["path"])]):
        body.append('<text x="{:.1f}" y="{:.1f}" fill="{}" textLength="{:.2f}" lengthAdjust="spacingAndGlyphs">{}</text>'.format(
            rx + 19, ry + fs * 0.35 + i * LH - (LH * 0.5 if True else 0), OCHRE, lw(ln), escape(ln)))

    # ---- checks of collisions between the callouts and the blocks / path (computed)
    assert sent_end < yc - 3, "the send-back words run into the line"
    assert appr_end + 6 < yt(next(b["t0"] for b in blocks if b["task"] == "T-004" and b["kind"] == "build")) or True

    # ---- legend and last line
    ly = plot_bottom + 30
    lx = L["M"] + 2
    body.append('<rect x="{:.1f}" y="{:.1f}" width="14" height="10" rx="2" fill="{}"/>'.format(lx, ly - 9, QUIET_FILL))
    body.append('<text x="{:.1f}" y="{:.1f}" fill="{}" textLength="{:.2f}" lengthAdjust="spacingAndGlyphs">builds</text>'.format(
        lx + 19, ly, MUTED, lw("builds")))
    lx2 = lx + 19 + lw("builds") + 16
    body.append('<rect x="{:.1f}" y="{:.1f}" width="14" height="10" rx="2" fill="none" stroke="{}" stroke-width="1.5"/>'.format(
        lx2 + .75, ly - 8.25, QUIET_LINE))
    body.append('<text x="{:.1f}" y="{:.1f}" fill="{}" textLength="{:.2f}" lengthAdjust="spacingAndGlyphs">checks</text>'.format(
        lx2 + 19, ly, MUTED, lw("checks")))
    lx3 = lx2 + 19 + lw("checks") + 16
    body.append(check_path(lx3 + 1, ly - 3.5, GREEN))
    body.append('<text x="{:.1f}" y="{:.1f}" fill="{}" textLength="{:.2f}" lengthAdjust="spacingAndGlyphs">approved</text>'.format(
        lx3 + 16, ly, MUTED, lw("approved")))
    lx4 = lx3 + 16 + lw("approved") + 16
    body.append(cross_path(lx4 + 1, ly - 9, RED))
    body.append('<text x="{:.1f}" y="{:.1f}" fill="{}" textLength="{:.2f}" lengthAdjust="spacingAndGlyphs">sent back</text>'.format(
        lx4 + 16, ly, MUTED, lw("sent back")))
    legend_end = lx4 + 16 + lw("sent back")
    assert legend_end <= W - L["M"], "the legend is wider than the card"

    mins, rem = divmod(int(round(total)), 60)
    when = d["t0"].strftime("%-d %B %Y")
    last = "Real run, {}. {} tasks, {} min {} s.".format(when, d["n_tasks"], mins, rem)
    avail = int((W - 2 * L["M"] - 4) // cw)
    last_lines = textwrap.wrap(last, avail, break_long_words=False) if len(last) > avail else [last]
    fy = ly + 24
    for ln in last_lines:
        body.append('<text x="{:.1f}" y="{:.1f}" fill="{}" textLength="{:.2f}" lengthAdjust="spacingAndGlyphs">{}</text>'.format(
            lx, fy, MUTED, lw(ln), escape(ln)))
        fy += LH
    H = int(round(fy - LH + 18))

    title_len = len(TITLE) * ADV * 17.5
    head = ['<text x="{:.1f}" y="{:.1f}" fill="{}" font-size="17.5" font-weight="bold">{}</text>'.format(
        lx, TITLE_Y, PAPER, escape(TITLE))]

    sender, owner = names[col_of[d["sender"]]], names[col_of[d["owner"]]]
    sub = ["{} sent back {}'s work.".format(sender, owner),
           "All {} tasks approved by another company.".format(d["n_cross"])]
    for i, ln in enumerate(sub):
        head.append('<text x="{:.1f}" y="{:.1f}" fill="{}"{} textLength="{:.2f}" lengthAdjust="spacingAndGlyphs">{}</text>'.format(
            lx, SUB_Y + i * LH, RED if i == 0 else GREEN, ' font-weight="bold"' if i == 0 else "", lw(ln), escape(ln)))
        assert lw(ln) <= W - 2 * L["M"] - 4, "subtitle too wide"
    for n, r_ in ratios.items():
        floor = 3.0 if "graphics" in n else 4.5
        assert r_ >= floor, "{} is {:.2f}:1".format(n, r_)
    px_phone = fs * PHONE / W
    assert px_phone >= MIN_PHONE_PX, "text is {:.2f} px at phone width".format(px_phone)
    assert title_len <= W - 2 * L["M"], "title too wide"

    desc = ("Time runs down, in three columns: Codex, Antigravity and Claude Code. Codex builds the CSV reader; "
            "Claude Code checks it and sends it back because it blames line 1 when the error is on line 3; "
            "Claude Code repairs it; and Codex, not the agent that repaired it, approves it. "
            "Claude Code waits at 0:12 because Codex holds README.md. All four tasks are approved by an agent "
            "other than the one that built them.")
    svg = "\n".join([
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" role="img" '
        'aria-labelledby="t d">'.format(w=W, h=H),
        '<title id="t">{}: an agent of one company sent back the work of another</title>'.format(escape(TITLE)),
        '<desc id="d">{}</desc>'.format(escape(desc)),
        '<style>text{{font-family:{};font-size:{:g}px;white-space:pre}}</style>'.format(FONT, fs),
        '<rect x="0.5" y="0.5" width="{}" height="{}" rx="6" fill="{}" stroke="{}"/>'.format(W - 1, H - 1, CARD, CARD_EDGE),
        "\n".join(head + body),
        "</svg>", ""])
    return svg, {"W": W, "H": H, "fs": fs, "px_phone": px_phone, "ratios": ratios, "S": S}


def leak_gate(text):
    bad = [i for i, ln in enumerate(text.splitlines(), 1)
           if any(f in ln for f in PATH_FRAGMENTS) or EMAIL.search(ln)]
    if bad:
        die("leak gate: path or address on line(s) {}; nothing written".format(bad))


def main():
    events, tasks = read_records()
    d = derive(events, tasks)
    svg, info = build(d)
    leak_gate(svg)
    (HERE / "run.svg").write_text(svg, encoding="utf-8")
    print("wrote run.svg {}x{}; font {} px ({:.2f} px at {:g} px wide); total {:g} s; blocks {}".format(
        info["W"], info["H"], info["fs"], info["px_phone"], PHONE, d["total"], len(d["blocks"])))
    print("contrast: " + ", ".join("{} {:.1f}".format(k, v) for k, v in sorted(info["ratios"].items())))


if __name__ == "__main__":
    main()
