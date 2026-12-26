"""migrate_project.py carries the live-lane skill like harness-status."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / ".harness" / "bin" / "migrate_project.py"
SRC = ROOT / ".claude" / "skills" / "live-lane" / "SKILL.md"
REL = Path(".claude") / "skills" / "live-lane" / "SKILL.md"


def migrate(target, *flags):
    return subprocess.run([sys.executable, str(SCRIPT), str(target), *flags],
                          capture_output=True, text=True)


class MigrateLiveLane(unittest.TestCase):
    def test_creates_skill_equal_to_source(self):
        with tempfile.TemporaryDirectory() as d:
            r = migrate(d)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual((Path(d) / REL).read_bytes(), SRC.read_bytes())

    def test_existing_different_file_kept_unless_force(self):
        with tempfile.TemporaryDirectory() as d:
            dst = Path(d) / REL
            dst.parent.mkdir(parents=True)
            dst.write_text("target-owned\n")
            r = migrate(d)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("SKIP-EXISTS", r.stdout)
            self.assertEqual(dst.read_text(), "target-owned\n")
            # A second run over the migrated target refuses without --force.
            r2 = migrate(d)
            self.assertNotEqual(r2.returncode, 0)
            self.assertEqual(dst.read_text(), "target-owned\n")
            # --force backs the file up by rename, then copies the source.
            r3 = migrate(d, "--force")
            self.assertEqual(r3.returncode, 0, r3.stderr)
            self.assertEqual(dst.read_bytes(), SRC.read_bytes())
            self.assertEqual(dst.with_name("SKILL.md.bak-1").read_text(), "target-owned\n")

    def test_dry_run_writes_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            r = migrate(d, "--dry-run")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("live-lane", r.stdout)
            self.assertEqual(list(Path(d).iterdir()), [])


if __name__ == "__main__":
    unittest.main()
