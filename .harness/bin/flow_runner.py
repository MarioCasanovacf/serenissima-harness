#!/usr/bin/env python3
"""flow_runner.py - validates, launches and gates flow runs. Design T-484 sections 3 and 4.
Standard library only, Python 3.9.

    flow_runner.py [--root R] list [--json]
    flow_runner.py [--root R] validate <name> [--json]
    flow_runner.py [--root R] launch <name> --mode agents|enqueue [--foreground] [--json]
    flow_runner.py [--root R] status [<run-id>] [--json]
    flow_runner.py [--root R] gate <run-id> (--approve | --reject) [--note N]
    flow_runner.py [--root R] readback <run-id> --task T (--approve | --correct)
                   [--note N] [--brief-file F]
    flow_runner.py [--root R] stop <run-id>
    flow_runner.py [--root R] explain <run-id> [--lang es|en]

A recipe is .harness/flows/<name>.json (design section 3). A run is
.harness/runs/<run-id>/run.json (untracked). Exit codes: 0 done, 2 refused (a rule said
no, nothing was changed), 1 error.

MODES
  enqueue  makes sure every track's tasks exist on the board (blackboard.py add-task, for
           a track that carries a `title`), writes a run record, and does nothing else.
  agents   the same, then a detached process drives every track in parallel: producer,
           then verifier, up to `rounds` rounds. Each step runs the Claude Code CLI in
           print mode with a single JSON final result, as one agent name, with the
           prompt on stdin. The verdict is read back from the board after the step,
           never taken from the agent's text. With `gate: true` the runner then runs
           fast_tests.py once and stops at `awaiting_operator`; the operator's decision
           is written by operator_desk.record_gate_decision, the same function the
           console calls.

THE READING (recipe key `readback: true`)
  Before any producer works, the producer reads its brief in plan mode, where it can
  read but not change anything, and writes back what it understood, what it will change,
  what it will leave alone, how it will test, and its doubts, in the operator's
  language. The run waits at `awaiting_readback` until the operator approves the reading
  or corrects it (a note, a new brief, or both); a correction runs the reading again.
  Only an approved reading lets the producer start, and the producer and the verifier
  both receive the brief and the reading the operator approved. The decision is written
  by operator_desk.record_readback_decision, the same function the console calls.

THE EXPLANATION
  When a run reaches its gate, one more session, in plan mode with Edit, Write,
  NotebookEdit and Bash disallowed, reads the briefs, the agents' final results, the
  board notes, the suite and the diff of the working tree, and writes for the operator,
  in the operator's language, what changed, why it matters, the files, how it was
  checked, the risks and a recommendation. It is stored as gate.explanation with the
  changed files and their line counts. It informs the decision and never makes it; a
  failed explanation leaves the gate as it was. `explain` writes it again on demand.

WHAT IT NEVER DOES
  It never passes --dangerously-skip-permissions or the bypassPermissions mode: the
  recipe's permission flags come from an allow list, and launch checks the final argument
  list again. It never edits blackboard.json, never signs, and reads nothing an agent
  prints while it works: only the step's final JSON result, after the process exits.
  HARNESS_CLAUDE_BIN names the CLI executable (default `claude`); tests point it at a
  fake that prints a scripted final result.

  It registers no session holders. Each step is its own CLI process whose ambient
  identity (CLAUDE_HARNESS_AGENT_ID) is the agent's name, so the lock hook already
  matches that agent's own locks; registering would only let the coordinator's session
  write through them, and session.py keeps registration a coordinator-only act.
"""
import argparse
import atexit
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import harness_common as hc
import operator_desk as od

THIS_ROOT = Path(__file__).resolve().parents[2]
RUNNER = "flow_runner"
CLAUDE_BIN_ENV = "HARNESS_CLAUDE_BIN"

FLOW_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
AGENT_NAME = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
MODEL_NAME = re.compile(r"^[a-z0-9][a-z0-9.-]{0,63}$")
RESERVED_NAMES = frozenset(["main", "operator", RUNNER])
EFFORTS = ("low", "medium", "high", "xhigh", "max")
TESTS_MODES = ("changed", "named")

RECIPE_KEYS = frozenset(["name", "description", "tests", "gate", "readback", "defaults",
                         "tracks"])
DEFAULT_KEYS = frozenset(["model", "effort", "rounds", "permissions", "timeout"])
TRACK_KEYS = DEFAULT_KEYS | frozenset(
    ["task", "verify_task", "producer", "verifier", "verify_first", "brief", "title"])

BUILTIN_DEFAULTS = {
    "model": "sonnet",
    "effort": "high",
    "rounds": 2,
    "timeout": 1800,
    "permissions": ["--permission-mode", "acceptEdits",
                    "--allowedTools", "Bash(python3 .harness/bin/*)"],
}

# Permission flags a recipe may carry. Anything else is refused.
PERMISSION_MODES = ("acceptEdits", "auto", "default", "dontAsk", "manual", "plan")
TOOL_LIST_FLAGS = ("--allowedTools", "--allowed-tools", "--disallowedTools",
                   "--disallowed-tools")
DENIED_FLAGS = ("--dangerously-skip-permissions", "--allow-dangerously-skip-permissions")
DENIED_VALUES = ("bypassPermissions",)

RUN_STATUSES = ("enqueued", "running", "awaiting_readback", "awaiting_operator", "approved",
                "rejected", "finished", "failed", "stopped")

PROTOCOL = """You are {agent}, the {role} of one track of a flow run in the Universal Agent \
Harness, in this repository. Your board task is {own_task}. Pass --agent {agent} to \
blackboard.py and --holder {agent} to lock.py on every call.

Protocol for this run:
1. Read the task first: python3 .harness/bin/blackboard.py show {own_task}
{role_steps}
- Tests: {tests_rule}
- Never sleep and never wait for another agent. If something blocks you, set the task \
blocked with a note that says why, and stop.
- Release every lock you took before you finish.
- Producer is never approver: never mark your own work done.

Brief from the recipe:
{brief}
"""

PRODUCER_STEPS = """2. Claim it: python3 .harness/bin/blackboard.py claim {task} --agent {agent}
3. Acquire a lock on every file before you edit it: \
python3 .harness/bin/lock.py acquire <path> --holder {agent} --task {task}
4. Do the work the brief asks for, and nothing outside it.
5. Hand off with replayable evidence: python3 .harness/bin/blackboard.py handoff {task} \
--to-role verifier --agent {agent} --note "<what you changed and the test result>"
"""

VERIFIER_STEPS = """2. Task {task} is in review. Replay the producer's evidence and read the diff.
3. If it meets the acceptance criteria: python3 .harness/bin/blackboard.py update {task} \
--status done --agent {agent} --note "<what you checked>"
4. If it does not: python3 .harness/bin/blackboard.py update {task} --status open \
--agent {agent} --note "REJECTED: <what is wrong>"
5. Only after an approval (step 3), record your verdict on your own task {own_task} with a \
note, and hand it off. After a return (step 4), add a note to {own_task} saying so and stop: \
do not hand it off, because it may depend on {task}.
"""

