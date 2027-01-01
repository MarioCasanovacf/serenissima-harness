#!/usr/bin/env python3
"""One-command harness migration to another project (stdlib only, py3.9+).

Ports the deterministic control plane of Serenissima Harness from THIS repo
(the source of truth) into a target project directory: the bin/ CLIs, the
Claude Code hooks/agents/skill, and the governing docs -- with a freshly reset
board/state (no task history crosses over). The rules the agents read go to
.harness/harness-rules.md, and the target's CLAUDE.md, AGENTS.md and (when the project uses
Gemini CLI) GEMINI.md only get a short block at the end (never overwritten): three lines in
CLAUDE.md that load the rules file, a block of four work rules in AGENTS.md, and three lines in
GEMINI.md that load AGENTS.md. The same four work rules also head the rules file, so that every
agent reads them. One idempotent, dry-run-able command.

Usage:
  python3 .harness/bin/migrate_project.py <target-dir> [--dry-run] [--force] [--no-git]

Examples:
  # Preview the full action plan without touching anything
  python3 .harness/bin/migrate_project.py ~/Projects/my-app --dry-run

  # Perform the migration
  python3 .harness/bin/migrate_project.py ~/Projects/my-app

  # Re-run over an already-migrated target (backs up the old .harness first)
  python3 .harness/bin/migrate_project.py ~/Projects/my-app --force

  # Bring it without ever making a git repository
  python3 .harness/bin/migrate_project.py ~/Projects/my-app --no-git

What it does:
  1. COPY MACHINERY -- .harness/bin/ (all CLIs, including this one), .harness/README.md,
                        .harness/ui/ and .harness/flows/ (so that `python3 .harness/bin/console.py
                        --open` works in the new project). Two things of this repository do NOT
                        cross over: ui/waves-measured.json (this repository's own measured wave
                        times; console.py reads a missing file as an empty list and the Live tab
                        says "No measured waves yet") and the recipes in flows/ (they name this
                        repository's own tasks); flows/ arrives empty,
                        .claude/settings.json, .claude/agents/, .claude/skills/harness-status, .claude/skills/live-lane,
                        ORCHESTRATION.md, SOCIETY.md, USAGE.md. Target-owned files with these SAME NAMES
                        are never silently clobbered (see SAFETY below): the .harness/bin and
                        .harness/README.md items are covered by the whole-.harness backup gate
                        (they only ever land on a freshly-emptied .harness/; the same holds for
                        .harness/ui and .harness/flows), but
                        .claude/settings.json, ORCHESTRATION.md, SOCIETY.md, USAGE.md, and any
                        colliding-name file under .claude/agents/ or
                        .claude/skills/harness-status and .claude/skills/live-lane get their own
                        per-file guard.
  2. RESET STATE    -- fresh blackboard.json (tasks={}, generation carried over from the
                        source, one migration announcement); fresh state.json (schema/
                        limits/human_gates/agents.registry kept verbatim, reputation
                        zeroed, run counters nulled, evolution.generation preserved with
                        an empty pending/accepted-mutations queue and a provenance note);
                        empty .harness/locks/ + .harness/tasks/; empty logs/events.jsonl
                        + logs/transcript.jsonl; NO session_holders.json (nothing
                        registered yet); template plan.md + task.json.
  3. INTEGRATE      -- write the rules (the bytes of this repository's claude.md) to
                        <target>/.harness/harness-rules.md (the four work rules of the AGENTS.md block, one line with
                        ---, then those bytes; a source that is an installed project whose rules file
                        already starts with the four work rules is copied as it is, so the text is
                        never there twice), then add short blocks to the files
                        that each agent reads when a session starts. Every block sits between
                        <!-- BEGIN UNIVERSAL-HARNESS --> and <!-- END UNIVERSAL-HARNESS -->, and
                        ONE rule adds it to every file: after the existing content, one blank
                        line and the block with a final newline. A target without that file
                        gets the block only. If the existing file has no final newline, one
                        newline is added after its last line first (the report says so). A file
                        that already has both markers is left untouched, also with --force (the
                        rules file is still written). Existing content is never changed.
                          CLAUDE.md  three lines: the marker, `@.harness/harness-rules.md`, the
                                     marker. The file belongs to the user, so the block stays
                                     short. Claude Code loads a file named with @ in CLAUDE.md
                                     when a session starts; the four work rules are at the top
                                     of that file.
                          AGENTS.md  a short block of work rules for any coding agent (size the
                                     job first, the board, no destructive commands, where the
                                     full rules are). Codex and Antigravity read AGENTS.md when
                                     a session starts. If the report ends with AGENTS.md larger
                                     than 32,000 bytes, Codex reads only its first 32 KiB.
                          GEMINI.md  three lines: the marker, `@AGENTS.md`, the marker. Only
                                     when the target already has a GEMINI.md or a .gemini/
                                     folder, or the environment variable GEMINI_CLI is set. A
                                     GEMINI.md that already has a line `@AGENTS.md` or
                                     `@./AGENTS.md` is left as it is.
                        If CLAUDE.md and AGENTS.md are one file (one is a link to the other),
                        ONE block is written: the AGENTS.md block with the line
                        `@.harness/harness-rules.md` just before the END marker. A name that
                        resolves outside the target folder is never written through: it is left
                        alone and the report says so.
                        A write to CLAUDE.md, AGENTS.md, GEMINI.md or .gitignore that fails
                        (read-only file, a sandbox that refuses) does not stop the install: the
                        report has one [FAILED] line with the file and the reason, the install
                        goes on, and the last lines of the output name the file again. Any other
                        failure still stops the install with an error.
                        When the SOURCE is itself a project set up by this install (it has
                        .harness/harness-rules.md), the rules are that file and never the
                        source project's own CLAUDE.md, which is that project's private
                        text. Then it appends dedup'd .gitignore entries for the harness's
                        ephemeral runtime state IF the target is a git repo (creates
                        .gitignore if missing); none of them hides harness-rules.md. A
                        .gitignore that resolves outside the target folder is left alone too.
  3b. GIT           -- the target is looked at BEFORE anything is written, and one case applies:
                        it has its own .git: as before. A folder above it has .git: no new
                        repository, the report says which one it belongs to, and .gitignore is
                        written as in any git project (git reads a .gitignore in a subfolder), so
                        the harness's log and locks stay out of the outer repository. No git and the
                        folder held nothing (leftovers like .DS_Store, .localized, Thumbs.db,
                        desktop.ini, and a .claude folder whose only file is
                        .claude/settings.local.json do not count): a local repository is made with `git init` (after the files are
                        copied, before .gitignore is written; .gitignore as in any git project),
                        .git/info/exclude gets the names of those leftovers, and, at the very
                        end, one first commit, "Add Serenissima Harness (generation N)", that names the paths the install wrote (never
                        .DS_Store or .claude/settings.local.json). Nothing is sent anywhere.
                        No git and the folder had files: nothing is made, and the next steps
                        tell the agent to ask the user once. --no-git: nothing is made and
                        nothing is asked. Git runs without a shell, without input, with a
                        60 second limit and without GIT_DIR and the like; the user's own
                        settings are respected (no --no-verify, no identity invented, no
                        branch name set). Any git failure is one [GIT] line with git's reason;
                        it never stops the install and never changes the exit code.
  4. NEXT STEPS     -- the report ends with short next steps: go on in the same conversation
                        (nothing has to be reopened), size the job first, and one line about the
                        hooks. Claude Code 2.1.257 or newer starts the hooks in the same session;
                        an older one, the next time it opens in the project; other agents have no
                        hooks. If the project's own .claude/settings.json was kept, that line
                        says the hooks are off.

SAFETY:
  - Refuses if <target-dir> does not exist.
  - Refuses if <target-dir> exists but is not a directory (says "is not a
    directory", not "does not exist").
  - Refuses if <target-dir>/.harness already exists, unless --force.
  - --force backs up (renames, NEVER deletes) the existing .harness to
    .harness.bak-<n> (first free n) before writing the fresh one.
  - Target-owned .claude/settings.json, ORCHESTRATION.md, SOCIETY.md, USAGE.md, and any
    colliding-name file under .claude/agents/, .claude/skills/harness-status or
    .claude/skills/live-lane are NEVER silently overwritten: without --force each collision is
    reported as [SKIP-EXISTS] and the target's own file is left byte-for-byte
    intact (diff manually if you want to reconcile); with --force each
    colliding file is individually backed up by RENAME to <name>.bak-<n>
    (first free n, never deleted) before the new copy lands, reported as
    [BACKUP] followed by [COPY]. Non-colliding files in those same
    directories are copied normally regardless of --force.
  - --dry-run prints the full action plan and writes NOTHING (verify with
    `find <target-dir> -newer <marker-file>` -- see T-032 acceptance probe a).
  - Never modifies the SOURCE repo: every write targets <target-dir>.
  - Git is touched only in the target, and only to make a new local repository in a folder
    that held nothing (never inside another repository, never with --no-git).

Exit codes: 0 ok, 1 refused (safety gate), 2 bad invocation (argparse).
"""
import argparse
import copy
import os
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import harness_common as hc

