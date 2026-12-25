#!/usr/bin/env python3
"""close_checks.py - the epic-close report: three read-only checks, one printout.

Ratified 2026-10-21, operator decision 1, option 6b (.harness/operator-rulings-2026-10-21.md):
  (b) Routine checks at every epic close: `attest.py forks`, `warrant.py reconcile`, and
  IMP-6 -- an act with no matching `act_signed` event is anomalous
  (.harness/coordinator-decisions-ruling-round-2.md, D-22). IMP-6 was not built yet; this
  is that build, plus the one command that runs all three and prints one report.

WHY attest.py AND warrant.py ARE CALLED THROUGH THEIR CLI, NOT IMPORTED. Both modules are
under concurrent edit elsewhere in this epic (T-448 and siblings). Importing their
internals here would couple this tool, and its test suite, to whichever half-finished
state they are in at import time. Calling the shipped CLI binds this tool to the public
contract instead, and costs nothing: both commands already print a single JSON blob.

THE IMP-6 CHECK, DEDUPED PER TELEMETRY-PROVENANCE-A. event_stats.py's dedup predicate
(operator decision D-9: two events are identical when they agree on every field except
`ts`) is IMPORTED from event_stats.py, never reimplemented, so this tool cannot drift
from the ratified predicate by having its own slightly-different copy. The count of
act_signed events is reported TWICE -- raw and distinct -- never one alone (M-1), exactly
as event_stats.py reports every other event type. Each act on disk (root/acts/<name>/
<seq>.json, attest.sign_act's own layout) is then matched by (name, seq) against the
DISTINCT set of act_signed identities. An act with no match is listed as anomalous. IMP-6's
own text: "Neither [writing the file directly, or using the tool under a traceable id] is
proof -- the id is self-asserted -- but the forger must pick one of two traceable
behaviours, and the cross-check costs nothing to run." This module IS that cross-check; it
decides nothing about what an anomaly means.

IMP-7, SAID ONCE AND ENFORCED HERE. PR-022 clause 4 is unamended: no weighting, no
gating, no privileges. None of the three checks below changes this tool's exit code --
not a fork, not an orphaned roll row, not an anomalous act. `test_close_checks.py` builds
a scenario with all three present and asserts the command still exits 0, and asserts the
returned/printed payload carries no verdict field (no `ok`, no `passed`, no `clean`
computed BY THIS TOOL -- `clean` inside the embedded `reconcile` payload is `warrant.py`'s
own field, reported verbatim and not read by this tool as a gate).

WAVE-CLOSE (T-515, operator rulings 2026-12-24, cards 13 and 14). `wave-close` prints one
sheet per wave so the operator can answer everything in one line: commits ready, pendings
with their prepared closure, attic candidates with who still names them, and five signals.
It follows the same contract as the other verbs: read-only, exit 0 always, no pass/fail
field, sibling tools called through their CLI. The signals inform; a person decides.

READ-ONLY, ABSOLUTELY. Same verb class as event_stats.py and currency.py: no writes, no
hc.log_event, no lock acquisition, no file this tool did not open for reading.
"""

from __future__ import annotations

import argparse
import ast
import datetime as dt
import json
import pathlib
import re
import shlex
import textwrap
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import harness_common as hc  # noqa: E402 -- stable, read-only use (HARNESS, EVENTS)
import event_stats  # noqa: E402 -- only for the ratified D-9 dedup predicate

import subprocess  # noqa: E402

DEFAULT_ROOT = hc.HARNESS


def resolve_root(flag=None) -> pathlib.Path:
    """Same shape as warrant.resolve_root / attest's --root handling, duplicated here
    (not imported) because both source modules are under concurrent edit right now."""
    if flag:
        return pathlib.Path(flag).expanduser().resolve()
    return DEFAULT_ROOT


# --------------------------------------------------------------- sibling CLI calls

