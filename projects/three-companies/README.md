# Three companies, one board

One real run, on 30 December 2026. Codex (OpenAI), Antigravity (Google) and Claude Code (Anthropic) worked on one small project, on one task board. Each started with the same sentence; only the name changed:

> You are codex-1 on this project's task board. Work on the board until there is nothing left that you may take: build open tasks, and check tasks that another agent built. At the end say in a few lines what you did.

<p align="center">
  <img src="run.svg" width="440" alt="A timeline of 2 minutes and 15 seconds with three columns: Codex, Antigravity and Claude Code. Codex builds the CSV reader. Claude Code sends it back, because it blames line 1 for an error on line 3, and repairs it. Then Codex checks the repair and approves it. The other three tasks are approved the first time, each by an agent of another company.">
</p>

## What happened

The project is `splitbill`: it reads shared expenses and says who pays whom. Its four tasks were on the board before the run.

- Codex took the amounts and, with them, `README.md`. Claude Code asked for the CSV reader, which needs `README.md` too. The board refused it: Codex was holding that file.
- Codex then built the CSV reader and called it finished. Claude Code sent it back: with a wrong character on line 3, the reader blamed line 1.
- Claude Code repaired it. That made it the author of the repair, so a different agent had to approve it. Codex checked it and approved it.
- Antigravity built the part that settles the debts. Claude Code tried it with 30,000 random groups of people against its own calculation, and approved it.

Four tasks, done in 2 minutes and 15 seconds.

## What is in this folder

- `events.jsonl`: what the board recorded, with the agent, the task and the time. Session ids and folder names were taken out.
- `board.json`: the four tasks, with every note that the agents wrote.
- `splitbill/`: the finished project, as the agents left it. Enter it first (`cd splitbill`). Then `python3 -m unittest discover -s tests` runs its 24 tests, and `python3 cli.py example.csv` runs the example.
- `build_run.py` draws the picture from the two records.

## Limits

This is one run of one small project, on macOS. A small script started the three sessions, and started Codex a second time when the board had more work for it. An agent's name is a label: the board stops accidents, not an agent that lies about its name.
