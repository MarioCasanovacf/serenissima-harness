# Attic

Tools that no longer run. Nothing here is deleted; it only left `.harness/bin`.
Entry rule: no recorded run in 60 days AND no file names it. Only these files do not count as
naming, because they are state and history, not specifications:
- everything under `tasks/` and `logs/` in the harness root;
- `blackboard.json`, `plan.md` and `state.json` directly in the harness root (not elsewhere).
Specifications, rulings, precedents, design files and dated files all hold a tool.
A tool that a hook command of `.claude/settings.json` or `.codex/hooks.json` runs is in use.
(`close_checks.py wave-close` section 3 lists the candidates under MOVABLE.)
To bring one back: `git mv .harness/attic/<tool>.py .harness/bin/<tool>.py`.
