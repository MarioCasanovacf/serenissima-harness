#!/usr/bin/env python3
"""assistant.py - the console's assistant: the operator asks, a Claude Code session that
can read the repository and change nothing answers. Standard library only, Python 3.9.

    assistant.py [--root R] ask "<question>" [--session S] [--lang es|en] [--json]

Each question runs the Claude Code CLI once in print mode, in plan mode (it reads, it
never writes), with Edit, Write, NotebookEdit and Bash also disallowed, so it reads with
Read, Grep and Glob only, as agent `assistant`.
The prompt carries a context packet: what the console shows right now (board, agents,
runs, readings, gates, decisions, recent events). A follow-up passes the previous
answer's session id, so the conversation goes on (--resume).

PROPOSALS
  The assistant never acts. When the operator asks for an act, it may add one line
  `PROPOSE {json}` per act after its answer. Only the kinds in PROPOSAL_KINDS survive,
  each field checked; anything else is dropped and counted. The console shows each
  proposal as a card and runs it only when the operator presses Confirm, through the
  route the button for that act already uses. This module has no write path of its own:
  it writes one event line per answer, with counts and no text.

One question at a time: a second question while one runs is refused.
HARNESS_CLAUDE_BIN names the CLI executable (default `claude`); tests point it at a fake.
HARNESS_ASSISTANT_MODEL and HARNESS_ASSISTANT_EFFORT choose the model (default sonnet)
and the effort (default medium).
"""
import argparse
import json
import os
import re
import sys
import threading
import time

import harness_common as hc
import flow_runner as fr
import operator_desk as od

AGENT = "assistant"
MODEL_ENV = "HARNESS_ASSISTANT_MODEL"
EFFORT_ENV = "HARNESS_ASSISTANT_EFFORT"
DEFAULT_MODEL = "sonnet"
DEFAULT_EFFORT = "medium"
READ_ONLY_ARGS = ["--permission-mode", "plan", "--disallowedTools", "Edit", "Write",
                  "NotebookEdit", "Bash"]
TIMEOUT = 240
MAX_QUESTION = 2000
MAX_CONTEXT = 24000
MAX_ANSWER = 4000
MAX_PROPOSALS = 5
MAX_NOTE = 500
MAX_PROPOSAL_LINE = 2000
WORDS = 90
LANGUAGES = {"es": "Spanish", "en": "English"}
SESSION_RE = re.compile(r"[0-9A-Za-z][0-9A-Za-z-]{7,63}")  # never starts with a dash

# Every pattern is applied with fullmatch, so a trailing newline never passes.
TASK = re.compile(r"T-\d{3,}")
DECISION = re.compile(r"D-\d{3,}")
RUN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
FLOW = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
CHOICE = re.compile(r"[^\n]{1,200}")
NOTE = "note"

# kind -> {field: a compiled pattern, a tuple of allowed values, or NOTE (optional text)}
PROPOSAL_KINDS = {
    "verdict": {"task": TASK, "outcome": ("done", "open"), "note": NOTE},
    "gate": {"run": RUN, "decision": ("approve", "reject"), "note": NOTE},
    "readback": {"run": RUN, "task": TASK, "decision": ("approve", "correct"), "note": NOTE},
    "rule": {"decision": DECISION, "choice": CHOICE, "note": NOTE},
    "launch": {"flow": FLOW, "mode": ("agents", "enqueue")},
    "stop": {"run": RUN},
}

