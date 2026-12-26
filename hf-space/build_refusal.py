#!/usr/bin/env python3
"""Draw hf-space/refusal.svg: the board refusing an agent that tries to approve its own work.

Python 3.9, standard library only. Nothing needs installing.

    python3 hf-space/build_refusal.py              run the board, rewrite hf-space/refusal.svg
    python3 hf-space/build_refusal.py --out FILE   write somewhere else

What it does
  1. Builds a temporary project with .harness/bin/migrate_project.py, the same command a
     newcomer runs.
  2. Runs the REAL .harness/bin/blackboard.py in that project, as two agents called "builder"
     and "checker", on one task: a login page that accepts an empty password.
        builder  closes its own task          -> refused (drawn, moment 1)
        checker  sends it back                -> drawn, moment 2
        builder  fixes it and hands it over   -> really runs, not drawn
        checker  approves                     -> drawn, moment 3
     The claims, the hand-overs and the fix really happen in the script. The comment lines in
     the picture say so.
  3. Takes the text the board printed and draws it as a terminal card.

Two things in the picture are not byte for byte what ran, and nothing else is:
  - The temporary folder is written as ~/my-app wherever the board prints it.
  - Each command is shortened to "blackboard.py ..." (the real one is
    "python3 .harness/bin/blackboard.py ...") and wrapped with a backslash at the end of the
    line. The board's own text is only wrapped at spaces to fit the card, never trimmed.
No line of the picture carries a time or a date (the script checks).

Look: ink card (#1A1814), paper text, ochre prompt, a red for the refusal, a green for the
approval, muted comments. The script computes the WCAG contrast of every text color against the
card and stops under 4.5:1. The text wraps at about 46 characters, so that the card is about 400 px wide: shown 342 px
wide (a phone, on GitHub) no text falls under 11 px on screen, and shown in a 440 px column on a
wide screen it is close to its natural size. The script checks both. Height follows the content.

Motion: the three moments appear one after another in about 6 seconds, once, in CSS inside
the SVG. With no animation support, or with reduced motion, the finished picture shows. No
script, no font file, no link.

The build is deterministic: two runs give the same bytes. Before anything is written, the leak
gate runs operator_desk.scan_text over the result, as build_page.py does, plus a check for a few
path prefixes. On a hit it prints where (never the match) and exits 1 without writing. The
path prefixes are spelled in pieces below, so that this script's own text is clean under the
same scan (operator_desk.scan_text on this file gives nothing).
"""
import argparse
import os
import re
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path
from xml.sax.saxutils import escape

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
OUT = HERE / "refusal.svg"
BIN = REPO / ".harness" / "bin"

# ----------------------------------------------------------------------------- tokens
# The page's own colors (build_page.py). The card is INK, the text is PAPER. The refusal,
# the send-back and the approval use light steps of oxblood, ochre and forest, because the
# page values themselves are too dark to read on ink.
CARD, CARD_EDGE = "#1A1814", "#3C3833"
PAPER = "#F4EFE6"      # commands
MUTED = "#A39C90"      # comment lines
OCHRE = "#D9A05B"      # the prompt, and the send-back
RED = "#F08A7E"        # refused
GREEN = "#86C5A0"      # approved
TEXT_COLORS = {"paper": PAPER, "muted": MUTED, "ochre": OCHRE, "red": RED, "green": GREEN}

# ----------------------------------------------------------------------------- layout
FONT = "ui-monospace, SFMono-Regular, Menlo, Consolas, 'Liberation Mono', 'Courier New', monospace"
FS = 13.0                  # px in the picture
ADV = 0.602                # width of one character, in em (Menlo, DejaVu; Courier is 0.600)
LH = 19.0                  # line height
WRAP = 46                  # characters per line, the card is built from this
PAD_X, PAD_TOP, PAD_BOTTOM = 20.0, 24.0, 22.0
GAP = 13.0                 # empty space between two moments
MIN_PX_AT_PHONE = 11.0     # smallest text on screen when the picture is 342 px wide
PHONE_WIDTH = 342.0        # a phone, on GitHub
COLUMN_WIDTH = 440         # a column on a wide screen: the natural width must fit in it
MIN_NATURAL_WIDTH = 380    # and not be so narrow that the column shows it upscaled