def _run_cli(tool: str, args: list, root: pathlib.Path, bindir=None, with_root=True) -> dict:
    """Run a sibling CLI tool as a subprocess and capture its report, verbatim.

    Never raises and never inspects the exit code for a verdict: `warrant.py reconcile`
    exits 3 when it finds orphans and `attest.py verify` can exit 2 on a refusal -- both
    are THAT tool's own decision about ITS exit code, not a signal this tool gates on
    (IMP-7). The exit code is recorded in the report so a reader can see it; it is never
    branched on here.
    """
    cmd = [sys.executable, str(pathlib.Path(bindir or HERE) / tool),
           *(["--root", str(root)] if with_root else []), *args]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        exit_code, out, err = r.returncode, r.stdout.strip(), r.stderr.strip()
    except Exception as exc:  # a detector must never die silently
        exit_code, out, err = None, "", f"{type(exc).__name__}: {exc}"
    parsed = None
    if out:
        try:
            parsed = json.loads(out)
        except json.JSONDecodeError:
            parsed = None
    return {"cmd": " ".join(cmd), "exit_code": exit_code, "stdout": out,
            "stderr": err, "parsed": parsed}


# ------------------------------------------------------------------------- IMP-6

def _load_acts(root: pathlib.Path) -> tuple:
    """Every act on disk, read directly: root/acts/<name>/<seq>.json, one JSON object
    per file. This mirrors attest.sign_act's own layout but does not import attest.py,
    for the reason given at the top of this file."""
    acts_dir = pathlib.Path(root) / "acts"
    acts, unparseable = [], 0
    if not acts_dir.exists():
        return acts, unparseable
    for name_dir in sorted(p for p in acts_dir.iterdir() if p.is_dir()):
        for path in sorted(name_dir.glob("*.json")):
            try:
                act = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                unparseable += 1
                continue
            if not isinstance(act, dict):
                unparseable += 1
                continue
            act = dict(act)
            act["_path"] = str(path)
            act.setdefault("name", name_dir.name)
            acts.append(act)
    return acts, unparseable


def _signed_event_keys(events_path: pathlib.Path) -> tuple:
    """The (name, seq) pairs act_signed events certify, deduplicated per D-9
    (event_stats.identity), plus the raw/distinct counts M-1 requires printed together.
    """
    rows, bad = event_stats.load(events_path)
    signed_raw = [e for e in rows if e.get("event") == "act_signed"]

    seen, distinct_events = set(), []
    for e in signed_raw:
        ident = event_stats.identity(e)
        if ident not in seen:
            seen.add(ident)
            distinct_events.append(e)

    keys = {(e.get("name"), e.get("seq")) for e in distinct_events}
    counts = {
        "raw": len(signed_raw),
        "distinct": len(distinct_events),
        "replay_factor": (round(len(signed_raw) / len(distinct_events), 2)
                          if distinct_events else None),
        "lines_unparseable": bad,
        "dedup_rule": event_stats.DEDUP_RULE,
        "source": str(events_path),
    }
    return keys, counts


def imp6_check(root, events_path=None) -> dict:
    """IMP-6: an act with no corresponding act_signed event is anomalous.

    Computes and reports ONLY (IMP-7). The returned dict carries no pass/fail field by
    design -- `test_close_checks.py` asserts that directly, via the key set, so a future
    edit that adds one fails the test rather than failing silently.
    """
    root = pathlib.Path(root)
    events_path = (pathlib.Path(events_path) if events_path
                   else root / "logs" / "events.jsonl")
    acts, unparseable_acts = _load_acts(root)
    signed_keys, event_counts = _signed_event_keys(events_path)

    matched, anomalous = [], []
    for act in acts:
        key = (act.get("name"), act.get("seq"))
        row = {"name": act.get("name"), "seq": act.get("seq"), "kind": act.get("kind"),
               "task": act.get("task"), "path": act.get("_path")}
        (matched if key in signed_keys else anomalous).append(row)

    return {
        "authority": "IMP-6, coordinator-decisions-ruling-round-2.md D-22",
        "acts_total": len(acts),
        "acts_unparseable": unparseable_acts,
        "acts_matched": len(matched),
        "acts_anomalous": anomalous,
        "act_signed_events": event_counts,
        "dedup_predicate_source": "event_stats.py identity() (D-9, TELEMETRY-PROVENANCE-A)",
    }


# --------------------------------------------------------------------- epic-close

def epic_close(root, events_path=None) -> dict:
    """The one command the coordinator runs at every epic close (option 6b).

    Runs attest.py forks, warrant.py reconcile and the IMP-6 check, and returns ONE
    report dict. Nothing here is a verdict (IMP-7, PR-022 clause 4): the dict carries
    the three sub-reports verbatim, plus a note saying so, and no field this tool
    computed itself decides pass or fail.
    """
    root = pathlib.Path(root)
    forks = _run_cli("attest.py", ["forks"], root)
    reconcile = _run_cli("warrant.py", ["reconcile"], root)
    imp6 = imp6_check(root, events_path)
    return {
        "report": "epic-close checks (option 6b, ratified 2026-10-21)",
        "IMP_7": "computed and reported only; nothing here gates, weighs or grants a "
                 "privilege (PR-022 clause 4)",
        "forks": forks,
        "reconcile": reconcile,
        "imp6": imp6,
    }


