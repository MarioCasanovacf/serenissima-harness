#!/usr/bin/env python3
"""Bring Serenissima Harness into a project (Python 3.9, standard library only).

    bring_harness.py <project-dir> [--dry-run] [--no-git] [--from <checkout>]

If the project already has .harness/bin/blackboard.py it says so and changes
nothing. Otherwise it finds a harness checkout, runs that checkout's
.harness/bin/migrate_project.py on the project, and prints a short summary.

In a folder that held nothing and has no git, the migration also makes a local git repository with
one first commit (--no-git turns that off); the summary says so in one sentence, and the undo says that
.git is new too and may go only if the person has made no commits of their own. In a folder inside another
repository, .gitignore is written as in any git project, so the log and the locks stay out of the outer one.
The undo is by hand in a terminal: the hooks refuse it when an agent runs it.

It never deletes the project's files and never overwrites them: files the project
already has are left as they are, and CLAUDE.md, AGENTS.md, .gitignore and, when
the project uses Gemini CLI, GEMINI.md only get lines added at the end (to
CLAUDE.md: one empty line and three lines that load .harness/harness-rules.md, where
the rules are, with the four work rules at the top; to AGENTS.md: one empty line and a
short block of the same work rules; to GEMINI.md: three lines that load AGENTS.md).
Claude Code reads CLAUDE.md, Codex and Antigravity read AGENTS.md.
The summary says which files are new and which only got lines, and how many, so
that the undo it prints touches nothing that was yours and gives the files back
byte for byte. It also says whether the hooks are on: they start in the same
session in Claude Code 2.1.257 or newer, and in an older one the next time it
opens in the project. A file it could not write is named, with the reason. Where it looks
for the checkout, in this order:

  1. --from <checkout>
  2. two folders above this plugin (the plugin was loaded from a clone)
  3. the marketplace clone: the plugin is installed at
     <plugins root>/cache/<marketplace>/<plugin>/<version>/ and the clone of
     the marketplace sits at <plugins root>/marketplaces/<marketplace>/
  4. a shallow HTTPS clone into a new temporary folder (needs git and network).
     This script made that folder, so it removes it when the run ends, also
     after an error, and removes nothing else.
"""
import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

PUBLIC_URL = "https://github.com/MarioCasanovacf/serenissima-harness"
# Tests point this at a local repository so the last resort can run offline.
CLONE_URL = os.environ.get("BRING_HARNESS_URL", PUBLIC_URL)
MIGRATE_REL = Path(".harness") / "bin" / "migrate_project.py"
TEMP_PREFIX = "serenissima-harness-"
# Files the migration may only add lines to (it never rewrites them).
EXTENDED = ("CLAUDE.md", "AGENTS.md", "GEMINI.md", ".gitignore")
# From this many new files in one folder, the summary names the folder once.
GROUP_FROM = 4
LINE = re.compile(r"^\s*\[(?P<tag>[A-Z-]+)\s*\]\s+(?P<text>.*)$")


class Stop(Exception):
    """A clear, final message for a person. No traceback."""

    def __init__(self, message, code=1):
        super().__init__(message)
        self.code = code


def is_checkout(path):
    return (Path(path) / MIGRATE_REL).is_file()


def plugin_dir(script=None):
    return Path(script or __file__).resolve().parents[1]


def marketplace_clone(script=None):
    """The marketplace clone for a plugin installed in the plugins cache, else None."""
    parents = Path(script or __file__).resolve().parents
    # <root>/cache/<marketplace>/<plugin>/<version>/scripts/bring_harness.py
    if len(parents) > 5 and parents[4].name == "cache":
        return parents[5] / "marketplaces" / parents[3].name
    return None


def git_reason(stderr):
    """The line of git's error that says why: the first one that starts with "fatal:",
    else the first line (the last line is often only a hint)."""
    lines = [ln.strip() for ln in (stderr or "").splitlines() if ln.strip()]
    return next((ln for ln in lines if ln.startswith("fatal:")), lines[0] if lines else "git clone failed")