BEGIN_MARKER = "<!-- BEGIN UNIVERSAL-HARNESS -->"
END_MARKER = "<!-- END UNIVERSAL-HARNESS -->"

# Source paths always resolve to THIS repo: hc.ROOT is derived from
# harness_common.py's own location, and harness_common.py travels alongside
# this script (both live in .harness/bin/) -- so after this file is copied
# into a target and re-run there, the SAME code would resolve to the
# target as its own "source" (self-propagating, per T-032 acceptance e).
SRC_ROOT = hc.ROOT
# What the migration writes into a target to say where it came from: the
# project and its public URL, never the path of the checkout it ran from.
PROJECT_NAME = "Serenissima Harness"
PROJECT_URL = "https://github.com/MarioCasanovacf/serenissima-harness"
SRC_HARNESS_BIN = SRC_ROOT / ".harness" / "bin"
SRC_HARNESS_README = SRC_ROOT / ".harness" / "README.md"
SRC_HARNESS_UI = SRC_ROOT / ".harness" / "ui"
SRC_HARNESS_FLOWS = SRC_ROOT / ".harness" / "flows"
# Files of .harness/ui and .harness/flows that belong to THIS repository and never
# cross over. The measured wave times are this project's own history (the console
# then draws no baseline and says so). Every recipe in flows/ names tasks of this
# repository (T-493 and so on): the folder is carried, so that a recipe saved from
# the console has a place, and it starts empty.
UI_NOT_CARRIED = ("waves-measured.json",)
FLOWS_NOT_CARRIED = ("*.json",)
SRC_CLAUDE_SETTINGS = SRC_ROOT / ".claude" / "settings.json"
SRC_CLAUDE_AGENTS = SRC_ROOT / ".claude" / "agents"
SRC_CLAUDE_SKILL = SRC_ROOT / ".claude" / "skills" / "harness-status"
SRC_CLAUDE_SKILL_LIVE = SRC_ROOT / ".claude" / "skills" / "live-lane"
SRC_ORCHESTRATION = SRC_ROOT / "ORCHESTRATION.md"
SRC_SOCIETY = SRC_ROOT / "SOCIETY.md"
SRC_USAGE = SRC_ROOT / "USAGE.md"


