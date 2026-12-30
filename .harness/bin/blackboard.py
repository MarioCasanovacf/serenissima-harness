#!/usr/bin/env python3
"""Blackboard CLI — the ONLY sanctioned writer of .harness/blackboard.json.

This tool mechanically encodes the delegation topology (see ORCHESTRATION.md):
  - CASCADE WHERE REAL: a task is claimable only when ALL of its depends_on
    tasks are done. The claim command refuses otherwise — delegation chains
    are enforced by the data, not by agent politeness.
  - PARALLEL WHERE POSSIBLE: independent open tasks can be claimed by
    different agents concurrently; write collisions are prevented by lock.py
    and by serializing all blackboard mutations through a single guard.
  - NO STALLS: claims carry a lease (claim_expires_at). Expired claims are
    auto-released on every command, so a crashed/stuck agent never blocks
    the DAG frontier.
  - PRODUCER != APPROVER: workers hand off to reviewers (status=review);
    only a different agent should mark a task done. This is now MECHANICAL,
    not just cultural: `update --status done` is refused unless (a) a
    handoff record exists (the task was actually reviewed by someone) AND
    (b) the acting --agent differs from handoff.from. AUTHORSHIP governs,
    not current status (P-011) -- a verifier who claimed/in_progress'd the
    review task may verdict done with no extra friction; only the original
    producer of record is blocked. Escape hatch: --override-producer-check
    (requires --note, saved in the task file with the mark FORCED APPROVAL);
    every refusal and override is logged to events.jsonl
    with the acting agent recorded explicitly. EXCEPTION (P-022): a
    role=='verifier' task (the task itself IS the review/execution step --
    tournament verdicts, epic joins) may go straight to done with NO handoff
    at all, provided --agent differs from the task's created_by; logged as
    event verifier_execute_done. Self-done by the creator is still refused;
    worker/thinker-role tasks are unaffected.

  - CLAIM TAKES THE LOCKS (T-514, card 15): a task declares the files it will
    write (`add-task --file PATH`, repeatable; `claim --file PATH` adds more).
    A claim from 'open' takes the write lock of every declared file, all or
    none, in the same guarded block as the claim; if one is held live by
    another holder the claim is refused and nothing changes. The lock lives as
    long as the lease (ttl_seconds = lease). A claim from 'review' (a verifier)
    takes no locks. `handoff` and `update --status done|failed|open|blocked` release
    the locks of that task held by the acting agent or the claimant, including
    ones taken by hand with `lock.py acquire --task`. A lease that expires takes
    its locks with it; `update --status in_progress|claimed` that renews an expired
    lease, or resumes a blocked task, takes the declared files again and is refused if one is busy. A task
    with no declared files behaves exactly as before.
  - NO DONE OVER AN OPEN DEPENDENCY (T-495): `update --status done` applies the
    same cascade gate as claim, on every path to done, including the
    verifier_execute_done path and --override-producer-check. The way through
    is to finish the dependency.
  - ADVANCE START, ON TRIAL (T-522, card C of operator-rulings-2026-12-25.md; design in
    design-T-522-advance-start.md): a dependent task may be claimed while every unmet base
    is handed off but not done. `claim` refuses with the cascade text, plus one line
    `advance start: not allowed: <reason>`, unless: the permission is on (the last 3 first
    verdicts were approvals, and no more than 3 of the first 20 advances were false:
    ADVANCE_STREAK / ADVANCE_TRIAL / ADVANCE_MAX_FALSE, the operator's numbers); the task is
    not a verifier role; no base has unmet bases of its own (one step); the task declares
    files, none shared with an unmet base and none in a signed or append-only register.
    The advance takes locks and a lease like any claim, is recorded in the task's `advances`
    list, and prints ADVANCE START. A task in review with unmet bases is not claimable and
    `update --status claimed|in_progress` on an open, blocked or review one is refused for
    everybody, the holder of the live advance included (the way back is claim); `handoff` on
    an open or blocked one is refused unless the agent holds the live advance (which outlives
    its lease). claude.md, gemini.md and harness-rules.md (the rules the install
    writes into a project), at any depth and case, are not discardable.
    `update` writes `first_verdict` once (approved, or returned), only when the acting agent
    is not the producer in handoff.from, and never on an override close; it settles
    live advances in the base's own guarded block: base done -> held (when all its bases
    are done); base returned -> false, the task goes back to open and its locks stay until
    their lease ends. `status` prints the permission, the trial count and who may start early.

Usage examples:
  python3 .harness/bin/blackboard.py status
  python3 .harness/bin/blackboard.py next --agent substrate-worker --role worker
  python3 .harness/bin/blackboard.py show T-003
  python3 .harness/bin/blackboard.py claim T-003 --agent substrate-worker [--lease 3600]
  python3 .harness/bin/blackboard.py update T-003 --status in_progress --note "plan: ..."
  python3 .harness/bin/blackboard.py update T-003 --artifact .harness/bin/ast_index.py
  python3 .harness/bin/blackboard.py handoff T-003 --to-role verifier --note "tests green: <cmds>"
  python3 .harness/bin/blackboard.py update T-003 --status done --note "verified by replaying cmds"
  # producer!=approver is mechanical: --status done is refused unless a handoff
  # record exists AND --agent != the handoff's from_agent (current status is
  # irrelevant -- P-011). Escape hatch (rare, audited): --override-producer-check
  # --note "why this is safe"
  # P-022: role=='verifier' tasks (the task itself IS the review/execution --
  # tournament verdicts, epic joins) may go straight to done with NO handoff,
  # as long as --agent differs from the task's created_by. Self-done by the
  # creator is still refused. worker/thinker-role tasks are unchanged (handoff
  # still required). Logged explicitly as event verifier_execute_done.
  python3 .harness/bin/blackboard.py add-task --id T-010 --title "..." --role worker \
      --engine any --depends-on T-001,T-003 --priority 2 --description "..."
  # P-021: --note takes raw shell args, so backticks/$()/etc are expanded by
  # YOUR shell before this CLI ever sees them (a live hazard, not a hypothetical
  # one). For any note containing those characters, use --note-file <path>
  # (content read byte-exact) or --note-stdin (byte-exact from stdin) instead --
  # available on both `update` and `handoff`, mutually exclusive with --note.
  printf '%s' 'note with `backticks` and $(danger)' > /tmp/note.txt
  python3 .harness/bin/blackboard.py update T-003 --note-file /tmp/note.txt
  echo 'note with `backticks`' | python3 .harness/bin/blackboard.py update T-003 --note-stdin
  # P-023: 'done'/'failed' are terminal -- nothing above can move a task off
  # them (by design). The only sanctioned way back is `reopen`, which only
  # acts on terminal tasks, MANDATES --note (no note = refused, no silent
  # resurrection), and logs task_reopened (who/why) to events.jsonl:
  python3 .harness/bin/blackboard.py reopen T-090 --agent worker-b \
      --note "re-running the scratch probe under the new goal_mode bound"
"""
import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import harness_common as hc
import dispatch_token as dtok
import lock as lockmod

VALID_STATUS = ["open", "claimed", "in_progress", "blocked", "review", "done", "failed"]
VALID_ROLES = ["thinker", "worker", "verifier"]
# How the note of an --override-producer-check starts in the task file. That file is committed
# with the code; events.jsonl, where the override is also logged, stays on the machine.
FORCED_NOTE = "FORCED APPROVAL (no check by a different agent on record): "
VALID_ENGINES = ["claude", "gemini", "codex", "any"]

# T-426 / PR-062 (YIELD-AT-NEXT, docket C-002): `next`'s yield exit code.
# Distinct from 0 (recommendation given) and 1 (no claimable task at all --
# the ratio's own words: "neither 0 nor 1, since 1 already means no
# claimable task"). Unused elsewhere in this file's return codes.
PHASE_B_YIELD_EXIT = 2

# T-422: fixed by this file's own location, NEVER by hc.HARNESS -- a test
# fixture redirects hc.HARNESS to a scratch root (it is the --root value
# reputation.py reads data from), but the reputation.py SCRIPT itself always
# lives next to this one, in the real .harness/bin/ directory.
_REPUTATION_PY = Path(__file__).resolve().parent / "reputation.py"


# ---------- shared helpers (call only while holding hc.guarded()) ----------

def load_bb():
    bb = hc.read_json(hc.BLACKBOARD)
    if bb is None:
        sys.exit("fatal: cannot read or parse {}".format(hc.BLACKBOARD))
    return bb


def save_bb(bb, actor):
    bb["updated_at"] = hc.now_iso()
    bb["updated_by"] = actor
    hc.atomic_write_json(hc.BLACKBOARD, bb)


def expire_claims(bb):
    """Release expired leases. Returns [(task_id, holder, released_to)]. A handed-off task
    goes back to 'review', never 'open' (it awaits a verdict, not fresh work); a 'blocked'
    task keeps its status but loses the stale claim, so a dead holder cannot pin it (PR #3)."""
    released = []
    for tid, t in bb.get("tasks", {}).items():
        if t.get("status") in ("claimed", "in_progress", "blocked"):
            exp = hc.parse_iso(t.get("claim_expires_at") or "")
            if exp is not None and exp < hc.now_utc():
                holder = t.get("claimed_by")
                if t.get("status") != "blocked":
                    t["status"] = "review" if t.get("handoff") else "open"
                released.append((tid, holder, t.get("status")))
                t["claimed_by"] = None
                t["claim_expires_at"] = None
    return released


def unconfirmed_records_for(task_id):
    """Active precedent records issued by this task that no distinct identity has
    confirmed yet.

    PR-015 requires a confirming identity; `precedent.py confirm` already refuses
    the publishing author mechanically (SDR-24.1). Measured 2026-08-16 before this
    function existed: 0 successful confirmations across 59 records, against 16
    distinct `precedent_confirm_refused` events -- 5 of them the author rule firing
    correctly and 11 usage errors. Nothing was broken. The verb was never wired to
    a step that runs, so the floor was never exercised.

    FAIL-OPEN BY CONSTRUCTION. A missing directory, an unreadable file or a
    malformed record all yield [], so a registry problem can never wedge the DAG.
    Only a record that is present, parseable, active and unconfirmed is returned.
    """
    out = []
    try:
        pdir = hc.HARNESS / "precedents"
        if not pdir.is_dir():
            return out
        for path in sorted(pdir.glob("PR-*.json")):
            try:
                rec = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                continue
            if not isinstance(rec, dict):
                continue
            if rec.get("issuing_task") != task_id:
                continue
            if rec.get("status") != "active":
                continue
            if rec.get("confirmation_status") == "confirmed":
                continue
            out.append(rec.get("id") or path.stem)
    except Exception:
        return []
    return out


def deps_unmet(bb, t):
    return [d for d in t.get("depends_on", []) if bb["tasks"].get(d, {}).get("status") != "done"]


def cascade_refusal(task_id, unmet, agent):
    """The cascade-gate refusal text, shared by claim and update --status done."""
    return ("refused (cascade gate): {} depends on unfinished task(s): {}. "
            "Delegation is dependency-gated — claim an unblocked task instead: "
            "`python3 .harness/bin/blackboard.py next --agent {}`".format(
                task_id, ", ".join(unmet), agent))


def declared_files(t, extra=None):
    """The task's declared files plus EXTRA (workspace-relative, deduplicated)."""
    files = list(t.get("files") or [])
    for f in extra or []:
        if f not in files:
            files.append(f)
    return files


def normalize_files(paths):
    """Workspace-relative form of each --file value; exits on a path outside the root."""
    out = []
    for raw in paths or []:
        rel = lockmod.normalize_path(raw)
        if rel is None:
            sys.exit("refused: --file '{}' is outside the workspace root {}".format(raw, hc.ROOT))
        if (hc.ROOT / rel).is_dir():
            sys.exit("refused: --file '{}' is a directory; name the files to lock".format(raw))
        if rel not in out:
            out.append(rel)
    return out


