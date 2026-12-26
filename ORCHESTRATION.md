# ORCHESTRATION.md — Delegation Topology of the Universal Agent Harness

> **Summary**: neither chaotic parallelism nor one giant cascade. Delegation is modeled as
> a **dependency-DAG**: a cascade exists exactly where a real artifact dependency exists
> (the claim is refused while its `depends_on` aren't `done`, bar the advance start of section 10), and everything else runs in
> parallel under TTL locks and leased claims, so no stuck agent ever stalls the rest.
> Producer ≠ approver, always.

This document is the shared topology contract for every engine (Claude, Gemini, Codex, human).
The NLAHs (`claude.md`, `gemini.md`) define *how each engine behaves*; this file defines
*how work flows between them*. The substrate reference is [.harness/README.md](.harness/README.md).

---

## 1. The false dichotomy (read this first)

Two failure modes motivated this design:

- **Unmanaged parallelism** (the observed problem): agents run concurrently with no shared
  task index, no ownership, no dependency gates and no hand-off ritual — so they duplicate
  work, overwrite each other, and nobody delegates.
- **The giant cascade** (the tempting fix): one long delegation chain A→B→C→…→N. It trades
  chaos for fragility: every hop adds latency and context loss, and one stalled link halts
  the entire pipeline — Tomašev's *serial stagnation* critique (research digest §3A).

The resolution: **delegation is a property of the task graph, not of the org chart.**

1. Work is decomposed into tasks with `depends_on` edges — an edge exists **only** when a
   task literally consumes another task's artifact.
2. **Cascade where real**: `blackboard.py claim` mechanically refuses any task whose
   dependencies are not `done`, bar the advance start of section 10 (on trial). Chains are enforced by data.
3. **Parallel where possible**: everything on the unblocked frontier can be claimed
   concurrently by different agents. Collisions are prevented by claims (task ownership)
   and TTL write locks (file ownership).
4. **Nothing stalls**: claims carry leases, locks carry TTLs; both auto-expire and release,
   so a crashed or looping agent returns its work to the pool instead of blocking the DAG.

## 2. The lifecycle (identical for every engine)

```
open ──claim──▶ claimed ──update──▶ in_progress ──handoff──▶ review ──verdict──▶ done
  ▲                                     │                        │
  └───────── lease expiry / REJECTED ◀──┴── blocked ◀────────────┘        failed = abandoned
```

| Step | Command |
|---|---|
| See the board | `python3 .harness/bin/blackboard.py status` |
| Get dispatched | `python3 .harness/bin/blackboard.py next --agent <you> [--role r] [--engine e]` |
| Claim (cascade-gated; `--file <path>`, repeatable, also on `add-task`) | `python3 .harness/bin/blackboard.py claim <T-ID> --agent <you> [--file <path>]` |
| Lock each file you'll edit | `claim --file` takes the locks of the declared files; `lock.py acquire <path> --holder <you> --task <T-ID>` for files found later |
| Announce | `blackboard.py update <T-ID> --status in_progress --note "plan: ..."` |
| Record artifacts/notes | `blackboard.py update <T-ID> --artifact <path>` / `--note "expected X, got Y"` |
| Hand off (never self-approve) | `blackboard.py handoff <T-ID> --to-role verifier --note "<replayable evidence>"` |
| Verdict (verifier only) | `blackboard.py update <T-ID> --status done` or `--status open --note "REJECTED: ..."` |
| Release locks | `handoff` and `update --status done\|failed\|open\|blocked` release all your locks of the task; `lock.py release` only to give a file back early or for a lock taken without `--task` |

**Terminal-state reopen (P-023)**: `done` and `failed` are terminal — nothing in the table
above moves a task off them, by design. The only sanctioned way back is an explicit verb,
never hand-editing `blackboard.json` (forbidden — `blackboard.py` is the sole writer):
`python3 .harness/bin/blackboard.py reopen <T-ID> --agent <you> --note "<why>"`. It (1) only
acts on tasks currently `done`/`failed` (refused otherwise — it is not a generic
status-setter), (2) mandates `--note`/`--note-file`/`--note-stdin` explaining why — no note
means no reopen, refusing silent resurrection, (3) logs a `task_reopened` event to
`events.jsonl` recording who and why, and (4) resets the task to `open`, clearing
claim/handoff/completion state so it re-enters the claimable frontier cleanly (cascade gate
re-evaluates `depends_on` normally on the next claim).

**Note taxonomy (U2) (PR-055)**: task notes SHOULD be prefixed with one of four tags so evolution
audits can `grep` them mechanically instead of re-reading prose:

| Prefix | Use for |
|---|---|
| `DECISION:` | A choice was made where more than one valid option existed |
| `DEVIATION:` | Work diverged from the plan/spec (disclose it, don't hide it) |
| `TRADEOFF:` | A benefit was traded for a cost (perf vs. simplicity, coverage vs. speed, …) |
| `OPEN-QUESTION:` | An unresolved ambiguity for the join or the next audit to chase |

Evolution audits (§6) count and chase every `OPEN-QUESTION:` note to closure before a
generation is declared clean (`audit_gen3.md` §5.7, input U2 — `state.json:356`).

**Test-discovery precision (P-025)**: acceptance criteria MUST carry the exact,
layout-matching test command — not a generic invocation that silently discovers zero
tests against a mismatched file layout. Verifiers MUST assert a **nonzero executed-test
count** before trusting a green run; exit 0 alone is not evidence. (PR-002) Precedent this
codifies: a bare `node --test` returned exit 0 with 0 tests executed against the
cronsplain `tests/test_*.js` layout (node's default discovery pattern doesn't match it)
— a false-green a less careful verifier could have rubber-stamped; the corrected,
layout-matching criterion command is `node --test tests/*.js` (T-044/T-052 join note,
`events.jsonl`).

## 3. Invariants and the risks they neutralize

| Invariant | Mechanism | Risk neutralized (digest §3A) |
|---|---|---|
| Single guarded index (PR-035) | Only `blackboard.py` writes `blackboard.json`, serialized by flock | Write collisions on shared state |
| Cascade gate (PR-064) | `claim` refuses unmet `depends_on`, except an advance start (section 10, on trial) | Chaotic parallelism / premature work |
| Leases + TTLs (PR-037) | Claims and locks auto-expire; sweeps release them | Serial stagnation, agentic traps (infinite loops holding resources) |
| Producer ≠ approver (PR-038) | Workers can only `handoff`; a different agent verdicts | Cognitive monoculture, self-graded homework |
| Replay, don't trust (PR-039) | Verifiers re-run hand-off commands themselves | Dynamic cloaking (falsified logs) |
| Human gates (PR-040) | `state.json human_gates` list (push, NLAH mutation, webhooks, deletions) | Automation bias |
| Bounded everything (PR-041) | `state.json limits` (steps, retries, timeouts, fan-out) | Runaway loops, rate-limit burn |
| Hook-fed logging (PR-042) | PostToolUse hook appends tool calls to `transcript.jsonl` in sessions rooted in this repo; `events.jsonl` (CLI-written) is the engine-agnostic floor | Unobservable trajectories (no evolution evidence) |

**Pre-gate ritual (U4) (PR-057)**: before any heavyweight human gate fires (first `git push`, first
messenger/notify activation), the epic join MUST produce an explainer artifact plus exactly
3 comprehension questions for the human, and the gate request cites them — "no publicar lo
que no se entiende" (`audit_gen3.md` §5.7, input U4 — `state.json:358`; worked example:
`docs/harness-explainer.html` §11 "Unknowns" — operator-local, not tracked in the public tree).

## 4. Roles and engines

**Roles** (claude.md §2B): `thinker` (plans, decomposes, audits — no source edits),
`worker` (claims, locks, implements, hands off), `verifier` (replays, verdicts, sweeps).
**Coordinator (PR-043)** (main session, strongest available model): decomposes goals into the DAG (or delegates that to the
planner), dispatches the frontier, synthesizes at joins, governs evolution. The
coordinator does not hog worker tasks on multi-task builds.

**Verifier rotation (F6)**: no single reviewer identity may be the sole approver of an
entire epic. Epic joins and guardrail changes require a reviewer distinct from every
producer in the epic — rotate identities or bring in a second reviewer with a different
lens. (PR-004) Precedent this codifies: T-031's guardrail was verdicted by a rotated `verifier-b`
(`events.jsonl:585`) and T-032/T-033 rotated in `verifier-c`. Counter-example this rule
forecloses: the mdtoc epic (T-021..T-029), where a single `harness-verifier` identity
claimed and approved all 9 producer tasks (`events.jsonl:312-481`) — exactly the
monoculture risk the §5A loop flagged (`audit_gen3.md` §4 row F6, input `state.json:352`).

**Proportional verification (P-024) (PR-046, PR-047)**: verification effort scales with blast radius —
doc/scratch tasks get a brief replay, control-plane/contract tasks get full adversarial
replay; do not spend 20 tool calls verifying a README. Reviewer tier defaults to
`sonnet`; the coordinator overrides to `opus` per-dispatch ONLY for high-stakes
categories — NLAH mutations, guardrail changes, epic joins, tournament promotions
(`state.json cost_policy` rules 3–4, operator directive 2026-07-05: 95% of token usage
traced to subagent-heavy sessions, 79% to 8h+ sessions).

**Frontier budget (P-030) (PR-049)**: frontier-tier (fable/opus) raw-token share across the
coordinator session plus all subagent transcripts targets **53–65% per mission window**,
measured by `python3 .harness/bin/token_share.py` (dedup by `message.id`; exit 2 above
band; a breach is a mandatory finding at the next §5A audit). Provenance, stated
honestly: the 2026-07-04..06 corpus measured **~80% raw tokens frontier / 95.1% of
list-price cost** — the 2026-07-05 "95%" figure above was about subagent-heavy
*sessions*, never about tokens shifted to cheaper *tiers*; any claim of the latter is
corrected by this paragraph. The band itself is an operator heuristic (2026-07-11,
top revised 60%→65% same day), not literature: a full corpus sweep found no canonical
frontier/cheap split percentage.

The partition that implements the budget is by **verifiability**
(`intelligent_ai_delegation.pdf` p.2), which coincides with the operator's ontology —
*the frontier model orchestrates, plans, and directs; the cheap tier executes*:
**low-verifiability judgment work stays frontier (PR-050)** (goal decomposition, DAG design, join
synthesis, direction — no adversarial replay can catch a bad decomposition, so
`orchestration-planner` stays `opus`; the cheap-coordinator pattern in
`trinity.pdf`/`conductor.pdf`/`sakana_fugu_tech_report.pdf` uses RL-*trained* routers
and does not transfer to prompted general models). **High-verifiability execution runs
`sonnet`** (code gated by tests, audits with replayable evidence, page-cited corpus
reading) — there, quality is protected by producer≠approver adversarial replay, not by
model tier. The coordinator emits decisions, dispatch prompts, and join syntheses, and
delegates drafting and bulk analysis to `sonnet` agents. `haiku` only for bounded
mechanical tasks, never long-horizon or strategic work (`coffee_bench.pdf` pp.6–7:
Haiku 4.5 idle-drift, −$630 net income).

**The bench** (`.claude/agents/` — mesa de internos): `orchestration-planner` (thinker),
`substrate-worker` (worker), `harness-verifier` (verifier), `evolution-analyst`
(thinker, §5A loop), `research-librarian` (thinker, corpus grounding), `context-scout`
(thinker, retrieval + request grilling — runs BEFORE the planner on new epics). Capability
contracts and reputation live in `state.json agents`.

**Engine routing**: `claude` for judgment, synthesis, architecture; `gemini` for
million-token digestion, heavy Python math, plotting. Gemini's default,
operator-driven route is the **prompt bridge**: the coordinator writes a numbered,
self-contained prompt in an operator-local `gemini-prompts/` folder (`1.md`, `2.md`,
…), the human pastes it into Antigravity, and the outputs come back into the
blackboard. The coordinator NEVER simulates Gemini's execution. Tasks tagged
`--engine gemini` wait for the bridge by default.

Gemini-native entry points (`.gemini/` agents/commands, `.harness/bin/gemini_headless_runner.py`)
are a second legitimate route, per `GEMINI_ADAPTER.md`, bounded mechanically by
`max_turns`/timeouts in `.gemini/settings.json` rather than by a human pasting prompts.
Hard boundary, identical in `GEMINI_ADAPTER.md` and in `gemini_headless_runner.py`'s
module docstring: a Claude-coordinated session must never invoke
`gemini_headless_runner.py` to outsource reasoning to another model — the
no-external-LLM rule extends to local model subprocesses; engines coordinate through
the blackboard, not through each other.

`codex` is a native local adapter rather than a prompt bridge. Codex reads `AGENTS.md`, exposes
the five project roles from `.codex/agents/`, and uses `.agents/skills/` for board status, direct
claims, or full-frontier orchestration. A coordinator may use the interactive app/CLI, native
subagents, or `codex exec`; all three speak the same blackboard and lock CLI contract. A Codex
worker uses a unique identity such as `codex-worker-a`, and a Codex verifier uses a different
identity such as `codex-verifier`. Plugin installation exposes the reusable skills, while the
project-scoped agent profiles activate when Codex is opened in this repository.

Engine adapters need not have identical convenience hooks. The portable enforcement floor is
the guarded blackboard lifecycle plus explicit TTL locks and replayable handoffs. Where an engine
does not load a pre-edit hook, its worker contract still requires `lock.py acquire` before every
write; this is auditable protocol discipline, not a claim that the host intercepted every tool.

**Deployment modes** — the substrate is file-based, so all engines share the same lifecycle:
- *In-session fan-out*: the coordinator spawns bench agents in parallel over the frontier.
- *Multi-session swarm*: several terminals/machines/engines, each exporting its own
  `CLAUDE_HARNESS_AGENT_ID`. Claude Code sessions get mechanical lock enforcement via
  hooks; other engines follow the CLI protocol per their NLAH.

## 5. Topology patterns

- **Fan-out / join**: default. Independent siblings in parallel; a join task
  (`depends_on` all siblings) integrates and verifies.
- **Tournament / consensus** (Co-Scientist): for high-uncertainty nodes, publish N
  parallel candidate tasks with different approaches, then one verifier task compares
  and picks. Prefer diversity of method over redundancy of the same method.
  **Verbatim promotion (P-026)**: when the winner is promoted into production, "verbatim"
  means algorithm **byte-identical** PLUS legitimate decoupling from its candidate
  harness — candidate-identifying strings/prefixes renamed, the candidate's own
  self-test/`__main__` block stripped, and zero runtime `require`/`import` of anything
  under `candidates/`. (PR-003) Precedent: T-049's promoted `lib/schedule.js` is byte-identical to
  `schedule_b.js` except two renamed error-message prefixes (`schedule_b:` →
  `schedule:`), with the self-check guard dropped and no runtime dependency on
  `candidates/` (`events.jsonl` T-049 verdict note, "PROMOTION FIDELITY").
- **Market-lite dispatch**: `blackboard.py next` is a greedy dispatcher (priority, then
  id) filtered by role/engine — a minimal stand-in for bid/auction protocols until
  reputation data (state.json) justifies smarter assignment.

## 6. Governance: evolving the harness itself

`claude.md` and `gemini.md` are mutable **only** through the §5A loop:
logs → audit with quoted evidence (`evolution-analyst`) → proposals in
`state.json evolution.pending_proposals` → **human approval** (human_gates) → gated apply
+ re-verification → `harness_generation` bump + git commit. Generation 0 was committed at
bootstrap; every accepted mutation is a new generation and a new commit (rollback = revert).

## 7. The seeded DAG (generation 0)

```mermaid
graph TD
  T000["T-000 smoke test (lifecycle dry-run)"]
  T001["T-001 substrate bootstrap ✅ done"]
  T002["T-002 Gemini cross-engine contract test"]
  T003["T-003 AST semantic indexer v0"]
  T004["T-004 goal-mode runner v0"]
  T005["T-005 remote messenger hook v0"]
  T006["T-006 evolution audit gen-1"]
  T007["T-007 gated NLAH mutation → generation 1"]
  T001 --> T002
  T001 --> T003
  T001 --> T004
  T001 --> T005
  T002 --> T006
  T003 --> T006
  T004 --> T006
  T006 --> T007
```

T-002/T-003/T-004/T-005 are the parallel frontier (no edges between them — no shared
artifacts). T-006 is a real join: the audit consumes their logs. T-007 is a real cascade:
mutations require the audit's verdicts. That is the whole philosophy in one picture.

> **Historical note**: this is the generation-0 *seed*. Its `T-001`–`T-007` are still the first
> rows of the live board in `.harness/`, all `done` since, and the board has grown far past them.
> The 4-task onboarding example reuses the ids `T-001`–`T-004` for EXAMPLE placeholders; it lives
> in `examples/onboarding/`, never on the live board (see `examples/onboarding/README.md`).

## 8. Review by traffic light

The files a task touches decide how much review it gets (operator ruling of 2026-12-24,
card 12):

- **Green** (tests only, board, notes): no verifier before closing; 1 in 4 is audited
  after. The coordinator closes the task, so producer and approver are still different.
- **Amber** (harness code and docs): one verifier who is not the producer.
- **Red** (interface, design, identity, signatures, push, `claude.md`): one verifier plus a
  second look with another lens, plus the operator's gate where one already exists.
- A defect found in a green change moves that kind of file to amber for two weeks.

The files decide and never the author, so PR-022 clause 6 holds: the burden follows the act,
never the name of who did it. The coordinator applies the rule at dispatch; no tool enforces
it.

**Closing sheet.** `close_checks.py wave-close` prints one sheet per wave, and the operator
answers it in one line. Every pending is born with a prepared closure: the recommended
answer, its effect, and the exact command when it is a signature.

## 9. Size first

Choose the smallest shape that fits before you create a task.

- **One sitting, one agent.** If one agent can finish the job alone in one sitting, do not open
  the board, write a plan or split the job. Build first the part a person can see or hear, and
  save that version. Then build the rest with its tests. Then one closing check by a different agent.
- **Split** when at least two parts touch different files and each is more than a sitting of work,
  or when the job outlives the session.
- **Red files and this repository's control plane** always go through the board (section 8).
- **Every dependency edge costs a review wait**: median 4.6 minutes over 275 dependent tasks in
  11 boards. Remove the edge before you shorten the review.
- **Put what a person can see at the front of the DAG**, not at its end.

Measured 2026-12-24 on one small API (same model, same 20 hidden checks, every run complete).
One agent took 1:15 and 2:25. One agent that shows something first took 2:21 to 4:02, with the
first audio at 0:24 to 0:31, plus 1:13 to 1:56 for the closing check. The full harness took 6:09
and 10:41, with the first audio at 1:30 and 4:34. These are few runs of one small job: they give
a direction, not a constant. The `live-lane` skill is the recipe for a job on a clock.

## 10. Advance start (on trial)

Operator ruling 2026-12-25, card C. A task may start when the task it depends on is handed off, before
that review ends. It may never close early: `done` still waits for every base. Design: `.harness/design-T-522-advance-start.md`.

**The four rules.** (1) Clean streak: the last 3 first verdicts of the board are approvals; one return
switches the permission off, 3 approvals in a row switch it on.
(2) Discardable work: the task declares its own files, none shared with its base and none in a signed or
append-only register. (3) One step: no base may itself wait on another. (4) Close in order: if the base is
returned, the early work stops and is compared with what changed.

The coordinator's reading: fewer than 3 first verdicts means no permission yet.

**The trial.** The first 20 early starts. If more than 3 turn out false (the base was returned), the permission
is removed and does not return by itself. The numbers 3, 20 and 3 are the operator's; no agent changes them.

**When `claim` prints ADVANCE START.** Write only the declared files. Do not push, delete, sign or send. Hand off when
ready; nobody can review it before the base is done. If the base is returned the task goes back to `open`: stop,
and compare your files with the base's change before going on. Its locks are kept until the lease ends.
`status` shows the permission and the candidates; `close_checks.py wave-close` lists early files nobody approved.

**What it does not protect.** It cannot see a push, a deletion or a message sent by early work: those stay under the
human gates. It does not undo files, and the board's verdict is not a commit gate. It never looks at who produced the base. Names
are not authenticated, so one agent under two names can approve its own work and feed the streak, as it can feed any review today.

**Measured, with limits.** 148 dependent tasks in 11 boards, July to December 2026: start always gave 25 false starts;
this rule gave 9 of 91 and kept 640 of 825 net minutes of wait. Several variants were tried on the same data and a few
projects weigh a lot, so this is a direction, not a constant. The trial decides.