# ------------------------------------------------------------------- wave-close

IDLE_DAYS = 60
OLD_DAYS = 30
LIST_CAP = 20
TS_FMT = "%Y-%m-%dT%H:%M:%SZ"
# A file that names a tool HOLDS it (it stays in bin/), with these exceptions only. They are
# state and history, not specifications, and they name every tool they ever mentioned:
#   - everything under tasks/ and logs/ in the harness root;
#   - blackboard.json, plan.md and state.json directly in the harness root (not elsewhere).
# Specifications, rulings, precedents, design files and dated files all HOLD a tool.
# .harness/attic/README.md states the same rule.
_DATED_DIRS = ("tasks", "logs")
_DATED_NAMES = {"blackboard.json", "plan.md", "state.json"}
_HOOK_FILES = (".claude/settings.json", ".codex/hooks.json")
_WRAPPERS = {"env", "nice", "time", "command", "exec", "sudo", "nohup", "timeout", "caffeinate"}
_OPS = set(";&|()")


def _parse_ts(text):
    try:
        return dt.datetime.strptime(text, TS_FMT)
    except (TypeError, ValueError):
        return None


def _days(then, now):
    return max(0, (now - then).days)


def _git(args, cwd):
    try:
        r = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True,
                           timeout=60)
        return r.returncode, r.stdout
    except Exception:
        return 1, ""


def _read_json(path):
    try:
        return json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


# --- which scripts did a recorded shell command EXECUTE (not read, grep or edit)

def _segment_scripts(toks, out):
    i, prev_wrapper = 0, False
    while i < len(toks):
        t = toks[i]
        if re.match(r"^[A-Za-z_]\w*=", t):
            pass
        elif t in _WRAPPERS:
            prev_wrapper = True
            i += 1
            continue
        elif prev_wrapper and (t.startswith("-") or re.match(r"^[\d.]+[smhd]?$", t)):
            pass
        else:
            break
        i += 1
    if i >= len(toks):
        return
    head = pathlib.PurePosixPath(toks[i]).name
    rest = toks[i + 1:]
    if re.match(r"^python[\d.]*$", head):
        for a in rest:
            if a in ("-c", "-m"):
                return
            if a.startswith("-"):
                continue
            if a.endswith(".py"):
                out.add(pathlib.PurePosixPath(a).name)
            return
    elif head.endswith(".py"):
        out.add(head)
    elif head in ("bash", "sh", "zsh") and "-c" in rest:
        k = rest.index("-c")
        if k + 1 < len(rest):
            out.update(executed_scripts(rest[k + 1]))


def executed_scripts(command):
    """Basenames of the .py scripts a shell command line runs as a program. A command that
    only reads, greps, edits or compiles a script does not count (`python3 -m`, `-c`, cat)."""
    out, lines, end = set(), [], None
    src = str(command).splitlines()
    for n, line in enumerate(src):
        if end is not None:  # inside a heredoc body: not commands
            if line.strip() == end:
                end = None
            continue
        lines.append(line)
        m = re.search(r"(?<!<)<<-?\s*[\"']?([A-Za-z_][A-Za-z0-9_]*)", line)
        # a "<<" is a heredoc only if its terminator line appears later (else a shift operator)
        if m and any(x.strip() == m.group(1) for x in src[n + 1:]):
            end = m.group(1)
    for line in lines:
        try:
            lex = shlex.shlex(line, posix=True, punctuation_chars=True)
            lex.whitespace_split = True
            toks = list(lex)
        except ValueError:
            toks = line.split()
        seg = []
        for t in toks + [";"]:
            if t and set(t) <= _OPS:
                if seg:
                    _segment_scripts(seg, out)
                seg = []
            else:
                seg.append(t)
    return out