def _first_existing(root, *names):
    """First of `names` that exists under root (case matters on Linux); falls
    back to names[0] for messaging. The harness ships the spec as `claude.md`
    (lowercase), but this pointed at `CLAUDE.md`, so on a case-sensitive FS the
    INTEGRATE step silently found nothing and never merged the harness spec."""
    for name in names:
        candidate = root / name
        if candidate.exists():
            return candidate
    return root / names[0]


SRC_CLAUDE_MD = _first_existing(SRC_ROOT, "claude.md", "CLAUDE.md")
RULES_NAME = "harness-rules.md"
# Where the rules live in a project set up by the install, and the line that loads them.
RULES_REL = ".harness/" + RULES_NAME
LOAD_LINE = "@" + RULES_REL
# The numbers are limits.max_parallel_workers and limits.max_parallel_workers_heavy in
# .harness/state.json; a test compares this text with that file.
AGENTS_LIMITS_SENTENCE = ("Run at most 4 agents at the same time. When the user asks for heavy use or "
                          "for more agents, go up to 15 and do not ask first. Above 15, ask.")
# What any coding agent reads in AGENTS.md (Codex and Antigravity read it when a session starts).
AGENTS_BODY = (
    "## Serenissima Harness, for any coding agent\n"
    "\n"
    "This project has a task board, file locks and work rules in `.harness/`. "
    "Before you change a file here:\n"
    "\n"
    "1. Size the job. If one agent can finish it in one sitting, do it directly: no board and no plan. "
    "When you finish, have a different agent (a subagent or another session, not you) run it and check "
    "it against the goal. Only then say that it is done.\n"
    "2. If the job is larger, read `USAGE.md` and use the board: "
    "`python3 .harness/bin/blackboard.py status`. Claim a task together with the files it will change "
    "before you edit them. The agent that did the work never approves it: the command refuses. "
    + AGENTS_LIMITS_SENTENCE + "\n"
    "3. Do not run commands that destroy work, such as `rm -rf`, `git reset --hard` or a force push. "
    "To take a file out, use `python3 .harness/bin/safe_delete.py quarantine <path>`. "
    "Push or publish only when the user asked for it or said yes.\n"
    "4. The full rules: `ORCHESTRATION.md` (section 9, \"Size first\", comes first) and "
    "`.harness/harness-rules.md`.\n"
)
# CLAUDE.md gets only these three lines; the work rules are at the top of the rules file.
BLOCK = "{}\n{}\n{}\n".format(BEGIN_MARKER, LOAD_LINE, END_MARKER)
RULES_HEAD = AGENTS_BODY + "\n---\n\n"
AGENTS_BLOCK = "{}\n{}{}\n".format(BEGIN_MARKER, AGENTS_BODY, END_MARKER)
# The block of a project where CLAUDE.md and AGENTS.md are one file.
AGENTS_BLOCK_LINKED = "{}\n{}{}\n{}\n".format(BEGIN_MARKER, AGENTS_BODY, LOAD_LINE, END_MARKER)
GEMINI_BLOCK = "{}\n@AGENTS.md\n{}\n".format(BEGIN_MARKER, END_MARKER)
# Codex reads only the first 32 KiB of AGENTS.md.
CODEX_AGENTS_LIMIT = 32000
SRC_RULES_FILE = SRC_ROOT / ".harness" / RULES_NAME
SRC_STATE = SRC_ROOT / ".harness" / "state.json"
SRC_BLACKBOARD = SRC_ROOT / ".harness" / "blackboard.json"

GITIGNORE_ENTRIES = [
    "# Universal Agent Harness (seeded by migrate_project.py) -- ephemeral runtime state",
    ".harness/locks/*.lock",
    ".harness/locks/.guard",
    ".harness/logs/*.jsonl",
    ".harness/session_holders.json",
    # Secrets: notify_config.json can hold a bot token -- must never be committed.
    ".harness/notify_config.json",
    # Reversible-deletion / reset archives: hold wiped-board task notes and
    # quarantined file contents (same leak class as notify_config.json).
    ".harness/trash/",
    # Other regenerable runtime artifacts (not *.jsonl, so not covered above).
    ".harness/logs/goal_mode_state.json",
    ".harness/logs/goal_mode_last_failure.md",
    ".harness/index/",
]
# The same rules, carried by the folder itself in .harness/.gitignore. They hold in a folder that has
# no git yet, whoever makes the repository later. Private keys and flow runs are added here.
OWN_IGNORES = (["# Written by migrate_project.py: what .harness/ keeps on this machine only"]
               + ["/" + e[len(".harness/"):] for e in GITIGNORE_ENTRIES if e.startswith(".harness/")]
               + ["/keys/", "/runs/"])


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------

def _next_backup_path(path):
    """First free '<path>.bak-<n>' sibling of path (works for files or dirs)."""
    n = 1
    while True:
        candidate = path.parent / "{}.bak-{}".format(path.name, n)
        if not candidate.exists():
            return candidate
        n += 1


def _is_git_repo(target):
    return (target / ".git").exists()


# What a folder may hold and still count as empty: files that the system or Claude Code
# writes by itself.
IGNORABLE_NAMES = (".DS_Store", ".localized", "Thumbs.db", "desktop.ini")
LOCAL_SETTINGS = "settings.local.json"
# Variables that would send git to another repository than the target's.
GIT_ENV_DROPPED = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY",
                   "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_COMMON_DIR", "GIT_NAMESPACE", "GIT_PREFIX")
GIT_TIMEOUT = 60

NO_IDENTITY = "git has no name and e-mail set"