def shallow_clone(temp=None):
    """Clone into a folder this call creates. The folder is appended to `temp` (a list)
    so the caller can remove it; on failure it is removed here before the error leaves."""
    folder = Path(tempfile.mkdtemp(prefix=TEMP_PREFIX))
    if temp is not None:
        temp.append(folder)
    dest = folder / "checkout"
    try:
        env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
        try:
            proc = subprocess.run(
                ["git", "clone", "--depth", "1", "--quiet", CLONE_URL, str(dest)],
                capture_output=True, text=True, env=env, timeout=300)
        except FileNotFoundError:
            raise Stop("git is not installed, and no local copy of the harness was found.\n"
                       "Install git, or clone {} yourself and run again with --from <that folder>.".format(PUBLIC_URL))
        except subprocess.TimeoutExpired:
            raise Stop("Fetching the harness took too long. Check the network, or run again with "
                       "--from <a clone of {}>.".format(PUBLIC_URL))
        if proc.returncode != 0:
            raise Stop("Could not fetch the harness ({}).\nCheck the network, or clone {} yourself and "
                       "run again with --from <that folder>.".format(git_reason(proc.stderr), PUBLIC_URL))
        if not is_checkout(dest):
            raise Stop("The fetched copy has no {}: it is not a harness checkout.".format(MIGRATE_REL))
    except BaseException:
        remove_temp([folder])
        if temp is not None and folder in temp:
            temp.remove(folder)
        raise
    return dest, "fetched into {}".format(folder)


def remove_temp(folders):
    """Remove the temporary folders this script created, and only those."""
    for folder in folders:
        folder = Path(folder)
        if folder.name.startswith(TEMP_PREFIX) and folder.is_dir() and not folder.is_symlink():
            shutil.rmtree(str(folder), ignore_errors=True)


def find_checkout(from_arg=None, script=None, temp=None):
    """Returns (checkout path, short text saying where it came from).
    A temporary clone, if one is made, is appended to `temp`."""
    if from_arg:
        path = Path(from_arg).expanduser().resolve()
        if not is_checkout(path):
            raise Stop("{} is not a harness checkout (no {}).".format(path, MIGRATE_REL))
        return path, "--from"
    here = plugin_dir(script)
    above = here.parent.parent
    if is_checkout(above):
        return above, "the clone this plugin was loaded from"
    clone = marketplace_clone(script)
    if clone is not None and is_checkout(clone):
        return clone, "the marketplace clone"
    return shallow_clone(temp)


def parse_report(stdout):
    """Pairs (tag, text) from migrate_project.py's report."""
    out = []
    for raw in stdout.splitlines():
        m = LINE.match(raw)
        if m:
            out.append((m.group("tag"), m.group("text")))
    return out


def rel(project, text, last=False):
    """A path under the project named in a report line, relative to it (None if none)."""
    found = re.findall(re.escape(str(project)) + r"/([^\s]+)", text)
    if not found:
        return None
    return found[-1] if last else found[0]


def read_before(project):
    """The bytes of the files the migration may extend, or None where the project has none."""
    out = {}
    for name in EXTENDED:
        path = Path(project) / name
        out[name] = path.read_bytes() if path.is_file() else None
    return out


def added_tail(before, after):
    """What the migration added at the end of a file the project already had, from the bytes
    around the run: (lines added, the lines of the block without the empty ones, empty lines
    in front of the block, whether one newline was added after the project's last line).
    None if the file does not simply continue what it was."""
    if before is None or after is None or not after.startswith(before) or after == before:
        return None
    added = after[len(before):].decode("utf-8", "replace")
    newline_added = bool(before) and not before.endswith(b"\n")
    leading = len(added) - len(added.lstrip("\n"))
    block = added.lstrip("\n").splitlines()
    empty = max(leading - 1, 0) if newline_added else leading
    return empty + len(block), block, empty, newline_added


def group_new_files(paths):
    """New files, exactly: .harness/ as one item; a folder with many new files named once,
    with every file name printed (all of them are new)."""
    items, by_dir = [], {}
    for path in paths:
        if path == ".harness" or path.startswith(".harness/"):
            if ".harness/" not in items:
                items.append(".harness/")
            continue
        folder = path.rpartition("/")[0]
        by_dir.setdefault(folder, []).append(path)
    for folder, files in by_dir.items():
        if folder and len(files) >= GROUP_FROM:
            names = ", ".join(f.rpartition("/")[2] for f in files)
            items.append("{} files in {} ({})".format(len(files), folder, names))
        else:
            items.extend(files)
    return items