def take_task_locks_locked(files, agent, task_id, ttl):
    """All or none: take a write lock on every file for AGENT, with TTL seconds.
    Call only while holding hc.guarded() (it never takes it itself). Returns
    (refusal_or_None, [lock_acquired event fields]); on refusal nothing was written."""
    states = [(f,) + lockmod.lock_state_locked(f, agent) for f in files]
    for f, _lp, existing, _live, busy in states:
        if busy:
            lockmod.log_busy(f, existing, agent, task_id)
            acquired = hc.parse_iso(existing.get("acquired_at", ""))
            try:
                expires = (acquired + dt.timedelta(seconds=float(existing.get("ttl_seconds", 900)))
                           ).strftime(hc.ISO_FMT)
            except (TypeError, ValueError):
                expires = "unknown"
            return ("refused: {} declares '{}', which is held by '{}' (task {}) until {}. "
                    "Nothing was claimed and no lock was taken; wait for the expiry or "
                    "pick another task.".format(task_id, f, existing.get("holder"),
                                                existing.get("task_id", "?"), expires)), []
    taken = []
    for f, lp, existing, live, _busy in states:
        lockmod.write_lock_locked(lp, f, agent, task_id, ttl)
        taken.append(dict(path=f, holder=agent, task=task_id, ttl_seconds=ttl,
                          stole_expired=bool(existing and not live and existing.get("holder") != agent),
                          refreshed=bool(live and existing.get("holder") == agent)))
    return None, taken


def log_locks(taken, to_release):
    """After the guarded block: log the per-file lock_acquired events, then release each
    collected (path, holder) through lock.py's own release, which clears the file inside its
    own guarded() block, logs lock_released and prints one line. guarded() must not nest,
    hence this runs only after the board block is left.

    Between leaving the guard and the release the lock is still ours and live, so nobody
    can take it; if this process dies in that gap the TTL ends the lock."""
    for fields in taken:
        hc.log_event("lock_acquired", **fields)
    for path, holder in to_release:
        lockmod.release(argparse.Namespace(path=path, holder=holder, force=False))


def is_claimable(bb, t):
    """Open with all dependencies done, or handed off for review with its bases done
    (T-522: a task in review with unmet bases waits for them)."""
    if t.get("status") == "review":
        return not deps_unmet(bb, t)
    return t.get("status") == "open" and not deps_unmet(bb, t)


# ---------- T-522: advance start (design-T-522-advance-start.md) ----------
#
# Authority: .harness/operator-rulings-2026-12-25.md, card C. A dependent task may be
# claimed while its bases are handed off but not done ("advance"), on trial.
# The three numbers are the operator's; no agent may change them. The streak counts
# the FIRST verdict of each task (the coordinator's reading); fewer than 3 means no
# permission yet.
ADVANCE_STREAK = 3
ADVANCE_TRIAL = 20
ADVANCE_MAX_FALSE = 3
# .harness/ folders that hold signed or append-only records: early work never lands there.
ADVANCE_NO_FOLDERS = frozenset(["trust", "keys", "constitutional", "warrants", "attestations",
                                "acts", "precedents", "rulings", "decisions", "revocations"])


def handed_off(base):
    """A base is handed off when it has a hand-off record and is in review, or is held
    (claimed/in_progress) by somebody other than the producer of that hand-off."""
    h = base.get("handoff")
    if not h:
        return False
    if base.get("status") == "review":
        return True
    return (base.get("status") in ("claimed", "in_progress")
            and base.get("claimed_by") != h.get("from"))


def live_advance(t):
    """The last advance entry of the task that is not settled, or None."""
    for e in reversed(t.get("advances") or []):
        if e.get("outcome") is None:
            return e
    return None


def holds_advance(t, agent):
    adv = live_advance(t)
    return bool(adv and adv.get("by") == agent)


def advance_trial(bb):
    """(started, false) over the first ADVANCE_TRIAL advances of the board by time,
    the replaced ones left out."""
    rows = []
    for tid, t in bb.get("tasks", {}).items():
        for i, e in enumerate(t.get("advances") or []):
            if e.get("outcome") != "replaced":
                rows.append((e.get("at") or "", tid, i, e))
    rows.sort(key=lambda r: r[:3])
    window = [r[3] for r in rows[:ADVANCE_TRIAL]]
    return len(window), sum(1 for e in window if e.get("outcome") == "false")


def advance_permission(bb):
    """(on, reason). Off when the trial failed (never switches back by itself) or when
    the last ADVANCE_STREAK first verdicts are not all approvals."""
    started, false = advance_trial(bb)
    if false > ADVANCE_MAX_FALSE:
        return False, "trial failed: {} of the first {} early starts were false (limit {})".format(
            false, ADVANCE_TRIAL, ADVANCE_MAX_FALSE)
    verdicts = sorted((t["first_verdict"].get("ts") or "", tid, t["first_verdict"].get("outcome"))
                      for tid, t in bb.get("tasks", {}).items() if t.get("first_verdict"))
    last = verdicts[-ADVANCE_STREAK:]
    if len(last) < ADVANCE_STREAK:
        return False, "fewer than {} first verdicts so far ({})".format(ADVANCE_STREAK, len(last))
    if any(v[2] != "approved" for v in last):
        return False, "one of the last {} first verdicts was a return".format(ADVANCE_STREAK)
    return True, "last {} first verdicts approved".format(ADVANCE_STREAK)


def advance_trial_text(bb):
    started, false = advance_trial(bb)
    return "trial: {} started, {} false, limit {} of {}".format(
        started, false, ADVANCE_MAX_FALSE, ADVANCE_TRIAL)


def discardable_refusal(files):
    """A reason when a declared file lives in a signed or append-only register, or
    cannot be placed inside the repository. Paths are normalised and compared without
    case (the filesystem may be case-insensitive)."""
    for f in files:
        norm = os.path.normpath(str(f))
        parts = [p.lower() for p in Path(norm).parts]
        if parts and parts[-1] in ("claude.md", "gemini.md", "harness-rules.md"):
            return ("'{}' is a spec file whose edits are a human gate; early work must be "
                    "discardable".format(f))
        if Path(norm).is_absolute() or (parts and parts[0] == ".."):
            return "'{}' is outside the repository; early work must be discardable".format(f)
        if len(parts) >= 2 and parts[0] == ".harness" and (
                parts[1] in ADVANCE_NO_FOLDERS or parts[1].startswith("operator-rulings-")):
            return "'{}' is in a signed or append-only register; early work must be discardable".format(f)
    return None


def paths_overlap(a, b):
    """True when two declared paths are the same file or one is a folder holding the
    other. Compared without case: the filesystem may be case-insensitive."""
    pa = Path(os.path.normpath(str(a)).lower()).parts
    pb = Path(os.path.normpath(str(b)).lower()).parts
    n = min(len(pa), len(pb))
    return n > 0 and pa[:n] == pb[:n]


def advance_ineligible(bb, t, unmet, files):
    """Why an open task with unmet bases may NOT advance (reasons 2 to 6 of the design),
    or None. Reason 1 (a base not handed off) is the caller's: it keeps the plain text."""
    ok, why = advance_permission(bb)
    if not ok:
        return "the permission is off ({})".format(why)
    if t.get("role") == "verifier":
        return "a review never starts early (role verifier)"
    for b in unmet:
        if deps_unmet(bb, bb["tasks"][b]):
            return "{} has unmet bases of its own; only one step early is allowed".format(b)
    if not files:
        return "the task declares no file, so its early work is not separable"
    for b in unmet:
        bt = bb["tasks"][b]
        theirs = list(bt.get("files") or []) + list(bt.get("artifacts") or [])
        shared = [f for f in files if any(paths_overlap(f, g) for g in theirs)]
        if shared:
            return "'{}' is also a file or artifact of {}".format(shared[0], b)
    return discardable_refusal(files)


def advance_candidates(bb):
    """[(task, [bases])] that `claim` would let advance now, with their declared files."""
    out = []
    for tid, t in sorted(bb.get("tasks", {}).items()):
        unmet = deps_unmet(bb, t)
        if (t.get("status") == "open" and unmet
                and all(handed_off(bb["tasks"].get(b, {})) for b in unmet)
                and not advance_ineligible(bb, t, unmet, declared_files(t))):
            out.append((tid, unmet))
    return out


def false_start_hint(task_id, t, agent):
    """Extra refusal text for an agent whose advance on this task just turned false."""
    last = [e for e in (t.get("advances") or []) if e.get("by") == agent]
    if not last or last[-1].get("outcome") != "false":
        return ""
    lines = ["\nadvance start: your early start on {} turned out false: {} was returned. "
             "Stop work on it.".format(task_id, last[-1].get("returned_base", "a base"))]
    for path, holder in lockmod.collect_task_locks_locked(task_id, {agent}):
        lines.append("You still hold a lock; give it back with: python3 .harness/bin/lock.py "
                     "release {} --holder {}".format(path, holder))
    return "\n".join(lines)


def gate_refusal(bb, task_id, t, unmet, agent, files=None):
    """The cascade refusal for a task that may not start now, or None when an advance is
    allowed. Reason 1 gives today's text alone; reasons 2 to 6 add one line."""
    text = cascade_refusal(task_id, unmet, agent) + false_start_hint(task_id, t, agent)
    if t.get("status") != "open" or not all(handed_off(bb["tasks"].get(b, {})) for b in unmet):
        return text
    why = advance_ineligible(bb, t, unmet, declared_files(t) if files is None else files)
    return text + "\nadvance start: not allowed: {}".format(why) if why else None


def side_door_refusal(bb, task_id, t, agent, verb="update"):
    """update --status claimed|in_progress and handoff on an open, blocked or review task
    with unmet bases go through claim. `update` is refused for everybody, the holder of the
    live advance included (the way back in is claim); only `handoff` lets that holder through."""
    unmet = deps_unmet(bb, t)
    if not unmet or t.get("status") not in ("open", "blocked", "review"):
        return None
    holder = holds_advance(t, agent)
    if holder and verb == "handoff":
        return None
    if verb == "review" and t.get("status") == "review":
        return None
    text = cascade_refusal(task_id, unmet, agent) + false_start_hint(task_id, t, agent)
    if holder:
        text += ("\nadvance start: you hold the advance on this task, but update cannot "
                 "put it back in progress; the way back in is claim.")
    return text


def start_advance_locked(bb, task_id, t, unmet, agent):
    """Mark an older unsettled advance replaced and append the new one."""
    for e in t.get("advances") or []:
        if e.get("outcome") is None:
            e["outcome"] = "replaced"
            e["settled_at"] = hc.now_iso()
    t.setdefault("advances", []).append({"by": agent, "at": hc.now_iso(), "bases": list(unmet),
                                         "outcome": None, "settled_at": None})


def advance_message(task_id, unmet):
    return ("ADVANCE START: {t} rests on {b}, which {v} still in review.\n"
            "Write only the declared files. Do not push, delete, sign or send anything.\n"
            "Hand off when ready. Nobody can review it before {b} is done. If {b} is returned, "
            "stop: this task goes back to open.").format(
                t=task_id, b=", ".join(unmet), v="is" if len(unmet) == 1 else "are")