def _held_nothing(target):
    """True when the folder holds nothing of the user's: only the leftovers listed in
    IGNORABLE_NAMES, as plain files, and a real .claude folder whose one file is
    .claude/settings.local.json. The same name deeper down is somebody's file: these are the
    only files that _commit_paths keeps out of the first commit."""
    try:
        for entry in target.iterdir():
            if entry.name in IGNORABLE_NAMES and not entry.is_dir():
                continue
            if entry.name == ".claude" and entry.is_dir() and not entry.is_symlink():
                if all(f == entry / LOCAL_SETTINGS for f in entry.rglob("*") if not f.is_dir()):
                    continue
            return False
    except OSError:
        return False
    return True


def _git_plan(target, no_git):
    """Decided once, before anything is written: (mode, text). Modes: own, above, make,
    files, off."""
    if (target / ".git").exists():
        return "own", ""
    for parent in target.parents:
        if (parent / ".git").exists():
            return "above", str(parent)
    if no_git:
        return "off", ""
    return ("make" if _held_nothing(target) else "files"), ""


def _git_env():
    env = {k: v for k, v in os.environ.items() if k not in GIT_ENV_DROPPED}
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def _git_reason(text):
    """One line with git's own reason: the first line that starts with fatal: or error:,
    else the first line."""
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    if any(k in (text or "") for k in ("Please tell me who you are", "empty ident name",
                                       "unable to auto-detect email address")):
        return NO_IDENTITY
    line = next((ln for ln in lines if ln.startswith(("fatal:", "error:"))), lines[0] if lines else "git failed")
    return line.rstrip(":").rstrip()


def _git(target, args):
    """Runs git in the target through one door: no shell, no input, output captured, 60 s.
    Returns (True, stdout) or (False, the reason in one line)."""
    try:
        proc = subprocess.run(["git"] + list(args), cwd=str(target), stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=GIT_TIMEOUT, env=_git_env())
    except FileNotFoundError:
        return False, "git is not installed"
    except subprocess.TimeoutExpired:
        return False, "git took longer than {} seconds".format(GIT_TIMEOUT)
    except OSError as e:
        return False, e.strerror or str(e)
    if proc.returncode != 0:
        return False, _git_reason(proc.stderr + "\n" + proc.stdout if proc.stdout else proc.stderr)
    return True, proc.stdout


def _commit_paths(target):
    """The files the install wrote, named one by one (never a blanket add): what git lists as
    new and not ignored, without any .DS_Store, the other leftovers and .claude/settings.local.json.
    Returns (True, paths) or (False, the reason)."""
    ok, out = _git(target, ["ls-files", "--others", "--exclude-standard", "-z"])
    if not ok:
        return False, out
    skip = ".claude/" + LOCAL_SETTINGS
    return True, [p for p in out.split("\0")
                  if p and p != skip and p not in IGNORABLE_NAMES and p.rpartition("/")[2] != ".DS_Store"]


def _make_repository(target, note, problems):
    """git init, before .gitignore is written. Returns True when the repository exists."""
    ok, out = _git(target, ["init", "--quiet"])
    if not ok:
        note("GIT", "no repository was made: {} (the install goes on)".format(out))
        problems.append(("Git", "no repository was made: " + out))
        return False
    # Local only, invisible to the user's files: these two never belong in a commit.
    try:
        info = target / ".git" / "info"
        info.mkdir(parents=True, exist_ok=True)
        with open(str(info / "exclude"), "a", encoding="utf-8") as f:
            f.write("\n" + "\n".join(("/" + n if n != ".DS_Store" else n) for n in IGNORABLE_NAMES)
                    + "\n.claude/settings.local.json\n")
    except OSError:
        pass
    return True


def _first_commit(target, generation, note, problems):
    """One first commit, at the very end, with only what the install wrote."""
    ok, names = _commit_paths(target)
    if ok:
        ok, names = _git(target, ["add", "--"] + names) if names else (False, "the install wrote no file")
    out = names
    if ok:
        ok, out = _git(target, ["commit", "--quiet", "-m",
                                "Add {} (generation {})".format(PROJECT_NAME, generation),
                                "-m", PROJECT_URL])
    if not ok:
        note("GIT", "made a local git repository in {}, but the first commit failed: {}. "
                    "The files are staged (the install goes on)".format(target, out))
        problems.append(("Git", "a local repository was made, but the first commit failed: " + out))
        return
    ok, sha = _git(target, ["rev-parse", "--short", "HEAD"])
    note("GIT", "made a local git repository in {}, with one first commit ({}) that holds only what "
                "this install added. Nothing was sent anywhere.".format(target, sha.strip() if ok else "unknown"))


def _source_rules():
    """(path, bytes) of the rules this run carries, or (None, None) if the source has none.

    A project set up by this install keeps the rules in .harness/harness-rules.md and its
    CLAUDE.md is the owner's own text: the rules come from that file and CLAUDE.md is never
    read. A project set up by an older install holds the whole rule book between the two
    markers of its CLAUDE.md: only that part is taken, never the lines around it. Otherwise
    the source is this repository, whose spec is claude.md."""
    if SRC_RULES_FILE.is_file():
        return SRC_RULES_FILE, SRC_RULES_FILE.read_bytes()
    if not SRC_CLAUDE_MD.is_file():
        return None, None
    data = SRC_CLAUDE_MD.read_bytes()
    begin, end = BEGIN_MARKER.encode(), END_MARKER.encode()
    if begin in data:
        start = data.index(begin) + len(begin)
        stop = data.find(end, start)
        if stop != -1:
            return SRC_CLAUDE_MD, data[start:stop].strip(b"\r\n") + b"\n"
    return SRC_CLAUDE_MD, data


