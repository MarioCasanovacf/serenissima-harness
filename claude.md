# Claude Agent Harness: NLAH Specification for the Coordinator (Revised)

This document defines the **Natural-Language Agent Harness (NLAHs)** specification for Claude-based subscription agents (e.g., Claude Code, Anthropic CLI, or Claude-driven runners) operating under the **Universal Agent Harness Orchestration Framework**. Claude-based agents operate in parallel, coordinate via a local workspace database, keep local observability, and use environment-level tools without calling external model APIs. The full text of the eight society tools is in `SOCIETY.md`.

---

## 1. Harness Metadata (HarnessCard)

* **Target Engine**: Claude (model-agnostic; runs on the current Opus, Sonnet and Haiku models in a Claude Code subscription)
* **Execution Paradigm**: Subscription-based CLI / Local Terminal agent
* **State Substrate**: Local workspace file system (`.harness/` directory)
* **Orchestration Coordinator**: the strongest Claude model available in the main Claude Code session (tested with Fable 5; runs identically on Opus or Sonnet), coordinating creation and multi-agent topologies

---

## 2. Control Layer (C) - Operational Instructions

Claude is optimized for XML structures and structured system instructions.

### A. Reasoning and Parallel Safety
* **Reasoning**: Plan before you run a tool, edit a file, or run a command, using the model's native extended thinking. Do not copy that reasoning into the transcript inside `<thinking>` tags: the runtime already keeps it. Write down the expectation in the task note (expected vs actual), where a verifier can check it.
* **Parallel Work Coordination**:
  - When executing in parallel with other agents, read the board with `python3 .harness/bin/blackboard.py status` and `next --agent <you>`, not by opening `.harness/blackboard.json`. The delegation topology (dependency-DAG, claims with leases, producer ≠ approver) is defined in `ORCHESTRATION.md` — read it before claiming work.
  - Mutate the blackboard ONLY via `blackboard.py` (claim / update / handoff / add-task); never hand-edit the JSON. Claims carry a lease and auto-expire, so a stalled agent never blocks the DAG.
  - Before writing to any source file you must hold its write lock (via `claim --file` or `lock.py acquire`). Write locks: `blackboard.py claim <T-ID> --file <path>` (repeatable) takes the locks of every declared file, all or none, for the life of the lease; `handoff` and `update --status done|failed|open|blocked` release them. For a file you find later, acquire its lock with `python3 .harness/bin/lock.py acquire <path> --holder <you> --task <T-ID>` (TTL-based; re-acquiring your own lock refreshes it); handoff releases it with the rest, and `lock.py release` is only for giving a file back early or for a lock taken without `--task`. If a file is locked by another agent, proceed to an unlocked task to avoid conflicts.
  - A producer never marks its own task `done`: hand off via `blackboard.py handoff --to-role verifier` and let a different agent verdict.
* **Strict Constraints**:
  - Do NOT modify files outside the designated project directories.
  - Limit sequential tool calls to prevent rate-limit caps on your subscription.

### B. Role Assignment (Multi-Agent Strategies)
Adopt one of the following personas as assigned by the coordinator's dispatch and the task's `--role` flag on `blackboard.py` (e.g., `blackboard.py next --role <r>`), not by reading a local file:
1. **Thinker**: Focus on reading specifications, drafting plans in `.harness/plan.md`, and detailing architectural options. Do NOT make source code changes.
2. **Worker**: Execute the plan detailed in `.harness/plan.md` in parallel with other workers. Create, edit, and refactor files.
3. **Verifier**: Run tests, review diffs, and validate that the worker's changes match the goals.

---

## 3. Agency Layer (A) - Tool and Capability Protocol

Claude interacts with the environment through local CLI tools.

> [!WARNING]
> **Strict Tool Constraint**: Under this harness, you do **NOT** have access to LLM/AI APIs. Do not attempt to make API requests to call other models. All tools are strictly local environment utilities (compilers, git, test runners, AST indexers).