def settle_advances_locked(bb, base_id, outcome, agent):
    """Settle every live advance that rests on BASE_ID, in the guarded block of the base's
    verdict. outcome 'held' (base done, and only when all the bases are done) or 'false'
    (base returned: the task goes back to open, its locks stay until the lease ends).
    Returns [(task, base, outcome)]; notes are written here, events and lines by the caller."""
    settled = []
    for tid, t in sorted(bb.get("tasks", {}).items()):
        adv = live_advance(t)
        if not adv or base_id not in adv.get("bases", []):
            continue
        if outcome == "held" and any(bb["tasks"].get(b, {}).get("status") != "done"
                                     for b in adv["bases"]):
            continue
        adv["outcome"], adv["settled_at"] = outcome, hc.now_iso()
        if outcome == "false":
            adv["returned_base"] = base_id
            if t.get("status") in ("claimed", "in_progress", "review", "blocked"):
                t["status"] = "open"
                t["claimed_by"] = None
                t["claim_expires_at"] = None
                t["handoff"] = None
            append_note(tid, agent, "ADVANCE FALSE: {} was returned. The early work is in: {}. "
                        "Compare it with the change made to {} before going on. Locks of this "
                        "task are kept until their lease ends.".format(
                            base_id, ", ".join(t.get("files") or []) or "(no declared file)",
                            base_id))
        settled.append((tid, base_id, outcome))
    return settled


def report_settled(settled, agent):
    for tid, base, outcome in settled:
        hc.log_event("advance_settled", task=tid, base=base, outcome=outcome, by=agent)
        print("advance start: {} on {} settled as {}.".format(tid, base, outcome))


def bump_reputation_locked(agent, outcome):
    """Update state.json reputation counters. Caller must hold the guard."""
    state = hc.read_json(hc.STATE)
    if state is None:
        return
    rep = state.setdefault("agents", {}).setdefault("reputation", {})
    entry = rep.setdefault(agent, {"tasks_done": 0, "tasks_failed": 0})
    key = "tasks_done" if outcome == "done" else "tasks_failed"
    entry[key] = entry.get(key, 0) + 1
    entry["last_outcome_at"] = hc.now_iso()
    hc.atomic_write_json(hc.STATE, state)


def default_lease():
    return hc.limit("claim_lease_seconds_default", 3600)


def detail_path(task_id):
    return hc.TASKS / "{}.json".format(task_id)


def append_note(task_id, agent, note):
    detail = hc.read_json(detail_path(task_id)) or {
        "id": task_id,
        "title": "",
        "description": "",
        "acceptance_criteria": [],
        "context_files": [],
        "notes": [],
    }
    detail.setdefault("notes", []).append({"ts": hc.now_iso(), "agent": agent, "note": note})
    hc.atomic_write_json(detail_path(task_id), detail)


def resolve_note(args):
    """P-021: resolve the effective note text from --note / --note-file / --note-stdin.

    argparse's mutually-exclusive group (set up in main()) already refuses more
    than one of these being passed together, so no re-check is needed here.
    --note-file and --note-stdin are read as raw bytes and decoded utf-8 with
    NO stripping/rstrip -- byte-exact -- specifically so hazardous shell
    metacharacters (backticks, $(), etc.) survive intact instead of being
    expanded by the invoking shell (the P-021 hazard --note is inherently
    exposed to).
    """
    note_file = getattr(args, "note_file", None)
    note_stdin = getattr(args, "note_stdin", False)
    if note_file:
        try:
            with open(note_file, "rb") as f:
                return f.read().decode("utf-8")
        except OSError as e:
            sys.exit("refused: cannot read --note-file {}: {}".format(note_file, e))
    if note_stdin:
        return sys.stdin.buffer.read().decode("utf-8")
    return args.note


def report_expirations(released):
    for tid, holder, dest in released:
        hc.log_event("claim_expired", task=tid, previous_holder=holder, released_to=dest)
        print("note: lease on {} (held by {}) expired -> task released to {}".format(tid, holder, dest))


# ------------------- T-422: Phase B claim-order CONSUMER -------------------
#
# gen-8 consumer scaffold (docket C-002). PR-061 (RAT-01) authorizes
# reputation.py's `dispatch` as the one consequence verb reputation.py
# exposes, gated by an operator-signed, activated constitutional file; PR-060
# clause 6 splits parameters into CONSTITUTIONAL (the operator's alone --
# decay rate, weights) versus OPERATIONAL (claim priority ordering -- the one
# thing a consumer may act on). Everything below builds the READ side: it
# asks dispatch what it would recommend and prints the answer as an ADVISORY
# line, in `cmd_status` (unconditionally) and in `cmd_next` (unconditionally,
# on every path -- byte-identical to before this task).
#
# T-426 / PR-062 (YIELD-AT-NEXT, docket C-002 disposition) ATTACHES the one
# consequence C-002 authorized, and no other: on `cmd_next`'s success path
# ONLY (never `status`, never `claim`), when the SAME dispatch read that
# produced the advisory line also shows the requesting agent is OUTRANKED
# (PR-062 clause 4: another live candidate's Phase B `total_score` is
# STRICTLY GREATER, zero margin) by another live candidate, the dispatcher's
# RECOMMENDATION yields: `cmd_next` prints one additional line, logs one
# named event (`phase_b_yield`, carrying task/agent/outranked_by) to this
# board's OWN event log, and returns `PHASE_B_YIELD_EXIT` instead of 0. The
# 'next:' and 'claim it:' lines stay byte-identical under a yield (see
# `cmd_next` below) and `cmd_claim` is untouched -- claim stays first-come.
# See `phase_b_yield_check`'s docstring for the outranked-by rule and the
# documented (not hidden) rename bypass.

def live_candidates(bb, agent):
    """T-422's definition of 'live candidates' for the Phase B claim-order
    ADVISORY: identities holding an UNEXPIRED claim in blackboard.json
    (status 'claimed' or 'in_progress', and claim_expires_at either unset or
    still in the future -- an already-expired claim is stale data that
    `expire_claims()` releases separately and is never a live candidate)
    PLUS the requesting --agent, deduplicated, first-seen order preserved.

    This is bookkeeping for what to ask reputation.py to SCORE, nothing
    more -- it does not decide who may claim anything, and it is not a
    quorum, standing, or eligibility computation of any kind."""
    now = hc.now_utc()
    seen = []
    for t in bb.get("tasks", {}).values():
        if t.get("status") not in ("claimed", "in_progress"):
            continue
        holder = t.get("claimed_by")
        if not holder:
            continue
        exp = hc.parse_iso(t.get("claim_expires_at") or "")
        if exp is not None and exp < now:
            continue
        if holder not in seen:
            seen.append(holder)
    if agent and agent not in seen:
        seen.append(agent)
    return seen


def _phase_b_reason_from_stderr(stderr, returncode):
    """Builds the one-line refusal reason named by the spec. On every refusal
    path, `reputation.py dispatch` prints line 2 of stderr as
    '  constitutional file: <STATE> -- <detail>' (the `_phase_b_activation`
    status token); this strips the label and surfaces '<STATE> -- <detail>'
    verbatim. Falls back to naming the exit code when stderr doesn't have
    that shape -- e.g. exit 4 (REGISTRY INTEGRITY ERROR) prints exactly one
    stderr line, no 'constitutional file:' line at all."""
    lines = (stderr or "").splitlines()
    marker = "constitutional file: "
    if len(lines) >= 2:
        idx = lines[1].find(marker)
        if idx != -1:
            return lines[1][idx + len(marker):].strip()
    return "dispatch exited {}".format(returncode)


def _phase_b_dispatch_plan(candidates):
    """The ONE subprocess call onto reputation.py's `dispatch` verb (T-422,
    extended by T-426 to also hand back per-candidate scores from that SAME
    read -- PR-062 clause 4 requires the outranked-by check run "from one
    read and with no second dispatch run"). `phase_b_claim_order` (the
    order-only view) and `phase_b_yield_check` (the T-426 consequence) both
    read from whatever ONE call to this function already produced; neither
    calls `dispatch` again.

    Contract (unchanged from T-422's `phase_b_claim_order`, restated here):
      - Runs `<python> reputation.py dispatch --json --root <hc.HARNESS>
        --candidates <csv>` as a SUBPROCESS (sys.executable running the
        script at `_REPUTATION_PY`). Never imports reputation.py, never
        calls any of its functions -- public or private -- in-process.
      - NEVER passes --half-life-days: that is a CONSTITUTIONAL parameter
        under PR-060 and `dispatch` itself refuses it on the CLI; this seam
        does not attempt it either.
      - Returns `(plan, reason)`. `plan` is dispatch's own parsed `--json`
        payload (a dict carrying `recommended_claim_order` and `candidates`
        -- the latter a list of `{"identity": ..., "total_score": ...}`
        sorted `(-total_score, identity)`, the same sort `dispatch` itself
        performs) and ONLY when the subprocess exits 0, stdout parses as
        JSON, and that JSON carries a non-empty `recommended_claim_order`
        list. Every other outcome -- exit 1 (gate closed: NOT_PRESENT /
        UNSIGNED / BAD_SIGNATURE / WRONG_NAMESPACE / UNVERIFIABLE /
        VERIFIED_OFF / UNREADABLE), exit 4 (REGISTRY INTEGRITY ERROR), any
        other nonzero code, a missing/empty stdout, or stdout that fails to
        parse -- returns `(None, reason)` instead.
      - `reason` is built from dispatch's own stderr (see
        `_phase_b_reason_from_stderr`) or, on success, is the fixed string
        'VERIFIED, activation on' (the only state `dispatch` can exit 0
        under -- `_phase_b_activation` returns a payload only when the
        signature verifies AND activation is 'on').
      - NEVER RAISES: subprocess errors/timeouts, an unreadable script,
        malformed JSON, and any other unexpected condition are all caught
        and folded into `(None, reason)`.
      - NEVER WRITES: this function performs no file I/O of its own, and
        `dispatch` itself is read-only (T-421's `ZeroWritesAcrossPhaseB`).
    """
    if not candidates:
        return None, "no live candidates"
    try:
        proc = subprocess.run(
            [sys.executable, str(_REPUTATION_PY), "dispatch", "--json",
             "--root", str(hc.HARNESS), "--candidates", ",".join(candidates)],
            capture_output=True, text=True, timeout=30)
    except Exception as e:  # subprocess.SubprocessError, OSError, ... -- never raise
        return None, "reputation.py dispatch could not run: {}".format(e)

    try:
        if proc.returncode != 0:
            return None, _phase_b_reason_from_stderr(proc.stderr, proc.returncode)
        if not proc.stdout or not proc.stdout.strip():
            return None, "dispatch exited 0 with no stdout"
        plan = json.loads(proc.stdout)
        order = plan.get("recommended_claim_order") if isinstance(plan, dict) else None
        if not isinstance(order, list) or not order:
            return None, "dispatch JSON carried no recommended_claim_order"
        return plan, "VERIFIED, activation on"
    except Exception as e:  # malformed JSON, ... -- never raise
        return None, "dispatch output could not be parsed: {}".format(e)


def phase_b_claim_order(candidates):
    """Read-only consumer seam onto reputation.py's `dispatch` verb (T-422).

    Cites PR-061 (RAT-01, the ruling that authorizes `dispatch` at all) and
    PR-060 clause 6 (the constitutional/operational parameter split): this
    helper reads dispatch's recommended operational ordering and hands it
    back for a caller to PRINT. NO CONSEQUENCE BINDS HERE -- it is a thin
    `(order, reason)` view over `_phase_b_dispatch_plan`, used by
    `phase_b_advisory_line` (the `status` advisory and, unconditionally, the
    `next` advisory). Attaching the one consequence PR-062 authorizes is
    `phase_b_yield_check`'s job, called separately by `cmd_next` against the
    SAME plan on its own success path -- not this function's concern.

    Returns `(order, reason)`: `order` is `_phase_b_dispatch_plan`'s plan's
    `recommended_claim_order` on success, else `None`; `reason` is that
    call's own second return value, verbatim.
    """
    plan, reason = _phase_b_dispatch_plan(candidates)
    if plan is None:
        return None, reason
    return plan.get("recommended_claim_order"), reason


def _phase_b_advisory_text(order, reason):
    """Shared by `phase_b_advisory_line` and `cmd_next`'s success path (T-426
    -- the latter builds `order`/`reason` from the single dispatch plan it
    already read for the yield check, rather than calling
    `phase_b_claim_order` a second time) so both print the byte-identical
    line for the same (order, reason)."""
    if order:
        return "phase-b claim order: {} ({})".format(", ".join(order), reason)
    return "phase-b claim order not applied: {}".format(reason)


