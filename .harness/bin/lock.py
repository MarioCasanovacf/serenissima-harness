#!/usr/bin/env python3
"""Write-lock manager for the Universal Agent Harness (.harness/locks/).

Usage:
  python3 .harness/bin/lock.py acquire <path> --holder <agent> [--task T-XXX] [--ttl N]
  python3 .harness/bin/lock.py release <path> --holder <agent> [--force]
  python3 .harness/bin/lock.py status [--agent <name>]
  python3 .harness/bin/lock.py sweep [--agent <name>]

Rules:
  - One lock file per workspace file: the relative path percent-encoded
    (hc.lock_name_for: `%` -> %25, `/` -> %2F) plus .lock, with a JSON payload
    {path, holder, task_id, acquired_at, ttl_seconds}. --ttl defaults to
    state.json limits.lock_ttl_seconds_default (900 when absent).
  - Locks auto-expire after ttl_seconds. `sweep` (or any later acquire)
    clears expired locks, so a crashed agent can never stall the swarm.
  - Re-acquiring your own live lock refreshes it (heartbeat pattern).
  - The PreToolUse hook (check_lock.py) enforces these locks mechanically
    for Claude Code sessions; other engines must call this CLI voluntarily.

T-514 (card 15): blackboard.py claim takes the locks of a task's declared files
(add-task/claim --file) and handoff, update done/failed/open release them. The
read/write behind acquire and release lives in helpers (lock_state_locked,
write_lock_locked, collect_task_locks_locked) that both tools call while holding
hc.guarded(). A release by task COLLECTS the live locks of the task inside the
board's guarded() block; after that block is left, blackboard.py calls release()
below for each, so the file is cleared by the one existing guarded unlink. A
hand-made `acquire --task T` lock is released with the task too, when its holder
is the agent handing off.

G4 fix: `status` and `sweep` now ACCEPT (but ignore) a --agent flag. Neither
subcommand needs an actor identity -- status is a read-only report and sweep
only removes locks that are already expired regardless of who holds them --
so this is a harmless documented alias, not a behavior change: it exists
purely so the pass-identity-everywhere discipline (every harness CLI call
carries --agent/--holder) never errors out on these two read-only/janitor
subcommands. Bare `status`/`sweep` (no --agent) are byte-for-byte unchanged.
"""
import argparse
import json
import sys
from pathlib import Path

import harness_common as hc
import dispatch_token as dtok


def _normalized_log_path(p):
    """P-008a: normalize a path-like value for the log boundary -- relative to
    the workspace root (hc.ROOT) when it resolves inside it, else logged
    verbatim (out-of-repo paths are not silently dropped, just not relativized)."""
    try:
        return str(Path(p).resolve().relative_to(hc.ROOT))
    except ValueError:
        return str(p)


def _task_epic_and_role(task_id):
    """Read-only lookup of a task's epic/role from the board, for the dispatch-token
    gate below. lock.py never writes blackboard.json -- that is blackboard.py's sole
    job -- so this is a plain read, exactly as uninvolved in the write path as any
    other read-only probe in this file."""
    if not task_id:
        return None, None
    bb = hc.read_json(hc.BLACKBOARD) or {}
    t = bb.get("tasks", {}).get(task_id)
    if not t:
        return None, None
    return t.get("epic"), t.get("role")