READBACK = """You are {agent}. You will be the producer of one track of a flow run in the \
Universal Agent Harness, in this repository, on task {task}. Before any work starts, the \
operator wants to check that you understood the brief.

Do not change any file and do not run anything that writes. Read whatever you need.
Then answer in {language}, in plain words and short sentences, with exactly these five \
parts:
1. What I understood: the goal, in two or three sentences.
2. What I will change: each file, and what changes in it.
3. What I will not touch.
4. How I will know it works: the tests I will add or run.
5. Doubts: anything ambiguous in the brief, or "none".

Brief from the recipe:
{brief}
{correction}"""

READBACK_CORRECTION = """
The operator read your previous reading and corrected it. Their words:
{note}

Your previous reading was:
{previous}
"""

AGREED = """
Before work began the operator approved this reading of the brief. {use}
{reading}
"""

READBACK_ARGS = ["--permission-mode", "plan"]
READBACK_LANGUAGES = {"es": "Spanish", "en": "English"}
READBACK_POLL_ENV = "HARNESS_READBACK_POLL"
READBACK_POLL = 2.0
READBACK_WAIT = 24 * 3600
MAX_READBACKS = 5
MAX_READING = 6000

TESTS_RULES = {
    "changed": "run only the tests your change touches "
               "(python3 .harness/bin/fast_tests.py --changed, or name the files); "
               "never the full suite, the runner runs it once at the gate.",
    "named": "run only the test files the brief names, with "
             "python3 .harness/bin/fast_tests.py <files>; never the full suite.",
}


class Refused(od.Refused):
    """A rule said no. Nothing was changed."""


# ---------------------------------------------------------------- plumbing

def resolve_root(root=None):
    return od.resolve_root(root) if root else THIS_ROOT


def _harness(root):
    return resolve_root(root) / ".harness"


def flows_dir(root):
    return _harness(root) / "flows"


def runs_dir(root):
    return _harness(root) / "runs"


def _event(root, kind, **fields):
    rec = {"ts": hc.now_iso(), "event": kind, "agent": RUNNER}
    rec.update(fields)
    try:
        hc.append_jsonl(_harness(root) / "logs" / "events.jsonl", rec)
    except OSError:
        pass  # observability never blocks the run


def _board_tasks(root):
    board = od._read_json(_harness(root) / "blackboard.json") or {}
    tasks = board.get("tasks")
    return tasks if isinstance(tasks, dict) else {}


def _task_status(root, task_id):
    return (_board_tasks(root).get(task_id) or {}).get("status")


def _tool(root, name):
    return [sys.executable, str(_harness(root) / "bin" / name)]


def _run_tool(root, argv, agent):
    env = dict(os.environ)
    env["CLAUDE_HARNESS_AGENT_ID"] = agent
    return subprocess.run(argv, cwd=str(resolve_root(root)), env=env,
                          universal_newlines=True, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE)


# ---------------------------------------------------------------- recipes

def recipe_path(root, name):
    if not FLOW_NAME.match(str(name)):
        raise Refused("not a flow name: {!r} (lowercase letters, digits and -)".format(name))
    return flows_dir(root) / (name + ".json")


def list_flows(root):
    out = []
    d = flows_dir(root)
    if d.is_dir():
        for p in sorted(d.glob("*.json")):
            if not FLOW_NAME.match(p.stem):
                continue
            recipe = od._read_json(p)
            problems = validate(root, recipe, p.stem) if recipe is not None else ["does not parse"]
            out.append({"name": p.stem,
                        "description": (recipe or {}).get("description", "")
                        if isinstance(recipe, dict) else "",
                        "tracks": len((recipe or {}).get("tracks") or [])
                        if isinstance(recipe, dict) else 0,
                        "valid": not problems, "problems": problems})
    return out


def load_recipe(root, name):
    path = recipe_path(root, name)
    if not path.is_file():
        raise Refused("no such flow: {}".format(name))
    recipe = od._read_json(path)
    if recipe is None:
        raise Refused("{} does not parse as JSON".format(path.name))
    return recipe


def _check_permissions(flags, where):
    problems = []
    if not isinstance(flags, list) or not all(isinstance(f, str) for f in flags):
        return ["{}: permissions must be a list of strings".format(where)]
    i = 0
    while i < len(flags):
        f = flags[i]
        if f in DENIED_FLAGS or any(v in f for v in DENIED_VALUES):
            problems.append("{}: {} is on the deny list".format(where, f))
            i += 1
            continue
        if f == "--permission-mode":
            mode = flags[i + 1] if i + 1 < len(flags) else None
            if mode not in PERMISSION_MODES:
                problems.append("{}: --permission-mode {!r} is not one of {}".format(
                    where, mode, ", ".join(PERMISSION_MODES)))
            i += 2
            continue
        if f in TOOL_LIST_FLAGS:
            j = i + 1
            while j < len(flags) and not flags[j].startswith("-"):
                j += 1
            if j == i + 1:
                problems.append("{}: {} needs at least one tool".format(where, f))
            i = j
            continue
        problems.append("{}: {!r} is not an allowed permission flag".format(where, f))
        i += 1
    return problems


def effective(recipe, track, key):
    """A track's value for one of the default keys: track, then recipe defaults, then
    the built-in default."""
    if key in track:
        return track[key]
    defaults = recipe.get("defaults") or {}
    if key in defaults:
        return defaults[key]
    return BUILTIN_DEFAULTS[key]


def _check_settings(holder, where):
    problems = []
    if "model" in holder and not (isinstance(holder["model"], str)
                                  and MODEL_NAME.match(holder["model"])):
        problems.append("{}: model {!r} is not a model name".format(where, holder["model"]))
    if "effort" in holder and holder["effort"] not in EFFORTS:
        problems.append("{}: effort must be one of {}".format(where, ", ".join(EFFORTS)))
    if "rounds" in holder:
        r = holder["rounds"]
        if not isinstance(r, int) or isinstance(r, bool) or not 1 <= r <= 3:
            problems.append("{}: rounds must be 1, 2 or 3".format(where))
    if "timeout" in holder:
        t = holder["timeout"]
        if not isinstance(t, int) or isinstance(t, bool) or not 60 <= t <= 7200:
            problems.append("{}: timeout must be whole seconds from 60 to 7200".format(where))
    if "permissions" in holder:
        problems += _check_permissions(holder["permissions"], where)
    return problems