def has_constitution():
    """True when this harness root has a `constitutional/` folder. A project
    that never had one (a newcomer's fresh copy) has no phase-b gate to
    report on, so `status` and `next` print no phase-b line at all there
    instead of 'dispatch exited 1'. Where the folder exists, nothing changes."""
    return (hc.HARNESS / "constitutional").is_dir()


def phase_b_advisory_line(bb, agent):
    """The ONE advisory line `cmd_status` prints (T-422 spec item 4):
    'phase-b claim order: a, b, c (VERIFIED, activation on)' when
    `phase_b_claim_order` returns an order, else 'phase-b claim order not
    applied: <reason>'. Pure function of (bb, agent) plus one read-only
    subprocess call -- never mutates `bb`. `cmd_next`'s success path builds
    the identical text itself from its own single dispatch read instead of
    calling this (see `_phase_b_advisory_text`) so T-426's yield check never
    triggers a second `dispatch` subprocess. Returns None (print nothing)
    when the root has no constitutional folder (see `has_constitution`)."""
    if not has_constitution():
        return None
    order, reason = phase_b_claim_order(live_candidates(bb, agent))
    return _phase_b_advisory_text(order, reason)


def phase_b_yield_check(plan, agent):
    """T-426 / PR-062 (YIELD-AT-NEXT, docket C-002): decides whether
    `cmd_next`'s recommendation for `agent` YIELDS to a live candidate with a
    strictly greater Phase B score, from the SAME dispatch `plan` already
    read for the advisory line (`_phase_b_dispatch_plan`'s first return
    value) -- this function never runs a subprocess itself and never
    triggers a second `dispatch` call.

    Returns the outranking identity's name (truthy) when a yield fires, or
    `None` when it does not: gate closed / dispatch refused (`plan` is
    `None` or carries no `candidates`), `agent` is alone or unranked (its
    identity is absent from `plan['candidates']` -- score unknown to
    dispatch), tied for the top score, or already at the top.

    'Outranked' (PR-062 clause 4): STRICTLY GREATER Phase B `total_score`,
    ZERO MARGIN -- a margin would be a threshold, and PR-060 clause 1 makes
    any threshold constitutional, unsettable by any agent under clause 3.
    `plan['candidates']` is already sorted `(-total_score, identity)` (the
    same sort `recommended_claim_order` is derived from), so its first entry
    already carries the maximum score in the set: if that entry's identity
    is not `agent`, its score is compared to `agent`'s own score in that
    same list. A lower list POSITION never yields by itself (ties break
    lexicographically on the identity string, an attribute PR-060 clause 5
    forbids keying on) -- with 82 of 147 live identities at 0.0 that would
    make position-based yielding the common case, not the edge; ties and
    unranked identities never yield (PR-062's common floor).

    RENAME BYPASS (PR-062 clause 5, documented here rather than hidden):
    identity stays self-asserted (PR-023 clause 4 unamended); a requester
    that runs `next --agent <top identity>` is never outranked, because ties
    never yield and the rename inherits that identity's score. The payoff is
    nil -- `claim` stays first-come, entirely untouched by this function --
    and the deviation is legible without a verdict: a `phase_b_yield` row
    followed within seconds by `task_claimed` from the same agent, or a top
    identity claiming tasks its genuine holder never touched.
    """
    if not plan:
        return None
    scored = plan.get("candidates")
    if not isinstance(scored, list) or not scored:
        return None
    requester_score = None
    for c in scored:
        if isinstance(c, dict) and c.get("identity") == agent:
            requester_score = c.get("total_score")
            break
    if requester_score is None:
        return None
    top = scored[0]
    if not isinstance(top, dict) or top.get("identity") == agent:
        return None
    top_score = top.get("total_score")
    if isinstance(top_score, (int, float)) and top_score > requester_score:
        return top.get("identity")
    return None


# ------------------------------- commands ---------------------------------

def cmd_status(args):
    with hc.guarded():
        bb = load_bb()
        released = expire_claims(bb)
        if released:
            save_bb(bb, "lease-expiry")
    report_expirations(released)

    tasks = bb.get("tasks", {})
    counts = {}
    for t in tasks.values():
        counts[t.get("status", "?")] = counts.get(t.get("status", "?"), 0) + 1
    print("Universal Agent Harness — blackboard (generation {})".format(bb.get("generation", "?")))
    print("updated_at: {}   by: {}".format(bb.get("updated_at"), bb.get("updated_by")))
    print("counts: " + ", ".join("{}={}".format(k, v) for k, v in sorted(counts.items())))
    print()
    print("{:<6} {:<12} {:<8} {:<7} {:<18} {:<16} {}".format(
        "ID", "STATUS", "ROLE", "ENGINE", "CLAIMED_BY", "DEPENDS_ON", "TITLE"))
    for tid in sorted(tasks):
        t = tasks[tid]
        print("{:<6} {:<12} {:<8} {:<7} {:<18} {:<16} {}".format(
            tid,
            t.get("status", "?"),
            t.get("role", "?"),
            t.get("engine", "any"),
            str(t.get("claimed_by") or "-")[:17],
            ",".join(t.get("depends_on", [])) or "-",
            str(t.get("title", ""))[:48],
        ))
    claimable = [tid for tid in sorted(tasks) if is_claimable(bb, tasks[tid])]
    blocked = {tid: deps_unmet(bb, tasks[tid]) for tid in sorted(tasks)
               if tasks[tid].get("status") in ("open", "review") and deps_unmet(bb, tasks[tid])}
    print()
    print("claimable now: {}".format(", ".join(claimable) or "none"))
    for tid, unmet in blocked.items():
        print("gated (cascade): {} waits for {}".format(tid, ", ".join(unmet)))
    on, why = advance_permission(bb)
    print("advance start: {} ({}; {})".format("ON" if on else "OFF", why, advance_trial_text(bb)))
    for tid, unmet in advance_candidates(bb):
        print("may start early: {} on {}".format(tid, ", ".join(unmet)))
    for ann in bb.get("announcements", [])[-2:]:
        print("announcement [{}]: {}".format(ann.get("ts", "?"), ann.get("message", "")))
    advisory = phase_b_advisory_line(bb, args.agent)
    if advisory:
        print(advisory)
    return 0


def cmd_next(args):
    with hc.guarded():
        bb = load_bb()
        released = expire_claims(bb)
        if released:
            save_bb(bb, "lease-expiry")
    report_expirations(released)

    tasks = bb.get("tasks", {})
    cands = []
    for tid in sorted(tasks):
        t = tasks[tid]
        if not is_claimable(bb, t):
            continue
        if t.get("status") == "open":
            if args.role and t.get("role") != args.role:
                continue
            if args.engine and t.get("engine", "any") not in (args.engine, "any"):
                continue
        elif t.get("status") == "review":
            # review tasks go to verifiers regardless of the producer role
            if args.role and args.role != "verifier":
                continue
        cands.append((t.get("priority", 5), tid, t))
    if not cands:
        print("no claimable task for role={} engine={}. Run `blackboard.py status` "
              "to see cascade gates.".format(args.role or "any", args.engine or "any"))
        advisory = phase_b_advisory_line(bb, args.agent)
        if advisory:
            print(advisory)
        return 1
    cands.sort(key=lambda c: (c[0], c[1]))
    prio, tid, t = cands[0]
    print("next: {} [{}] (priority {}, role {}, engine {}) — {}".format(
        tid, t.get("status"), prio, t.get("role"), t.get("engine", "any"), t.get("title")))
    print("claim it: python3 .harness/bin/blackboard.py claim {} --agent {}".format(tid, args.agent))
    if len(cands) > 1:
        print("also claimable: " + ", ".join(c[1] for c in cands[1:]))

    # T-426 / PR-062 (YIELD-AT-NEXT): ONE dispatch read serves both the
    # advisory line (unchanged text/placement) and the yield check below --
    # never two `dispatch` subprocess calls for one `next` invocation.
    if has_constitution():
        plan, reason = _phase_b_dispatch_plan(live_candidates(bb, args.agent))
        order = plan.get("recommended_claim_order") if plan else None
        print(_phase_b_advisory_text(order, reason))
    else:
        plan = None  # no constitution here: no phase-b line, no yield check

    outranked_by = phase_b_yield_check(plan, args.agent)
    if outranked_by:
        hc.log_event("phase_b_yield", task=tid, agent=args.agent, outranked_by=outranked_by)
        print("yield: {} is outranked by live candidate '{}' on Phase B score "
              "(PR-062 YIELD-AT-NEXT) -- the recommendation above stands unchanged and "
              "`claim` stays first-come; this exit code ({}) marks the yield only.".format(
                  args.agent, outranked_by, PHASE_B_YIELD_EXIT))
        return PHASE_B_YIELD_EXIT
    return 0


def cmd_show(args):
    bb = load_bb()
    t = bb.get("tasks", {}).get(args.task_id)
    if t is None:
        sys.exit("unknown task {}".format(args.task_id))
    print(json.dumps({args.task_id: t}, indent=2, ensure_ascii=False))
    detail = hc.read_json(detail_path(args.task_id))
    if detail:
        print("--- detail file ({}) ---".format(detail_path(args.task_id)))
        print(json.dumps(detail, indent=2, ensure_ascii=False))
    return 0