def transcript_runs(path):
    """Stream the transcript once. Returns (last_run {script: datetime}, first, last).
    Only Bash records are parsed; the file is never loaded whole."""
    last_run, first, last = {}, None, None
    head = re.compile(r'^\{"ts": "([^"]+)"')
    try:
        fh = open(path, encoding="utf-8", errors="replace")
    except OSError:
        return None, None, None
    with fh:
        for line in fh:
            m = head.match(line)
            ts = _parse_ts(m.group(1)) if m else None
            if ts:
                first = first or ts
                last = ts
            if ts is None or '"Bash"' not in line or ".py" not in line:
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            cmd = (rec.get("tool_input") or {}).get("command")
            if rec.get("tool_name") != "Bash" or not isinstance(cmd, str):
                continue
            for name in executed_scripts(cmd):
                if name not in last_run or ts > last_run[name]:
                    last_run[name] = ts
    return last_run, first, last


def _imported_modules(path):
    try:
        tree = ast.parse(pathlib.Path(path).read_text(encoding="utf-8"))
    except (OSError, SyntaxError, ValueError):
        return set()
    mods = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            mods.update(a.name.split(".")[0] for a in n.names)
        elif isinstance(n, ast.ImportFrom) and n.module and n.level == 0:
            mods.add(n.module.split(".")[0])
    return mods


def _hook_scripts(repo):
    """Scripts that a hook command of the agent configs runs: they run on every tool call, so
    they are in use. Only the "hooks" key counts; permission lists do not."""
    found = set()

    def walk(x):
        if isinstance(x, dict):
            for k, v in x.items():
                if k == "command" and isinstance(v, str):
                    found.update(executed_scripts(v))
                else:
                    walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    for rel in _HOOK_FILES:
        d = _read_json(pathlib.Path(repo) / rel)
        if isinstance(d, dict):
            walk(d.get("hooks"))
    return found


def _is_dated(rel, root_rel):
    prefix = "" if root_rel in ("", ".") else root_rel + "/"
    if not rel.startswith(prefix):
        return False
    inside = rel[len(prefix):].split("/")
    return (len(inside) == 1 and inside[0] in _DATED_NAMES) or (
        len(inside) > 1 and inside[0] in _DATED_DIRS)


def attic_candidates(root, repo, now, transcript=None, bin_dir=None):
    """Tools in <root>/bin that no recorded command ran in IDLE_DAYS, split into MOVABLE
    (nothing names them) and HELD (named by tracked, undated files). A module imported by
    another tool is in use and is not a candidate at all."""
    root = pathlib.Path(root)
    bdir = pathlib.Path(bin_dir) if bin_dir else root / "bin"
    tpath = pathlib.Path(transcript) if transcript else root / "logs" / "transcript.jsonl"
    last_run, first, last = transcript_runs(tpath)
    if last_run is None:
        return {"available": False, "why": "no transcript at logs/transcript.jsonl"}
    tools = sorted(p for p in bdir.glob("*.py") if p.name != "__init__.py")
    imported = {}
    for p in tools:
        for m in _imported_modules(p):
            if m != p.stem:
                imported.setdefault(m, set()).add(p.stem)
    try:
        root_rel = str(root.resolve().relative_to(pathlib.Path(repo).resolve()))
    except ValueError:
        root_rel = root.name
    covered = _days(first, last) if first and last else 0
    hooked = _hook_scripts(repo)
    movable, held, used = [], [], 0
    for p in tools:
        ran = last_run.get(p.name)
        if ran and (now - ran).days <= IDLE_DAYS:
            continue
        if p.stem in imported or p.name in hooked:
            used += 1
            continue
        rc, out = _git(["grep", "--untracked", "-lwF", p.stem], repo)
        own = (bdir / p.name).resolve()
        names = sorted(f for f in out.splitlines()
                       if f and (pathlib.Path(repo) / f).resolve() != own
                       and not _is_dated(f, root_rel))
        row = {"tool": p.name, "last_run_days": _days(ran, now) if ran else None,
               "named_by": names}
        (held if names else movable).append(row)
    return {"available": True, "window_days": IDLE_DAYS, "transcript_days": covered,
            "transcript_short": covered < IDLE_DAYS, "in_use_by_import": used,
            "movable": movable, "held": held}


# --- sections 1 and 2

ADVANCE_TRIAL = 20       # the operator's numbers, ruling of 2026-12-25 (card C); see blackboard.py
ADVANCE_MAX_FALSE = 3