def _dispatch_token_gate(epic, agent, task_id, role, token_file):
    """T-454: optional, additive dispatch-token check for `acquire`, mirroring
    blackboard.py claim's gate with ONE deliberate difference: this function NEVER
    consumes a nonce. Re-acquiring/refreshing a lock you already hold is the ordinary
    heartbeat pattern this module exists to support (see module docstring); making the
    token single-use here would refuse the very first refresh under an otherwise
    still-valid, still-correct token. Single-use consumption, where it happens at all,
    lives in blackboard.py claim's own gate instead.

    Behavior is UNCHANGED from before this task when the epic carries no
    operator-signed requirement (dispatch_token.epic_requires_token) and no
    --token-file was given -- including when --task is omitted or names a task this
    board does not know, since then no epic can be resolved at all.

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
        dtok.verify(root, presented, claim_agent=agent, claim_task=task_id, claim_role=role)
    except dtok.TrustError as exc:
        return "dispatch token refused: {}".format(exc)
    return None


def normalize_path(path):
    """Workspace-relative form of PATH, or None when it lies outside the workspace root."""
    if hc.lock_name_for(path) is None:
        return None
    p = Path(path)
    if not p.is_absolute():
        p = hc.ROOT / p
    return str(p.resolve().relative_to(hc.ROOT))


# T-514: the lock read/write that `acquire` and `release` do, factored out so that
# blackboard.py claim/update/handoff call the same code INSIDE their own guarded()
# block. guarded() is a plain flock and must never nest, so none of these helpers
# takes it: the caller must already hold hc.guarded().

def lock_state_locked(path, holder):
    """Return (lock_path, existing, live, busy) for PATH as seen by HOLDER. `busy`
    means a live lock held by someone else. Caller holds hc.guarded()."""
    lock_path = hc.LOCKS / hc.lock_name_for(path)
    existing = hc.read_json(lock_path)
    live = existing and not hc.lock_is_expired(existing)
    busy = bool(live and existing.get("holder") != holder)
    return lock_path, existing, live, busy


def log_busy(path, existing, requester, task):
    """P-006: record the refusal itself and return the message to show."""
    hc.log_event(
        "lock_busy",
        path=_normalized_log_path(path),
        holder=existing.get("holder"),
        requester=requester,
        task=task,
    )
    return ("busy: '{}' held by '{}' (task {}, acquired {}, ttl {}s). "
            "Pick another task/file or wait for expiry.".format(
                path,
                existing.get("holder"),
                existing.get("task_id", "?"),
                existing.get("acquired_at"),
                existing.get("ttl_seconds"),
            ))


def write_lock_locked(lock_path, path, holder, task, ttl):
    """Write (or refresh) the lock file. Caller holds hc.guarded()."""
    hc.atomic_write_json(lock_path, {
        "path": path,
        "holder": holder,
        "task_id": task,
        "acquired_at": hc.now_iso(),
        "ttl_seconds": ttl,
    })


def collect_task_locks_locked(task_id, holders):
    """Collect (path, holder) of every live lock whose task_id is TASK_ID and whose
    holder is in HOLDERS; a lock held by anyone else is left alone. Nothing is written
    or deleted here: the caller leaves its guarded() block, then calls release() for
    each entry (release clears the file and logs lock_released). Caller holds
    hc.guarded()."""
    found = []
    if not hc.LOCKS.is_dir():
        return found
    for lp in sorted(hc.LOCKS.glob("*.lock")):
        data = hc.read_json(lp)
        if not data or data.get("task_id") != task_id or data.get("holder") not in holders:
            continue
        if hc.lock_is_expired(data):
            continue
        found.append((data.get("path", lp.name), data.get("holder")))
    return found


def acquire(args):
    epic, role = _task_epic_and_role(args.task)
    refusal = _dispatch_token_gate(epic, args.holder, args.task, role,
                                   getattr(args, "token_file", None))
    if refusal:
        hc.log_event("dispatch_token_gate_refused", path=_normalized_log_path(args.path),
                     holder=args.holder, task=args.task, epic=epic, reason=refusal)
        print("refused: {}".format(refusal))
        return 1
    name = hc.lock_name_for(args.path)
    if name is None:
        print("refused: '{}' is outside the workspace root {}".format(args.path, hc.ROOT))
        return 1
    with hc.guarded():
        lock_path, existing, live, busy = lock_state_locked(args.path, args.holder)
        if busy:
            # P-006: contention observability -- record the refusal itself,
            # not just the eventual acquire, so cross-agent contention is
            # visible in events.jsonl even when the requester gives up.
            print(log_busy(args.path, existing, args.holder, args.task))
            return 1
        stole_expired = bool(existing and not live and existing.get("holder") != args.holder)
        refreshed = bool(live and existing.get("holder") == args.holder)
        write_lock_locked(lock_path, args.path, args.holder, args.task, args.ttl)
    hc.log_event(
        "lock_acquired",
        path=_normalized_log_path(args.path),
        holder=args.holder,
        task=args.task,
        ttl_seconds=args.ttl,
        stole_expired=stole_expired,
        refreshed=refreshed,
    )
    verb = "refreshed" if refreshed else ("acquired (expired lock swept)" if stole_expired else "acquired")
    print("{}: {} (holder={}, ttl={}s)".format(verb, name, args.holder, args.ttl))
    return 0


def release(args):
    name = hc.lock_name_for(args.path)
    if name is None:
        print("refused: '{}' is outside the workspace root".format(args.path))
        return 1
    lock_path = hc.LOCKS / name
    with hc.guarded():
        existing = hc.read_json(lock_path)
        if existing is None:
            print("noop: no lock on '{}'".format(args.path))
            return 0
        if existing.get("holder") != args.holder and not args.force:
            print(
                "refused: lock on '{}' is held by '{}', not '{}'. Use --force only "
                "with coordinator authority.".format(args.path, existing.get("holder"), args.holder)
            )
            return 1
        lock_path.unlink(missing_ok=True)
    hc.log_event(
        "lock_released",
        path=_normalized_log_path(args.path),
        holder=args.holder,
        forced=bool(args.force and existing.get("holder") != args.holder),
    )
    print("released: {}".format(name))
    return 0


def status(args):
    # args.agent is accepted-but-unused (G4 harmless alias -- see module docstring).
    del args
    hc.LOCKS.mkdir(parents=True, exist_ok=True)
    locks = sorted(hc.LOCKS.glob("*.lock"))
    if not locks:
        print("no active lock files")
        return 0
    print("{:<44} {:<20} {:<8} {:<22} {}".format("PATH", "HOLDER", "TASK", "ACQUIRED_AT", "STATE"))
    for lp in locks:
        data = hc.read_json(lp) or {}
        state = "EXPIRED" if hc.lock_is_expired(data) else "live"
        print(
            "{:<44} {:<20} {:<8} {:<22} {}".format(
                str(data.get("path", lp.name))[:43],
                str(data.get("holder", "?"))[:19],
                str(data.get("task_id") or "-")[:7],
                str(data.get("acquired_at", "?")),
                state,
            )
        )
    return 0


def sweep(args):
    # args.agent is accepted-but-unused (G4 harmless alias -- see module docstring).
    del args
    hc.LOCKS.mkdir(parents=True, exist_ok=True)
    removed = []
    with hc.guarded():
        for lp in sorted(hc.LOCKS.glob("*.lock")):
            data = hc.read_json(lp)
            if hc.lock_is_expired(data):
                lp.unlink(missing_ok=True)
                removed.append(lp.name)
    for name in removed:
        hc.log_event("lock_swept", lock_file=name)
    print("swept {} expired lock(s)".format(len(removed)))
    return 0


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_acq = sub.add_parser("acquire", help="acquire or refresh a write lock")
    p_acq.add_argument("path")
    p_acq.add_argument("--holder", default=hc.agent_id())
    p_acq.add_argument("--task", default=None)
    p_acq.add_argument("--ttl", type=int, default=hc.limit("lock_ttl_seconds_default", 900))
    p_acq.add_argument("--token-file", dest="token_file", default=None,
                       help="T-454: path to a JSON file holding a presented dispatch "
                            "token (dispatch_token.py). Checked whenever given; "
                            "REQUIRED only if --task's epic carries an operator-signed "
                            "requirement. Never consumes the token's nonce (refreshing "
                            "a lock you already hold must keep working).")
    p_acq.set_defaults(func=acquire)

    p_rel = sub.add_parser("release", help="release a write lock you hold")
    p_rel.add_argument("path")
    p_rel.add_argument("--holder", default=hc.agent_id())
    p_rel.add_argument("--force", action="store_true")
    p_rel.set_defaults(func=release)

    p_st = sub.add_parser("status", help="list lock files and their liveness")
    p_st.add_argument("--agent", default=None, help="accepted-but-unused alias (G4); no behavior change")
    p_st.set_defaults(func=status)

    p_sw = sub.add_parser("sweep", help="remove expired lock files")
    p_sw.add_argument("--agent", default=None, help="accepted-but-unused alias (G4); no behavior change")
    p_sw.set_defaults(func=sweep)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