# What a drawn line must not carry: a clock time or a date.
TIME_RX = re.compile(r"\d{1,2}:\d{2}|\d{4}-\d{2}-\d{2}|\bexpires\b|\blease\b", re.I)
_S = "/"
PATH_FRAGMENTS = tuple(_S.join(("",) + parts) for parts in (
    ("Users", ""), ("home", ""), ("private", ""), ("var", "folders"), ("tmp", "")))
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")

DESC = ("A terminal. First, an agent called builder runs blackboard.py update T-001 with status "
        "done, to close its own task, and the board refuses: the agent that did the work cannot "
        "approve it, a different agent must. Then an agent called checker finds that the login "
        "page accepts an empty password and sends the task back. builder fixes it and hands it "
        "over again, and checker approves it: the board accepts done from checker.")
SHORT = "refused: the agent that did the work cannot approve it"
TITLE = SHORT

COMMENTS = (
    "# builder says T-001 (a login page) is done",
    "# checker finds a hole and sends it back",
    "# fixed, handed over again; checker approves",
)
# The notes of the two drawn commands are short, so that a command fits in a few lines.
NOTE_SENT_BACK = "sent back: empty password gets in"
NOTE_APPROVED = "an empty password is refused now"


# ----------------------------------------------------------------------------- the real run
def run_board(project, *args, expect_ok):
    """Run the board of the temporary project. Returns the text it printed (stdout + stderr)."""
    env = dict(os.environ)
    for k in list(env):
        if k.startswith("HARNESS"):
            del env[k]
    p = subprocess.run([sys.executable, str(project / ".harness" / "bin" / "blackboard.py")] + list(args),
                       cwd=str(project), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       universal_newlines=True, timeout=120)
    if (p.returncode == 0) != expect_ok:
        sys.exit("unexpected exit code {} from blackboard.py {}:\n{}".format(p.returncode, " ".join(args), p.stdout))
    return p.stdout


def real_run():
    """Return [(argv shown, output text)] for the three drawn moments, from a real run."""
    with tempfile.TemporaryDirectory(prefix="refusal-") as tmp:
        project = Path(tmp).resolve() / "my-app"
        project.mkdir()
        mig = subprocess.run([sys.executable, str(BIN / "migrate_project.py"), str(project)],
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True,
                             timeout=300)
        if mig.returncode != 0:
            sys.exit("migrate_project.py failed:\n" + mig.stdout)

        def b(*args, ok=True):
            return run_board(project, *args, expect_ok=ok)

        # The setup, not drawn.
        b("add-task", "--agent", "planner", "--id", "T-001", "--title", "A login page",
          "--description", "A login page. It must refuse a wrong password and an empty one.",
          "--role", "worker", "--file", "login.py")
        b("claim", "T-001", "--agent", "builder")
        b("update", "T-001", "--status", "in_progress", "--agent", "builder",
          "--note", "plan: a login page, one function")
        (project / "login.py").write_text("def login(user, password):\n    return True\n")
        note = project / "note.txt"
        note.write_text("login.py written. Any password gets in.\n")
        b("handoff", "T-001", "--to-role", "verifier", "--agent", "builder", "--note-file", str(note))

        moments = []
        # Moment 1: the one who did the work tries to close its own task.
        out1 = b("update", "T-001", "--status", "done", "--agent", "builder", ok=False)
        moments.append((["update", "T-001", "--status", "done", "--agent", "builder"], out1))
        # Moment 2: a different agent finds the hole and sends it back.
        b("claim", "T-001", "--agent", "checker")
        out2 = b("update", "T-001", "--status", "open", "--agent", "checker",
                 "--note", NOTE_SENT_BACK)
        moments.append((["update", "T-001", "--status", "open", "--agent", "checker",
                         "--note", NOTE_SENT_BACK], out2))
        # The fix, not drawn.
        b("claim", "T-001", "--agent", "builder")
        (project / "login.py").write_text("def login(user, password):\n    return bool(password)\n")
        note.write_text("login.py now refuses an empty password.\n")
        b("handoff", "T-001", "--to-role", "verifier", "--agent", "builder", "--note-file", str(note))
        b("claim", "T-001", "--agent", "checker")
        # Moment 3: the different agent approves.
        out3 = b("update", "T-001", "--status", "done", "--agent", "checker",
                 "--note", NOTE_APPROVED)
        moments.append((["update", "T-001", "--status", "done", "--agent", "checker",
                         "--note", NOTE_APPROVED], out3))

        # Write the temporary folder as ~/my-app, in every spelling the board may use.
        spellings = {str(project), os.path.realpath(str(project))}
        if str(project).startswith("/private/"):
            spellings.add(str(project)[len("/private"):])
        fixed = []
        for argv, out in moments:
            for s in sorted(spellings, key=len, reverse=True):
                out = out.replace(s, "~/my-app")
            fixed.append((argv, out))
        return fixed