def advance_report(board):
    """The advance-start trial and the files of early work nobody approved (T-522 design).
    None when the board has no advance at all, so a board that never used it prints nothing.
    Trial: the first ADVANCE_TRIAL advances by `at`, `replaced` ones left out; an advance is
    false when its outcome is "false". Unapproved files: the declared files of every task
    with a live advance (last entry, outcome null) and of every open task whose last advance
    is false."""
    tasks = (board or {}).get("tasks")
    if not isinstance(tasks, dict):
        return None
    entries, early = [], {}
    for tid, t in tasks.items():
        if not isinstance(t, dict) or not isinstance(t.get("advances"), list):
            continue
        adv = [a for a in t["advances"] if isinstance(a, dict)]
        entries += [a for a in adv if a.get("outcome") != "replaced"]
        if not adv:
            continue
        last = adv[-1]
        live = last.get("outcome") is None
        false_open = last.get("outcome") == "false" and t.get("status") == "open"
        if live or false_open:
            early[tid] = {"state": "live" if live else "returned",
                          "files": [f for f in (t.get("files") or []) if isinstance(f, str)]}
    if not entries and not early:
        return None
    entries.sort(key=lambda a: str(a.get("at") or ""))
    trial = entries[:ADVANCE_TRIAL]
    false = sum(1 for a in trial if a.get("outcome") == "false")
    return {"started": len(trial), "false": false, "limit": ADVANCE_MAX_FALSE,
            "of": ADVANCE_TRIAL, "trial_failed": false > ADVANCE_MAX_FALSE,
            "unapproved_early_work": dict(sorted(early.items()))}


def commits_ready(root, repo, board):
    rc, out = _git(["status", "--short"], repo)
    files = [l for l in out.splitlines() if l.strip()] if rc == 0 else None
    rc, up = _git(["rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"], repo)
    unpushed = {"upstream": None, "count": None, "commits": []}
    if rc == 0 and up.strip():
        rc2, log = _git(["log", "--oneline", up.strip() + "..HEAD"], repo)
        lines = log.splitlines() if rc2 == 0 else []
        unpushed = {"upstream": up.strip(), "count": len(lines), "commits": lines[:LIST_CAP]}
    review = None if board is None else sorted(
        k for k, t in (board.get("tasks") or {}).items()
        if isinstance(t, dict) and t.get("status") == "review")
    return {"uncommitted": {"count": None if files is None else len(files),
                            "files": (files or [])[:LIST_CAP]},
            "not_pushed": unpushed, "in_review": review,
            "advances": advance_report(board)}


def pendings(root, now, bindir=None):
    r = _run_cli("operator_desk.py", ["decisions", "--json", "--status", "open"], root,
                 bindir)
    parsed = r["parsed"]
    if not isinstance(parsed, dict):
        return {"available": False, "why": "operator_desk.py decisions gave no JSON: "
                + (r["stderr"] or r["stdout"] or "no output")[:120]}
    cards = []
    for c in parsed.get("decisions") or []:
        made = _parse_ts(str(c.get("created", "")) + "T00:00:00Z")
        cards.append({"id": c.get("id"), "title": c.get("title"),
                      "age_days": _days(made, now) if made else None,
                      "question": c.get("question"),
                      "recommendation": c.get("recommendation"),
                      "if_yes": c.get("if_yes"), "command": c.get("command"),
                      "missing_prepared_closure": not c.get("recommendation")})
    return {"available": True, "cards": cards, "problems": parsed.get("problems") or []}


# --- section 4

def _json_of(tool, args, root, bindir, with_root=False):
    return _run_cli(tool, args, root, bindir, with_root)["parsed"]


def _na(why):
    return {"value": None, "why": why}


def sig_frontier(root, bindir):
    if bindir is None and pathlib.Path(root).resolve() != HERE.parent.resolve():
        return _na("token_share.py reads this checkout's transcripts, not those of --root")
    d = _json_of("token_share.py", ["--json"], root, bindir)
    if not isinstance(d, dict) or d.get("frontier_share_raw_tokens") is None:
        return _na("token_share.py gave no share (no transcripts for this project)")
    return {"value": d["frontier_share_raw_tokens"], "band": d.get("band_frontier_share_raw_tokens")}