NEWLINE_NOTE = ("your last line had no newline at its end, so one newline was added after it: "
                "remove that newline too")
LOAD_LINES = ("<!-- BEGIN UNIVERSAL-HARNESS -->, @.harness/harness-rules.md and "
              "<!-- END UNIVERSAL-HARNESS -->")
BLOCK_BETWEEN = ("the block between <!-- BEGIN UNIVERSAL-HARNESS --> and "
                 "<!-- END UNIVERSAL-HARNESS -->")
NEW_LABELS = {
    "CLAUDE.md": "CLAUDE.md (new: the three lines that load .harness/harness-rules.md)",
    "AGENTS.md": "AGENTS.md (new: the work rules for any coding agent)",
    "GEMINI.md": "GEMINI.md (new: three lines that load AGENTS.md)",
}
SHARED_NEW = ["CLAUDE.md", "AGENTS.md", "GEMINI.md", ".gitignore", ".claude/settings.json"]
RULES_BY_HAND = "Your agent does not get the rules from it: tell it to read .harness/harness-rules.md first."
LINKED_OUT = {
    "CLAUDE.md": RULES_BY_HAND,
    "AGENTS.md": RULES_BY_HAND,
    "GEMINI.md": RULES_BY_HAND,
    ".gitignore": "Git does not hide the harness's local state (locks, logs) until you add those lines yourself.",
}
HOOKS_ON = ("Hooks: on in Claude Code 2.1.257 or newer, from this same session; in an older one, from the "
            "next time it opens in this project. Other agents have no hooks: they follow AGENTS.md.")


def git_sentence(texts, dry):
    """One plain sentence for what the migration reported about git (its GIT lines), or ""."""
    for text in texts:
        if text.startswith("would make a local git repository"):
            return ("It would also make a local git repository with one first commit that holds only what "
                    "this install adds. Nothing would be sent anywhere.")
        if "first commit failed" in text:
            reason = text.split("first commit failed: ", 1)[1].split(". The files", 1)[0]
            return ("A local git repository was made, but its first commit failed ({}). The files are "
                    "staged. The install went on.".format(reason))
        if text.startswith("made a local git repository"):
            return ("The folder was empty, so it also has a local git repository now, with one first commit "
                    "that holds only what this install added. Nothing was sent anywhere.")
        if text.startswith("no repository was made ("):
            return "No git repository was made, because you asked for --no-git."
        if text.startswith("no repository was made:"):
            return "No git repository was made: {}. The install went on.".format(
                text[len("no repository was made: "):].replace(" (the install goes on)", ""))
        if "has files and no git" in text:
            return ("This folder has files and no git, so no repository was made. Your agent should ask you "
                    "once whether to make one.")
        if " is inside the repository " in text:
            root = text.split(" is inside the repository ", 1)[1].split(": no new", 1)[0]
            return "This folder is inside the git repository {}, so no new repository was made.".format(root)
    return ""