def validate(root, recipe, name=None):
    """Every problem with a recipe, in words. An empty list means it may be launched."""
    if not isinstance(recipe, dict):
        return ["the recipe must be a JSON object"]
    problems = []
    unknown = sorted(set(recipe) - RECIPE_KEYS)
    if unknown:
        problems.append("unknown keys: {}".format(", ".join(unknown)))
    if not isinstance(recipe.get("name"), str) or not FLOW_NAME.match(recipe.get("name", "")):
        problems.append("name must be lowercase letters, digits and -")
    elif name is not None and recipe["name"] != name:
        problems.append("name {!r} does not match the file name {!r}".format(recipe["name"], name))
    if not isinstance(recipe.get("description", ""), str):
        problems.append("description must be text")
    if recipe.get("tests", "changed") not in TESTS_MODES:
        problems.append("tests must be changed or named")
    if not isinstance(recipe.get("gate", True), bool):
        problems.append("gate must be true or false")
    if not isinstance(recipe.get("readback", False), bool):
        problems.append("readback must be true or false")
    defaults = recipe.get("defaults", {})
    if not isinstance(defaults, dict):
        problems.append("defaults must be an object")
    else:
        bad = sorted(set(defaults) - DEFAULT_KEYS)
        if bad:
            problems.append("defaults: unknown keys: {}".format(", ".join(bad)))
        problems += _check_settings(defaults, "defaults")
    tracks = recipe.get("tracks")
    if not isinstance(tracks, list) or not tracks:
        problems.append("tracks must be a non-empty list")
        return problems
    board = _board_tasks(root)
    seen_tasks, seen_names = set(), set()
    for i, t in enumerate(tracks, 1):
        where = "track {}".format(i)
        if not isinstance(t, dict):
            problems.append("{}: must be an object".format(where))
            continue
        bad = sorted(set(t) - TRACK_KEYS)
        if bad:
            problems.append("{}: unknown keys: {}".format(where, ", ".join(bad)))
        task, vtask = t.get("task"), t.get("verify_task")
        for key, tid in (("task", task), ("verify_task", vtask)):
            if not isinstance(tid, str) or not od.TASK_ID.match(tid):
                problems.append("{}: {} must be a task id like T-123".format(where, key))
            elif tid in seen_tasks:
                problems.append("{}: {} appears in more than one track".format(where, tid))
            else:
                seen_tasks.add(tid)
                if tid not in board and not t.get("title"):
                    problems.append("{}: {} is not on the board (give the track a title "
                                    "to create it)".format(where, tid))
        if isinstance(task, str) and task == vtask:
            problems.append("{}: task and verify_task must differ".format(where))
        prod, ver = t.get("producer"), t.get("verifier")
        for key, n in (("producer", prod), ("verifier", ver)):
            if not isinstance(n, str) or not AGENT_NAME.match(n):
                problems.append("{}: {} must be an agent name (lowercase, digits, . _ -)".format(
                    where, key))
            elif n in RESERVED_NAMES:
                problems.append("{}: {} may not be the reserved name {!r}".format(where, key, n))
            elif n in seen_names:
                problems.append("{}: agent {} already works another track".format(where, n))
            else:
                seen_names.add(n)
        if isinstance(prod, str) and prod == ver:
            problems.append("{}: the producer cannot be its own verifier".format(where))
        if not isinstance(t.get("verify_first", False), bool):
            problems.append("{}: verify_first must be true or false".format(where))
        brief = t.get("brief")
        if not isinstance(brief, str) or not brief.strip():
            problems.append("{}: brief must say what to do".format(where))
        elif len(brief) > 4000:
            problems.append("{}: brief is longer than 4000 characters".format(where))
        if "title" in t and (not isinstance(t["title"], str) or not t["title"].strip()):
            problems.append("{}: title must be text".format(where))
        problems += _check_settings(t, where)
    text = json.dumps(recipe, ensure_ascii=False)
    hits = od.scan_text(text, "recipe")
    if hits:
        problems.append("the recipe would publish a leak: {}".format(od._format_hits(hits)))
    return problems


def save_recipe(root, name, recipe):
    """Validate, then write .harness/flows/<name>.json atomically. Refused on any problem."""
    problems = validate(root, recipe, name)
    if problems:
        raise Refused("; ".join(problems))
    path = recipe_path(root, name)
    hc.atomic_write_json(path, recipe)
    _event(root, "flow_saved", flow=name)
    return recipe


# ---------------------------------------------------------------- runs

def run_path(root, run_id):
    return od.run_json_path(root, run_id)


def read_run(root, run_id):
    run = od._read_json(run_path(root, run_id))
    if not isinstance(run, dict):
        raise Refused("no such run: {}".format(run_id))
    return run


def update_run(root, run_id, fn):
    """Read-modify-write run.json under <run dir>/.run.lock, the lock operator_desk takes."""
    path = run_path(root, run_id)
    with od._flock(path.parent / ".run.lock"):
        run = od._read_json(path)
        if not isinstance(run, dict):
            raise Refused("no such run: {}".format(run_id))
        fn(run)
        hc.atomic_write_json(path, run)
        return run


def list_runs(root):
    out = []
    d = runs_dir(root)
    if d.is_dir():
        for p in sorted(d.glob("*/run.json")):
            run = od._read_json(p)
            if isinstance(run, dict):
                out.append({k: run.get(k) for k in
                            ("id", "flow", "mode", "status", "started", "ended")})
    out.sort(key=lambda r: r.get("started") or "", reverse=True)
    return out


def _new_run_dir(root, flow):
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    base = "{}-{}".format(flow, stamp)
    for n in range(1, 100):
        run_id = base if n == 1 else "{}-{}".format(base, n)
        d = runs_dir(root) / run_id
        try:
            d.mkdir(parents=True)
            return run_id, d
        except FileExistsError:
            continue
    raise Refused("could not allocate a run id")


def _ensure_tasks(root, recipe, by):
    """add-task for every track task that is not on the board. Returns the ids created."""
    created = []
    board = _board_tasks(root)
    epic = "flow:" + recipe["name"]
    for t in recipe["tracks"]:
        title = (t.get("title") or "").strip()
        wanted = [(t["task"], ["--title", title, "--role", "worker"]),
                  (t["verify_task"], ["--title", "VERIFY {}: {}".format(t["task"], title),
                                      "--role", "verifier", "--depends-on", t["task"]])]
        for tid, extra in wanted:
            if tid in board:
                continue
            argv = _tool(root, "blackboard.py") + [
                "add-task", "--agent", by, "--id", tid, "--description",
                t["brief"].strip(), "--epic", epic] + extra
            cp = _run_tool(root, argv, by)
            if cp.returncode != 0:
                raise Refused("blackboard refused add-task {}: {}".format(
                    tid, (cp.stderr or cp.stdout).strip()[-300:]))
            created.append(tid)
    return created