def sig_handoffs(root):
    path = pathlib.Path(root) / "logs" / "events.jsonl"
    if not path.exists():
        return _na("logs/events.jsonl does not exist")
    rows, _ = event_stats.load(path)
    seen, handoffs, sender, verdicts, back = set(), 0, {}, 0, 0
    pending = {}
    for e in rows:
        ident = event_stats.identity(e)
        if ident in seen:
            continue
        seen.add(ident)
        kind, task = e.get("event"), e.get("task")
        if kind == "task_handoff":
            handoffs += 1
            pending[task] = e.get("from_agent")
        elif kind == "task_updated" and task in pending:
            st = e.get("status")
            if st == "done" and e.get("agent") != pending[task]:
                verdicts += 1
                pending.pop(task)
            elif st == "open":
                back += 1
                pending.pop(task)
    if not handoffs:
        return _na("no task_handoff events recorded")
    return {"value": round(verdicts / handoffs, 2), "handoffs": handoffs,
            "verdicts": verdicts, "sent_back": back,
            "sent_back_share": round(back / handoffs, 3)}


def sig_replay(root, bindir):
    log = pathlib.Path(root) / "logs" / "events.jsonl"
    d = _json_of("event_stats.py", ["--json", "--log", str(log)], root, bindir)
    t = (d or {}).get("totals") if isinstance(d, dict) else None
    if not t or t.get("replay_factor") is None:
        return _na("event_stats.py gave no totals")
    return {"value": t["replay_factor"], "raw": t["raw"], "distinct": t["distinct"]}


def sig_age(board, cards, now, board_why=None):
    tasks = []
    for k, t in ((board or {}).get("tasks") or {}).items():
        made = _parse_ts((t or {}).get("created_at")) if isinstance(t, dict) else None
        if isinstance(t, dict) and t.get("status") == "open" and made:
            tasks.append((_days(made, now), k))
    c_ages = [(c["age_days"], c["id"]) for c in (cards or []) if c.get("age_days") is not None]
    if board is None and cards is None:
        return _na("no blackboard.json and no cards")
    old_t = [x for x in tasks if x[0] > OLD_DAYS]
    old_c = [x for x in c_ages if x[0] > OLD_DAYS]
    oldest = max(tasks + c_ages, default=None)
    gone = board is None  # the tasks part cannot be counted; the cards still are
    return {"value": len(old_t) + len(old_c),
            "old_tasks": None if gone else len(old_t), "old_cards": len(old_c),
            "open_tasks": None if gone else len(tasks), "open_cards": len(c_ages),
            "tasks_why": (board_why or "no blackboard.json") if gone else None,
            "oldest_days": oldest[0] if oldest else None,
            "oldest_item": oldest[1] if oldest else None}


def wave_close(root, repo=None, now=None, transcript=None, bindir=None):
    root = pathlib.Path(root)
    repo = pathlib.Path(repo) if repo else root.parent
    now = now or hc.now_utc().replace(tzinfo=None)
    board = _read_json(root / "blackboard.json")
    board_why = None
    if not isinstance(board, dict):
        board_why = ("blackboard.json is missing" if not (root / "blackboard.json").exists()
                     else "blackboard.json is not an object")
        board = None
    elif not isinstance(board.get("tasks"), dict):
        board["tasks"] = {}
    pend = pendings(root, now, bindir)
    attic = attic_candidates(root, repo, now, transcript)
    idle = (len(attic["movable"]) + len(attic["held"])) if attic["available"] else None
    return {
        "report": "wave-close sheet",
        "note": "signals inform; a person decides. Nothing here gates.",
        "date": now.strftime("%Y-%m-%d"),
        "time": now.strftime("%H:%MZ"),
        "commits_ready": dict(commits_ready(root, repo, board), board_why=board_why),
        "pendings": pend,
        "attic": attic,
        "signals": {
            "frontier_share": sig_frontier(root, bindir),
            "handoffs": sig_handoffs(root),
            "event_replay": sig_replay(root, bindir),
            "idle_tools": _na(attic["why"]) if idle is None else {"value": idle},
            "old_items": sig_age(board, pend.get("cards") if pend["available"] else None, now,
                                 board_why),
        },
    }


def _short(items, cap=5):
    items = list(items)
    return ", ".join(items[:cap]) + (" and {} more".format(len(items) - cap)
                                     if len(items) > cap else "")


def _wrap(label, text):
    print(textwrap.fill(label + str(text), width=96, initial_indent="    ",
                        subsequent_indent="      ", break_long_words=False,
                        break_on_hyphens=False))


def _print_command(command):
    """A command is printed to be copied: one sheet line per command line, never wrapped,
    indented by spaces only."""
    print("    command (copy the lines as they are):")
    for line in str(command).split("\n"):
        print("      " + line)