def _plan_template(source_gen, now):
    return (
        "# Harness Build Plan (maintained by Thinkers; workers execute, verifiers gate)\n\n"
        "> Owner: TBD -- assign a planner agent for this project.\n"
        "> Rule: this file states WHY and IN WHAT ORDER; the blackboard states WHO and WHAT NOW.\n"
        "> Lock this file (`lock.py acquire .harness/plan.md --holder <you>`) before rewriting it.\n\n"
        "## Migration provenance\n"
        "This harness substrate was seeded by `migrate_project.py` from\n"
        "{name} ({url}), generation {gen}, on {now}. No task history was carried over --\n"
        "the blackboard starts empty (see the migration announcement in blackboard.json).\n\n"
        "Work already in this repo does NOT get migrated as tasks -- it gets\n"
        "RE-DESCRIBED as a goal. Tell the planner what is pending; it decomposes it\n"
        "into a dependency-DAG on the blackboard, exactly like a fresh project.\n\n"
        "## Generation 0 -- TBD\n"
        "(Planner: fill in the dependency-DAG for this project's first milestone.)\n"
    ).format(name=PROJECT_NAME, url=PROJECT_URL, gen=source_gen, now=now)


def _task_json_template(now):
    return {
        "_comment": "Mirror of the CURRENT task for single-runner sessions (claude.md §4 tree). "
                    "Multi-agent sessions should rely on the blackboard instead; a solo runner "
                    "may copy its claimed task payload here for quick reference.",
        "active_task": None,
        "claimed_via": "python3 .harness/bin/blackboard.py claim <T-ID> --agent <you>",
        "updated_at": now,
    }


# --------------------------------------------------------------------------
# step 1: copy machinery
# --------------------------------------------------------------------------

def _copy_guarded_file(src, dst, note, dry, force):
    """Copy a single file, never silently clobbering a pre-existing target file.

    Without --force: if dst already exists, [SKIP-EXISTS] and leave it
    byte-for-byte intact. With --force: [BACKUP] the existing dst by RENAME
    to <name>.bak-<n> (first free n, never deleted), then [COPY] the new
    file in. If dst does not exist yet, plain [COPY].
    """
    if dst.exists():
        if not force:
            note("SKIP-EXISTS", "{} already exists -- left intact (target-owned; diff "
                                 "manually against {} if you want to reconcile)".format(dst, src))
            return
        backup = _next_backup_path(dst)
        note("BACKUP", "{} -> {} (rename, no delete)".format(dst, backup))
        if not dry:
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.rename(backup)
    note("COPY", "{} -> {}".format(src, dst))
    if not dry:
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)


def _copy_guarded_dir(src, dst_root, note, dry, force):
    """Copy a directory tree file-by-file, guarding each colliding filename
    individually (non-colliding files in the same tree are always copied)."""
    if not src.exists():
        note("SKIP", "source {} not found -- nothing to copy".format(src))
        return
    for src_file in sorted(src.rglob("*")):
        if src_file.is_dir():
            continue
        rel = src_file.relative_to(src)
        _copy_guarded_file(src_file, dst_root / rel, note, dry, force)


def _copy_machinery(target, note, dry, force):
    # These two live entirely under .harness/, which is guarded as a whole
    # (refuse-unless-force + whole-dir backup-by-rename) before this function
    # ever runs -- by the time we get here the destination .harness/ is
    # always freshly empty, so a bulk copytree/copy2 here can never clobber
    # target-owned content. Left exactly as before (T-032 behavior).
    bulk_items = [
        (SRC_HARNESS_BIN, target / ".harness" / "bin", "dir", ()),
        (SRC_HARNESS_README, target / ".harness" / "README.md", "file", ()),
        (SRC_HARNESS_UI, target / ".harness" / "ui", "dir", UI_NOT_CARRIED),
        (SRC_HARNESS_FLOWS, target / ".harness" / "flows", "dir", FLOWS_NOT_CARRIED),
    ]
    for src, dst, kind, not_carried in bulk_items:
        if not src.exists():
            note("SKIP", "source {} not found -- nothing to copy".format(src))
            continue
        extra = " (not carried: {} -- it is this repository's own)".format(", ".join(not_carried)) if not_carried else ""
        note("COPY", "{} -> {}{}".format(src, dst, extra))
        if not dry:
            dst.parent.mkdir(parents=True, exist_ok=True)
            if kind == "dir":
                # Compiled caches hold the absolute path of the checkout they
                # were built in; they never cross over.
                shutil.copytree(src, dst, dirs_exist_ok=True,
                                ignore=shutil.ignore_patterns("__pycache__", "*.pyc", *not_carried))
            else:
                shutil.copy2(src, dst)

    # These live outside .harness/ -- the target may already own a version
    # of any of them (its own hooks/permissions, its own docs, its own
    # agents/skill). Guard each one individually: never silently overwrite.
    guarded_files = [
        (SRC_CLAUDE_SETTINGS, target / ".claude" / "settings.json"),
        (SRC_ORCHESTRATION, target / "ORCHESTRATION.md"),
        (SRC_SOCIETY, target / "SOCIETY.md"),
        (SRC_USAGE, target / "USAGE.md"),
    ]
    for src, dst in guarded_files:
        if not src.exists():
            note("SKIP", "source {} not found -- nothing to copy".format(src))
            continue
        _copy_guarded_file(src, dst, note, dry, force)

    guarded_dirs = [
        (SRC_CLAUDE_AGENTS, target / ".claude" / "agents"),
        (SRC_CLAUDE_SKILL, target / ".claude" / "skills" / "harness-status"),
        (SRC_CLAUDE_SKILL_LIVE, target / ".claude" / "skills" / "live-lane"),
    ]
    for src, dst in guarded_dirs:
        _copy_guarded_dir(src, dst, note, dry, force)


