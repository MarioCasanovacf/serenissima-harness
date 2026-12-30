# Serenissima Harness, Claude Code plugin

Your agent says it's done. A different agent has to agree.

Run several coding agents on one repository. A shared task board splits the work, file locks keep the agents
off each other's files, and the command refuses to let an agent approve its own work.

## What it needs

Python 3.9 or newer, git, and Claude Code or another agent that can run commands.

## Install

```
/plugin marketplace add MarioCasanovacf/serenissima-harness
/plugin install serenissima-harness@serenissima-harness
/serenissima-harness:start <your goal>
```

The plugin is light on purpose: one skill and one script. It does not change how Claude Code behaves in any
project until you run the start command in it.

## What the start command does

1. If the project has no `.harness/` folder, it previews what will be added, then brings the harness in with
   `scripts/bring_harness.py`. It never deletes and never overwrites a file the project already has. What it adds:
   - A `.harness/` folder: the task board, the file locks, the tools and the console's web page.
   - Three documents at the top of the project: `ORCHESTRATION.md`, `SOCIETY.md` and `USAGE.md`.
   - Three lines at the end of `CLAUDE.md`, between two markers, that load `.harness/harness-rules.md`: the rules
     your agent reads when a session starts, with the four work rules at the top. The file is created if it is
     missing.
   - A block with the same four work rules at the end of `AGENTS.md`, between the same two markers. Codex and Antigravity
     read that file when a session starts. If `CLAUDE.md` and `AGENTS.md` are one file, it gets one block, with the line that loads the rules file.
   - Three lines at the end of `GEMINI.md` that load `AGENTS.md`, only if the project already has a `GEMINI.md`
     or a `.gemini/` folder.
   - Hooks in `.claude/settings.json`, only if the project has no such file. They keep agents off each other's
     files, keep a local log of what your agents run, and refuse commands that destroy work, such as `rm -rf`,
     `git reset --hard` or a force push. If the project has its own settings file, yours stays as it is and the
     hooks stay off until you add them by hand.
2. It reads `ORCHESTRATION.md` section 9 (size first). A small job needs no board and gets one closing check by
   a different agent. A larger job goes onto the board.

When it finishes, the install prints exactly what it added and how to undo it. Nobody has to reopen anything:
the hooks are on from the same session in Claude Code 2.1.257 or newer, and from the next time it opens in the
project in an older one. Other agents have no hooks; they follow the rules in `AGENTS.md`.

To watch the board in a browser, run this from the project's root:

```
python3 .harness/bin/console.py --open
```

## When not to use it

A small job. One small API, same model, same 20 hidden checks, every run complete: one agent alone took 1 to 2.5
minutes; one agent plus one closing check by a different agent, 3.5 to 6; the full board, 6 to 11. A few runs of
one small job: a direction, not a constant. The start command knows this: for a small job it builds without the
board and asks one different agent for a closing check. The numbers and their sources are in
[ORCHESTRATION.md, section 9](https://github.com/MarioCasanovacf/serenissima-harness/blob/main/ORCHESTRATION.md).

## By hand

```
git clone --depth 1 https://github.com/MarioCasanovacf/serenissima-harness
python3 serenissima-harness/.harness/bin/migrate_project.py <your-project> --dry-run
python3 serenissima-harness/.harness/bin/migrate_project.py <your-project>
```

## Limits

- Agent names are labels. An agent that lies about its name can approve itself. The rule stops accidents, not
  cheating.
- The second agent is also a model. It can miss things.
- Two agents cost more tokens than one.
- It is not a sandbox. Your agents keep the permissions you gave them.
- The automatic guards (hooks) exist only in Claude Code, and they do not stop a normal push. In other agents
  the rules are text that the agent reads, and only the board command refuses.
- Every pull request runs the test suite on Linux, and on macOS when GitHub has a free machine. The code
  has paths for Windows, with no test run on record yet.

Did it fail on your machine? [Open an issue](https://github.com/MarioCasanovacf/serenissima-harness/issues/new?title=First%20run%3A%20&body=What%20I%20ran%3A%0A%0AWhat%20it%20printed%3A%0A%0AMy%20system%20and%20Python%20version%3A%0A) with what you ran and what it printed. That helps more than a star.

More: https://github.com/MarioCasanovacf/serenissima-harness
