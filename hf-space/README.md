---
title: Serenissima Harness
colorFrom: red
colorTo: gray
sdk: static
pinned: false
license: mit
short_description: Task board for coding agents; a different one approves
tags:
- claude-code
- coding-agents
- multi-agent
- agent-orchestration
- code-review
- developer-tools
thumbnail: https://huggingface.co/spaces/MarioCasanovaCF/serenissima-harness/resolve/main/thumbnail.png
---

# Serenissima Harness

Your agent says it's done. A different agent has to agree.

Run several coding agents on one repository. A shared task board splits the work, file locks keep the agents off
each other's files, and the command refuses to let an agent approve its own work.

Made for Claude Code. Any agent that can run a command line, such as Codex or Gemini CLI, can use the same board.
Plain files and Python's standard library: no hosted service, no extra API keys.

To start, say this to your agent, inside your project:

```
Bring the harness from https://github.com/MarioCasanovacf/serenissima-harness into this project, then: <your goal>
```

It adds a `.harness` folder, a few files and three lines in your `CLAUDE.md`. Nothing of yours is overwritten. The page says how to undo it.

The page (`index.html`) is static: the figures are inline SVG drawn from real snapshots of the
harness's own state, with one small inline script for the tooltips, the stream selector and the copy
buttons, and no plotting library.

Full spec, source, and evidence trail: [github.com/MarioCasanovacf/serenissima-harness](https://github.com/MarioCasanovacf/serenissima-harness)
