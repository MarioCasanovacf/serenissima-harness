"""Compute net balances and minimal-count settlement payments in whole cents."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence


def _validate_int_cents(value: int, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{label} must be an integer number of cents, got {value!r}")
    return value


def balances(rows: Iterable[tuple[str, int, Sequence[str]]]) -> dict[str, int]:
    """Return {name: cents} net balances from (payer, cents, [names]) rows.

    A positive balance means the person is owed money; a negative balance means
    the person owes money. Remainder cents from uneven division are assigned one
    by one in the order of ``names``, so ``sum(result.values()) == 0`` always.
    """
    net: dict[str, int] = {}
    for idx, (payer, cents, names) in enumerate(rows, start=1):
        amount = _validate_int_cents(cents, f"row {idx} amount")
        if amount < 0:
            raise ValueError(f"row {idx} amount must be non-negative, got {amount}")
        participants = list(names)
        if not participants:
            raise ValueError(f"row {idx} has no participants in shared_by")

        net.setdefault(payer, 0)
        net[payer] += amount

        base, rem = divmod(amount, len(participants))
        for pos, name in enumerate(participants):
            share = base + (1 if pos < rem else 0)
            net.setdefault(name, 0)
            net[name] -= share

    return net


def payments(net_balances: Mapping[str, int]) -> list[tuple[str, str, int]]:
    """Return a list of (debtor, creditor, cents) settling all balances to 0.

    Produces at most ``n - 1`` payments (where ``n`` is the number of people
    with non-zero balance, or 0 payments when everyone is already settled).
    """
    debtors: dict[str, int] = {}
    creditors: dict[str, int] = {}
    total = 0

    for name, raw in net_balances.items():
        amount = _validate_int_cents(raw, f"balance for {name!r}")
        total += amount
        if amount < 0:
            debtors[name] = -amount
        elif amount > 0:
            creditors[name] = amount

    if total != 0:
        raise ValueError(f"balances must sum to 0, got {total}")

    result: list[tuple[str, str, int]] = []

    while debtors and creditors:
        # Prefer exact matches (eliminates two participants in one payment),
        # choosing the largest amount first and breaking ties by name.
        exact_pair: tuple[int, str, str] | None = None
        creditors_by_amount: dict[int, list[str]] = {}
        for cname, camt in creditors.items():
            creditors_by_amount.setdefault(camt, []).append(cname)

        for dname, damt in sorted(debtors.items(), key=lambda kv: (-kv[1], kv[0])):
            matches = creditors_by_amount.get(damt)
            if matches:
                cname = min(matches)
                exact_pair = (damt, dname, cname)
                break

        if exact_pair is not None:
            amt, dname, cname = exact_pair
            result.append((dname, cname, amt))
            del debtors[dname]
            del creditors[cname]
            continue

        # Otherwise pair largest debtor with largest creditor (deterministic tie-break).
        dname, damt = min(debtors.items(), key=lambda kv: (-kv[1], kv[0]))
        cname, camt = min(creditors.items(), key=lambda kv: (-kv[1], kv[0]))
        amt = min(damt, camt)
        result.append((dname, cname, amt))

        if damt == amt:
            del debtors[dname]
        else:
            debtors[dname] = damt - amt

        if camt == amt:
            del creditors[cname]
        else:
            creditors[cname] = camt - amt

    result.sort(key=lambda item: (item[0], item[1]))
    return result