def describe_added(name, text, dry, before, after):
    """Says exactly which lines the migration added to a file the project already had.
    The count includes the empty line in front, so that deleting that many lines is the undo."""
    comment = "the block that starts with the harness comment (# Universal Agent Harness ...)"
    no_newline = bool(before) and not before.endswith(b"\n")
    if dry:
        block = re.search(r"append (\d+) lines", text)
        found = block or re.search(r"\+= (\d+) line", text)
        what = comment if not block else LOAD_LINES if name == "CLAUDE.md" else BLOCK_BETWEEN
        if not found:
            return what
        # the empty line in front counts, as in the real summary. Without a final newline,
        # .gitignore gets only that newline and no empty line
        empty = 1 if before and (block or not no_newline) else 0
        out = "{} lines at the end of the file: {}{}".format(
            int(found.group(1)) + empty, "one empty line, then " if empty else "", what)
        return out + (", and {}".format(NEWLINE_NOTE.replace("was added", "would be added")) if no_newline else "")
    tail = added_tail(before, after)
    if not tail:
        return LOAD_LINES if name == "CLAUDE.md" else (BLOCK_BETWEEN if name in ("AGENTS.md", "GEMINI.md") else comment)
    count, block, empty, newline_added = tail
    if name == "CLAUDE.md":
        what = LOAD_LINES
    elif name in ("AGENTS.md", "GEMINI.md"):
        what = BLOCK_BETWEEN
    else:
        what = "the block that starts with the line \"{}\"".format(block[0].strip() if block else "")
    front = "one empty line, then " if empty == 1 else ("{} empty lines, then ".format(empty) if empty else "")
    out = "the last {} lines of the file: {}{}".format(count, front, what)
    return out + (", and {}".format(NEWLINE_NOTE) if newline_added else "")


def summarize(project, report, dry, before=None, after=None):
    """before/after: read_before() of the project around the migration. Without them, any
    CLAUDE.md or .gitignore is treated as new (nothing is claimed about lines added)."""
    project = Path(project)
    before = before or {}
    after = after or {}
    new_files, extended, kept = [], {}, []
    settings_kept = False
    markers_kept = []
    linked_out = []
    failed = []
    for tag, text in report:
        if tag == "COPY":
            path = rel(project, text, last=True)
            if path and path not in new_files:
                new_files.append(path)
        elif tag in ("MERGE", "APPEND"):
            path = rel(project, text)
            if not path:
                continue
            if before.get(path) is None:
                # the migration created it: it is a new file, whole
                if path not in new_files:
                    new_files.append(path)
            else:
                extended[path] = text
        elif tag == "SKIP" and "already has UNIVERSAL-HARNESS markers" in text:
            path = rel(project, text)
            if path:
                markers_kept.append(path)
        elif tag == "SKIP" and " resolves outside " in text:
            path = rel(project, text)
            if path:
                linked_out.append(path)
        elif tag == "FAILED":
            path = rel(project, text)
            found = re.search(r"could not be written: (.*?) \(the install goes on\)", text)
            if path:
                failed.append((path, found.group(1) if found else "see the full report with --verbose"))
        elif tag == "SKIP-EXISTS":
            path = rel(project, text)
            if path:
                kept.append(path)
                if path.endswith(".claude/settings.json"):
                    settings_kept = True

    # a file it could not write got nothing: it is neither new nor extended
    failed_paths = {path for path, _ in failed}
    new_files = [p for p in new_files if p not in failed_paths]
    extended = {k: v for k, v in extended.items() if k not in failed_paths}
    items = group_new_files(new_files)
    labels = dict(NEW_LABELS)
    labels[".harness/"] = ".harness/ (the board, the locks, the tools, and harness-rules.md with the rules)"
    items = [labels.get(i, i) for i in items]
    lines = []
    lines.append("Preview. Nothing was written." if dry else "The harness is now in {}.".format(project))
    lines.append("{} {}".format("It would add:" if dry else "Added:", ", ".join(items) or "nothing new"))
    git_texts = [text for tag, text in report if tag == "GIT"]
    git_line = git_sentence(git_texts, dry)
    if git_line:
        lines.append(git_line)
    repo_made = any(t.startswith("made a local git repository") for t in git_texts)
    if extended:
        parts = ["{} ({})".format(name, describe_added(name, extended[name], dry, before.get(name), after.get(name)))
                 for name in EXTENDED if name in extended]
        lines.append("{} lines to files you already have: {}".format(
            "It would add" if dry else "Added", "; ".join(parts)))
    if kept:
        lines.append("Left alone, because you already have them: {}.".format(", ".join(kept)))
    if "CLAUDE.md" in markers_kept:
        lines.append("Your CLAUDE.md already has the harness markers, so it was left as it is. Make sure it "
                     "loads the rules with the line @.harness/harness-rules.md.")
    for name in markers_kept:
        if name != "CLAUDE.md":
            lines.append("Your {} already has the harness markers, so it was left as it is.".format(name))
    for name in linked_out:
        lines.append("Your {} is a link that leaves the project, so it is left alone. {}".format(
            name, LINKED_OUT.get(name, "")))
    for name, reason in failed:
        lines.append("Could not write {}: {}. The install went on without it.".format(name, reason))
    if settings_kept:
        lines.append("Your own .claude/settings.json was kept, so the hooks are not on (they keep agents off each "
                     "other's files, log what agents run and refuse commands that destroy work). To add them, "
                     "copy the \"hooks\" block of {}/blob/main/.claude/settings.json into yours.".format(PUBLIC_URL))
    if dry:
        lines.append("Run again without --dry-run to bring it.")
    else:
        undo = ("To undo, by hand in a terminal (the hooks refuse it when an agent does it): remove .harness/, "
                "the new files listed under Added, and any folder that this leaves empty.")
        own = [n for n in SHARED_NEW if n in new_files]
        if own:
            undo += (" The exceptions are {}: by now {} may hold your own notes, ignore lines or settings, so "
                     "remove only the harness block or lines from {}, and the file itself only if nothing else "
                     "is in it.".format(", ".join(own[:-1]) + (" and " if len(own) > 1 else "") + own[-1],
                                        "they" if len(own) > 1 else "it", "them" if len(own) > 1 else "it"))
        if repo_made:
            undo += " .git is new too: remove it only if you have made no commits of your own."
        if extended:
            undo += (" In the files under \"Added lines to files you already have\", delete only the last lines "
                     "named there (the count includes the empty line in front of them, where there is one) and keep the files.")
        undo += " Nothing of yours was overwritten."
        if failed:
            undo += " Files it could not write are named above: they were left as they were."
        lines.append(undo)
        if not settings_kept:
            lines.append(HOOKS_ON)
        lines.append("Next: read ORCHESTRATION.md section 9 (size first). To watch the board: "
                     "python3 .harness/bin/console.py --open")
    return "\n".join(lines)


