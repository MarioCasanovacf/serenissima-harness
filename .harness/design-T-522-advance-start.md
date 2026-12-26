# Design T-522: advance start (a dependent task starts on the hand-off, on trial)

Authority: `.harness/operator-rulings-2026-12-25.md`, card C. It supersedes PR-036 on one point:
the cascade gate gets one way through. Revised after three critics attacked the first draft;
what they changed is listed at the end.

## Words

- **Base**: a task that another task depends on. **Unmet**: not `done`.
- **Advance**: a claim of an open task while one or more of its bases are handed off but not done.
- **First verdict**: the first verdict a task gets after its first hand-off.
- **False start**: an advance whose base was returned (`open` or `failed`) before it was done.

## Numbers

`ADVANCE_STREAK = 3`, `ADVANCE_TRIAL = 20`, `ADVANCE_MAX_FALSE = 3` in blackboard.py. They are the operator's.
The comment also says what is the coordinator's reading: the streak counts first verdicts, and fewer than 3 means no permission yet.

## Data, both on the board record of a task

- `first_verdict`: `{"outcome": "approved"|"returned", "ts": iso}`. `update` writes it once, when a task that has a
  `handoff` goes to `done` (approved), `open` or `failed` (returned), and only when the acting agent is not the producer in
  `handoff.from`: a producer who takes back their own hand-off, with or without an advance, reviewed nothing. A close with
  `--override-producer-check` writes nothing for the same reason. A verifier-execute close has no hand-off and writes nothing.
- `advances`: list of `{"by", "at", "bases": [ids], "outcome": null|"held"|"false"|"replaced", "settled_at"}`.
  The last entry with outcome null is the **live advance**.

No counter is stored. The streak and the trial are computed from these fields.

## Permission: `advance_permission(bb)`

Off when either holds:
1. **Trial failed.** Take the first 20 advances of the board by `at`, without the `replaced` ones. More than 3 are false.
   This does not switch back on by itself.
2. **No streak.** The 3 most recent `first_verdict` entries (by `ts`, then id) are not 3 approvals.

## Eligibility, asked by `claim` for an `open` task with unmet bases

Refuse when:
1. Some unmet base is not handed off. It needs a `handoff`, and status `review`, or `claimed`/`in_progress` held by
   somebody other than the producer in `handoff.from`.
2. The permission is off.
3. The task's role is `verifier`: a review never starts early.
4. **One step.** Some unmet base has unmet bases of its own.
5. **Own files.** The task declares no file, or a declared file is also a declared file or an artifact of an unmet base.
6. **Discardable.** A declared file is in a signed or append-only register: under `.harness/`, the folders `trust`, `keys`,
   `constitutional`, `warrants`, `attestations`, `acts`, `precedents`, `rulings`, `decisions`, `revocations`, or a file
   `.harness/operator-rulings-*`; or it is `claude.md` or `gemini.md`, at any depth and in any case, whose edits are a human gate.

When reason 1 applies the refusal is exactly today's cascade text (test_claim_locks.py compares it). For 2 to 6 it is that
text plus one line: `advance start: not allowed: <reason>`.

An advance takes locks and lease like any claim, marks an older unsettled advance of the task `replaced`, appends the new
entry, logs `advance_started`, and prints:

    ADVANCE START: T-b rests on T-a, which is still in review.
    Write only the declared files. Do not push, delete, sign or send anything.
    Hand off when ready. Nobody can review it before T-a is done. If T-a is returned, stop: this task goes back to open.

## Closing in order

- A task in `review` with unmet bases is not claimable: `is_claimable` says so, `claim` refuses it with the cascade text, and
  `status` lists it as gated. `update --status done` already refuses (T-495).
- No side door around `claim`. When the task has unmet bases and is `open`, `blocked` or `review`, `update --status
  claimed|in_progress` is refused with the cascade text for everybody, the holder of the live advance included: the way back in is
  `claim`, which asks for the permission again and marks the older advance `replaced` (a `blocked` task goes to `open` first).
  `update --status review` on an `open` or `blocked` one is refused for everybody too: it is a hand-off without a hand-off record.
  `handoff` on an `open` or `blocked` one, or on one in `review` without a hand-off, is refused unless the acting agent holds the live
  advance. A hand-off of early work can be written over only by its producer while a base is unmet. A task already claimed or in progress whose base was reopened is left as today.
- Early work in `review` cannot be returned or failed by anybody but its producer while a base is unmet: a return is a review.
- Only the hand-off outlives the lease: the holder of the live advance may still hand off after the lease expired.
- When a refusal hits an agent whose advance just turned false, it says which base was returned and gives the `lock.py release`
  command for the files that agent still holds.

## Settling, in the same guarded block as the base's verdict

- Base goes to `done`: each live advance on it whose bases are now all done gets `held`.
- A base with a hand-off goes to `open` or `failed`: each live advance on it gets `false`, whatever the state of its task. If that
  task is `claimed`, `in_progress`, `review` or `blocked`, it goes back to `open` with claim, lease and hand-off cleared. Its
  locks are **not** released: somebody may still be writing, and they end with their lease. A note on the task says which
  base was returned, which files hold the early work, and to compare them with the base's change before going on.
  This writes no `first_verdict` for the dependent task.
- Each settlement logs `advance_settled` (task, base, outcome, by) and prints one line to whoever gave the verdict.

## Reading it

`status` prints one line, and the candidates when there are any:

    advance start: ON (last 3 first verdicts approved; trial: 4 started, 0 false, limit 3 of 20)
    may start early: T-b on T-a

`close_checks.py wave-close`, in its commits section, prints the trial count and the files of early work that nobody approved: those of live
advances, and those of an `open` task whose last advance is false. Someone who commits everything would sweep them in. `next` does not
recommend early starts: the coordinator names the task.

`flow_runner.py` still waits for each verdict. Its verifier prompt told a verifier that returned T to hand off its own task,
which depends on T; now it hands off only after an approval.

## What it does not do

- It never looks at who produced the base (PR-022 clause 6).
- It cannot see a push, a deletion or a message sent by the early work. Those stay under the human gates.
- It does not know who an agent is. Names are not authenticated, so one agent under two names can approve its own work and feed
  the streak, as it can feed any review today. SOCIETY.md says what the identity gate closes and what it does not.
- It does not undo files. The board's verdict is not a commit gate; the closing sheet names the files.

## Evidence

148 dependent tasks in 11 boards, July to December 2026. Start always: 25 false starts. This rule: 9 of 91, keeping 640 of 825 net minutes of
wait. An independent replication of a near variant gave 11 of 108 where this count gives 10 of 104. Several variants were tried on the
same data and a few projects weigh a lot, so this is a direction. Checks at the hand-off (kind of file, replayable evidence, first
attempt, kind of base) did not predict returns, so none is a rule here. The trial decides.

## What the critics changed

Closed the two-call side door (open, blocked, in progress); self-approval no longer feeds the streak; a false start no longer frees files
under a writer; a stalled advance counts by its base and is not lost from the trial; `next`, `status` and `claim` share one
rule; the closing sheet names unapproved early files. Three rounds of attack on the code then closed: register and own-file checks
bypassed by path spelling or case, a third party returning early work, a producer's own withdrawal counted as a verdict, and re-entry
through `update` with the permission off. Dropped as too much: a new verb, a sixth signal, an off switch, a
recommendation in `next`.