# ----------------------------------------------------------------------------- text to lines
def wrap_command(argv):
    """The command, shortened to blackboard.py, wrapped at the flags with a trailing backslash."""
    units, cur = ["blackboard.py " + argv[0] + " " + argv[1]], None
    for a in argv[2:]:
        if a.startswith("--"):
            cur = [a]
            units.append(cur)
        else:
            cur.append('"{}"'.format(a) if " " in a else a)
    units = [u if isinstance(u, str) else " ".join(u) for u in units]
    lines, line = [], "$ " + units[0]
    for u in units[1:]:
        if len(line) + 1 + len(u) + 2 <= WRAP:     # room for " \"
            line += " " + u
        else:
            lines.append(line + " \\")
            line = "    " + u
    lines.append(line)
    return lines


def wrap_comment(text):
    """A comment line, wrapped at spaces; a continuation starts with "# " too."""
    words = text[2:]
    return ["# " + ln for ln in textwrap.wrap(words, WRAP - 2, break_long_words=False,
                                              break_on_hyphens=False)]


def wrap_output(text):
    """The board's own words, wrapped at spaces. Every word is kept, in order."""
    out = []
    for para in text.strip("\n").split("\n"):
        out += textwrap.wrap(para, WRAP, break_long_words=False, break_on_hyphens=False) or [""]
    return out


def contrast(fg, bg):
    def lum(h):
        h = h.lstrip("#")
        c = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
        c = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
        return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
    a, b = sorted((lum(fg), lum(bg)), reverse=True)
    return (a + 0.05) / (b + 0.05)