def run(args):
    project = Path(args.project_dir).expanduser().resolve()
    if not project.exists():
        raise Stop("The project folder does not exist: {}".format(project))
    if not project.is_dir():
        raise Stop("{} is not a folder.".format(project))
    if (project / ".harness" / "bin" / "blackboard.py").exists():
        print("The harness is already in {}. Nothing was changed.".format(project))
        return 0
    if (project / ".harness").exists():
        raise Stop("{} already exists, but it is not a working harness (it has no bin/blackboard.py).\n"
                   "Rename that folder (for example to .harness-old) and run again. Nothing was changed.".format(
                       project / ".harness"))

    temp = []
    try:
        checkout, where = find_checkout(args.source, temp=temp)
        before = read_before(project)
        cmd = [sys.executable, str(checkout / MIGRATE_REL), str(project)]
        if args.dry_run:
            cmd.append("--dry-run")
        if args.no_git:
            cmd.append("--no-git")
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise Stop("Could not run the migration: {}".format(e))
        if proc.returncode != 0:
            msg = proc.stderr.strip() or proc.stdout.strip() or "exit {}".format(proc.returncode)
            raise Stop("The migration refused, and nothing was changed by this command:\n{}".format(msg))
        if args.verbose:
            print(proc.stdout)
        print(summarize(project, parse_report(proc.stdout), args.dry_run, before, read_before(project)))
    finally:
        remove_temp(temp)
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Bring Serenissima Harness into a project. Never deletes, never overwrites.")
    ap.add_argument("project_dir", help="the project folder (it must exist)")
    ap.add_argument("--dry-run", action="store_true", help="show what would be added; write nothing")
    ap.add_argument("--no-git", action="store_true",
                    help="never make a git repository (passed on to the migration only when given)")
    ap.add_argument("--from", dest="source", metavar="CHECKOUT",
                    help="a folder that holds a checkout of the harness")
    ap.add_argument("--verbose", action="store_true", help="also print the full migration report")
    args = ap.parse_args(argv)
    try:
        return run(args)
    except Stop as e:
        print("bring_harness: {}".format(e), file=sys.stderr)
        return e.code
    except KeyboardInterrupt:
        print("bring_harness: stopped.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