def _dispatch_token_gate(bb, epic, agent, task_id, role, token_file):
    """T-454: optional, additive dispatch-token check for `claim`. Behavior is
    UNCHANGED from before this task when the epic carries no operator-signed
    requirement (dispatch_token.epic_requires_token) and no --token-file was given --
    that is the "no flag day" clause in T-454's acceptance criteria.

    Design choice recorded here rather than re-litigated at the call site: the
    requirement lives INSIDE the epic's own signed dispatch-token set
    (`"required": true`, part of the same signed bytes as the tokens themselves --
    see dispatch_token.draft()'s `required` parameter), not as a second,
    separately-signed record. One signed artifact per epic stays the only thing the
    operator mints for T-432's whole mechanism.

    Nonce decision for THIS call site (claim): single-use. A claim is a one-shot
    transition (open/review -> claimed) for one (agent, task, role); dispatch_token.py
    itself keeps no consumption state by design (see its module docstring), so this
    function records "token_set_id, nonce" pairs it has consumed into `bb`'s own
    "used_dispatch_nonces" list -- the caller's existing `with hc.guarded(): ... save_bb`
    cycle persists it atomically with the claim itself, with no second lock. lock.py
    acquire deliberately makes the OPPOSITE choice (never consumes); see its own gate.

    Returns None on success (proceed exactly as before); a refusal string otherwise.
    """
    root = dtok.resolve_root(None)
    presented = None
    if token_file:
        try:
            presented = json.loads(Path(token_file).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            return "cannot read --token-file {!r}: {}".format(token_file, exc)
    if presented is None:
        if epic and dtok.epic_requires_token(root, epic):
            return ("dispatch token required for epic {!r} (operator-signed "
                    "requirement); supply --token-file".format(epic))
        return None
    try:
        verified = dtok.verify(root, presented, claim_agent=agent, claim_task=task_id,
                               claim_role=role)
    except dtok.TrustError as exc:
        return "dispatch token refused: {}".format(exc)
    used = bb.setdefault("used_dispatch_nonces", [])
    key = [verified["token_set_id"], presented.get("nonce")]
    if key in used:
        return ("dispatch token already used for a claim (single-use at this call "
                "site; dispatch_token.py itself keeps no consumption state): "
                "token_set={} nonce={}".format(verified["token_set_id"],
                                               presented.get("nonce")))
    used.append(key)
    return None


def cmd_claim(args):
    new_files = normalize_files(getattr(args, "file", None))
    with hc.guarded():
        bb = load_bb()
        released = expire_claims(bb)
        t = bb.get("tasks", {}).get(args.task_id)
        if t is None:
            sys.exit("unknown task {}".format(args.task_id))
        unmet = deps_unmet(bb, t)
        advancing = False
        if t.get("status") == "review" and unmet:
            sys.exit(cascade_refusal(args.task_id, unmet, args.agent))
        if t.get("status") == "open" and unmet:
            refusal = gate_refusal(bb, args.task_id, t, unmet, args.agent,
                                   declared_files(t, new_files))
            if refusal:
                sys.exit(refusal)
            advancing = True
        if t.get("status") not in ("open", "review"):
            extra = " (claimed_by={})".format(t.get("claimed_by")) if t.get("claimed_by") else ""
            sys.exit("refused: {} is '{}'{} — not claimable.".format(args.task_id, t.get("status"), extra))
        refusal = _dispatch_token_gate(bb, t.get("epic"), args.agent, args.task_id,
                                       t.get("role"), getattr(args, "token_file", None))
        if refusal:
            hc.log_event("dispatch_token_gate_refused", task=args.task_id, agent=args.agent,
                         epic=t.get("epic"), reason=refusal)
            sys.exit("refused: {}".format(refusal))
        lease = args.lease if args.lease is not None else default_lease()
        previous_status = t.get("status")
        files = declared_files(t, new_files)
        taken = []
        if previous_status == "open" and files:
            # T-514: all or none, inside this same guarded block. A refusal exits
            # before save_bb, so the board, the locks and the token nonce are untouched.
            refusal, taken = take_task_locks_locked(files, args.agent, args.task_id, lease)
            if refusal:
                sys.exit(refusal)
        if files:
            t["files"] = files
        if advancing:
            start_advance_locked(bb, args.task_id, t, unmet, args.agent)
        t["status"] = "claimed"
        t["claimed_by"] = args.agent
        t["claim_expires_at"] = hc.iso_in(lease)
        save_bb(bb, args.agent)
    report_expirations(released)
    hc.log_event("task_claimed", task=args.task_id, holder=args.agent,
                 lease_seconds=lease, previous_status=previous_status)
    if advancing:
        hc.log_event("advance_started", task=args.task_id, agent=args.agent, bases=unmet)
    log_locks(taken, [])
    print("claimed {} for {} (lease {}s, expires {}).".format(
        args.task_id, args.agent, lease, t["claim_expires_at"]))
    if taken:
        print("next steps: write locks are held on {} (until the claim ends: handoff, done, "
              "failed or open releases them), then `blackboard.py update {} --status "
              "in_progress --note \"<plan>\"`".format(", ".join(f["path"] for f in taken),
                                                       args.task_id))
    else:
        print("next steps: acquire locks (lock.py acquire <path> --holder {a} --task {t}), "
              "then `blackboard.py update {t} --status in_progress --note \"<plan>\"`".format(
                  a=args.agent, t=args.task_id))
    if advancing:
        print(advance_message(args.task_id, unmet))
    return 0


def cmd_update(args):
    note = resolve_note(args)
    if args.status and args.status not in VALID_STATUS:
        sys.exit("invalid --status '{}'. Valid: {}".format(args.status, ", ".join(VALID_STATUS)))
    if not (args.status or note or args.artifact):
        sys.exit("nothing to update: pass --status, --note (or --note-file/--note-stdin) and/or --artifact")
    if args.override_producer_check and not note:
        sys.exit("refused: --override-producer-check requires --note (or --note-file/--note-stdin) "
                  "explaining why (the reason is recorded to events.jsonl for audit)")
    if getattr(args, "allow_unconfirmed", False) and not note:
        sys.exit("refused: --allow-unconfirmed requires --note (or --note-file/--note-stdin) "
                  "explaining why a record ships without its confirming identity "
                  "(the reason is recorded to events.jsonl for audit)")
    with hc.guarded():
        bb = load_bb()
        released = expire_claims(bb)
        t = bb.get("tasks", {}).get(args.task_id)
        if t is None:
            sys.exit("unknown task {}".format(args.task_id))
        claimant = t.get("claimed_by")
        previous_status = t.get("status")
        override_used = False
        verifier_execute_used = False
        unconfirmed_allowed = None
        taken, released_locks = [], []
        if args.status and previous_status in ("done", "failed"):
            # P-023: done/failed are terminal for EVERY verb, not just reopen's
            # docstring. Without this, `update --status open` was a silent
            # resurrection path that skipped reopen's mandatory note and audit
            # event, and `update --status done` on an already-done task
            # re-credited reputation for the same work. A note or artifact
            # without --status is still accepted on a terminal task.
            hc.log_event("terminal_update_refused", task=args.task_id, agent=args.agent,
                         previous_status=previous_status, requested_status=args.status)
            sys.exit(
                "refused: {tid} is '{prev}' -- terminal (P-023). `update` cannot move a task "
                "off done/failed; the only sanctioned way back is `blackboard.py reopen {tid} "
                "--agent <you> --note \"why\"` (mandatory note, audited).".format(
                    tid=args.task_id, prev=previous_status))
        if args.status in ("claimed", "in_progress"):
            # T-522: no side door around claim for a task with unmet bases.
            refusal = side_door_refusal(bb, args.task_id, t, args.agent)
            if refusal:
                hc.log_event("cascade_gate_refused", task=args.task_id, agent=args.agent,
                             unmet=deps_unmet(bb, t), requested_status=args.status)
                sys.exit(refusal)
        if args.status == "review" and previous_status in ("open", "blocked"):
            # T-522: update --status review on an open or blocked task with unmet bases is a
            # hand-off without a hand-off record: it skips the advance checks. Refused for
            # everybody, the holder of the live advance included (it uses `handoff`).
            refusal = side_door_refusal(bb, args.task_id, t, args.agent, verb="review")
            if refusal:
                hc.log_event("cascade_gate_refused", task=args.task_id, agent=args.agent,
                             unmet=deps_unmet(bb, t), requested_status="review")
                sys.exit(refusal)
        if (args.status in ("open", "failed") and t.get("handoff") and live_advance(t)
                and deps_unmet(bb, t)):
            # T-522: nobody reviews early work before its base is done, and a return is a
            # review. Only the producer may take its own hand-off back.
            if args.agent != t["handoff"].get("from"):
                unmet = deps_unmet(bb, t)
                hc.log_event("cascade_gate_refused", task=args.task_id, agent=args.agent,
                             unmet=unmet, requested_status=args.status)
                sys.exit(cascade_refusal(args.task_id, unmet, args.agent))
        if args.status == "done":
            # T-495: the cascade gate claim applies, on EVERY path to done (normal,
            # verifier_execute_done, --override-producer-check). No override flag:
            # the way through is to finish the dependency.
            unmet = deps_unmet(bb, t)
            if unmet:
                hc.log_event("cascade_gate_refused", task=args.task_id, agent=args.agent,
                             unmet=unmet, requested_status="done")
                sys.exit(cascade_refusal(args.task_id, unmet, args.agent))
            # MECHANICAL producer != approver guardrail -- AUTHORSHIP-FIRST (P-011).
            # Originally this gated on previous_status == 'review' BEFORE checking
            # authorship, which false-refused legitimate cross-agent verifiers who
            # had claimed the review task and moved it to claimed/in_progress
            # themselves (ev604/605, ev617/618) -- forcing honest actors into the
            # override path. Current status no longer matters: what matters is (a)
            # a handoff record exists at all (the task was actually reviewed by
            # someone), and (b) the acting agent differs from that handoff's
            # producer. A verifier who claimed/in_progress'd the review task may
            # verdict done with zero friction; only the original producer of
            # record is blocked.
            handoff = t.get("handoff")
            handoff_producer = handoff.get("from") if handoff else None
            refusal = None
            if not handoff:
                # P-022: a role=='verifier' task IS the review/execution step
                # itself (tournament verdicts, epic joins -- T-049/T-052/T-054/
                # T-092 precedent) -- there is no separate reviewer to hand off
                # to. Previously these had NO clean path and were forced through
                # --override-producer-check every time (audited: T-052, T-054
                # both overrode). Model it properly instead: allow done with NO
                # handoff when the task's role is 'verifier' AND the acting
                # agent differs from the task's created_by (someone other than
                # whoever authored the task executed/verdicted it). Self-done by
                # the creator is still refused below -- worker/thinker-role
                # tasks are completely unaffected, handoff is still required.
                if t.get("role") == "verifier" and args.agent != t.get("created_by"):
                    verifier_execute_used = True
                else:
                    refusal = (
                        "refused: {tid} cannot go to 'done' -- no handoff record exists (current "
                        "status '{prev}'). Mechanical guardrail (producer != approver): a task must "
                        "be handed off for review first -- `blackboard.py handoff {tid} --to-role "
                        "verifier --note \"...\"` -- before it can be marked done. Pass "
                        "--override-producer-check together with --note to force it."
                    ).format(tid=args.task_id, prev=previous_status)
            elif args.agent == handoff_producer:
                # Plain words, the same sentence whatever the task's status is (it is the
                # sentence the front door shows; tests and the public page quote it).
                refusal = (
                    "refused: {tid} was handed off by '{producer}'. The agent that did the work "
                    "cannot approve it. A different agent must mark it done, or pass "
                    "--override-producer-check with a --note that says why."
                ).format(tid=args.task_id, producer=handoff_producer)
            if refusal:
                if args.override_producer_check:
                    override_used = True
                    hc.log_event("producer_check_overridden", task=args.task_id, agent=args.agent,
                                 previous_status=previous_status, producer=handoff_producer,
                                 refused_reason=refusal, note=note)
                    print("WARNING: producer-check override used on {} by {}: {}".format(
                        args.task_id, args.agent, refusal))
                else:
                    hc.log_event("producer_check_refused", task=args.task_id, agent=args.agent,
                                 previous_status=previous_status, producer=handoff_producer,
                                 reason=refusal)
                    sys.exit(refusal)
            # PR-015's confirmation floor, wired to the one step that already
            # establishes a distinct identity. The guard immediately above has
            # just proven that `args.agent` is not the producer, so SDR-24.1 is
            # satisfied by construction and this gate recruits no extra party --
            # it asks the verifier who is already here to say what they verified.
            # The escape hatch mirrors --override-producer-check exactly: audited,
            # note-mandatory, never silent.
            pending = unconfirmed_records_for(args.task_id)
            if pending:
                gate = (
                    "refused: {tid} cannot go to 'done' -- it issued {n} active record(s) that "
                    "no distinct identity has confirmed: {ids}. PR-015 requires a confirming "
                    "identity; PR-038 requires it not be the author, and `precedent.py confirm` "
                    "enforces that itself. Run:\n"
                    "  python3 .harness/bin/precedent.py confirm {first} --agent {agent} "
                    "--outcome confirmed --note \"what you verified\"\n"
                    "(use --outcome narrowed with --scope if you restate the scope, or "
                    "--outcome rejected). Then retry. To close without it, pass "
                    "--allow-unconfirmed together with --note."
                ).format(tid=args.task_id, n=len(pending), ids=", ".join(pending),
                         first=pending[0], agent=args.agent)
                if getattr(args, "allow_unconfirmed", False):
                    unconfirmed_allowed = pending
                    hc.log_event("confirmation_gate_overridden", task=args.task_id,
                                 agent=args.agent, records=pending, note=note)
                    print("WARNING: closing {} with {} unconfirmed record(s): {}".format(
                        args.task_id, len(pending), ", ".join(pending)))
                else:
                    hc.log_event("confirmation_gate_refused", task=args.task_id,
                                 agent=args.agent, records=pending)
                    sys.exit(gate)
        settled = []
        if args.status:
            had_handoff = bool(t.get("handoff"))
            if (args.status in ("done", "open", "failed") and had_handoff
                    and not t.get("first_verdict") and not override_used
                    and args.agent != (t.get("handoff") or {}).get("from")):
                # T-522: the first verdict after the first hand-off feeds the streak. A
                # producer taking back its own hand-off reviewed nothing: no verdict.
                t["first_verdict"] = {"outcome": "approved" if args.status == "done" else "returned",
                                      "ts": hc.now_iso()}
            t["status"] = args.status
            if args.status in ("claimed", "in_progress"):
                # NO STALLS: a claimed/in_progress task must always carry a live
                # lease, or expire_claims can never release it when its owner
                # dies (update was a lease-less side door around claim).
                exp = hc.parse_iso(t.get("claim_expires_at") or "")
                if exp is None or exp < hc.now_utc() or previous_status == "blocked":
                    holder = t.get("claimed_by") or args.agent
                    lease = default_lease()
                    if t.get("files") and not t.get("handoff"):
                        # T-514 rule 6: the expired lease took its locks with it; a
                        # renewed claim takes them again, or is refused if one is busy.
                        refusal, taken = take_task_locks_locked(t["files"], holder,
                                                                args.task_id, lease)
                        if refusal:
                            sys.exit(refusal)
                    t["claimed_by"] = holder
                    t["claim_expires_at"] = hc.iso_in(lease)
            if args.status in ("done", "failed", "open", "blocked"):
                released_locks = lockmod.collect_task_locks_locked(
                    args.task_id, {h for h in (args.agent, claimant) if h})
            if args.status in ("done", "failed"):
                t["completed_at"] = hc.now_iso()
                t["completed_by"] = args.agent
                t["claimed_by"] = None
                t["claim_expires_at"] = None
                # credit the PRODUCER (who handed the work off), not whoever
                # holds the claim at verdict time (usually the verifier). An
                # orphan task with neither handoff nor claimant gets NO credit:
                # crediting the verdicting agent let anyone farm reputation by
                # closing orphans. This matches reputation.py's _task_producer
                # (handoff.from, else claimed_by -- never the verdicting agent).
                producer = (t.get("handoff") or {}).get("from") or claimant
                if producer:
                    bump_reputation_locked(producer, args.status)
                else:
                    hc.log_event("reputation_skipped", task=args.task_id, agent=args.agent,
                                 reason="no handoff producer and no claimant of record")
            elif args.status == "open":
                t["claimed_by"] = None
                t["claim_expires_at"] = None
                t["handoff"] = None
            if args.status == "done":
                settled = settle_advances_locked(bb, args.task_id, "held", args.agent)
            elif args.status in ("open", "failed") and had_handoff:
                settled = settle_advances_locked(bb, args.task_id, "false", args.agent)
        if args.artifact:
            arts = t.setdefault("artifacts", [])
            for art in args.artifact:
                if art not in arts:
                    arts.append(art)
        save_bb(bb, args.agent)
        if note:
            append_note(args.task_id, args.agent,
                        FORCED_NOTE + note if override_used else note)
    report_expirations(released)
    # F7: log the acting agent explicitly on every status change, not just the
    # ambient CLAUDE_HARNESS_AGENT_ID default -- makes producer != approver
    # auditable from events.jsonl alone, without reconstructing from notes.
    hc.log_event("task_updated", task=args.task_id, agent=args.agent, status=args.status,
                 artifact=args.artifact, has_note=bool(note),
                 override_producer_check=override_used if args.status == "done" else None)
    log_locks(taken, released_locks)
    report_settled(settled, args.agent)
    if verifier_execute_used:
        # P-022: explicit, separately-greppable event for the verifier-execute
        # done path (distinct from producer_check_overridden -- this is not an
        # override, it's a sanctioned path with its own authorship guard).
        hc.log_event("verifier_execute_done", task=args.task_id, agent=args.agent,
                     created_by=t.get("created_by"))
    bits = []
    if args.status:
        bits.append("status={}".format(args.status))
    if args.artifact:
        bits.append("artifact+={}".format(", ".join(args.artifact)))
    if note:
        bits.append("note appended to {}".format(detail_path(args.task_id)))
    print("updated {}: {}".format(args.task_id, "; ".join(bits)))
    if args.status == "done":
        with hc.guarded():
            bb = load_bb()
        unlocked = [tid for tid, task in sorted(bb.get("tasks", {}).items())
                    if task.get("status") == "open" and not deps_unmet(bb, task)
                    and args.task_id in task.get("depends_on", [])]
        if unlocked:
            print("cascade unlocked: {} now claimable".format(", ".join(unlocked)))
    return 0


def cmd_handoff(args):
    note = resolve_note(args)
    if args.to_role not in VALID_ROLES:
        sys.exit("invalid --to-role '{}'. Valid: {}".format(args.to_role, ", ".join(VALID_ROLES)))
    with hc.guarded():
        bb = load_bb()
        released = expire_claims(bb)
        t = bb.get("tasks", {}).get(args.task_id)
        if t is None:
            sys.exit("unknown task {}".format(args.task_id))
        if t.get("status") in ("done", "failed"):
            # P-023: handoff was a second resurrection side door -- it set
            # status='review' unconditionally, even on terminal tasks.
            sys.exit("refused: {tid} is '{status}' -- terminal (P-023). Reopen it first "
                     "(`blackboard.py reopen {tid} --agent <you> --note \"why\"`) before "
                     "handing it off again.".format(tid=args.task_id, status=t.get("status")))
        refusal = side_door_refusal(bb, args.task_id, t, args.agent, verb="handoff")
        if refusal and (t.get("status") in ("open", "blocked")
                        or (t.get("status") == "review" and not t.get("handoff"))):
            # T-522: also a task in review without a hand-off record (reached by
            # `update --status review`): only the holder of the live advance may hand off.
            sys.exit(refusal)
        if (t.get("status") == "review" and t.get("handoff") and live_advance(t)
                and deps_unmet(bb, t) and args.agent != t["handoff"].get("from")):
            # T-522: early work in review keeps its producer's hand-off; nobody else
            # may overwrite it (the producer-only check on update reads handoff.from).
            unmet = deps_unmet(bb, t)
            hc.log_event("cascade_gate_refused", task=args.task_id, agent=args.agent,
                         unmet=unmet, requested_status="handoff")
            sys.exit(cascade_refusal(args.task_id, unmet, args.agent))
        t["status"] = "review"
        t["handoff"] = {"to_role": args.to_role, "from": args.agent,
                        "note": note, "ts": hc.now_iso()}
        t["claimed_by"] = None
        t["claim_expires_at"] = None
        # T-514 rule 5: release every lock of this task held by the agent handing off,
        # including ones it took by hand with `lock.py acquire --task`. Others' stay.
        released_locks = lockmod.collect_task_locks_locked(args.task_id, {args.agent})
        save_bb(bb, args.agent)
        if note:
            append_note(args.task_id, args.agent, "HANDOFF -> {}: {}".format(args.to_role, note))
    report_expirations(released)
    log_locks([], released_locks)
    hc.log_event("task_handoff", task=args.task_id, from_agent=args.agent, to_role=args.to_role)
    print("handed off {} to role '{}'. A {} must now claim it and verdict done/open.".format(
        args.task_id, args.to_role, args.to_role))
    return 0


def cmd_reopen(args):
    """P-023: terminal-state resurrection, done properly instead of by hand-editing JSON.

    'done' and 'failed' are terminal today -- nothing in this CLI can move a task
    off them, so the only way back was hand-editing blackboard.json, which the
    harness explicitly forbids (claude.md Agency layer, ORCHESTRATION.md
    invariant table: blackboard.py is the ONLY sanctioned writer). This verb
    provides a narrow, audited escape hatch instead:
      (1) only acts on tasks whose status is currently 'done' or 'failed'
          (open/claimed/in_progress/blocked/review are refused -- reopen is not
          a generic status-setter, use `update` for those);
      (2) --note is MANDATORY -- no note is a silent resurrection and is
          refused outright, before any state is touched;
      (3) logs a `task_reopened` event to events.jsonl recording who (--agent)
          and why (the note), plus the previous terminal status;
      (4) resets the task to 'open', clearing claim/handoff/completion state
          the same way `update --status open` already does, so the task
          re-enters the claimable frontier cleanly (cascade gate re-evaluates
          depends_on normally on the next claim attempt).
    """
    note = resolve_note(args)
    if not note:
        sys.exit("refused: reopen requires --note (or --note-file/--note-stdin) explaining "
                  "why this terminal task is being resurrected -- no note means no reopen "
                  "(P-023: refuses silent resurrection)")
    with hc.guarded():
        bb = load_bb()
        released = expire_claims(bb)
        t = bb.get("tasks", {}).get(args.task_id)
        if t is None:
            sys.exit("unknown task {}".format(args.task_id))
        previous_status = t.get("status")
        if previous_status not in ("done", "failed"):
            sys.exit(
                "refused: {tid} is '{prev}', not terminal -- reopen only acts on 'done' or "
                "'failed' tasks (use `update {tid} --status ...` for non-terminal transitions)."
                .format(tid=args.task_id, prev=previous_status))
        t["status"] = "open"
        t["claimed_by"] = None
        t["claim_expires_at"] = None
        t["handoff"] = None
        t["completed_at"] = None
        t["completed_by"] = None
        save_bb(bb, args.agent)
        append_note(args.task_id, args.agent, "REOPEN (was {}): {}".format(previous_status, note))
    report_expirations(released)
    hc.log_event("task_reopened", task=args.task_id, agent=args.agent,
                 previous_status=previous_status, note=note)
    print("reopened {} (was '{}') -> 'open' by {}. Reason logged to events.jsonl and {}.".format(
        args.task_id, previous_status, args.agent, detail_path(args.task_id)))
    return 0


# T-434: fixed by this file's own location, same discipline as _REPUTATION_PY
# above (never derived from hc.HARNESS, which a test fixture may redirect) --
# the SCRIPT always lives next to this one; `--root` tells it which DATA root
# to read.
_PRECEDENT_PY = Path(__file__).resolve().parent / "precedent.py"

# T-434: thin parse of `precedent.py cite --all`'s own plain-text line shape
# ("{pid} cites {token}: {label}", cmd_cite -- SDR-23), just enough to pick
# out which hits name a task. Never reimplements the citation-field WALK
# itself (cites/tier_evidence/sources/relations) -- that stays precedent.py's
# job; `cite --all` is the single call site, not duplicated logic.
_CITE_ALL_LINE_RE = re.compile(r"^(\S+) cites (\S+): (.+)$")
_T_TOKEN_RE = re.compile(r"^T-\d{3,}$")
_DECISION_TOKEN_RE = re.compile(r"^decision:(T-\d{3,})#")
# T-438: `cmd_cite`'s own trailer ("{} of {} citation(s) dangling", printed
# only when dangling > 0) is the ONE other line shape `cite --all` emits by
# design -- recognized and skipped on purpose, not a drift signal. Anything
# else unrecognized IS a drift signal (see the fail-closed check below).
_CITE_ALL_SUMMARY_RE = re.compile(r"^\d+ of \d+ citation\(s\) dangling$")


def _precedent_task_citations():
    """T-434: read-only pre-flight for `reset` -- shells out to the real
    `precedent.py cite --all` (SDR-23's own verb; reused, never reimplemented)
    and reports which hits name a T-NNN (plain or `decision:T-NNN#frag`) that
    STILL HAS A FILE under hc.TASKS right now -- i.e. a task on the live
    board, about to be archived by `reset`. A citation that is already
    dangling before this reset ran (its task file is already gone for an
    unrelated reason) is NOT a hit: it was never 'on the live board'.

    Mirrors `_phase_b_dispatch_plan`'s contract: NEVER RAISES, NEVER WRITES.

    Returns (hits, problem):
      hits    -- list of (pid, token) pairs for every live-board citation
                 found, in `cite --all`'s own scan order.
      problem -- None when the scan completed cleanly (`cite --all` only
                 ever exits 0 or 3 for a completed scan, SDR-15); otherwise a
                 short string naming why the scan could not be trusted (a
                 subprocess error, an unexpected exit code such as 4 --
                 REGISTRY INTEGRITY ERROR, or output that failed to parse).
                 Callers must treat a non-None `problem` exactly like a
                 nonempty `hits` -- an unverifiable scan blocks the wipe the
                 same way a real citation does, through the same override.
    """
    try:
        proc = subprocess.run(
            [sys.executable, str(_PRECEDENT_PY), "cite", "--all",
             "--root", str(hc.HARNESS / "precedents")],
            capture_output=True, text=True, timeout=30)
    except Exception as e:  # subprocess.SubprocessError, OSError, ... -- never raise
        return [], "precedent.py cite --all could not run: {}".format(e)

    if proc.returncode not in (0, 3):
        tail = [ln for ln in (proc.stderr or proc.stdout or "").strip().splitlines() if ln]
        detail = tail[-1] if tail else "no output"
        return [], "precedent.py cite --all exited {} ({})".format(proc.returncode, detail)

    hits = []
    try:
        for line in (proc.stdout or "").splitlines():
            if not line.strip():
                continue
            m = _CITE_ALL_LINE_RE.match(line)
            if not m:
                if _CITE_ALL_SUMMARY_RE.match(line):
                    continue  # the expected "N of M dangling" trailer -- not drift
                # T-438: fail CLOSED on format drift. Silently skipping an
                # unrecognized line would drive `hits` to empty on a line
                # format change and let `reset` proceed as if nothing were
                # cited -- a nonempty line this scan cannot even parse the
                # SHAPE of is reported as a `problem`, exactly like a
                # subprocess error, which blocks the wipe through the same
                # channel `hits` does.
                return [], ("precedent.py cite --all printed a line this scan does not "
                            "recognize (format drift): {!r}".format(line))
            pid, token, label = m.group(1), m.group(2), m.group(3)
            if not label.startswith("OK"):
                continue
            task_id = None
            if _T_TOKEN_RE.match(token):
                task_id = token
            else:
                dm = _DECISION_TOKEN_RE.match(token)
                if dm:
                    task_id = dm.group(1)
            if task_id is None:
                continue
            if (hc.TASKS / (task_id + ".json")).exists():
                hits.append((pid, token))
    except Exception as e:  # malformed/unexpected output -- never raise
        return [], "precedent.py cite --all output could not be parsed: {}".format(e)
    return hits, None


def cmd_reset(args):
    """Clear the board back to empty -- the sanctioned 'start clean' verb (PR #3).

    For an adopter starting their own project from a clone. The 4-task
    onboarding example (T-001..T-004) lives in examples/onboarding/, not on the
    live board; examples/onboarding/README.md shows how to explore it in a
    throwaway copy, or how to start clean with `reset` and copy it in. `reset`
    clears the board WITHOUT hand-editing blackboard.json, which the harness
    forbids (blackboard.py is the ONLY sanctioned writer). It is reversible:
    the current board, task detail files, and state are copied to
    .harness/trash/reset-<ts>-<uuid>/ before anything is cleared, and --yes is
    required so it can never fire by accident.

    Config in state.json (limits, human gates, the evolution ledger, capability
    contracts) is preserved -- only task-derived reputation is cleared, since it
    described tasks that no longer exist.

    NOT FOR THIS REPOSITORY'S LIVE BOARD (sync 2026-09-22, ruling D1): the
    precedent registry and the signed acts in .harness/acts/ cite task ids on
    the live board, and reputation.py's Phase B figures are computed from it
    (blackboard.json plus tasks/*.json). A reset archives every task
    file those citations resolve against, so `precedent.py cite --all` would
    report them dangling until the archive is restored.

    T-434 (operator ratified 2026-09-23, decision 7) resolves the open
    question T-430's handoff recorded: `reset` now REFUSES (non-zero exit,
    named event `board_reset_refused_citations`) when `precedent.py cite
    --all` finds any citation that still resolves to a task on the live
    board -- see `_precedent_task_citations`. `--override-precedent-citations`
    together with a mandatory `--note` (reason) lets it proceed anyway,
    logged as `board_reset_citations_overridden`. The archive-copy behavior
    below is unchanged either way.
    """
    # Imported here, not at module top, so the line numbers PR-063 cites
    # (.harness/bin/blackboard.py:522-575, cmd_next) stay exact after the merge.
    import shutil
    import uuid

    if not args.yes:
        sys.exit(
            "refused: `reset` wipes the board (all tasks, epics, and task-derived "
            "reputation). Re-run with --yes to confirm. The current board, task "
            "files, and state are archived to .harness/trash/ first, so it is "
            "reversible.")

    # T-434: refuse while a precedent still cites a task on the live board --
    # a `reset` would archive that task's file, turning the citation dangling.
    note = resolve_note(args)
    hits, problem = _precedent_task_citations()
    if hits or problem:
        if problem:
            finding = "the check itself could not be trusted: {}".format(problem)
        else:
            shown = ["{} cites {}".format(pid, tok) for pid, tok in hits[:5]]
            more = "" if len(hits) <= 5 else " (+{} more)".format(len(hits) - 5)
            finding = "{} live citation(s) found: {}{}".format(len(hits), "; ".join(shown), more)
        refusal = (
            "refused: `reset` would archive task file(s) a precedent still cites -- "
            "{finding}. Archived, those citations would go DANGLING. Pass "
            "--override-precedent-citations together with --note (or --note-file/"
            "--note-stdin) explaining why the wipe is safe anyway to force it."
        ).format(finding=finding)
        citation_strs = ["{} cites {}".format(pid, tok) for pid, tok in hits]
        if args.override_precedent_citations:
            if not note:
                sys.exit(
                    "refused: --override-precedent-citations requires --note (or "
                    "--note-file/--note-stdin) recording why the wipe is safe despite "
                    "{} -- no reason means no override.".format(finding))
            hc.log_event("board_reset_citations_overridden", agent=args.agent,
                         citations=citation_strs, problem=problem, reason=note)
            print("WARNING: reset proceeding over precedent citations by {}: {}".format(
                args.agent, note))
        else:
            hc.log_event("board_reset_refused_citations", agent=args.agent,
                         citations=citation_strs, problem=problem)
            sys.exit(refusal)

    # timestamp + uuid (mirrors safe_delete's entry_id) with exist_ok=False, so
    # two resets in the same second can never collide and overwrite the first
    # run's archive -- the backup is what makes this command reversible.
    stamp = hc.now_iso().replace(":", "").replace("-", "") + "-" + uuid.uuid4().hex[:12]
    backup = hc.HARNESS / "trash" / "reset-{}".format(stamp)
    with hc.guarded():
        old = load_bb()
        (backup / "tasks").mkdir(parents=True, exist_ok=False)
        if hc.BLACKBOARD.exists():
            shutil.copy2(str(hc.BLACKBOARD), str(backup / "blackboard.json"))
        if hc.STATE.exists():
            shutil.copy2(str(hc.STATE), str(backup / "state.json"))
        archived = 0
        for task_file in sorted(hc.TASKS.glob("*.json")):
            shutil.move(str(task_file), str(backup / "tasks" / task_file.name))
            archived += 1
        fresh = {"schema_version": old.get("schema_version", "0.1.0"),
                 "generation": old.get("generation", 0),
                 "tasks": {}, "epics": {}}
        if old.get("protocol") is not None:
            fresh["protocol"] = old["protocol"]
        save_bb(fresh, args.agent)
        state = hc.read_json(hc.STATE)
        if isinstance(state, dict) and isinstance(state.get("agents"), dict):
            state["agents"]["reputation"] = {}
            hc.atomic_write_json(hc.STATE, state)
    rel_backup = backup.relative_to(hc.ROOT)
    hc.log_event("board_reset", agent=args.agent, backup=str(rel_backup), tasks_archived=archived)
    print("board reset to empty by {}. Archived {} task file(s) + board + state to {} (reversible).".format(
        args.agent, archived, rel_backup))
    print("start clean: `add-task` your own tasks, or let the orchestration-planner decompose a goal.")
    return 0


def cmd_add_task(args):
    if not re.match(r"^T-\d{3}$", args.id):
        sys.exit("invalid --id '{}': expected T-NNN (e.g. T-010)".format(args.id))
    if args.role not in VALID_ROLES:
        sys.exit("invalid --role '{}'. Valid: {}".format(args.role, ", ".join(VALID_ROLES)))
    if args.engine not in VALID_ENGINES:
        sys.exit("invalid --engine '{}'. Valid: {}".format(args.engine, ", ".join(VALID_ENGINES)))
    deps = [d.strip() for d in (args.depends_on or "").split(",") if d.strip()]
    files = normalize_files(getattr(args, "file", None))
    with hc.guarded():
        bb = load_bb()
        if args.id in bb.get("tasks", {}):
            sys.exit("refused: task {} already exists".format(args.id))
        missing = [d for d in deps if d not in bb.get("tasks", {})]
        if missing:
            sys.exit("refused: unknown dependency task(s): {}".format(", ".join(missing)))
        bb["tasks"][args.id] = {
            "epic": args.epic,
            "title": args.title,
            "status": "open",
            "role": args.role,
            "engine": args.engine,
            "depends_on": deps,
            "claimed_by": None,
            "claim_expires_at": None,
            "priority": args.priority,
            "detail_file": str(detail_path(args.id).relative_to(hc.ROOT)),
            "artifacts": [],
            "handoff": None,
            "created_at": hc.now_iso(),
            "created_by": args.agent,
        }
        if files:
            bb["tasks"][args.id]["files"] = files
        save_bb(bb, args.agent)
        hc.atomic_write_json(detail_path(args.id), {
            "id": args.id,
            "title": args.title,
            "description": args.description or "",
            "acceptance_criteria": [],
            "context_files": [],
            "notes": [],
        })
    hc.log_event("task_added", task=args.id, agent=args.agent, by=args.agent, depends_on=deps)
    print("added {} (role {}, engine {}, depends_on: {}). Fill acceptance_criteria in {}".format(
        args.id, args.role, args.engine, ", ".join(deps) or "none", detail_path(args.id)))
    return 0


# Shortest literal `redact` accepts. Anything shorter matches ordinary words and
# would rewrite prose nobody asked to change.
REDACT_MIN_LITERAL = 4


def _redact_node(node, literal, replacement):
    """Replace `literal` in every string VALUE under `node`.

    Returns (new_node, occurrences, key_hits). Dict keys are never rewritten,
    because on this board they are identifiers (task ids, field names); a key
    that contains the literal is counted in key_hits so the caller can refuse.
    Insertion order is kept, so a rewritten file differs from the original only
    in the strings that held the literal.
    """
    if isinstance(node, str):
        count = node.count(literal)
        return (node.replace(literal, replacement) if count else node), count, 0
    if isinstance(node, list):
        out, total, keys = [], 0, 0
        for item in node:
            new, count, k = _redact_node(item, literal, replacement)
            out.append(new)
            total += count
            keys += k
        return out, total, keys
    if isinstance(node, dict):
        out, total, keys = {}, 0, 0
        for key, value in node.items():
            if isinstance(key, str) and literal in key:
                keys += 1
            new, count, k = _redact_node(value, literal, replacement)
            out[key] = new
            total += count
            keys += k
        return out, total, keys
    return node, 0, 0


def _read_literal(path):
    try:
        with open(path, "rb") as f:
            raw = f.read().decode("utf-8")
    except (OSError, UnicodeDecodeError) as e:
        sys.exit("refused: cannot read --literal-file {}: {}".format(path, e))
    # One trailing newline is what `printf '%s\n'`, `echo` and most editors add.
    # It is not part of the literal.
    if raw.endswith("\r\n"):
        return raw[:-2]
    if raw.endswith("\n"):
        return raw[:-1]
    return raw


def cmd_redact(args):
    """Take a leaked literal back out of the board -- the audited alternative to hand-editing.

    T-430 round 2: an operator identifier was quoted inside an old handoff note,
    and the reopen note that reported it quoted it again. blackboard.py is the
    only sanctioned writer of blackboard.json and tasks/*.json, and until this
    verb it had no way to take text back out, so a leak in a note could only stay
    or be hand-edited. This verb:
      (1) reads the literal from --literal-file, never from argv, so the literal
          is not echoed into shell history or tool-call transcripts;
      (2) refuses a literal shorter than REDACT_MIN_LITERAL characters, a literal
          that spans lines, a --replacement that still contains the literal, and
          a note that contains it (the REDACTED note would put it straight back);
      (3) replaces the literal in every string VALUE of blackboard.json and of
          every tasks/*.json. Keys are identifiers and are never rewritten, so a
          key that contains the literal refuses the whole run, and so does a task
          file that does not parse: "every occurrence" is the promise, and a file
          it cannot read would break it;
      (4) requires --note/--note-file/--note-stdin, appends a "REDACTED" note to
          each task whose index entry or detail file changed, and logs
          `notes_redacted` with the literal's sha256 (never the literal) and the
          per-file counts;
      (5) with --dry-run prints the per-file counts and writes nothing, so a
          verifier can replay the check with its own copy of the literal and
          expect 0.

    It changes the working board only. Committed history is a git matter with its
    own record (.harness/logs/commit-map-2026-09-22.md, second table).
    """
    # Imported here, not at module top, so the line numbers PR-063 cites
    # (.harness/bin/blackboard.py:522-575, cmd_next) stay exact.
    import hashlib

    literal = _read_literal(args.literal_file)
    replacement = args.replacement
    if len(literal) < REDACT_MIN_LITERAL:
        sys.exit("refused: the literal is {} character(s); redact needs at least {} so it "
                 "cannot rewrite ordinary words".format(len(literal), REDACT_MIN_LITERAL))
    if "\n" in literal or "\r" in literal:
        sys.exit("refused: the literal spans lines; redact replaces one single-line literal per run")
    if literal in replacement:
        sys.exit("refused: --replacement contains the literal, so the redaction would not remove it")
    note = resolve_note(args)
    if not args.dry_run:
        if not note:
            sys.exit("refused: redact requires --note (or --note-file/--note-stdin) saying why "
                     "these records are being changed -- no note means no redaction")
        if literal in note:
            sys.exit("refused: the note contains the literal; the REDACTED note would put it back")

    board_rel = str(hc.BLACKBOARD.relative_to(hc.ROOT))
    with hc.guarded():
        bb = load_bb()
        released = [] if args.dry_run else expire_claims(bb)
        new_bb, board_hits, key_hits = _redact_node(bb, literal, replacement)
        per_task = {}
        for tid, entry in bb.get("tasks", {}).items():
            count = _redact_node(entry, literal, replacement)[1]
            if count:
                per_task[tid] = per_task.get(tid, 0) + count
        changed = {}
        if board_hits:
            changed[board_rel] = (board_hits, new_bb)
        unreadable = []
        for path in sorted(hc.TASKS.glob("*.json")):
            data = hc.read_json(path)
            if data is None:
                unreadable.append(path.name)
                continue
            new_data, count, k = _redact_node(data, literal, replacement)
            key_hits += k
            if count:
                changed[str(path.relative_to(hc.ROOT))] = (count, new_data)
                per_task[path.stem] = per_task.get(path.stem, 0) + count
        if unreadable:
            sys.exit("refused: task file(s) that do not parse, so redact cannot promise every "
                     "occurrence is gone: {}".format(", ".join(unreadable)))
        if key_hits:
            sys.exit("refused: the literal appears in {} key(s); keys are identifiers and redact "
                     "never rewrites them".format(key_hits))
        total = sum(count for count, _ in changed.values())
        for rel in sorted(changed):
            print("{}: {} occurrence(s)".format(rel, changed[rel][0]))
        if args.dry_run:
            print("dry run: {} occurrence(s) in {} file(s); nothing written".format(total, len(changed)))
            return 0
        if total == 0:
            if released:
                save_bb(bb, args.agent)
        else:
            if board_rel in changed:
                save_bb(new_bb, args.agent)
            elif released:
                save_bb(bb, args.agent)
            for rel in sorted(changed):
                if rel != board_rel:
                    hc.atomic_write_json(hc.ROOT / rel, changed[rel][1])
            for tid in sorted(per_task):
                append_note(tid, args.agent,
                            "REDACTED: {} occurrence(s) of a withheld literal in this task's records "
                            "replaced with '{}'. Why: {}".format(per_task[tid], replacement, note))
    report_expirations(released)
    if total == 0:
        print("no occurrences of the literal on the board; nothing redacted")
        return 0
    hc.log_event("notes_redacted", agent=args.agent,
                 literal_sha256=hashlib.sha256(literal.encode("utf-8")).hexdigest(),
                 replacement=replacement, occurrences=total,
                 files={rel: changed[rel][0] for rel in sorted(changed)},
                 tasks=sorted(per_task), note=note)
    print("redacted {} occurrence(s) in {} file(s) by {}; REDACTED note appended to {}; "
          "event notes_redacted logged".format(total, len(changed), args.agent, ", ".join(sorted(per_task))))
    return 0


def add_note_args(parser):
    """P-021: shared --note / --note-file / --note-stdin mutually-exclusive group.

    --note is plain argv text -- your shell expands backticks, $(), etc.
    BEFORE this CLI ever receives them, so a note containing those characters
    is corrupted (or worse, executed) at the shell, not by this tool. Use
    --note-file <path> or --note-stdin for byte-exact content containing
    shell metacharacters.
    """
    grp = parser.add_mutually_exclusive_group()
    grp.add_argument("--note", default=None,
                     help="inline note text -- AVOID backticks/$()/other shell metacharacters "
                          "here, your shell expands them before this CLI sees them (P-021); "
                          "use --note-file or --note-stdin instead for hazardous content")
    grp.add_argument("--note-file", dest="note_file", default=None,
                     help="read note content byte-exact from a file; safe for backticks/$()")
    grp.add_argument("--note-stdin", dest="note_stdin", action="store_true", default=False,
                     help="read note content byte-exact from stdin; safe for backticks/$()")


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--agent", default=hc.agent_id(), help="acting agent id")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status", parents=[common],
                   help="board overview: counts, DAG gates, claimable frontier").set_defaults(func=cmd_status)

    p_next = sub.add_parser("next", parents=[common], help="dispatcher: highest-priority claimable task for you")
    p_next.add_argument("--role", choices=VALID_ROLES, default=None)
    p_next.add_argument("--engine", choices=VALID_ENGINES, default=None)
    p_next.set_defaults(func=cmd_next)

    p_show = sub.add_parser("show", parents=[common], help="dump one task (index entry + detail file)")
    p_show.add_argument("task_id")
    p_show.set_defaults(func=cmd_show)

    p_claim = sub.add_parser("claim", parents=[common], help="claim a task (refused if dependencies unmet; takes the locks of its declared files)")
    p_claim.add_argument("task_id")
    p_claim.add_argument("--lease", type=int, default=None, help="seconds (default from state.json)")
    p_claim.add_argument("--token-file", dest="token_file", default=None,
                         help="T-454: path to a JSON file holding a presented dispatch "
                              "token's own fields (dispatch_token.py). Checked whenever "
                              "given; REQUIRED only if the task's epic carries an "
                              "operator-signed requirement (dispatch_token.epic_requires_token). "
                              "Consumed single-use on success.")
    p_claim.add_argument("--file", action="append", default=None, metavar="PATH",
                         help="T-514: repeatable; a file this task will write, added to the task's "
                              "declared files. A claim from 'open' takes the write lock of every "
                              "declared file, all or none, for the life of the lease (refused if one "
                              "is held live by another holder, or if the path is outside the "
                              "workspace). A claim from 'review' takes no locks.")
    p_claim.set_defaults(func=cmd_claim)

    p_upd = sub.add_parser("update", parents=[common], help="update status / add note / register artifact")
    p_upd.add_argument("task_id")
    p_upd.add_argument("--status", default=None)
    add_note_args(p_upd)
    p_upd.add_argument("--artifact", action="append", default=None,
                       help="repeatable; each value is appended to the task's artifact list (values already present are skipped)")
    p_upd.add_argument("--override-producer-check", dest="override_producer_check", action="store_true",
                       default=False,
                       help="escape hatch for the mechanical producer!=approver guardrail on "
                            "--status done; requires --note/--note-file/--note-stdin (logged to events.jsonl, "
                            "and saved in the task file with the mark FORCED APPROVAL)")
    p_upd.add_argument("--allow-unconfirmed", dest="allow_unconfirmed", action="store_true",
                       default=False,
                       help="close the task even though it issued active precedent records that "
                            "no distinct identity has confirmed (PR-015); requires "
                            "--note/--note-file/--note-stdin (logged to events.jsonl)")
    p_upd.set_defaults(func=cmd_update)

    p_ho = sub.add_parser("handoff", parents=[common], help="hand the task to another role (producer != approver)")
    p_ho.add_argument("task_id")
    p_ho.add_argument("--to-role", required=True)
    add_note_args(p_ho)
    p_ho.set_defaults(func=cmd_handoff)

    p_reopen = sub.add_parser("reopen", parents=[common],
                              help="P-023: resurrect a terminal ('done'/'failed') task back to 'open' "
                                   "(--note mandatory, logged as task_reopened)")
    p_reopen.add_argument("task_id")
    add_note_args(p_reopen)
    p_reopen.set_defaults(func=cmd_reopen)

    p_reset = sub.add_parser("reset", parents=[common],
                             help="clear the board to empty for a clean start "
                                  "(archives current board to .harness/trash/ first; --yes required; "
                                  "refused while a precedent cites a live task unless "
                                  "--override-precedent-citations --note is given)")
    p_reset.add_argument("--yes", action="store_true", help="confirm the wipe (required; reset refuses without it)")
    p_reset.add_argument("--override-precedent-citations", action="store_true",
                         help="T-434: force the wipe even though `precedent.py cite --all` finds a "
                              "live citation to a task on the board; requires --note (the reason)")
    add_note_args(p_reset)
    p_reset.set_defaults(func=cmd_reset)

    p_add = sub.add_parser("add-task", parents=[common], help="publish a new task on the board")
    p_add.add_argument("--id", required=True)
    p_add.add_argument("--title", required=True)
    p_add.add_argument("--description", default="")
    p_add.add_argument("--role", default="worker")
    p_add.add_argument("--engine", default="any")
    p_add.add_argument("--depends-on", dest="depends_on", default="")
    p_add.add_argument("--priority", type=int, default=5)
    p_add.add_argument("--epic", default="E-01")
    p_add.add_argument("--file", action="append", default=None, metavar="PATH",
                       help="T-514: repeatable; a file this task will write, stored as the task's "
                            "'files'. claim locks them and handoff/done/failed/open release them.")
    p_add.set_defaults(func=cmd_add_task)

    # allow_abbrev=False: `--literal <text>` must not be read as an abbreviation
    # of --literal-file, which would put the literal on argv after all.
    p_redact = sub.add_parser("redact", parents=[common], allow_abbrev=False,
                              help="replace a leaked literal in the board's notes (literal read from a "
                                   "file; --note mandatory; logged as notes_redacted)")
    p_redact.add_argument("--literal-file", dest="literal_file", required=True,
                          help="file holding the literal to remove (one trailing newline is ignored); "
                               "never passed on argv, so it stays out of shell history")
    p_redact.add_argument("--replacement", required=True,
                          help="text that takes the literal's place, e.g. '<operator>'")
    p_redact.add_argument("--dry-run", dest="dry_run", action="store_true", default=False,
                          help="print per-file occurrence counts and write nothing")
    add_note_args(p_redact)
    p_redact.set_defaults(func=cmd_redact)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