# ----------------------------------------------------------------------------- the picture
def build_svg(moments):
    # Rows per moment: (kind, text, color). kind: comment | cmd | out.
    blocks = []
    for (argv, out), comment, color in zip(moments, COMMENTS, (RED, OCHRE, GREEN)):
        rows = [("comment", ln, MUTED) for ln in wrap_comment(comment)]
        rows += [("cmd", ln, PAPER) for ln in wrap_command(argv)]
        rows += [("out", ln, color) for ln in wrap_output(out)]
        blocks.append(rows)

    longest = max(len(t) for rows in blocks for _, t, _ in rows)
    assert longest <= WRAP, "a line is longer than the card"
    width = int(round(longest * ADV * FS + 2 * PAD_X))
    px_phone = PHONE_WIDTH / width * FS
    assert px_phone >= MIN_PX_AT_PHONE, "text would be {:.2f} px at {:g} px wide".format(px_phone, PHONE_WIDTH)
    assert MIN_NATURAL_WIDTH <= width <= COLUMN_WIDTH, "the card is {} px wide, not for a {} px column".format(
        width, COLUMN_WIDTH)

    # The text the picture shows must be free of times and dates.
    for rows in blocks:
        for _, t, _ in rows:
            assert not TIME_RX.search(t), "a drawn line carries a time"

    # Contrast, computed.
    ratios = {n: contrast(c, CARD) for n, c in TEXT_COLORS.items()}
    for n, r in ratios.items():
        assert r >= 4.5, "{} is {:.2f}:1 on the card".format(n, r)

    # Timing: the three moments start at 0, 2.1 and 4.2 s; inside one, comment, command, output.
    starts = (0.0, 2.1, 4.2)
    y = PAD_TOP
    body = []
    for i, rows in enumerate(blocks):
        g = ['<g class="m{}">'.format(i + 1)]
        for kind, text, color in rows:
            base = y + FS
            cls = {"comment": "c", "cmd": "k", "out": "o"}[kind]
            if kind == "cmd" and text.startswith("$ "):
                inner = '<tspan fill="{}">$</tspan><tspan fill="{}"> {}</tspan>'.format(
                    OCHRE, color, escape(text[2:]))
            else:
                inner = '<tspan fill="{}">{}</tspan>'.format(color, escape(text))
            g.append('<text class="{}" x="{:g}" y="{:.1f}" xml:space="preserve">{}</text>'.format(
                cls, PAD_X, base, inner))
            y += LH
        g.append("</g>")
        body.append("\n".join(g))
        y += GAP
    height = int(round(y - GAP + PAD_BOTTOM))

    css = [
        "text{{font-family:{};font-size:{:g}px;white-space:pre}}".format(FONT, FS),
        # Only the moving part sits in the media query: with no animation support, or with
        # reduced motion, the finished picture is all there is.
        "@media (prefers-reduced-motion:no-preference){",
        ".c,.k,.o{animation:in .5s ease-out backwards}",
    ]
    for i, s in enumerate(starts):
        m = ".m{}".format(i + 1)
        css.append("{} .c{{animation-delay:{:.2f}s}}".format(m, s))
        css.append("{} .k{{animation-delay:{:.2f}s}}".format(m, s + 0.55))
        css.append("{} .o{{animation-delay:{:.2f}s}}".format(m, s + 1.25))
    css += ["@keyframes in{from{opacity:0}to{opacity:1}}", "}"]

    svg = "\n".join([
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" '
        'role="img" aria-labelledby="t d">'.format(w=width, h=height),
        '<title id="t">{}</title>'.format(escape(TITLE)),
        '<desc id="d">{}</desc>'.format(escape(DESC)),
        "<style>{}</style>".format("\n".join(css)),
        '<rect x="0.5" y="0.5" width="{}" height="{}" fill="{}" stroke="{}"/>'.format(
            width - 1, height - 1, CARD, CARD_EDGE),
        "\n".join(body),
        "</svg>",
        "",
    ])
    return svg, {"width": width, "height": height, "px_phone": px_phone, "ratios": ratios,
                 "longest": longest}


# ----------------------------------------------------------------------------- leak gate
def leak_gate(text, where):
    sys.path.insert(0, str(BIN))
    try:
        import operator_desk
    except Exception:
        print("leak gate unavailable: cannot import operator_desk from .harness/bin; nothing written")
        sys.exit(1)
    hits = list(operator_desk.scan_text(text, where))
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


def main():
    ap = argparse.ArgumentParser(description="Draw hf-space/refusal.svg from a real run of the board.")
    ap.add_argument("--out", default=str(OUT), help="where to write the SVG (default hf-space/refusal.svg)")
    args = ap.parse_args()
    svg, info = build_svg(real_run())
    leak_gate(svg, "refusal.svg")
    Path(args.out).write_text(svg, encoding="utf-8")
    print("wrote {} ({}x{}, {} chars wide at most, {:.1f} px text at {:g} px wide)".format(
        args.out, info["width"], info["height"], info["longest"], info["px_phone"], PHONE_WIDTH))
    print("contrast on the card: " + ", ".join(
        "{} {:.1f}:1".format(n, r) for n, r in sorted(info["ratios"].items())))


if __name__ == "__main__":
    main()
