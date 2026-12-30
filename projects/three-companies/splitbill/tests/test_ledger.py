import tempfile
import unittest
from pathlib import Path

from ledger import read


HEADER = "payer,amount,shared_by\n"


class LedgerTests(unittest.TestCase):
    def load(self, text):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "expenses.csv"
            path.write_text(text, encoding="utf-8")
            return read(path)

    def test_shares(self):
        rows = self.load(HEADER + 'Ana,"1,234.50",Ana; Luis\nLuis,0.01,Ana')
        self.assertEqual(rows, [("Ana", 123450, ["Ana", "Luis"]), ("Luis", 1, ["Ana"])])

    def test_header(self):
        with self.assertRaisesRegex(ValueError, "line 1: .*header"):
            self.load("payer,amount\n")
        self.assertEqual(self.load(HEADER), [])

    def test_not_utf8(self):
        for end in [b"\n", b"\r\n"]:
            with self.subTest(end=end), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "expenses.csv"
                path.write_bytes(end.join([b"\xef\xbb\xbfpayer,amount,shared_by", b"A,1,B", b"Jos\xe9,2,A"]))
                with self.assertRaisesRegex(ValueError, "line 3: not valid UTF-8"):
                    read(path)

    def test_bad_rows(self):
        for row, reason in [("A,1", "fields"), (",1,A", "payer"), ("A,1,A;", "shared_by"),
                            ("A,1.001,B", "amount"), ('A,1,"B', "unexpected")]:
            with self.subTest(row=row), self.assertRaisesRegex(ValueError, f"line 3: .*{reason}"):
                self.load(HEADER + "A,1,B\n" + row)
