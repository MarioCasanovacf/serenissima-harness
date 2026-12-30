import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def run_cli(path):
    return subprocess.run(
        [sys.executable, "-B", "cli.py", path],
        cwd=ROOT, capture_output=True, text=True,
    )


class CommandTests(unittest.TestCase):
    def test_example(self):
        result = run_cli("example.csv")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout, (
            "Marta pays Ana 21.34\n"
            "Marta pays Luis 0.83\n"
            "Pedro pays Ana 24.16\n"
        ))
        self.assertIn(result.stdout, (ROOT / "README.md").read_text(encoding="utf-8"))

    def test_settled(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "equal.csv"
            path.write_text("payer,amount,shared_by\nA,1,B\nB,1,A\n")
            result = run_cli(path)
            self.assertEqual(result.returncode, 0)
            self.assertEqual(result.stdout, "Nobody owes anything\n")
            self.assertEqual(result.stderr, "")

    def test_missing_and_invalid_files(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bad.csv"
            for data, reason in [(None, "bad.csv"), ("payer,amount,shared_by\nA,1,B\nB,x,A", "line 3")]:
                with self.subTest(reason=reason):
                    if data:
                        path.write_text(data)
                    result = run_cli(path)
                    self.assertEqual(result.returncode, 2)
                    self.assertEqual(result.stdout, "")
                    self.assertEqual(len(result.stderr.splitlines()), 1)
                    self.assertIn(reason, result.stderr)
