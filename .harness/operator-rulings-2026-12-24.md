# Operator rulings, 2026-12-24: less governance per task, and pendings that close

The decision sheet cut on 2026-12-19 carried cards 11 to 15, drawn from the measured
diagnosis of what the harness spends on its own rules. On 2026-12-20 the operator
answered: *"¿Por qué haríamos el 11? Pero me hace mucho sentido. El 12 también me hace
mucho sentido. 13 y 14, sí, pero creo que lo que tendríamos que hacer acá, más bien, es
intentar eficientar esos cerramientos, ¿no?"* The coordinator explained cards 11 and 15,
redesigned 13 and 14 around closing, and asked whether to launch the wave, whether to
pause the judge, and whether to include 15. On 2026-12-24 the operator answered:
*"Excelente la 15 entonces. Y sí, lanza las olas. Hay que chambearle."*

This file is the durable record. Nothing was signed in ruling.

## Card 11: the specification diet

**Ruling: yes.** The detail of the eight society tools moves from `claude.md` 3.A to
`SOCIETY.md`; `claude.md` keeps one line per tool. This is the human approval the
`state.json` gate asks for before `claude.md` changes. It does not cover `gemini.md`,
which stays as it is.

**Limit.** A sentence that states what a mechanism does NOT prove moves complete. Two
blind panels refuted shortened versions of those sentences; no summary replaces them.

## Card 12: review by traffic light

**Ruling: yes.** The files a task touches decide how much review it gets.

- Green (tests only, board, notes): no verifier before closing; 1 in 4 is audited after.
- Amber (harness code and docs): one verifier who is not the producer.
- Red (interface, design, identity, signatures, push, `claude.md`): one verifier plus a
  second look with another lens, plus the operator's gate where one already exists.
- A defect found in a green change moves that kind of file to amber for two weeks.

The burden follows the act, never the name of who did it, so PR-022 clause 6 holds.
The coordinator applies it at dispatch; no tool enforces it.

## Cards 13 and 14: close, do not park

**Ruling: yes, redirected by the operator to closing faster.** Every pending is born with
a prepared closure: the recommended answer, its effect, and the exact command when it is
a signature. Each wave close prints one sheet, and the operator answers in one line.

The attic keeps its rule (60 days without a run) and gains a condition the first list
missed: a tool that a specification, a test or another tool still names does not move.
Of the five tools on the card, that leaves one, `gen_perfil_gasto.py`.

## Card 15: claiming a task takes its locks

**Ruling: yes.** `claim` takes the write locks of the files the task declares; `handoff`
releases them.

## The eight pendings that close today

| Pending | Closure |
|---|---|
| First real `notify.py` send | Closed. No hook calls it. Reopens when something does; the human gate on the first send stays. |
| T-314, Gemini headless approval (card 7) | Closed as not applicable. |
| Citation levy, PR-023 against PR-026 (card 5) | Closed until identity exists: a charge on a forged name lands on the wrong party. |
| Rewriting public history (card 8) | No. |
| Notary duties c and d | Closed until identity exists. |
| The three numbers of decision 3 (card 10) | Paused until the first real suit. |
| Signature of the judge seat, W-003 | Paused with it. |
| Whether a future warrant inherits the operator's authorization | Paused with it. |

**Coordinator's reading, not the operator's words.** The question about pausing the judge
was asked in the same message as the launch, and the answer was "sí, lanza las olas". The
coordinator reads that "sí" as covering the pause. It is reversible: the operator can
lift it in one line, and nothing was deleted.

## What stays with the operator

- The signed git tag that `warrant.py audit --expect` needs, so an audit can pass as
  verified.
- Decision 4a / T-460, the retraction, which no agent may dispatch.
