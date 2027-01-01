"""The agents-at-the-same-time rule says the same thing everywhere.

state.json holds two numbers: limits.max_parallel_workers (the normal number)
and limits.max_parallel_workers_heavy (when the user asks for heavy use).
Every live text that agents read must carry both, and none may still say 3.
Dated records (plan, audits, old rulings) are history and are not checked.
"""
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

TEXTS = [
    "USAGE.md",
    ".claude/agents/orchestration-planner.md",
    "AGENTS.md",
    "skills/harness-orchestrate/SKILL.md",
    ".agents/skills/harness-orchestrate/SKILL.md",
    ".agents/workflows/work-frontier.md",
    ".gemini/commands/harness/orchestrate.toml",
]

# A line that ties the number 3 to agents running together.
OLD_THREE = re.compile(
    r"\b(3|three)\b (max )?(parallel|agents|workers)"
    r"|(at the same time|at once)[^.\n]{0,40}\b(3|three)\b",
    re.I,
)


def limits():
    state = json.loads((ROOT / ".harness" / "state.json").read_text())["limits"]
    return state["max_parallel_workers"], state["max_parallel_workers_heavy"]


# Every place a text states a number, by the words around it.
NORMAL_CTX = [r"max_parallel_workers` \((\d+)", r"(\d+) agents at the same time"]
HEAVY_CTX = [r"max_parallel_workers_heavy` \((\d+)", r"up to (\d+)"]
ABOVE_CTX = [r"above (\d+)"]


def stated(text, contexts):
    return [int(m) for c in contexts for m in re.findall(c, text, re.I)]


class ParallelLimitTests(unittest.TestCase):
    def test_state_numbers_are_the_ruling(self):
        self.assertEqual(limits(), (4, 15))

    def test_every_text_carries_both_numbers(self):
        normal, heavy = limits()
        for rel in TEXTS:
            text = (ROOT / rel).read_text()
            for name, ctx, want in (
                ("normal", NORMAL_CTX, normal),
                ("heavy", HEAVY_CTX, heavy),
                ("above", ABOVE_CTX, heavy),
            ):
                got = stated(text, ctx)
                self.assertTrue(got, "%s does not state the %s number" % (rel, name))
                self.assertEqual(set(got), {want}, "%s states %s, want %d" % (rel, got, want))

    def test_no_live_text_says_without_asking_again(self):
        for rel in TEXTS:
            self.assertNotIn("without asking again", (ROOT / rel).read_text(), rel)

    def test_planner_names_both_keys(self):
        text = (ROOT / ".claude/agents/orchestration-planner.md").read_text()
        self.assertIn("limits.max_parallel_workers_heavy", text)
        self.assertIn("limits.max_parallel_workers", text)

    def test_no_text_still_says_three(self):
        for rel in TEXTS:
            for n, line in enumerate((ROOT / rel).read_text().splitlines(), 1):
                self.assertIsNone(OLD_THREE.search(line), "%s:%d says 3: %s" % (rel, n, line))

    def test_codex_ceiling_allows_heavy_plus_coordinator(self):
        normal, heavy = limits()
        text = (ROOT / ".codex/config.toml").read_text()
        m = re.search(r"^max_threads\s*=\s*(\d+)", text, re.M)
        self.assertEqual(int(m.group(1)), heavy + 1)

    def test_orchestration_cites_a_record_that_supersedes_pr_041(self):
        line = (ROOT / "ORCHESTRATION.md").read_text().splitlines()[101]
        self.assertIn("Bounded everything", line)
        ids = re.findall(r"PR-\d+", line)
        self.assertNotIn("PR-041", ids)
        self.assertTrue(ids)
        rec = json.loads((ROOT / ".harness" / "precedents" / (ids[0] + ".json")).read_text())
        self.assertEqual(rec["relations"][0]["target"], "PR-041")
        self.assertEqual(rec["relations"][0]["type"], "supersedes")


if __name__ == "__main__":
    unittest.main()