def launch(root, name, mode, by=od.OPERATOR, foreground=False, lang="en"):
    """Start a run of flow `name`. Returns the run dict as written. `lang` is the
    language the producer writes its reading in."""
    root = resolve_root(root)
    if mode not in ("agents", "enqueue"):
        raise Refused("mode must be agents or enqueue")
    if lang not in READBACK_LANGUAGES:
        raise Refused("lang must be one of: {}".format(", ".join(sorted(READBACK_LANGUAGES))))
    recipe = load_recipe(root, name)
    problems = validate(root, recipe, name)
    if problems:
        raise Refused("the recipe does not validate: " + "; ".join(problems))
    for t in recipe["tracks"]:
        for argv in (claude_argv(recipe, t), readback_argv(recipe, t)):
            if any(f in DENIED_FLAGS for f in argv) or any(
                    v in f for f in argv for v in DENIED_VALUES):
                raise Refused("refusing to start an agent that skips permissions")
    created = _ensure_tasks(root, recipe, by)
    run_id, d = _new_run_dir(root, name)
    run = {
        "id": run_id, "flow": name, "mode": mode, "by": by, "lang": lang,
        "status": "enqueued" if mode == "enqueue" else "running",
        "started": hc.now_iso(), "ended": hc.now_iso() if mode == "enqueue" else None,
        "created_tasks": created, "recipe": recipe, "pid": None,
        "tracks": [{"task": t["task"], "verify_task": t["verify_task"],
                    "producer": t["producer"], "verifier": t["verifier"],
                    "status": "enqueued" if mode == "enqueue" else "pending",
                    "round": 0, "readback": None} for t in recipe["tracks"]],
        "steps": [],
        "gate": {"status": "pending" if recipe.get("gate", True) else "none", "suite": None},
    }
    if mode == "enqueue":
        run["gate"]["status"] = "none"
    hc.atomic_write_json(d / "run.json", run)
    _event(root, "flow_run_started", run=run_id, flow=name, mode=mode, created=created)
    if mode == "agents":
        if foreground:
            drive(root, run_id)
        else:
            log = open(str(d / "driver.log"), "a")
            proc = subprocess.Popen(
                [sys.executable, str(Path(__file__).resolve()), "--root", str(root),
                 "_drive", run_id],
                cwd=str(root), stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                start_new_session=True, close_fds=True)
            log.close()
            update_run(root, run_id, lambda r: r.update(pid=proc.pid))
    return read_run(root, run_id)


# ---------------------------------------------------------------- one step

def claude_argv(recipe, track):
    binary = os.environ.get(CLAUDE_BIN_ENV) or "claude"
    return ([binary, "-p", "--output-format", "json",
             "--model", effective(recipe, track, "model"),
             "--effort", effective(recipe, track, "effort")]
            + list(effective(recipe, track, "permissions")))


def readback_argv(recipe, track):
    """The reading runs in plan mode with none of the recipe's permission flags."""
    binary = os.environ.get(CLAUDE_BIN_ENV) or "claude"
    return ([binary, "-p", "--output-format", "json",
             "--model", effective(recipe, track, "model"),
             "--effort", effective(recipe, track, "effort")] + READBACK_ARGS)


def build_prompt(recipe, track, role, agreed=None):
    agent = track["producer"] if role == "producer" else track["verifier"]
    own = track["task"] if role == "producer" else track["verify_task"]
    steps = (PRODUCER_STEPS if role == "producer" else VERIFIER_STEPS).format(
        task=track["task"], agent=agent, own_task=own)
    brief = (agreed or {}).get("brief") or track["brief"]
    text = PROTOCOL.format(agent=agent, role=role, own_task=own, role_steps=steps,
                           tests_rule=TESTS_RULES[recipe.get("tests", "changed")],
                           brief=brief.strip())
    if agreed and agreed.get("reading"):
        use = ("Do what it says." if role == "producer"
               else "Judge the work against it as well as against the brief.")
        text += AGREED.format(use=use, reading=agreed["reading"].strip())
    return text


def build_readback_prompt(track, brief, lang, previous=None, note=None):
    correction = ""
    if previous is not None:
        correction = READBACK_CORRECTION.format(note=(note or "").strip() or "(no note)",
                                                previous=previous.strip())
    return READBACK.format(agent=track["producer"], task=track["task"],
                           language=READBACK_LANGUAGES.get(lang, "English"),
                           brief=brief.strip(), correction=correction)