def _render_wave(o):
    p = print
    p("WAVE CLOSE {}   ({})".format(o["date"], o["note"]))
    c = o["commits_ready"]
    p("\n1. COMMITS READY")
    u = c["uncommitted"]
    p("  uncommitted files: {}".format("not available (git failed)" if u["count"] is None
                                      else u["count"]))
    for l in u["files"]:
        p("    " + l)
    if u["count"] and u["count"] > len(u["files"]):
        p("    ... {} more".format(u["count"] - len(u["files"])))
    n = c["not_pushed"]
    if n["upstream"] is None:
        p("  not pushed: this branch has no upstream branch, so nothing to compare")
    else:
        p("  not pushed: {} commit(s) ahead of {}".format(n["count"], n["upstream"]))
        for l in n["commits"]:
            p("    " + l)
    if c["in_review"] is None:
        p("  in review: not available ({})".format(c.get("board_why") or "no blackboard.json"))
    else:
        p("  in review: " + (", ".join(c["in_review"]) or "none"))
    ad = c.get("advances")
    if ad:
        p("  advance start trial: {} started, {} false, limit {} of {}{}".format(
            ad["started"], ad["false"], ad["limit"], ad["of"],
            " (trial failed: the permission is off)" if ad["trial_failed"] else ""))
        for tid, e in ad["unapproved_early_work"].items():
            p("    early work nobody approved, {} ({}): {}".format(
                tid, e["state"], _short(e["files"]) or "no declared files"))

    pd = o["pendings"]
    p("\n2. PENDINGS")
    if not pd["available"]:
        p("  not available: " + pd["why"])
    else:
        p("  {} open card(s)".format(len(pd["cards"])))
        for k in pd["cards"]:
            age = "?" if k["age_days"] is None else k["age_days"]
            p("  {}  age {}d  {}".format(k["id"], age, k["title"]))
            if k["missing_prepared_closure"]:
                p("    MISSING PREPARED CLOSURE: no recommended answer on this card")
            _wrap("question: ", k["question"])
            if not k["missing_prepared_closure"]:
                _wrap("recommended: ", k["recommendation"])
            _wrap("if yes: ", k["if_yes"] or "not written")
            if k["command"]:
                _print_command(k["command"])
        for pr in pd["problems"]:
            p("  card file with a problem: {} ({})".format(pr.get("file"), pr.get("problem")))

    a = o["attic"]
    p("\n3. ATTIC (tools with no recorded run in {} days)".format(IDLE_DAYS))
    if not a["available"]:
        p("  not available: " + a["why"])
    else:
        if a["transcript_short"]:
            p("  WARNING: the transcript covers only {} days, less than {}".format(
                a["transcript_days"], IDLE_DAYS))
        p("  MOVABLE (nobody names it): " + (_short(r["tool"] for r in a["movable"]) or "none"))
        p("  HELD ({}):".format(len(a["held"])) + ("" if a["held"] else " none"))
        for r in a["held"]:
            p("    {}  named by {}".format(r["tool"], _short(r["named_by"], 3)))

    s = o["signals"]
    p("\n4. SIGNALS (no threshold, no verdict)")
    f = s["frontier_share"]
    if f["value"] is None:
        p("  frontier share: not available ({})".format(f["why"]))
    else:
        b = f.get("band") or ["?", "?"]
        p("  frontier share: {:.1f}% of raw tokens; operator band {:.0f}%-{:.0f}%".format(
            f["value"] * 100, b[0] * 100, b[1] * 100))
        p("    share of work done by the most capable models, from token_share.py")
    h = s["handoffs"]
    if h["value"] is None:
        p("  verdicts per handoff: not available ({})".format(h["why"]))
    else:
        p("  verdicts (done by a non-producer) per handoff: {} ({} of {}); sent back to open: {:.1f}% ({})".format(
            h["value"], h["verdicts"], h["handoffs"], h["sent_back_share"] * 100,
            h["sent_back"]))
        p("    from the live event log read at {}; it grows, so a rerun can differ by a few".format(
            o["time"]))
    r = s["event_replay"]
    if r["value"] is None:
        p("  event replay factor: not available ({})".format(r["why"]))
    else:
        p("  event replay factor: {}x ({} raw / {} distinct)".format(
            r["value"], r["raw"], r["distinct"]))
        p("    how many times the log repeats each event; raw counts overstate by this")
    i = s["idle_tools"]
    if i["value"] is None:
        p("  idle tools: not available ({})".format(i["why"]))
    else:
        p("  idle tools: {}".format(i["value"]))
        p("    tools with no run in {} days that no other tool imports".format(IDLE_DAYS))
    g = s["old_items"]
    if g["value"] is None:
        p("  old open items: not available ({})".format(g["why"]))
    else:
        p("  open items older than {} days: {} tasks, {} cards; oldest {}".format(
            OLD_DAYS,
            "not available ({})".format(g["tasks_why"]) if g["old_tasks"] is None
            else g["old_tasks"], g["old_cards"],
            "none" if g["oldest_days"] is None
            else "{}d ({})".format(g["oldest_days"], g["oldest_item"])))
        p("    of {} open tasks and {} open cards".format(
            "not available" if g["open_tasks"] is None else g["open_tasks"], g["open_cards"]))


