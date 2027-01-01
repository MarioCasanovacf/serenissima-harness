---
name: start
description: Bring Serenissima Harness into this project if it is not here yet, then do the goal with the smallest shape that fits. Use when the user types /serenissima-harness:start, or asks to bring or start the harness.
argument-hint: "[your goal]"
disable-model-invocation: true
allowed-tools: Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/bring_harness.py" *)
---

# Start

The user's goal: $ARGUMENTS

If the goal above is empty, ask for it in one sentence ("What do you want to build or change?") and stop until
the user answers. Do not guess a goal.

## 1. Is the harness here?

Check whether `.harness/bin/blackboard.py` exists in the project (the folder Claude Code was opened in).

- **It exists.** Go to step 3.
- **It does not.** Do step 2.

## 2. Bring it

1. Preview. This writes nothing:
   `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/bring_harness.py" . --dry-run`
2. Tell the user in two lines what will be added, in these words:
   - "A `.harness/` folder (the task board, the file locks, the tools and the rules), three guide files
     (`ORCHESTRATION.md`, `SOCIETY.md`, `USAGE.md`), three lines at the end of `CLAUDE.md`, between two
     markers, that load `.harness/harness-rules.md` (Claude Code reads it, and the four work rules are at its top), and a
     block with the same work rules at the end of `AGENTS.md`, which Codex and Antigravity read. `GEMINI.md` gets
     three lines too, only if the project already uses Gemini CLI. Nothing the project already has is
     overwritten."
   - "Hooks in `.claude/settings.json`, only if the project has no such file. They keep agents off each other's
     files, keep a local log of what your agents run, and refuse commands that destroy work, such as `rm -rf`,
     `git reset --hard` or a force push. If the project has its own settings file, yours stays as it is and the
     hooks stay off until you add them by hand."
   - If the preview says it would make a local git repository: "The folder is empty, so it also starts a local git
     repository with one first commit that holds only what the install adds, so your project has a history from the start.
     Nothing is sent anywhere." If the preview says the folder has files and no git, no repository is made: ask
     the user once, in your first report, whether to make one, and go on without waiting.
3. Bring it:
   `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/bring_harness.py" .`
   If it prints an error (for example no network), show it to the user in plain words and stop. A missing git repository is not an error.
4. Remember these things for your last message. Whether the hooks are on: in Claude Code 2.1.257 or newer they
   work from this same session, and in an older one from the next time it opens here. Nobody has to reopen
   anything to go on. If the summary says the project's own `.claude/settings.json` was kept, the hooks
   are not on: repeat the one line that says how to add them. If the summary names a file it could not write,
   say which file and why. If the summary says a local git repository was made, say it in one line; there is
   nothing to ask. If it says the repository or the first commit failed, say that in one line, with the reason.

## 3. Do the goal

Read `ORCHESTRATION.md` section 9 (Size first) with the Read tool, then choose the smallest shape that fits.
Build in this project's own files; do not publish anything anywhere else.

- **A small job** (one agent can finish it in one sitting): no board and no plan. Build first the part a person
  can see, run it, then finish the rest. Then the closing check: start one different agent (a fresh subagent,
  not you) with the goal and the files, and ask it to run the work, read the code once against the goal and
  try the likeliest way to break it. Do not say the job is done before that agent has answered.
- **A larger job** (two or more parts in different files, each more than a sitting, or work that outlives this
  session): read `USAGE.md`, then split it onto the board with `python3 .harness/bin/blackboard.py`. The agent
  that did the work never approves it; a different agent does. Run at most 4 agents at the same time. When the
  user asks for heavy use or for more agents, go up to 15 and do not ask first. Above 15, ask.

## 4. Your last message

Three lines: what works, what is missing, how to start it. Then, if you brought the harness in during this run,
one more line, always: what the hooks do (they keep agents off each other's files and refuse commands that
destroy work) and whether they are on now, as the summary says. Never ask the user to reopen anything. Add the
settings.json line from step 2 when it applies. If the summary said the folder has files and no git, the
question about a local repository goes in this message if you have not asked it yet.