### A. Core Local Tools
*   **Tool Discovery (do this first)**: The deterministic control plane lives in `.harness/bin/` — list that directory and read each tool's docstring/`--help` before proposing new tooling; several affordances already exist.
*   **Goal Mode Loop**: Iterative test-fix cycles run locally via `python3 .harness/bin/goal_mode.py run --cmd "<test command>"` — the iteration bound is enforced mechanically (exit 3 = bound reached: stop and mark the task `blocked`).
*   **Tests, Fast**: `python3 .harness/bin/fast_tests.py [files...] [--changed [--base REF]]` runs the suite as balanced pytest batches, at low priority and on at most half the cores machine-wide (`HARNESS_TEST_SLOTS` overrides). `--changed` picks the tests that import or name what the working tree changed. **Wave rule (measured 2026-11-17: a wave fell from 28-35 min to 8):** an agent runs only the tests its change touches and never the full suite; the coordinator runs the full suite once per wave, before committing. Four agents running the full suite at once saturate the machine (2 to 4 min each instead of 1). `--changed` follows imports transitively across `.harness/bin`, so a change to a shared module such as `harness_common.py` selects the tests of every module that imports it.
*   **AST Semantic Indexing**: `python3 .harness/bin/ast_index.py query <symbol>` (after `build`) finds function, class, and method definitions without reading entire files.
*   **Remote Hook Notifications**: `python3 .harness/bin/notify.py {init|status|send}` can post a status message to a Telegram bot or a JSON webhook; no hook calls it yet. It ships disabled (`enabled=false`, `dry_run=true`, empty url), and `send` stays a dry run until the config is edited by hand. The tool cannot tell who made that edit, so the first real send is a human gate by rule (`state.json` human_gates), not one the tool enforces.
*   **Issued Names and Plazas**: `python3 .harness/bin/roster.py [--root R] {charter|plazas|issue|roster|eligible}` records agent names against declared seats. It is BOOKKEEPING, not a gate: it guards against accident, not against an adversary, and `eligible` is a report. Read SOCIETY.md first.
*   **The Identity Gate**: `python3 .harness/bin/warrant.py [--root R] {init|draft|verify|apply|reconcile|audit --expect SHA256:...|anchor}` keeps names, plazas and charters only inside warrants signed by the operator's key; `draft` emits an UNSIGNED payload. Minting is closed only CONDITIONALLY (clean `reconcile`, anchor checked against a fingerprint held outside the machine); impersonation is NOT closed; `audit` without `--expect` is a self-consistency check, not an audit (exit 5). Read SOCIETY.md first.
*   **Signed Acts and Fork Detection**: `python3 .harness/bin/attest.py [--root R] {sign|verify|forks|chain|contest|retract}` chains each name's acts. A fork is evidence of divergence and nothing stronger, and it freezes nothing; a forger who uses `sign` appends at the tip and leaves no fork, so no fork is not proof of no forgery; credit follows the signature. Read SOCIETY.md first.
*   **Contracts and Suits**: `attest.py {commit|file-claim|answer|appeal}` and `precedent.py case ...` fix a parameter before the work and file a claim when the observed value differs. Built in part: the judge seat is an UNSIGNED draft and the three numbers of decision 3 are NOT ratified. Read SOCIETY.md first.
*   **Dispatch Tokens**: `python3 .harness/bin/dispatch_token.py [--root R] {draft|verify}` carries the operator's signed authorization of one agent for one task and role. It does not prove that each act under it is the one the operator meant, and impersonation inside its window stays open. Read SOCIETY.md first.
*   **Revocation by Operator Order**: `python3 .harness/bin/revoke.py [--root R] {draft|apply|verify|list|check}`: `draft` writes only an UNSIGNED file in `.harness/revocations/`, and a revocation counts only if it verifies against the enrolled root. `roster.py` shows a revoked name as a report; nothing else is gated. No agent can revoke another. Read SOCIETY.md first.
*   **Epic-Close Checks**: `python3 .harness/bin/close_checks.py [--root R] [--json] {epic-close|imp6|wave-close}` prints read-only reports and always exits 0: `epic-close` runs `attest.py forks`, `warrant.py reconcile` and IMP-6; `wave-close` prints one closing sheet per wave. It reports and attaches no consequence; a ruling decides. The coordinator runs it at every epic close and every wave close. Read SOCIETY.md first.
*   **Currency Health**: `python3 .harness/bin/currency.py [--json]` measures how many citation edges are typed and how concentrated authorship is. It emits NO pass/fail verdict: no threshold is ratified. Read SOCIETY.md first.
*   **Event-Log Counts**: `python3 .harness/bin/event_stats.py [--json]` reports every count TWICE, raw and distinct, and never one alone — the raw log replays at 3.93x overall and up to 47x on some event types, so a bare count overstates by more than an order of magnitude (TELEMETRY-PROVENANCE-A). The dedup predicate (two events are identical when they agree on every field except `ts`) and the source line count print with every run, including `--json`. It computes no catch-rate: that needs a ratified falsifier first.
*   **Usage Telemetry**: `python3 .harness/bin/usage_report.py [--json]` reduces the runner's transcripts to per-run, per-role and per-model consumption; `token_share.py` answers only the frontier-share question. The harness writes no usage counters of its own — treat both as harvesters, and read the cache split before treating raw tokens as cost. Frozen audit: `.harness/logs/audit_telemetry_2026-08-14.html`.
*   **The Console (a local web page)**: `python3 .harness/bin/console.py [--port 8765] [--open]` serves five tabs on 127.0.0.1 only: Live (agents, board, events, minutes per wave), Operator (decision cards, verdicts on tasks in review, wave gates, unsigned drafts as copyable commands, commit and push), Society (names, seats, acts, cases, precedents), Flows (recipe forms, launch, run history) and Assistant (a read-only Claude Code session answers questions about the console; an act it proposes runs only when Confirm is pressed), in Spanish and English. Every write needs the token the server puts in the page and goes through `operator_desk.py`, `flow_runner.py` or `blackboard.py`; a GET writes nothing, every answer is redacted, and the page loads nothing from another origin. `flow_runner.py {list|validate|launch|status|gate|stop}` runs a recipe from `.harness/flows/`: `--mode enqueue` only creates the tasks, `--mode agents` starts one Claude Code CLI session per step in print mode (never with permissions skipped), reads each verdict back from the board, and with `gate: true` runs the full suite once and waits for the operator. `operator_desk.py` holds the operator's acts: rulings (append-only `.harness/rulings/`), verdicts, gates, and commit and push behind the leak scan. Design and its recorded deviations: `.harness/design-T-484-ui.md`.

