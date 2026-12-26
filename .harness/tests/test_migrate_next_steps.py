"""migrate_project.py closes with the size-first next steps (and not on --dry-run)."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / ".harness" / "bin" / "migrate_project.py"


def migrate(target, *flags):
    return subprocess.run([sys.executable, str(SCRIPT), str(target), *flags],
                          capture_output=True, text=True)


class MigrateNextSteps(unittest.TestCase):
    def test_section_9_named_before_board(self):
        with tempfile.TemporaryDirectory() as d:
            r = migrate(d)
            self.assertEqual(r.returncode, 0, r.stderr)
            out = r.stdout
            self.assertIn("Next steps:", out)
            tail = out[out.index("Next steps:"):]
            self.assertIn("Work in " + str(Path(d).resolve()), tail)
            self.assertIn("section 9 (Size first)", tail)
            self.assertLess(tail.index("section 9"), tail.index("board"))

    def test_no_board_path_present(self):
        with tempfile.TemporaryDirectory() as d:
            tail = migrate(d).stdout
            self.assertIn("do it now, with no board and no plan", tail)
            self.assertIn("one closing check by a different agent", tail)
            self.assertNotIn("protected_paths", tail)
            self.assertIn("Reopen it there before board work.", tail)

    def test_dry_run_does_not_print_it(self):
        with tempfile.TemporaryDirectory() as d:
            r = migrate(d, "--dry-run")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertNotIn("Next steps:", r.stdout)
            self.assertNotIn("Size first", r.stdout)


if __name__ == "__main__":
    unittest.main()