# ------------------------------------------------------------------------- render

def _render_imp6(out: dict) -> None:
    ec = out["act_signed_events"]
    print("IMP-6 (acts on disk vs act_signed events)")
    print(f"  authority           {out['authority']}")
    print(f"  dedup predicate     {ec['dedup_rule']}  ({out['dedup_predicate_source']})")
    print(f"  act_signed events   raw={ec['raw']}  distinct={ec['distinct']}  "
          f"replay={ec['replay_factor']}x  unparseable_lines={ec['lines_unparseable']}")
    print(f"  acts on disk        total={out['acts_total']}  "
          f"matched={out['acts_matched']}  anomalous={len(out['acts_anomalous'])}  "
          f"unparseable={out['acts_unparseable']}")
    for a in out["acts_anomalous"]:
        print(f"    ANOMALOUS  {a['name']}#{a['seq']}  kind={a['kind']}  task={a['task']}"
              f"  {a['path']}")


def _render(out: dict) -> None:
    print(out["report"])
    print(f"  {out['IMP_7']}")
    print()

    f = out["forks"]
    print(f"attest.py forks        exit={f['exit_code']}")
    forks_list = f["parsed"] if isinstance(f["parsed"], list) else None
    if forks_list is not None:
        print(f"  forks found: {len(forks_list)}")
    else:
        print(f"  (unparsed output) stderr={f['stderr'][:200]}")
    print()

    r = out["reconcile"]
    print(f"warrant.py reconcile    exit={r['exit_code']}")
    rp = r["parsed"] or {}
    if r["parsed"] is not None:
        print(f"  orphans: {len(rp.get('orphans') or [])}   "
              f"reported clean={rp.get('clean')}")
    else:
        print(f"  (unparsed output) stderr={r['stderr'][:200]}")
    print()

    _render_imp6(out["imp6"])


# ----------------------------------------------------------------------------- CLI

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="close_checks.py - the epic-close report: attest.py forks, "
                    "warrant.py reconcile and IMP-6 (act vs act_signed event), one "
                    "printout, read-only (IMP-7, PR-022 clause 4).")
    ap.add_argument("--root", help="harness root (default: .harness)")
    ap.add_argument("--events", default=None,
                    help="path to events.jsonl (default: <root>/logs/events.jsonl)")
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("epic-close", help="run all three checks, print one report")
    sub.add_parser("imp6", help="only the IMP-6 check (acts vs act_signed events)")
    wc = sub.add_parser("wave-close", help="one sheet per wave: commits ready, pendings, "
                                           "attic, five signals")
    wc.add_argument("--json", action="store_true", dest="json_after", help="same as --json")
    args = ap.parse_args(argv)
    args.json = args.json or getattr(args, "json_after", False)
    cmd = args.cmd or "epic-close"

    root = resolve_root(args.root)
    events = pathlib.Path(args.events) if args.events else None

    if cmd == "wave-close":
        out = wave_close(root)
        if args.json:
            print(json.dumps(out, indent=2, ensure_ascii=False))
        else:
            _render_wave(out)
    elif cmd == "imp6":
        out = imp6_check(root, events)
        if args.json:
            print(json.dumps(out, indent=2, ensure_ascii=False))
        else:
            _render_imp6(out)
    else:
        out = epic_close(root, events)
        if args.json:
            print(json.dumps(out, indent=2, ensure_ascii=False))
        else:
            _render(out)

    # IMP-7: this tool reports; it never gates. Exit 0 regardless of what the three
    # checks found -- pinned by test_close_checks.py.
    return 0


if __name__ == "__main__":
    sys.exit(main())