def _final_result(stdout):
    """The CLI's single JSON final result: the last line that parses as an object."""
    for line in reversed((stdout or "").strip().splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if isinstance(obj, dict):
                return obj
    return None


def _stopped(root, run_id):
    try:
        return read_run(root, run_id).get("status") == "stopped"
    except Refused:
        return True


def _call_cli(root, run_id, recipe, track, agent, argv, prompt, rel, limit=4000):
    """Run one CLI session as `agent` and keep its final result under the run dir.
    Returns (seconds, state, kept) where state is ended, error or timeout."""
    env = dict(os.environ)
    env["CLAUDE_HARNESS_AGENT_ID"] = agent
    t0 = time.monotonic()
    timeout = effective(recipe, track, "timeout")
    code, out, err, state = _run_bounded(argv, prompt, resolve_root(root), env, timeout)
    seconds = round(time.monotonic() - t0, 1)
    final = _final_result(out)
    if state == "ended" and (code != 0 or final is None or final.get("is_error")):
        state = "error"
    keep = {"exit": code, "seconds": seconds, "state": state}
    if final:
        for k in ("is_error", "subtype", "duration_ms", "num_turns", "total_cost_usd"):
            if k in final:
                keep[k] = final[k]
        keep["result"] = str(final.get("result", ""))[:limit]
    elif err:
        keep["stderr_tail"] = err.strip()[-1000:]
    hc.atomic_write_json(runs_dir(root) / run_id / rel, keep)
    return seconds, state, keep


def run_step(root, run_id, recipe, track, role, rnd, agreed=None):
    """One agent session. Returns the board status of the track's task afterwards, or
    None when the run was stopped."""
    if _stopped(root, run_id):
        return None
    agent = track["producer"] if role == "producer" else track["verifier"]
    step = {"track": track["task"], "role": role, "round": rnd, "agent": agent,
            "status": "running", "started": hc.now_iso(), "ended": None,
            "verdict": None, "result_file": None}

    def add(run):
        run["steps"].append(step)
        for t in run["tracks"]:
            if t["task"] == track["task"]:
                t["status"], t["round"] = "running", rnd
    run = update_run(root, run_id, add)
    index = len(run["steps"]) - 1
    _event(root, "flow_step_started", run=run_id, task=track["task"], role=role,
           round=rnd, step_agent=agent)
    rel = "{}-{}-{}.json".format(track["task"], role, rnd)
    seconds, state, _ = _call_cli(root, run_id, recipe, track, agent,
                                  claude_argv(recipe, track),
                                  build_prompt(recipe, track, role, agreed), rel)
    board_status = _task_status(root, track["task"])

    def finish(run):
        s = run["steps"][index]
        if run.get("status") == "stopped":
            s["status"] = "stopped"
        else:
            s["status"] = state
        s["ended"] = hc.now_iso()
        s["seconds"] = seconds
        s["result_file"] = rel
        s["verdict"] = board_status
    update_run(root, run_id, finish)
    _event(root, "flow_step_ended", run=run_id, task=track["task"], role=role, round=rnd,
           step_agent=agent, state=state, board_status=board_status, seconds=seconds)
    return None if _stopped(root, run_id) else board_status


def _refresh_status(run):
    """A live run waits on the operator while any of its readings is ready to decide."""
    if run.get("status") in ("running", "awaiting_readback"):
        ready = any((t.get("readback") or {}).get("status") == "ready"
                    for t in run.get("tracks", []))
        run["status"] = "awaiting_readback" if ready else "running"


def _set_readback(root, run_id, task, **fields):
    def fn(run):
        for t in run["tracks"]:
            if t["task"] == task:
                rb = t.get("readback") or {}
                rb.update(fields)
                t["readback"] = rb
        _refresh_status(run)
    return update_run(root, run_id, fn)


def run_readback(root, run_id, recipe, track, brief, n, lang, previous=None, note=None):
    """One reading session in plan mode. Returns (state, text); state is None when the
    run was stopped."""
    if _stopped(root, run_id):
        return None, ""
    agent = track["producer"]
    step = {"track": track["task"], "role": "readback", "round": n, "agent": agent,
            "status": "running", "started": hc.now_iso(), "ended": None,
            "verdict": None, "result_file": None}

    def add(run):
        run["steps"].append(step)
        for t in run["tracks"]:
            if t["task"] == track["task"]:
                t["status"] = "reading"
                t["readback"] = {"status": "running", "round": n, "brief": brief,
                                 "text": None, "decision": None}
        _refresh_status(run)
    run = update_run(root, run_id, add)
    index = len(run["steps"]) - 1
    _event(root, "flow_step_started", run=run_id, task=track["task"], role="readback",
           round=n, step_agent=agent)
    rel = "{}-readback-{}.json".format(track["task"], n)
    seconds, state, keep = _call_cli(
        root, run_id, recipe, track, agent, readback_argv(recipe, track),
        build_readback_prompt(track, brief, lang, previous, note), rel, limit=MAX_READING)
    text = keep.get("result", "").strip() if state == "ended" else ""
    ok = bool(text)

    def finish(run):
        s = run["steps"][index]
        s["status"] = "stopped" if run.get("status") == "stopped" else state
        s["ended"] = hc.now_iso()
        s["seconds"] = seconds
        s["result_file"] = rel
        for t in run["tracks"]:
            if t["task"] == track["task"]:
                rb = t.get("readback") or {}
                rb.update(status="ready" if ok else "failed", text=text, seconds=seconds)
                t["readback"] = rb
        _refresh_status(run)
    update_run(root, run_id, finish)
    _event(root, "flow_readback_ready" if ok else "flow_step_ended", run=run_id,
           task=track["task"], role="readback", round=n, step_agent=agent, state=state,
           seconds=seconds)
    if _stopped(root, run_id):
        return None, ""
    return state, text


def wait_readback(root, run_id, task, n):
    """Poll run.json until the operator decides reading `n` of `task`. Returns the
    decision dict, None when the run was stopped, or {"kind": "expired"}."""
    poll = float(os.environ.get(READBACK_POLL_ENV) or READBACK_POLL)
    deadline = time.monotonic() + READBACK_WAIT
    while True:
        try:
            run = read_run(root, run_id)
        except Refused:
            return None
        if run.get("status") == "stopped":
            return None
        for t in run.get("tracks", []):
            if t["task"] == task:
                rb = t.get("readback") or {}
                if rb.get("decision") and rb.get("round") == n:
                    return rb["decision"]
        left = deadline - time.monotonic()
        if left <= 0:  # the read above came after the deadline: a decision in time is seen
            return {"kind": "expired"}
        time.sleep(min(poll, left))


def readback_track(root, run_id, recipe, track, lang):
    """Readings until the operator approves one. Returns {"brief", "reading"} when one is
    approved, None when the run was stopped, or {"failed": reason}."""
    brief, previous, note = track["brief"], None, None
    for n in range(1, MAX_READBACKS + 1):
        state, text = run_readback(root, run_id, recipe, track, brief, n, lang,
                                   previous, note)
        if state is None:
            return None
        if not text:
            return {"failed": "failed: the reading ended '{}'".format(state)}
        d = wait_readback(root, run_id, track["task"], n)
        if d is None:
            return None
        if d.get("kind") == "approve":
            _set_readback(root, run_id, track["task"])  # refresh the run's status
            return {"brief": brief, "reading": text}
        if d.get("kind") != "correct":
            return {"failed": "failed: nobody decided the reading"}
        brief = (d.get("brief") or "").strip() or brief
        previous, note = text, d.get("note") or ""
    return {"failed": "failed: the reading was corrected {} times".format(MAX_READBACKS)}


def run_track(root, run_id, recipe, track, agreed=None):
    """Producer, then verifier, up to `rounds`. Returns the track's final status."""
    rounds = effective(recipe, track, "rounds")
    outcome = "failed"
    for rnd in range(1, rounds + 1):
        status = _task_status(root, track["task"])
        if status == "done":
            outcome = "done"
            break
        skip_producer = (rnd == 1 and track.get("verify_first")) or status == "review"
        if not skip_producer:
            status = run_step(root, run_id, recipe, track, "producer", rnd, agreed)
            if status is None:
                return "stopped"
            if status != "review":
                outcome = "failed: producer left the task '{}'".format(status)
                break
        status = run_step(root, run_id, recipe, track, "verifier", rnd, agreed)
        if status is None:
            return "stopped"
        if status == "done":
            outcome = "done"
            break
        if status == "open":
            outcome = "sent back"
            continue
        outcome = "failed: verifier left the task '{}'".format(status)
        break
    return outcome


def _set_track(root, run_id, task, status):
    def fn(run):
        for t in run["tracks"]:
            if t["task"] == task:
                t["status"] = status
                rb = t.get("readback")
                if rb and rb.get("status") in ("running", "ready") and status != "reading":
                    # a reading nobody can decide any more
                    rb["status"] = "stopped" if status == "stopped" else "failed"
        _refresh_status(run)
    update_run(root, run_id, fn)


SUITE_RE = re.compile(r"(\d+) (passed|failed|skipped|errors?)")
MAX_GATE_FAILURES = 30


def run_suite(root):
    """fast_tests.py once, over the whole suite. Returns the gate's suite record."""
    script = _harness(root) / "bin" / "fast_tests.py"
    if not script.is_file():
        return {"exit": None, "summary": "no fast_tests.py under this root"}
    t0 = time.monotonic()
    env = dict(os.environ)
    env["CLAUDE_HARNESS_AGENT_ID"] = RUNNER
    cp = subprocess.run([sys.executable, str(script)], cwd=str(resolve_root(root)), env=env,
                        universal_newlines=True, stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT)
    lines = [l for l in cp.stdout.strip().splitlines() if l.strip()]
    last = lines[-1] if lines else ""
    counts = {}
    for n, k in SUITE_RE.findall(last):
        counts["errors" if k.startswith("error") else k] = int(n)
    # Name what failed: a gate that only counts failures cannot be checked again later.
    failures = [_redact(l.strip()[:300]) for l in lines
                if l.startswith(("FAILED ", "ERROR "))][:MAX_GATE_FAILURES]
    return {"exit": cp.returncode, "summary": _redact(last[:300]), "counts": counts,
            "failures": failures, "seconds": round(time.monotonic() - t0, 1)}


EXPLAIN = """You are explaining a finished wave of the Universal Agent Harness to its \
operator, who must now approve it or reject it. The operator does not work inside this \
code base: write so that a smart person outside it understands on the first reading.

Do not change any file. You may read files in this repository to check what you say.

Answer in {language}, in plain words and short sentences. No markdown headings, no code \
blocks, no backticks, no emoji; write numbers in digits. Exactly these six parts, each \
starting with its number:
1. What changed: two or three sentences, without jargon.
2. Why it matters: one concrete example, with numbers when you can count them.
3. Files: each changed file and, in a few words, what changed in it.
4. How it was checked: the tests the producer added or ran, and what the verifier said.
5. Risks or doubts: what could go wrong, or "none found".
6. My recommendation: approve or reject, and the one reason that decides it.

The wave, as JSON:
{wave}

The diff against the last commit of the files the wave's producers locked (it may be cut;
if they locked none, the whole working tree):
{diff}
"""
EXPLAIN_ARGS = ["--permission-mode", "plan", "--disallowedTools", "Edit", "Write",
                "NotebookEdit", "Bash"]
EXPLAINER = "wave-explainer"
EXPLAIN_TIMEOUT = 600
MAX_EXPLANATION = 6000
MAX_DIFF = 30000
BOOKKEEPING = (".harness/blackboard.json", ".harness/state.json", ".harness/tasks/",
               ".harness/runs/", ".harness/logs/", ".harness/locks/")
_explaining = threading.Lock()


def _git(root, *args):
    """git's output as UTF-8 text, with paths unquoted so they match the raw paths a lock
    records ("café.py", not "caf\\303\\251.py")."""
    try:
        cp = subprocess.run(["git", "-c", "core.quotePath=false"] + list(args),
                            cwd=str(resolve_root(root)), encoding="utf-8", errors="replace",
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    except OSError:
        return ""
    return cp.stdout if cp.returncode == 0 else ""


def _events(root):
    path = _harness(root) / "logs" / "events.jsonl"
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if isinstance(e, dict):
            out.append(e)
    return out


def wave_paths(root, run, events=None):
    """The paths the run's producers locked while it ran: the files the wave meant to
    change. Every write in the harness takes a lock first, so this leaves out whatever
    else sits uncommitted in the working tree."""
    producers = {t.get("producer") for t in (run.get("recipe") or {}).get("tracks") or []}
    start, paths = run.get("started") or "", []
    for e in events if events is not None else _events(root):
        if (e.get("event") == "lock_acquired" and e.get("holder") in producers
                and (e.get("ts") or "") >= start and e.get("path") not in paths):
            paths.append(e.get("path"))
    return [p for p in paths if p]


def _later_full_runs(root, run, events):
    """Full-suite runs after the gate's own: they settle failures the gate could not name."""
    tests = list((_harness(root) / "tests").glob("test_*.py"))
    floor = max(10, int(0.9 * len(tests)))
    after = (run.get("gate") or {}).get("suite") and run.get("ended") or ""
    return [{"ts": e.get("ts"), "by": e.get("agent"), "counts": e.get("counts")}
            for e in events if e.get("event") == "tests_run" and (e.get("ts") or "") > after
            and (e.get("file_count") or 0) >= floor][-3:]


def wave_files(root, paths=None):
    """[{path, added, removed, new}] of the working tree against HEAD, without the
    board's own bookkeeping files, and only `paths` when given."""
    keep = (lambda path: path in paths) if paths else (lambda path: True)
    out = []
    # -z: one NUL-terminated record per file, never quoted; --no-renames: one path each.
    for rec in _git(root, "diff", "--numstat", "-z", "--no-renames", "HEAD").split("\0"):
        parts = rec.split("\t", 2)  # a path may itself hold a tab
        if len(parts) == 3 and not parts[2].startswith(BOOKKEEPING) and keep(parts[2]):
            a, r, path = parts
            out.append({"path": path, "added": int(a) if a.isdigit() else None,
                        "removed": int(r) if r.isdigit() else None, "new": False})
    for path in _git(root, "ls-files", "-z", "--others", "--exclude-standard").split("\0"):
        if path and not path.startswith(BOOKKEEPING) and keep(path):
            try:
                n = len((resolve_root(root) / path).read_text(
                    encoding="utf-8", errors="replace").splitlines())
            except OSError:
                n = None
            out.append({"path": path, "added": n, "removed": 0, "new": True})
    return out


def _wave_diff(root, files):
    tracked = [f["path"] for f in files if not f["new"]]
    text = _git(root, "diff", "HEAD", "--", *tracked) if tracked else ""
    for f in files:
        if f["new"]:
            try:
                body = (resolve_root(root) / f["path"]).read_text(encoding="utf-8",
                                                                   errors="replace")
            except OSError:
                continue
            text += "\nnew file {}:\n{}".format(f["path"], body[:4000])
    return _redact(text[:MAX_DIFF]) or "(no diff: the work may already be committed)"


def _wave_facts(root, run, events=()):
    tracks = []
    for t in run.get("tracks", []):
        spec = next((rt for rt in run["recipe"]["tracks"] if rt["task"] == t["task"]), {})
        steps = []
        for st in run.get("steps", []):
            if st.get("track") == t["task"] and st.get("result_file"):
                kept = od._read_json(runs_dir(root) / run["id"] / st["result_file"]) or {}
                steps.append({"role": st.get("role"), "round": st.get("round"),
                              "board_after": st.get("verdict"),
                              "result": str(kept.get("result", ""))[:1500]})
        notes = []
        for task in (t["task"], t.get("verify_task")):
            rec = od._read_json(_harness(root) / "tasks" / "{}.json".format(task)) or {}
            notes += [{"task": task, "agent": n.get("agent"), "note": str(n.get("note"))[:800]}
                      for n in (rec.get("notes") or [])[-4:] if isinstance(n, dict)]
        tracks.append({"task": t["task"], "final_status": t.get("status"),
                       "title": spec.get("title"), "brief": spec.get("brief"),
                       "steps": steps, "notes": notes})
    return {"run": run["id"], "flow": run.get("flow"), "tracks": tracks,
            "suite": (run.get("gate") or {}).get("suite"),
            "later_full_suite_runs": _later_full_runs(root, run, events)}


_live = set()  # process-group ids of CLI sessions in flight in this process
_live_lock = threading.RLock()


def kill_live():
    """SIGKILL every CLI session group this process has in flight. Safe from any thread
    and from a signal handler."""
    with _live_lock:
        pgids = list(_live)
    for pgid in pgids:
        try:
            os.killpg(pgid, signal.SIGKILL)
        except OSError:
            pass


atexit.register(kill_live)


def _on_driver_signal(signum, frame):
    kill_live()
    signal.signal(signum, signal.SIG_DFL)
    os.kill(os.getpid(), signum)


def _run_bounded(argv, prompt, cwd, env, timeout):
    """(exit code, stdout, stderr, state) of one CLI session, state ended, error or
    timeout, never waiting past `timeout`. The session runs in its own process group:
    at the bound the whole group is killed and the pipes are closed without waiting for
    EOF, so a child that holds stdout cannot hold the caller. Residual: a child that
    left the group (setsid) keeps running, but the caller is not held by it. The group
    is listed in `_live` while it runs, so the driver's SIGTERM handler and exit can
    kill it (stop() only signals the driver's own group). Every process is waited for.

    Two residuals found in review. (a) A process that a session leaves behind after the
    session ended by itself stays in that session's process group, so stop() no longer
    signals it; before the session got its own group it shared the driver's group.
    (b) A signal that lands between the start of a session and its registration in
    `_live` misses that one session."""
    try:
        proc = subprocess.Popen(argv, cwd=str(cwd), env=env, universal_newlines=True,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, start_new_session=True)
    except OSError as e:
        return None, "", str(e), "error"
    with _live_lock:
        _live.add(proc.pid)
    try:
        out, err = proc.communicate(prompt, timeout=timeout)
        return proc.returncode, out, err, "ended"
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            proc.kill()
        proc.wait()
        for pipe in (proc.stdin, proc.stdout, proc.stderr):
            if pipe:
                pipe.close()
        return None, "", "", "timeout"
    finally:
        with _live_lock:
            _live.discard(proc.pid)


def explain(root, run_id, lang=None):
    """Write gate.explanation for a run that is no longer working. Returns the record."""
    root = resolve_root(root)
    run = read_run(root, run_id)
    if run.get("status") == "enqueued":
        raise Refused("{} never started; there is no wave to explain".format(run_id))
    if run.get("status") in ("running", "awaiting_readback"):
        raise Refused("{} is still working; it is explained at its gate".format(run_id))
    if not isinstance(run.get("recipe"), dict) or not isinstance(
            run["recipe"].get("tracks"), list):
        raise Refused("{} has no readable recipe".format(run_id))
    lang = lang or run.get("lang") or "en"
    if lang not in READBACK_LANGUAGES:
        raise Refused("lang must be one of: {}".format(", ".join(sorted(READBACK_LANGUAGES))))
    if not _explaining.acquire(blocking=False):
        raise Refused("an explanation is already being written")
    try:
        events = _events(root)
        paths = wave_paths(root, run, events)
        files = wave_files(root, paths)
        wave = json.dumps(_wave_facts(root, run, events), ensure_ascii=False, indent=1)[:20000]
        prompt = EXPLAIN.format(language=READBACK_LANGUAGES[lang], wave=_redact(wave),
                                diff=_wave_diff(root, files))
        binary = os.environ.get(CLAUDE_BIN_ENV) or "claude"
        argv = ([binary, "-p", "--output-format", "json",
                 "--model", (run["recipe"].get("defaults") or {}).get("model") or
                 BUILTIN_DEFAULTS["model"], "--effort", "medium"] + EXPLAIN_ARGS)
        env = dict(os.environ)
        env["CLAUDE_HARNESS_AGENT_ID"] = EXPLAINER
        t0 = time.monotonic()
        code, out, _err, state = _run_bounded(argv, prompt, root, env, EXPLAIN_TIMEOUT)
        seconds = round(time.monotonic() - t0, 1)
    finally:
        _explaining.release()
    final = _final_result(out)
    if state == "ended" and (code != 0 or final is None or final.get("is_error")):
        state = "error"
    text = _redact(str((final or {}).get("result", "")).strip())[:MAX_EXPLANATION]
    record = {"state": state if text else ("error" if state == "ended" else state),
              "text": text if state == "ended" else "", "seconds": seconds, "lang": lang,
              "files": files, "scope": "locked" if paths else "working_tree",
              "ts": hc.now_iso()}

    def put(r):
        r.setdefault("gate", {})["explanation"] = record
    update_run(root, run_id, put)
    _event(root, "flow_wave_explained", run=run_id, state=record["state"], seconds=seconds,
           files=len(files))
    return record


def _redact(text):
    home = str(Path.home())
    return text.replace(home, "~") if home and home != "/" else text


def drive(root, run_id):
    """The body of an agents run: every track in parallel, then the gate."""
    root = resolve_root(root)
    run = read_run(root, run_id)
    recipe = run["recipe"]
    results = {}

    def work(track):
        try:
            agreed = None
            if recipe.get("readback"):
                agreed = readback_track(root, run_id, recipe, track, run.get("lang", "en"))
                if agreed is None:
                    results[track["task"]] = "stopped"
                    _set_track(root, run_id, track["task"], "stopped")
                    return
                if "failed" in agreed:
                    results[track["task"]] = agreed["failed"]
                    _set_track(root, run_id, track["task"], agreed["failed"])
                    return
                _set_track(root, run_id, track["task"], "pending")
            results[track["task"]] = run_track(root, run_id, recipe, track, agreed)
        except Exception as e:  # one broken track never takes the others down
            results[track["task"]] = "failed: {}".format(type(e).__name__)
        _set_track(root, run_id, track["task"], results[track["task"]])

    threads = [threading.Thread(target=work, args=(t,)) for t in recipe["tracks"]]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    if _stopped(root, run_id):
        return read_run(root, run_id)
    ok = all(v == "done" for v in results.values())
    if recipe.get("gate", True):
        suite = run_suite(root)

        def gate(run):
            if run.get("status") == "stopped":
                return
            run["gate"]["suite"] = suite
            run["gate"]["status"] = "pending"
            run["status"] = "awaiting_operator"
            run["ended"] = hc.now_iso()
        run = update_run(root, run_id, gate)
        _event(root, "flow_gate_ready", run=run_id, suite_exit=suite.get("exit"),
               tracks_done=sum(v == "done" for v in results.values()), tracks=len(results))
        if run.get("status") == "awaiting_operator":
            try:
                explain(root, run_id)
            except Exception:  # the explanation informs the gate; it never blocks it
                pass
            run = read_run(root, run_id)
    else:
        def end(run):
            if run.get("status") != "stopped":
                run["status"] = "finished" if ok else "failed"
                run["ended"] = hc.now_iso()
        run = update_run(root, run_id, end)
    _event(root, "flow_run_ended", run=run_id, status=run.get("status"))
    return run


# ---------------------------------------------------------------- gate and stop

def gate(root, run_id, decision, note="", via="cli"):
    return od.record_gate_decision(root, run_id, decision, note=note, by=od.OPERATOR, via=via)


def readback(root, run_id, task, decision, brief=None, note="", via="cli"):
    return od.record_readback_decision(root, run_id, task, decision, brief=brief, note=note,
                                       by=od.OPERATOR, via=via)


PROC_DIR = "/proc"  # Linux; missing on macOS and Windows


def _command_line(pid):
    """The whole command line of a process, or "" when it cannot be read.

    Linux keeps it in /proc, which needs no ps. Elsewhere it is asked of ps, with -ww:
    without it, ps may cut the line at COLUMNS, and a cut line hides our own driver."""
    try:
        with open(os.path.join(PROC_DIR, str(pid), "cmdline"), "rb") as fh:
            raw = fh.read()
        if raw:
            return raw.replace(b"\0", b" ").decode("utf-8", "replace")
    except OSError:
        pass
    try:
        return subprocess.run(["ps", "-ww", "-o", "command=", "-p", str(pid)],
                              universal_newlines=True, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL).stdout
    except OSError:
        return ""


def _is_our_driver(pid):
    try:
        os.kill(pid, 0)
    except (OSError, TypeError):
        return False
    line = _command_line(pid)
    return "flow_runner.py" in line and "_drive" in line


def stop(root, run_id):
    """Mark the run stopped, then end its driver and every agent it started.

    The driver's SIGTERM handler kills the sessions registered in `_live`; a process left
    behind by a session that ended by itself, and a session not yet registered when the
    signal lands, are not reached (see `_run_bounded`)."""
    root = resolve_root(root)
    state = {}

    def fn(run):
        if run.get("status") not in ("running", "awaiting_readback"):
            raise Refused("{} is '{}', only a running run can be stopped".format(
                run_id, run.get("status")))
        state["pid"] = run.get("pid")
        run["status"] = "stopped"
        run["ended"] = hc.now_iso()
        for s in run["steps"]:
            if s.get("status") == "running":
                s["status"] = "stopped"
                s["ended"] = hc.now_iso()
    run = update_run(root, run_id, fn)
    pid = state.get("pid")
    killed = False
    if isinstance(pid, int) and hasattr(os, "killpg") and _is_our_driver(pid):
        try:
            os.killpg(pid, signal.SIGTERM)
            killed = True
        except OSError:
            pass
    _event(root, "flow_run_stopped", run=run_id, signalled=killed)
    run["signalled"] = killed
    return run


# ---------------------------------------------------------------- CLI

def _print(obj, as_json):
    if as_json:
        print(json.dumps(obj, indent=2, ensure_ascii=False))
    elif isinstance(obj, list):
        for row in obj:
            print("  ".join(str(row.get(k, "")) for k in row))
    elif isinstance(obj, dict):
        for k in ("id", "flow", "mode", "status", "started", "ended"):
            if k in obj:
                print("{:8} {}".format(k, obj[k]))
        for t in obj.get("tracks", []):
            print("track    {} -> {}  {} / {}  {}".format(
                t["task"], t["verify_task"], t["producer"], t["verifier"], t["status"]))
            rb = t.get("readback") or {}
            if rb.get("status") == "ready":
                print("reading  {} (round {}), waiting for the operator:\n{}".format(
                    t["task"], rb.get("round"), rb.get("text", "")))
        if obj.get("gate"):
            print("gate     {}  {}".format(obj["gate"].get("status"),
                                           (obj["gate"].get("suite") or {}).get("summary", "")))
    else:
        print(obj)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--root", default=None, help="repository root (default: this checkout)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("list", help="list flow recipes")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("validate", help="check a recipe")
    p.add_argument("name")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("launch", help="start a run")
    p.add_argument("name")
    p.add_argument("--mode", required=True, choices=("agents", "enqueue"))
    p.add_argument("--foreground", action="store_true", help="drive in this process")
    p.add_argument("--lang", default="en", choices=sorted(READBACK_LANGUAGES),
                   help="the language the producers write their reading in")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("status", help="runs, or one run")
    p.add_argument("run", nargs="?")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("gate", help="approve or reject a run waiting at its gate")
    p.add_argument("run")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--approve", action="store_true")
    g.add_argument("--reject", action="store_true")
    p.add_argument("--note", default="")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("readback", help="approve or correct a producer's reading")
    p.add_argument("run")
    p.add_argument("--task", required=True)
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--approve", action="store_true")
    g.add_argument("--correct", action="store_true")
    p.add_argument("--note", default="")
    p.add_argument("--brief-file", default=None, help="a corrected brief, read from a file")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("stop", help="stop a running run")
    p.add_argument("run")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("explain", help="write the plain-words explanation of a run")
    p.add_argument("run")
    p.add_argument("--lang", default=None, choices=sorted(READBACK_LANGUAGES))
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("_drive", help=argparse.SUPPRESS)
    p.add_argument("run")
    a = ap.parse_args(argv)
    root = resolve_root(a.root)
    try:
        if a.cmd == "list":
            _print(list_flows(root), a.json)
        elif a.cmd == "validate":
            problems = validate(root, load_recipe(root, a.name), a.name)
            _print({"name": a.name, "valid": not problems, "problems": problems}, True)
            return 0 if not problems else 2
        elif a.cmd == "launch":
            _print(launch(root, a.name, a.mode, foreground=a.foreground, lang=a.lang), a.json)
        elif a.cmd == "status":
            _print(read_run(root, a.run) if a.run else list_runs(root), a.json)
        elif a.cmd == "gate":
            _print(gate(root, a.run, "approve" if a.approve else "reject", a.note), a.json)
        elif a.cmd == "readback":
            brief = None
            if a.brief_file:
                brief = Path(a.brief_file).read_text(encoding="utf-8")
            _print(readback(root, a.run, a.task, "approve" if a.approve else "correct",
                            brief=brief, note=a.note), a.json)
        elif a.cmd == "stop":
            _print(stop(root, a.run), a.json)
        elif a.cmd == "explain":
            rec = explain(root, a.run, a.lang)
            if a.json:
                _print(rec, True)
            else:
                print(rec["text"] or "({})".format(rec["state"]))
            return 0 if rec["state"] == "ended" else 1
        elif a.cmd == "_drive":
            # Each CLI session has its own process group, so stop()'s SIGTERM to the
            # driver's group no longer reaches it: the driver ends them itself.
            for sig in (signal.SIGTERM, signal.SIGINT):
                signal.signal(sig, _on_driver_signal)
            drive(root, a.run)
    except od.Refused as e:
        print("refused: {}".format(e), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
