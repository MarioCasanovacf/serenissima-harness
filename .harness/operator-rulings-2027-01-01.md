# Operator rulings, 2027-01-01: start with a history, and let more agents work

The operator answered one question with one line. Nothing was signed in ruling.

His words: *"Sí a todo. Que suba a 15 sin preguntarle y el default sea 4"* ("Yes to all of
it. Let it go up to 15 without asking, and make the default 4.")

What led to it: he brought the harness into an empty folder and asked for heavy use. The agent
stopped to ask for permission to make a local git repository, and offered 3 agents at once.

## 1. An empty folder gets a local git repository

**Ruling: yes.** When the folder is empty and has no git, the install makes a local repository
with a first commit, and the agent says so in one line. When the folder already has files and
no git, the agent asks once.

## 2. How many agents work at the same time

**Ruling: 4 by default. When the user asks for heavy use, up to 15, without asking.**
The coordinator had proposed 3 and 8; the operator chose 4 and 15. The values live in
`.harness/state.json`, `limits.max_parallel_workers` and `limits.max_parallel_workers_heavy`.
The old value was 3, set on 2026-07-03. In this repository 20 of 44 measured runs had already
passed it, with up to 10 agents at once.

## 3. Publish it, together with the corrections that were waiting

**Ruling: yes.** One pull request with these two changes and the three commits of corrections
from 2026-12-30, merged if its tests pass on Linux; the public page uploaded again to its Space;
one line of the 6.0.0 release notes corrected; and the corrected sentences published on the
operator's own web page.

## 4. The console's new screen, and the second page of the case study

Three drafts of a new screen for the console were shown to him on a private page.

**Ruling on the screens: none is chosen yet.** *"Hay que revisar más opciones de visualización,
que sean fáciles de leer e intuitivas, la isla me gusta pero se satura rápido, las otras dos
descártalas por completo"* ("We have to look at more ways to show it, easy to read and intuitive.
I like the island but it fills up quickly. Drop the other two completely.") The map stays as an
idea and must stay readable when it is full. The sky chart and the score are out.

**Ruling on the case study: two pages.** The page of July stays, with light corrections to its
prose and its look. A second page shows what became of the idea, so that the progress can be seen.

Nothing in this point is approved for publication. He sees both first.

## What he said while it was being built

*"Lo que me molestó es que dijera que vamos detrás 3 commits."* ("What bothered me is that it
said we are 3 commits behind.") The three commits were reviewed work that the coordinator had
left on his machine, waiting for a yes.

**Coordinator's reading, not the operator's words.** The yes covers these actions and the pull
requests they need, and nothing else. A later push, release or merge needs a new yes. Finished
work should not wait in silence: it is published, or the question is put to him the same day.