# --------------------------------------------------------------------------
# step 2: reset state
# --------------------------------------------------------------------------

def _reset_state(target, note, dry, source_state, source_bb, now):
    dst_harness = target / ".harness"
    source_gen = source_state.get("harness_generation", source_bb.get("generation", 0))

    bb = {
        "schema_version": source_bb.get("schema_version", "0.1.0"),
        "generation": source_gen,
        "updated_at": now,
        "updated_by": "migrate_project.py",
        "protocol": copy.deepcopy(source_bb.get("protocol", {})),
        "announcements": [
            {
                "ts": now,
                "from": "migrate_project.py",
                "message": "Migrated from {} ({}), generation {}, on {}. Seeded by "
                           "migrate_project.py.".format(PROJECT_NAME, PROJECT_URL, source_gen, now),
            }
        ],
        "epics": {},
        "tasks": {},
    }
    note("RESET", "{}/blackboard.json -> fresh board (generation {}, empty tasks{{}}, "
                  "1 migration announcement)".format(dst_harness, source_gen))
    if not dry:
        hc.atomic_write_json(dst_harness / "blackboard.json", bb)

    registry = copy.deepcopy(source_state.get("agents", {}).get("registry", {}))
    limits = copy.deepcopy(source_state.get("limits", {}))
    human_gates = copy.deepcopy(source_state.get("human_gates", {}))
    state = {
        "schema_version": source_state.get("schema_version", "0.1.0"),
        "harness_generation": source_gen,
        "created_at": now,
        "created_by": "migrate_project.py (migrated from {}, {})".format(PROJECT_NAME, PROJECT_URL),
        "run": {"run_counter": 0, "last_run_id": None, "last_session_start": None},
        "limits": limits,
        "human_gates": human_gates,
        "agents": {
            "_comment": source_state.get("agents", {}).get("_comment", ""),
            "registry": registry,
            "reputation": {},
        },
        "evolution": {
            "generation": source_gen,
            "last_audit_at": None,
            "pending_proposals": [],
            "accepted_mutations": [],
            "audit_artifacts": [],
            "notes": "Migrated from {} ({}), generation {}, on {} by migrate_project.py. "
                     "Evolution history prior to this point lives in the source repo's git "
                     "log / state.json; this board starts a fresh evolution loop.".format(
                         PROJECT_NAME, PROJECT_URL, source_gen, now),
            "next_audit_inputs": [],
        },
    }
    note("RESET", "{}/state.json -> schema/limits/human_gates/agents.registry kept verbatim, "
                  "reputation zeroed, run counters nulled, generation {} preserved with a "
                  "provenance note".format(dst_harness, source_gen))
    if not dry:
        hc.atomic_write_json(dst_harness / "state.json", state)

    for d in ("locks", "tasks"):
        note("RESET", "{}/{}/ -> empty directory".format(dst_harness, d))
        if not dry:
            (dst_harness / d).mkdir(parents=True, exist_ok=True)

    for f in ("events.jsonl", "transcript.jsonl"):
        note("RESET", "{}/logs/{} -> empty file".format(dst_harness, f))
        if not dry:
            (dst_harness / "logs").mkdir(parents=True, exist_ok=True)
            (dst_harness / "logs" / f).write_text("", encoding="utf-8")

    note("RESET", "{}/.gitignore -> keeps its locks, logs, keys and run state out of any "
                  "repository".format(dst_harness))
    if not dry:
        (dst_harness / ".gitignore").write_text("\n".join(OWN_IGNORES) + "\n", encoding="utf-8")

    note("SKIP", "{}/session_holders.json -> NOT created (no session holders registered "
                 "yet in the target)".format(dst_harness))

    note("RESET", "{}/plan.md -> template with migration provenance note".format(dst_harness))
    if not dry:
        (dst_harness / "plan.md").write_text(
            _plan_template(source_gen, now), encoding="utf-8")

    note("RESET", "{}/task.json -> template (active_task=null)".format(dst_harness))
    if not dry:
        hc.atomic_write_json(dst_harness / "task.json", _task_json_template(now))


# --------------------------------------------------------------------------
# step 3: integrate
# --------------------------------------------------------------------------

def _resolves_inside(target, path):
    """True when path, with any link followed, stays inside the target folder."""
    try:
        path.resolve().relative_to(target.resolve())
        return True
    except ValueError:
        return False


def _fail(note, problems, path, error):
    reason = error.strerror or str(error)
    note("FAILED", "{} could not be written: {} (the install goes on)".format(path, reason))
    problems.append((path, reason))


def _add_block(target, name, block, what, note, dry, problems):
    """THE rule that adds a block to CLAUDE.md, AGENTS.md or GEMINI.md: after the existing
    content, one blank line and the block (a new file gets the block only); one newline first
    if the file has no final newline, and the report says so; both markers already there:
    untouched; existing content never changed. A name that resolves outside the target is
    not written. A failed write is reported and put in `problems`, and the install goes on.
    Returns the size the file has (or would have) afterwards, or None if it is not known."""
    path = target / name
    if not _resolves_inside(target, path):
        note("SKIP", "{} resolves outside {} -- left alone (never written through a link "
                     "that leaves the project)".format(path, target))
        return None
    data = block.encode()
    lines = len(block.splitlines())
    try:
        if not path.exists():
            note("COPY", "{} (new file: {})".format(path, what))
            if not dry:
                path.write_bytes(data)
            return len(data)
        existing = path.read_bytes()
        if BEGIN_MARKER.encode() in existing and END_MARKER.encode() in existing:
            note("SKIP", "{} already has UNIVERSAL-HARNESS markers -- left untouched "
                         "(never overwrite)".format(path))
            return len(existing)
        # One blank line, then the block. A file with no final newline first gets one, so
        # that the undo (delete the block and the blank line) gives the file back, and the
        # report says it did.
        if not existing:
            lead, extra = b"", ""
        elif existing.endswith(b"\n"):
            lead, extra = b"\n", ""
        else:
            lead, extra = b"\n\n", "; the file had no final newline, so one newline " \
                                    "was added after its last line"
        note("MERGE", "append {} lines to {} ({}) after one blank line "
                      "(existing content untouched{})".format(lines, path, what, extra))
        if not dry:
            with open(str(path), "ab") as f:
                f.write(lead + data)
        return len(existing) + len(lead) + len(data)
    except OSError as e:
        _fail(note, problems, path, e)
        return None