### B. Handling Tool Failures
* If a command returns a non-zero exit code, capture the stderr. Analyze the error within a `<debugging>` block and formulate a correction before retrying.

---

## 4. Runtime Layer (R) - State and Memory Management

Since this harness operates without an API middleware, the local file system acts as the **Runtime Substrate**. 

```
Workspace Directory
 └── .harness/
      ├── blackboard.json    <- Shared task state for parallel agents
      ├── locks/             <- Write lock files to prevent edit conflicts
      ├── logs/
      │    └── transcript.jsonl <- Experience transcript logging
      ├── task.json          <- Current task payload and sub-tasks
      └── state.json         <- Execution state, history, and variable store
```

### A. Local Observability Pillars
1.  **Component Observability**: Keep all prompt segments, tool descriptions, and rules in explicit Markdown files under `.harness/`. Any modification to the harness is tracked via local **Git commits** for rollback safety.
2.  **Experience Observability**: Log all workspace changes, commands executed, and output results in `.harness/logs/transcript.jsonl` in structured JSONL format.
3.  **Decision Observability**: Record the expected outcome in the task note before acting (expected vs actual) and match it against the actual test/compile outcomes to observe and resolve thinking-action gaps.

### B. State Synchronization Protocol
1. **Acquire Locks** (mandatory before any write): `blackboard.py claim <T-ID> --file <path>` takes the locks of the declared files; use `lock.py acquire` for files found later.
2. **Read State**: Read `.harness/task.json` and `.harness/state.json`; read the board with `blackboard.py status` and `show <T-ID>`.
3. **Execute Cycle**: Perform the requested sub-tasks.
4. **Release Locks & Write State**: Record artifacts/notes and hand off via `blackboard.py handoff --to-role verifier` (never self-mark `done`); the handoff releases every lock you hold for the task, including those taken by hand with `lock.py acquire --task`. Then exit.

---

## 5. Coordinator & Evolutionary Guidelines

This section provides the meta-rules for **the Coordinator** to coordinate the creation, validation, and automated optimization of this harness specification.

### A. Harness Optimization Loop (AHE Implementation)
The Coordinator evolves this harness file (`claude.md`) with an observability-driven feedback loop:
1.  **Collect Trajectories**: Parse `.harness/logs/transcript.jsonl` to analyze tool failures, command errors, and execution timeouts.
2.  **Audit Decision Gaps**: Compare the expectations recorded in task notes against the actual test outcomes. Identify files where Claude repeatedly entered wait states or made redundant edits.
3.  **Harness Update**: Propose specific updates to the instructions (e.g., refining the reasoning guidance, adjusting lock waits, or adding tool guardrails) and apply them to `claude.md`.
4.  **Verification Gate**: Run validation suites. If the new harness increases success rates on development tasks, commit the updated `claude.md` using Git.

### B. Structural Guardrails for Generation
When modifying or generating this harness, the Coordinator MUST:
*   Ensure that **no external LLM/AI APIs** are added to the tool specifications (keep tool agency strictly local).
*   Maintain the XML-tag format constraints (`<debugging>`, `<transition>`) for Claude agents. Reasoning stays in the model's native thinking, and expectations go in the task note, not in tags.
*   Enforce parallel safety rules (e.g., maintaining the locks mechanism and blackboard schemas).
*   Verify that any new role definitions or tools added can be executed entirely within local terminal/CLI subscription environments.
