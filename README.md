# Serenissima Harness

**Your agent says it's done. A different agent has to agree.**

Run several coding agents on one repository. A shared task board splits the work, file locks keep the agents off each other's files, and the command refuses to let an agent approve its own work.

Made for Claude Code. One message sets it up and starts on your goal, in Claude Code, Codex and Antigravity (tested on macOS, 30 December 2026). The automatic guards (hooks) are for Claude Code; in any agent, the board command itself refuses. Plain files and Python's standard library: no hosted service, no extra API keys.

[![Tests](https://github.com/MarioCasanovacf/serenissima-harness/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/MarioCasanovacf/serenissima-harness/actions/workflows/tests.yml?query=branch%3Amain)

## Start: say this to your agent, inside your project

```
Bring the harness from
https://github.com/MarioCasanovacf/serenissima-harness
into this project, then: <your goal>
```

The agent adds a `.harness/` folder, three documents, some agents and skills, three lines at the end of `CLAUDE.md`, a short block of work rules at the end of `AGENTS.md` and about ten lines at the end of `.gitignore`. That same message is enough: no second chat, and nothing to reopen. Nothing of yours is overwritten. In an empty folder it also starts a local git repository with a first commit, so your project has a history from the start. [Here is how to undo it](#to-undo-it).

<p align="center">
  <img src="hf-space/refusal.svg" width="400" alt="A terminal card. An agent called builder tries to mark its own task done, and the board answers: refused, the agent that did the work cannot approve it. Then a different agent, checker, finds that the login page accepts an empty password and sends the task back. builder fixes it, and checker approves it.">
</p>

## Other ways to start

As a Claude Code plugin:

```
/plugin marketplace add MarioCasanovacf/serenissima-harness
/plugin install serenissima-harness@serenissima-harness
/serenissima-harness:start <your goal>
```

<details>
<summary>By hand</summary>

```
git clone --depth 1 https://github.com/MarioCasanovacf/serenissima-harness
python3 serenissima-harness/.harness/bin/migrate_project.py <your-project> --dry-run
python3 serenissima-harness/.harness/bin/migrate_project.py <your-project>
```

The first `migrate_project.py` line only previews: it prints what it would do and writes nothing.

</details>

The same message, by agent:

| Agent | One message is enough | Reads the rules in later sessions | Automatic guards |
| --- | --- | --- | --- |
| Claude Code | yes | yes | yes, from the same session in version 2.1.257 or newer |
| Codex | yes, it asks you before it downloads, because its sandbox has no network | yes | no |
| Antigravity | yes | yes | no |
| Gemini CLI | not tested with an account | `GEMINI.md` loads the rules when the project uses it | no |

You need Python 3.9 or newer, git, and Claude Code or another agent that can run commands.

Did it fail on your machine? [Open an issue](https://github.com/MarioCasanovacf/serenissima-harness/issues/new?title=First%20run%3A%20&body=What%20I%20ran%3A%0A%0AWhat%20it%20printed%3A%0A%0AMy%20system%20and%20Python%20version%3A%0A) with what you ran and what it printed. That helps more than a star.

### What it adds to your project

- A `.harness/` folder: the task board, the file locks, the tools, the console's web page (`.harness/ui/`) and an empty `.harness/flows/` folder for recipes you save from the console.
- Three documents at the top of the project: `ORCHESTRATION.md`, `SOCIETY.md` and `USAGE.md`.
- Six agents in `.claude/agents/` and two skills in `.claude/skills/` (`harness-status` and `live-lane`).
- Hooks in `.claude/settings.json`, only if the project has no such file. They keep agents off each other's files, keep a local log of what your agents run, and refuse commands that destroy work, such as `rm -rf`, `git reset --hard` or a force push. If the project has its own settings file, yours stays as it is and the hooks stay off until you add them by hand.
- Three lines at the end of `CLAUDE.md`, between two markers, that load `.harness/harness-rules.md`. Claude Code reads that file when a session starts. The four work rules (size the job first, the board, no destructive commands and no push without your yes, where the full rules are) are at the top of it. `CLAUDE.md` stays short because it is yours. The file is created if it is missing.
- A block with the same four work rules at the end of `AGENTS.md`, between the same two markers. Codex and Antigravity read that file when a session starts. If `CLAUDE.md` and `AGENTS.md` are one file, it gets one block, with the line that loads the rules file. The file is created if it is missing.
- Three lines at the end of `GEMINI.md` that load `AGENTS.md`, only if the project already has a `GEMINI.md` or a `.gemini/` folder, or you run Gemini CLI.
- About ten lines at the end of `.gitignore` (git projects only) that keep the harness's local state out of git.
- In an empty folder with no git, a local git repository with one first commit that holds only what the install added. Nothing is sent anywhere. Pass `--no-git` to `migrate_project.py` to skip it. If the folder already has files and no git, no repository is made: the agent asks you once.

Nothing of yours is overwritten. When a file with the same name is already there, the install skips it and says so. The log is in `.harness/logs/`. It never leaves your machine, and `.gitignore` keeps it out of git.

### To undo it

Take out only what the install added. There is no uninstall command, because the install only adds. If you already had a file with one of these names, the install left yours alone and said so. That file is yours: keep it.

In a git project, commit your work before you install. Then `git status` lists every new file, and `git diff` shows the only files it edits, all by appending: `CLAUDE.md`, `AGENTS.md`, `.gitignore`, and `GEMINI.md` when it applies. Delete `.harness/`, the new documents, the new files under `.claude/`, the harness block in each of those files between the two markers (and the empty line before it) and the harness lines in `.gitignore`. If the install also started the git repository, `.git` is new too. Delete it only if you have made no commits of your own: it holds the history of your project. Do the deleting yourself, in a terminal: once the hooks are on, they refuse `rm` when an agent runs it. The plugin's own summary at the end of the install lists what is new and what it left alone.

## What the second agent caught

Three real cases from this repository's own board. Each link opens the task's notes, with the commands the second agent ran.

- **[T-044](.harness/tasks/T-044.json).** A new `npm test` passed. It had run zero tests. Its maker had noted the doubt and handed the work over anyway. The checker ran it, saw "tests 0", and sent it back.
- **[T-310](.harness/tasks/T-310.json).** A guard against deletion let the deletion of the very folder it protected go through. The checker ran that exact command. The fix came back and was approved the same day.
- **[T-392](.harness/tasks/T-392.json).** A report asked for approval and said the tests were green. One was failing.

Across the board's history, an agent handed work over for a check 258 times, and the second agent sent it back 41 times: about 1 in 6. Read that number with its limits. It is a snapshot of 26 December 2026 (`hf-space/data/state.json`, `counts`), taken from a local log that is not in this repository. It comes from one person's repository, and most of that work was the harness working on itself.

## If you have to answer for the code

Whoever prepares a paycheck should not also authorize it. That rule for people is old and has a name, [separation of duty](https://csrc.nist.gov/glossary/term/separation_of_duty). This applies it to coding agents, and leaves the record in your repository.

This is the record of one real task, word for word. `[...]` marks a cut.

```text
codex-1   HANDOFF -> verifier: [...] test_ledger.py passed. [...]
claude-1  REJECTED: wrong line number. [...] raises 'line 1: utf-8 codec ...'; bad row is line 3 [...]
claude-1  HANDOFF -> verifier: [...] now decodes the whole file and names the bad line. [...]
codex-1   Verified claude-1's replacement handoff after rejection. All four ledger tests pass [...]
```

- **You can ask who approved it.** Each task keeps who built it, who checked it and what the checker wrote, in files that you commit with the code.
- **The checker can come from another company.** On 30 December 2026 Codex called a CSV reader finished, with its own tests passing. Claude Code ran them again, tried a file they did not cover, and sent it back: for an error on line 3, the reader blamed line 1. Claude Code repaired it. No agent approves its own repair, so Codex checked that one. [The run, second by second](projects/three-companies/).
- **A forced approval shows.** It needs a written reason, and the task file marks it as forced.
- **You decide what goes out.** Every agent is told to push or publish only when you asked for it or said yes.

<p align="center">
  <img src="projects/three-companies/run.svg" width="440" alt="A timeline of 2 minutes and 15 seconds with three columns: Codex, Antigravity and Claude Code. Codex builds a CSV reader. Claude Code sends it back, because it blames line 1 for an error on line 3, and repairs it. Then Codex, not the agent that repaired it, checks the repair and approves it.">
</p>

It is a control, not a certificate: names are labels, and the rule about pushing is text, not a lock. Read the [limits](#limits).

## When not to use it

For a small job, do not open the board. Here is one small API, built with the same model, checked by the same 20 hidden checks, every run complete:

- One agent alone: 1 to 2.5 minutes.
- One agent, plus one closing check by a different agent: 3.5 to 6 minutes.
- The full board: 6 to 11 minutes.

These are a few runs of one small job, so read them as a direction, not a constant. [ORCHESTRATION.md](ORCHESTRATION.md), section 9, has the numbers and the rule for choosing the size.

## Limits

- Agent names are labels. An agent that lies about its name can approve itself. The rule stops accidents, not cheating.
- The second agent is also a model. It can miss things.
- Two agents cost more tokens than one.
- It is not a sandbox. Your agents keep the permissions you gave them.
- The automatic guards (hooks) exist only in Claude Code, and they do not stop a normal push. In other agents the rules are text that the agent reads, and only the board command refuses.
- Every pull request runs the test suite on Linux, and on macOS when GitHub has a free machine. The code has paths for Windows, with no test run on record yet.

## Watch it work

The harness has a local web console. It shows the agents at work, the task board, the events as they happen, and how long each wave took. A wave is a group of agents that work at the same time. The console listens on your machine only. From your project's root folder:

```
python3 .harness/bin/console.py --open
```

<picture>
  <source media="(max-width: 600px)" srcset="hf-space/console-phone.png">
  <img src="hf-space/console.png" width="720" alt="The Live tab of the harness console: counts of active agents and tasks, the agents working now, minutes per wave as a bar chart, and the latest events.">
</picture>

## If you are an agent

You were told to bring the harness into a project. Do these steps in order, from the project's root folder. Do not merge or copy this repository into the project: the command in step 4 adds only what it needs.

1. If `.harness/bin/blackboard.py` already exists here, the harness is installed: skip steps 2 to 5 and go to step 6.
2. Clone it, shallow, over HTTPS, into a temporary folder:
   ```
   HARNESS="$(mktemp -d)/serenissima-harness"
   git clone --depth 1 https://github.com/MarioCasanovacf/serenissima-harness "$HARNESS"
   ```
   If your sandbox has no network, ask the user to let you run the clone outside it. Leave the temporary clone where it is: the system clears it (once the hooks are on, they refuse commands that destroy work, such as `rm -rf`).
3. Preview. This writes nothing:
   ```
   python3 "$HARNESS/.harness/bin/migrate_project.py" . --dry-run
   ```
   Tell the user in two lines what will be added (see "What it adds to your project" above), and that nothing of theirs is overwritten.
4. Run it:
   ```
   python3 "$HARNESS/.harness/bin/migrate_project.py" .
   ```
   If it prints an error, show it to the user in plain words and stop.
5. Tell the user in one line what the hooks do (they keep agents off each other's files and refuse commands that destroy work, such as `rm -rf`, `git reset --hard` or a force push) and whether they are on now, as the install's "Next steps" say: Claude Code 2.1.257 or newer has them on already, an older one from the next time it opens here, and other agents have no hooks. If the install kept their own `.claude/settings.json`, say that the hooks are off. Never ask the user to reopen anything. If the install's "Next steps" have a line that begins with "Git:" after its number, say it in that same line. If it says the folder has files and no git, ask the user once in that same message whether to make a local repository, and go on without waiting.
6. Read `ORCHESTRATION.md`, section 9 ("Size first"), before you create any task.
7. If the user gave no goal, ask for it in one sentence and go on in this same conversation. Then do the goal in the smallest shape that fits. A small job: do it directly, with no board and no plan. Build first the part a person can see, run it, then finish the rest. End with one closing check by a different agent, who runs it and reads the code once against the goal. A larger job: read `USAGE.md` and split it onto the board with `python3 .harness/bin/blackboard.py`. The agent that did the work never approves it. Run at most 4 agents at the same time. When the user asks for heavy use or for more agents, go up to 15 and do not ask first. Above 15, ask.
8. Close with three lines: what works, what is missing, how to start it.

---

The name comes from how its author pictured it: the whole city of Venice in the Renaissance working toward your goal, a society of agents coordinated by institutions instead of a single brain.

The rest of this page is for people who work on the harness itself. The documents below call this project the Universal Agent Harness, the name it had before Serenissima Harness. It is the same project.

This workspace holds the specifications, research digests, reference implementations and research papers behind the harness, coordinated by the strongest Claude model available in the main session (tested with Fable 5; runs identically on Opus or Sonnet).

## The Console

The harness has a local web console: `python3 .harness/bin/console.py --open` serves it on 127.0.0.1 (port 8765 by default); the server listens on this machine only. Five tabs, in Spanish and English:

*   **Live**: agents at work, the task board, the event stream and minutes per wave.
*   **Operator**: everything that waits on the human: decision cards, verdicts on tasks in review, wave gates, unsigned drafts shown as commands to copy (a withdrawn, expired, undated or placeholder draft is shown blocked, never offered), and commit and push behind a leak scan. At a wave's gate a read-only session explains in plain words what the wave changed, why, which files, how it was tested, the risks and a recommendation.
*   **Society**: names, seats, signed acts, cases and precedents.
*   **Flows**: recipes in `.harness/flows/` you can launch as a wave of agents. In agents mode each agent is a Claude Code session, and in a recipe with `readback: true` a producer first reads its brief back in plan mode and waits for your approval or correction. Enqueue mode only creates the board tasks.
*   **Assistant**: answers questions about what the console shows; it can read the repository but never changes it, and any act it proposes runs only when you press Confirm.

Every write needs the token the server puts in the page, and a GET writes nothing. Design and recorded deviations: [.harness/design-T-484-ui.md](.harness/design-T-484-ui.md).

---

## Workspace Structure

### 1. Harness Specifications (NLAHs)
*   **[claude.md](claude.md)**: Natural-Language Agent Harness for Claude models. Includes Section 5 detailing guidelines for the Coordinator to coordinate the creation, validation, and evolution of the harness.
*   **[gemini.md](gemini.md)**: Natural-Language Agent Harness for Gemini models, utilizing ReContext (Evidence Replay) and long-context optimizations.

### 2. Research & Literature
*   **[harness_research_digest.md](harness_research_digest.md)**: Synthesized findings from core papers on CAR framework, NLAHs, parallel orchestration, Humanity-Level intelligence, local observability, and ZCode tools.
*   **[papers/](papers/)**: The eleven papers the harness cites, each with its arXiv link. The PDF files themselves are not in the repository.
*   `fetched_docs/` (operator-local, not tracked): synthesized web content and podcast summaries that ground the research-librarian agent.

### 3. Reference Repositories (operator-local, not tracked in the public tree)
These reference source repositories are cloned into the operator's local workspace and are **not** part of the public tree — a fresh clone will not contain them (the papers behind them are listed in `papers/`):
*   `harness-optimization-reference/`: Joel Niklaus's *"Don't Train the Model, Evolve the Harness"* framework and the Legal-Agent Benchmark (LAB) codebase.
*   `coffee-bench-reference/`: Sakana AI's CoffeeBench B2B economic simulation environment.
*   `agentic-harness-engineering-reference/`: The Agentic Harness Engineering (AHE) framework, including `evolve.py` and the paper PDF.

### 4. Runtime Substrate & Orchestration (Generation 0 — bootstrapped 2026-07-03)
*   **[AGENTS.md](AGENTS.md)**: The capability directory — every resident agent, skill, hook, and loop that ships with the harness, with intent-to-resource routing and the extension patterns proven in sibling deployments. Engines should read this before deciding how to route a task.
*   **[SOCIETY.md](SOCIETY.md)**: The full text of the eight society tools (rosters, warrants, signed acts, contracts, dispatch tokens, revocations, epic-close checks, currency health), moved out of `claude.md`, which keeps one line per tool. Read it before running or changing one.
*   **[ORCHESTRATION.md](ORCHESTRATION.md)**: The delegation topology contract — dependency-DAG delegation (cascade where a real artifact dependency exists, parallel everywhere else), claims with leases, TTL write locks (taken by `claim --file`, released by `handoff`), producer ≠ approver, review by traffic light, engine routing, and the seeded task DAG.
*   **[.harness/](.harness/)**: The Runtime layer (R): guarded `blackboard.json`, `state.json` (limits, capability contracts, human gates, evolution queue), `tasks/` detail files, `locks/`, `logs/` (JSONL observability), and the deterministic control plane in `bin/` (`blackboard.py`, `lock.py`, hook scripts). See `.harness/README.md`.
*   **[examples/onboarding/](examples/onboarding/)**: A 4-task example board, one task in each lifecycle state, for learning the protocol in a throwaway copy of the harness, plus the `blackboard.py reset --yes` recipe an adopter uses to start their own project clean. It is not the live board: this repository's board stays in `.harness/`, where the precedent registry and the signed acts cite its task ids. See `examples/onboarding/README.md`.
*   **[.claude/](.claude/)**: Claude Code integration — the agent bench (orchestration-planner, substrate-worker, harness-verifier, evolution-analyst, research-librarian), observability + lock-enforcement hooks in `settings.json`, and the `harness-status` skill.
*   **[.gemini/](.gemini/)** and **[.agents/workflows/](.agents/workflows/)**: The deeper Gemini adapter — bounded native role agents, namespaced `/harness:*` commands with non-preview fallbacks, shared context loading, and Antigravity workflows that preserve independent producer/verifier contexts.
*   **[GEMINI_ADAPTER.md](GEMINI_ADAPTER.md)**: The precedence-safe scope note that enables Gemini/Antigravity-native coordination without mutating the human-gated `gemini.md`, and keeps external webhooks/telemetry opt-in.
*   **[GEMINI_HEADLESS.md](GEMINI_HEADLESS.md)**: The unattended Gemini CLI bridge. It executes self-contained assignments with `stream-json`, preserves exit codes and raw JSONL evidence, uses distinct harness identities, and never bypasses approvals or silently mutates the board.
*   `GEMINI_DEEPMIND_INTEGRATION_RESEARCH.md` (operator-local, not tracked): Current primary-source architecture research for a deeper Gemini implementation across interactive CLI, native subagents, shared skills, headless JSONL workers, Antigravity workflows, extensions, policies, and future Managed Agents.
*   **[.codex/](.codex/)**: Native Codex project integration — bounded multi-agent configuration plus planner, worker, verifier, evolution, and research profiles that speak the same blackboard lifecycle.
*   **[.agents/skills/](.agents/skills/)**: Repo-scoped Codex workflows for board status, direct Codex claims, and full-frontier orchestration. The same workflow format is also a future interoperability surface for Gemini CLI and Antigravity.
*   **[.codex-plugin/](.codex-plugin/)** and **[skills/](skills/)**: Installable Codex plugin manifest and packaged copies of the reusable workflows, guarded by a synchronization test against `.agents/skills/`.
*   **[DATA_LOSS_SAFETY.md](DATA_LOSS_SAFETY.md)**: Codex-specific defense in depth against project deletion and discarded edits: native command rules, a project/plugin pre-tool guard, and reversible audited quarantine instead of permanent deletion.

---

## Instructions for the Coordinator

The Coordinator should begin by reading `README.md` and `harness_research_digest.md` to acquire the necessary context. 
It should then parse Section 5 of `claude.md` to run the harness generation and evolutionary optimization loop.

**Generation 0 exists.** Before planning any new work: run `python3 .harness/bin/blackboard.py status`, read `ORCHESTRATION.md`, and dispatch the claimable frontier to the bench instead of working serially. Mutations to `claude.md`/`gemini.md` go exclusively through the evolution queue in `.harness/state.json` (human-gated, per §5A).