PROMPT = """You are the assistant of the Universal Agent Harness console, in this \
repository. The operator talks to you and hears your answer read aloud.

Rules:
- Answer in {language}, in at most {words} words, in short spoken sentences. No markdown, \
no lists, no code, no emoji. Write numbers in digits.
- You may read files to answer. You never change anything and you run no commands.
- What the console shows right now is in the context below. Trust it over memory, and \
say so when it does not answer the question.
- If the operator asks you to do something, do not do it: propose it. After your answer \
add one line per act, exactly `PROPOSE ` followed by one JSON object on the same line. \
Nothing happens until the operator presses Confirm. The only kinds are:
  PROPOSE {{"kind": "verdict", "task": "T-123", "outcome": "done", "note": "why"}}   (outcome done or open)
  PROPOSE {{"kind": "gate", "run": "<run id>", "decision": "approve", "note": "why"}}   (approve or reject)
  PROPOSE {{"kind": "readback", "run": "<run id>", "task": "T-123", "decision": "approve", "note": "what to correct"}}   (approve or correct)
  PROPOSE {{"kind": "rule", "decision": "D-001", "choice": "<one of its options>", "note": "why"}}
  PROPOSE {{"kind": "launch", "flow": "<flow name>", "mode": "agents"}}   (agents or enqueue)
  PROPOSE {{"kind": "stop", "run": "<run id>"}}
  Propose only acts the context shows are possible now, and say in your answer what you \
propose.
{tail}"""

TAIL = """
Context (JSON, as of {ts}):
{context}

The operator says:
{question}
"""


def check_proposal(obj):
    """The proposal with only its known fields, or None when any field fails."""
    if not isinstance(obj, dict) or not isinstance(obj.get("kind"), str):
        return None
    spec = PROPOSAL_KINDS.get(obj["kind"])
    if spec is None:
        return None
    out = {"kind": obj["kind"]}
    for field, rule in spec.items():
        value = obj.get(field)
        if rule == NOTE:
            if value is None:
                continue
            if not isinstance(value, str) or len(value) > MAX_NOTE:
                return None
            out[field] = value.strip()
        elif isinstance(rule, tuple):
            if value not in rule:
                return None
            out[field] = value
        else:
            if not isinstance(value, str) or not rule.fullmatch(value):
                return None
            out[field] = value
    if out["kind"] == "readback" and out["decision"] == "correct" and not out.get("note"):
        return None
    return out


def split_answer(text):
    """(spoken text, proposals, dropped count) from the CLI's final result text."""
    spoken, proposals, dropped = [], [], 0
    for line in (text or "").splitlines():
        s = line.strip().strip("`").strip()
        if s.startswith("PROPOSE"):
            try:
                p = check_proposal(json.loads(s[len("PROPOSE"):].strip())) \
                    if len(s) <= MAX_PROPOSAL_LINE else None
            except (ValueError, RecursionError):
                p = None
            if p is not None and len(proposals) < MAX_PROPOSALS and p not in proposals:
                proposals.append(p)
            else:
                dropped += 1
        else:
            spoken.append(line)
    return "\n".join(spoken).strip()[:MAX_ANSWER], proposals, dropped


