"""Print the payments needed to settle a shared expenses file."""

import argparse
import sys

from amounts import fmt
from ledger import read
from settle import balances, payments


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("expenses", metavar="expenses.csv")
    args = parser.parse_args()
    try:
        transfers = payments(balances(read(args.expenses)))
    except (OSError, ValueError) as error:
        print(f"splitbill: {error}", file=sys.stderr)
        return 2

    if not transfers:
        print("Nobody owes anything")
    for debtor, creditor, cents in transfers:
        print(f"{debtor} pays {creditor} {fmt(cents)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
