"""Unit tests for settle.py."""

import random
import unittest

from settle import balances, payments


class TestBalances(unittest.TestCase):
    def test_empty_rows(self) -> None:
        self.assertEqual(balances([]), {})

    def test_even_split_with_payer_included(self) -> None:
        rows = [("Ana", 1000, ["Ana", "Luis"])]
        result = balances(rows)
        self.assertEqual(result, {"Ana": 500, "Luis": -500})
        self.assertEqual(sum(result.values()), 0)

    def test_even_split_with_payer_excluded(self) -> None:
        rows = [("Ana", 900, ["Luis", "Marta", "Pedro"])]
        result = balances(rows)
        self.assertEqual(result, {"Ana": 900, "Luis": -300, "Marta": -300, "Pedro": -300})
        self.assertEqual(sum(result.values()), 0)

    def test_uneven_split_remainder_given_in_name_order(self) -> None:
        # 100 / 3 -> 34, 33, 33 in order of names
        rows = [("Ana", 100, ["Bob", "Cara", "Dan"])]
        result = balances(rows)
        self.assertEqual(result, {"Ana": 100, "Bob": -34, "Cara": -33, "Dan": -33})
        self.assertEqual(sum(result.values()), 0)

        # 101 / 3 -> 34, 34, 33 in order of names
        rows2 = [("Ana", 101, ["Dan", "Cara", "Bob"])]
        result2 = balances(rows2)
        self.assertEqual(result2, {"Ana": 101, "Dan": -34, "Cara": -34, "Bob": -33})
        self.assertEqual(sum(result2.values()), 0)

    def test_uneven_split_payer_in_shared_by_order_matters(self) -> None:
        # Ana first gets the extra cent -> share 34 -> +100 - 34 = +66
        r1 = balances([("Ana", 100, ["Ana", "Bob", "Cara"])])
        self.assertEqual(r1, {"Ana": 66, "Bob": -33, "Cara": -33})

        # Bob first gets the extra cent -> Ana share 33 -> +100 - 33 = +67
        r2 = balances([("Ana", 100, ["Bob", "Ana", "Cara"])])
        self.assertEqual(r2, {"Ana": 67, "Bob": -34, "Cara": -33})

    def test_multiple_rows_accumulate_to_zero_sum(self) -> None:
        rows = [
            ("Ana", 1000, ["Ana", "Luis", "Marta"]),  # 334, 333, 333
            ("Luis", 500, ["Ana", "Luis"]),          # 250, 250
            ("Marta", 701, ["Luis", "Marta", "Ana"]),  # 234, 234, 233
        ]
        result = balances(rows)
        self.assertEqual(
            result,
            {
                "Ana": 1000 - 334 - 250 - 233,
                "Luis": -333 + 500 - 250 - 234,
                "Marta": -333 + 701 - 234,
            },
        )
        self.assertEqual(sum(result.values()), 0)

    def test_zero_amount_and_self_only_expense(self) -> None:
        self.assertEqual(balances([("Ana", 0, ["Ana", "Luis"])]), {"Ana": 0, "Luis": 0})
        self.assertEqual(balances([("Ana", 250, ["Ana"])]), {"Ana": 0})

    def test_invalid_inputs_raise_value_error(self) -> None:
        with self.assertRaises(ValueError):
            balances([("Ana", 100, [])])
        with self.assertRaises(ValueError):
            balances([("Ana", -5, ["Ana", "Luis"])])
        with self.assertRaises(ValueError):
            balances([("Ana", True, ["Ana"])])  # type: ignore[list-item]


class TestPayments(unittest.TestCase):
    def _apply(self, net: dict[str, int], transfers: list[tuple[str, str, int]]) -> dict[str, int]:
        after = dict(net)
        for debtor, creditor, cents in transfers:
            self.assertGreater(cents, 0)
            self.assertNotEqual(debtor, creditor)
            after[debtor] += cents
            after[creditor] -= cents
        return after

    def test_empty_and_already_settled(self) -> None:
        self.assertEqual(payments({}), [])
        self.assertEqual(payments({"Ana": 0, "Luis": 0}), [])

    def test_single_payment(self) -> None:
        net = {"Ana": 500, "Luis": -500}
        result = payments(net)
        self.assertEqual(result, [("Luis", "Ana", 500)])
        self.assertEqual(self._apply(net, result), {"Ana": 0, "Luis": 0})

    def test_exact_match_reduces_payment_count(self) -> None:
        net = {"A": -500, "B": 500, "C": -300, "D": 300}
        result = payments(net)
        self.assertEqual(result, [("A", "B", 500), ("C", "D", 300)])
        self.assertEqual(len(result), 2)
        self.assertEqual(self._apply(net, result), {"A": 0, "B": 0, "C": 0, "D": 0})

    def test_does_not_mutate_input(self) -> None:
        net = {"Ana": 400, "Luis": -150, "Marta": -250}
        snapshot = dict(net)
        _ = payments(net)
        self.assertEqual(net, snapshot)

    def test_non_zero_sum_raises_value_error(self) -> None:
        with self.assertRaises(ValueError):
            payments({"Ana": 100, "Luis": -99})

    def test_randomized_property_at_most_n_minus_1_and_zeros_all(self) -> None:
        rng = random.Random(42)
        names = [f"P{i}" for i in range(12)]
        for _ in range(100):
            k = rng.randint(2, len(names))
            subset = names[:k]
            rows = [
                (
                    rng.choice(subset),
                    rng.randint(0, 10000),
                    rng.sample(subset, rng.randint(1, k)),
                )
                for _ in range(rng.randint(1, 15))
            ]
            net = balances(rows)
            self.assertEqual(sum(net.values()), 0)

            transfers = payments(net)
            non_zero = sum(1 for v in net.values() if v != 0)
            max_allowed = max(0, non_zero - 1)
            self.assertLessEqual(len(transfers), max_allowed)

            settled = self._apply(net, transfers)
            self.assertTrue(all(v == 0 for v in settled.values()))


if __name__ == "__main__":
    unittest.main()
