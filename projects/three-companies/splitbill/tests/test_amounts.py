import unittest

from amounts import fmt, parse


class AmountTests(unittest.TestCase):
    def test_parse(self):
        for text, expected in [("1,234.5", 123450), ("1234.50", 123450), (" 12 ", 1200)]:
            self.assertEqual(parse(text), expected)

    def test_invalid(self):
        for text in ["-1", "1.234", "abc", "", "12,34", "1.", "+1", "1e3"]:
            with self.subTest(text=text), self.assertRaises(ValueError) as error:
                parse(text)
            self.assertIn(repr(text), str(error.exception))

    def test_format(self):
        self.assertEqual(fmt(123450), "1,234.50")
        for cents in [0, 1, 99, 100, 9007199254740993]:
            self.assertEqual(parse(fmt(cents)), cents)