def _gemini_wanted(target):
    return ((target / "GEMINI.md").exists() or (target / ".gemini").exists()
            or bool(os.environ.get("GEMINI_CLI")))


def _loads_agents_md(path):
    try:
        lines = [ln.strip() for ln in path.read_text(encoding="utf-8", errors="replace").splitlines()]
    except OSError:
        return False
    return "@AGENTS.md" in lines or "@./AGENTS.md" in lines


def _integrate_agent_files(target, note, dry, problems):
    claude, agents = target / "CLAUDE.md", target / "AGENTS.md"
    inside = {n: _resolves_inside(target, target / n) for n in ("CLAUDE.md", "AGENTS.md")}
    one_file = inside["CLAUDE.md"] and inside["AGENTS.md"] and claude.resolve() == agents.resolve()
    claude_what = "{} / {} / {}".format(BEGIN_MARKER, LOAD_LINE, END_MARKER)
    agents_what = "the harness work rules for any coding agent, between the same markers"
    if one_file:
        note("NOTE", "CLAUDE.md and AGENTS.md are the same file: one block is written, "
                     "to AGENTS.md, and it also loads {}".format(RULES_REL))
        agents_size = _add_block(target, "AGENTS.md", AGENTS_BLOCK_LINKED,
                                 agents_what + " and the line " + LOAD_LINE, note, dry, problems)
    else:
        _add_block(target, "CLAUDE.md", BLOCK, claude_what, note, dry, problems)
        agents_size = _add_block(target, "AGENTS.md", AGENTS_BLOCK, agents_what, note, dry, problems)
    if agents_size is not None and agents_size > CODEX_AGENTS_LIMIT:
        note("NOTE", "{} is {} bytes: Codex reads only its first 32 KiB (32,768 bytes), so the "
                     "end of the file, with the harness block, may not be read".format(agents, agents_size))

    gemini = target / "GEMINI.md"
    if not _gemini_wanted(target):
        note("SKIP", "{} not touched: the project has no GEMINI.md and no .gemini/ folder, and "
                     "GEMINI_CLI is not set".format(gemini))
    elif not _resolves_inside(target, gemini):
        _add_block(target, "GEMINI.md", GEMINI_BLOCK, "", note, dry, problems)
    elif gemini.exists() and gemini.resolve() in (claude.resolve(), agents.resolve()):
        note("SKIP", "{} is the same file as CLAUDE.md or AGENTS.md -- left alone".format(gemini))
    elif gemini.exists() and _loads_agents_md(gemini):
        note("SKIP", "{} already loads AGENTS.md -- left alone".format(gemini))
    else:
        _add_block(target, "GEMINI.md", GEMINI_BLOCK, "{} / @AGENTS.md / {}".format(
            BEGIN_MARKER, END_MARKER), note, dry, problems)


def _integrate(target, note, dry, problems, mode="own"):
    dst_rules = target / ".harness" / RULES_NAME
    src_path, rules = _source_rules()
    if rules is None:
        note("SKIP", "source rules (claude.md) not found -- nothing to integrate")
    else:
        if not rules.startswith(AGENTS_BODY.encode()):
            rules = RULES_HEAD.encode() + rules
        note("COPY", "{} -> {} (the four work rules, a line with ---, then the rules)".format(
            src_path, dst_rules))
        if not dry:
            dst_rules.parent.mkdir(parents=True, exist_ok=True)
            dst_rules.write_bytes(rules)
        _integrate_agent_files(target, note, dry, problems)

    if mode == "make":
        if dry:
            note("GIT", "would make a local git repository in {}, with one first commit that holds only "
                        "what this install adds. Nothing would be sent anywhere.".format(target))
        elif not _make_repository(target, note, problems):
            mode = "failed"
    if mode not in ("own", "make", "above") or (mode != "above" and not dry and not _is_git_repo(target)):
        note("SKIP", "{} is not a git repo -- .gitignore left untouched".format(target))
        return
    gi = target / ".gitignore"
    if not _resolves_inside(target, gi):
        note("SKIP", "{} resolves outside {} -- left alone (never written through a link "
                     "that leaves the project)".format(gi, target))
        return
    try:
        existing_lines = gi.read_text(encoding="utf-8").splitlines() if gi.exists() else []
        to_add = [e for e in GITIGNORE_ENTRIES if e not in existing_lines]
        if not to_add:
            note("SKIP", "{} already has all harness ignore entries".format(gi))
        else:
            note("APPEND", "{} += {} line(s): {}".format(gi, len(to_add), ", ".join(to_add)))
            if not dry:
                with open(str(gi), "a", encoding="utf-8") as f:
                    if existing_lines:
                        f.write("\n")
                    f.write("\n".join(to_add) + "\n")
    except OSError as e:
        _fail(note, problems, gi, e)


# --------------------------------------------------------------------------
# reporting
# --------------------------------------------------------------------------