def _context_text(context):
    """The context as compact JSON within MAX_CONTEXT, trimming the longest lists first."""
    ctx = dict(context or {})
    text = json.dumps(ctx, ensure_ascii=False, separators=(",", ":"), default=str)
    while len(text) > MAX_CONTEXT:
        lists = [(len(json.dumps(v, default=str)), k) for k, v in ctx.items()
                 if isinstance(v, list) and v]
        if not lists:
            return text[:MAX_CONTEXT]
        _, key = max(lists)
        ctx[key] = ctx[key][:len(ctx[key]) // 2]
        text = json.dumps(ctx, ensure_ascii=False, separators=(",", ":"), default=str)
    return text


def build_prompt(question, context, lang, follow_up=False):
    tail = TAIL.format(ts=hc.now_iso(), context=_context_text(context), question=question)
    if follow_up:
        return ("The operator asks again. Same rules as before, in {}.\n".format(
            LANGUAGES[lang]) + tail)
    return PROMPT.format(language=LANGUAGES[lang], words=WORDS, tail=tail)


def assistant_argv(session=None):
    binary = os.environ.get(fr.CLAUDE_BIN_ENV) or "claude"
    argv = [binary, "-p", "--output-format", "json",
            "--model", os.environ.get(MODEL_ENV) or DEFAULT_MODEL,
            "--effort", os.environ.get(EFFORT_ENV) or DEFAULT_EFFORT] + READ_ONLY_ARGS
    if session:
        argv += ["--resume", session]
    if any(f in fr.DENIED_FLAGS for f in argv) or any(
            v in f for f in argv for v in fr.DENIED_VALUES):
        raise od.Refused("refusing to start an assistant that skips permissions")
    return argv


_busy = threading.Lock()


def ask(root, question, context=None, session=None, lang="es"):
    """Ask once. Returns {state, text, proposals, dropped, session, seconds, lang}; state
    is ended, error or timeout. Raises Refused when the question is not asked at all.

    The session runs in its own process group through flow_runner._run_bounded: at TIMEOUT
    the whole group is killed and the call returns without waiting on pipes a child holds.
    This runs on a console request thread, so nothing here installs a signal handler. An
    in-flight session is killed when the console exits normally (flow_runner registers an
    atexit hook that kills every live group, from any thread); if the console is killed
    by SIGTERM or SIGKILL no hook runs, and the session keeps running with nothing left to bound it. A child that calls setsid leaves the group and survives, but never holds the caller."""
    root = fr.resolve_root(root)
    question = (question or "").strip()
    if not question:
        raise od.Refused("ask a question")
    if len(question) > MAX_QUESTION:
        raise od.Refused("the question is longer than {} characters".format(MAX_QUESTION))
    if lang not in LANGUAGES:
        raise od.Refused("lang must be one of: {}".format(", ".join(sorted(LANGUAGES))))
    if session is not None and (not isinstance(session, str)
                                or not SESSION_RE.fullmatch(session)):
        raise od.Refused("that is not a session id")
    argv = assistant_argv(session)
    if not _busy.acquire(blocking=False):
        raise od.Refused("the assistant is still answering the previous question")
    try:
        env = dict(os.environ)
        env["CLAUDE_HARNESS_AGENT_ID"] = AGENT
        t0 = time.monotonic()
        code, out, err, state = fr._run_bounded(
            argv, build_prompt(question, context, lang, bool(session)), root, env, TIMEOUT)
        seconds = round(time.monotonic() - t0, 1)
    finally:
        _busy.release()
    final = fr._final_result(out)
    if state == "ended" and (code != 0 or final is None or final.get("is_error")):
        state = "error"
    text, proposals, dropped = split_answer(str((final or {}).get("result", "")))
    result = {"state": state, "text": text if state == "ended" else "",
              "proposals": proposals if state == "ended" else [], "dropped": dropped,
              "session": (final or {}).get("session_id") or session, "seconds": seconds,
              "lang": lang}
    if state != "ended":
        result["detail"] = fr._redact((err or "").strip()[-500:])
    fr._event(root, "assistant_answered", state=state, seconds=seconds,
              proposals=len(result["proposals"]), dropped=dropped,
              question_chars=len(question), step_agent=AGENT)
    return result


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--root", default=None, help="repository root (default: this checkout)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("ask", help="ask one question")
    p.add_argument("question")
    p.add_argument("--session", default=None, help="continue this conversation")
    p.add_argument("--lang", default="es", choices=sorted(LANGUAGES))
    p.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    root = fr.resolve_root(a.root)
    try:
        import console
        context = console.redact(console.assistant_context(root))
        out = ask(root, a.question, context, session=a.session, lang=a.lang)
    except od.Refused as e:
        print("refused: {}".format(e), file=sys.stderr)
        return 2
    if a.json:
        print(json.dumps(out, indent=2, ensure_ascii=False))
    else:
        print(out["text"] or "({})".format(out["state"]))
        for prop in out["proposals"]:
            print("proposes: " + json.dumps(prop, ensure_ascii=False))
        if out["session"]:
            print("session: " + out["session"])
    return 0 if out["state"] == "ended" else 1


if __name__ == "__main__":
    sys.exit(main())