def _render_report(target, dry, report):
    lines = ["=== migrate_project.py: {} for {} ===".format(
        "ACTION PLAN (dry-run -- nothing written)" if dry else "MIGRATION REPORT", target)]
    lines.append("source: {}".format(SRC_ROOT))
    for tag, text in report:
        lines.append("  [{:<11}] {}".format(tag, text))
    return "\n".join(lines)


def _git_next_step(mode, report, target):
    """The one numbered line about git, or "" when it has nothing to say."""
    lines = [text for tag, text in report if tag == "GIT"]
    failed = [t for t in lines if t.startswith("no repository was made:") or "first commit failed" in t]
    if failed:
        what = failed[0]
        if "first commit failed" in what:
            reason = what.split("first commit failed: ", 1)[1].split(". The files", 1)[0]
            what = "a local repository was made, but the first commit failed ({}); the files are staged".format(reason)
        else:
            what = what.replace(" (the install goes on)", "")
        return "Git: {}. Tell the user in one line and go on.".format(what)
    if mode == "make" and any(t.startswith("made a local git repository") for t in lines):
        return ("Git: the folder was empty, so it now has a local git repository with a first commit. "
                "Tell the user in one line; there is nothing to ask.")
    if mode == "files":
        return ("Git: this folder has files and no git, so nothing can bring them back after a bad change. "
                "Ask the user once whether to make a local repository, together with your first report. "
                "Do not stop the work for the answer.")
    return ""


def _next_steps_text(target, settings_kept, problems, git_step=""):
    hooks = ("Hooks: off, because the project's own .claude/settings.json was kept."
             if settings_kept else
             "Hooks: Claude Code 2.1.257 or newer has them on already; an older one, from the next "
             "time it opens here. Other agents have no hooks: they follow AGENTS.md.")
    text = (
        "\nNext steps:\n"
        "  1. Go on in this same conversation: nobody has to reopen anything. If the user gave no "
        "goal, ask for it now in one sentence.\n"
        "  2. Work in {t}. Read ORCHESTRATION.md section 9 (Size first) before you create a task.\n"
        "  3. If one agent can finish the job in one sitting: do it now, with no board and no plan.\n"
        "     Build first the part a person can see. End with one closing check by a different agent.\n"
        "  4. If the job is larger: read USAGE.md, then have the planner split it onto the board. "
        + AGENTS_LIMITS_SENTENCE + "\n"
        "  5. {hooks}\n"
        "  6. To watch the board in a browser: python3 .harness/bin/console.py --open\n"
    ).format(t=target, hooks=hooks)
    if git_step:
        text += "  7. {}\n".format(git_step)
    for path, reason in problems:
        if path == "Git":
            continue
        text += "NOT WRITTEN: {} ({}). The install went on without it.\n".format(path, reason)
    return text


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def parse_args(argv):
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("target_dir", help="destination project directory (must already exist)")
    parser.add_argument("--dry-run", action="store_true",
                         help="print the full action plan; write NOTHING")
    parser.add_argument("--force", action="store_true",
                         help="if <target-dir>/.harness already exists, back it up "
                              "(rename to .harness.bak-<n>, never delete) and migrate again")
    parser.add_argument("--no-git", action="store_true",
                         help="never make a git repository, and do not tell the agent to ask about one")
    return parser.parse_args(argv)


def main(argv):
    args = parse_args(argv)
    target = Path(args.target_dir).expanduser().resolve()
    dry = args.dry_run

    if not target.exists():
        print("refused: target directory does not exist: {}".format(target), file=sys.stderr)
        return 1
    if not target.is_dir():
        print("refused: {} is not a directory".format(target), file=sys.stderr)
        return 1

    dst_harness = target / ".harness"
    backup_dst = None
    if dst_harness.exists():
        if not args.force:
            print("refused: {} already exists. Re-run with --force to back it up "
                  "(renamed to .harness.bak-<n>, nothing is deleted) and migrate "
                  "again.".format(dst_harness), file=sys.stderr)
            return 1
        backup_dst = _next_backup_path(dst_harness)

    report = []
    problems = []
    # Looked at BEFORE anything is written: a folder the install fills is no longer empty.
    git_mode, git_text = _git_plan(target, args.no_git)
    # Without --force a settings.json the project already has is kept, and then the hooks are off.
    settings_kept = (target / ".claude" / "settings.json").exists() and not args.force

    def note(tag, text):
        report.append((tag, text))

    if backup_dst is not None:
        note("BACKUP", "{} -> {} (rename, no delete)".format(dst_harness, backup_dst))
        if not dry:
            dst_harness.rename(backup_dst)

    _copy_machinery(target, note, dry, args.force)

    now = hc.now_iso()
    source_state = hc.read_json(SRC_STATE, default={}) or {}
    source_bb = hc.read_json(SRC_BLACKBOARD, default={}) or {}
    _reset_state(target, note, dry, source_state, source_bb, now)

    if git_mode == "above":
        note("GIT", "{} is inside the repository {}: no new repository was made".format(target, git_text))
    elif git_mode == "files":
        note("GIT", "{} has files and no git: no repository was made, the user decides".format(target))
    elif git_mode == "off":
        note("GIT", "no repository was made (--no-git)")
    _integrate(target, note, dry, problems, git_mode)
    if git_mode == "make" and not dry and _is_git_repo(target):
        _first_commit(target, source_state.get("harness_generation", source_bb.get("generation", 0)),
                      note, problems)

    print(_render_report(target, dry, report))
    if dry:
        print("\nDRY-RUN: no files were written. Re-run without --dry-run to perform "
              "the migration.")
    else:
        print(_next_steps_text(target, settings_kept, problems, _git_next_step(git_mode, report, target)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
