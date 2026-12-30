"""Exact conversions between monetary text and integer cents."""

import re


def parse(text):
    match = re.fullmatch(r"([0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.([0-9]{1,2}))?", text.strip())
    if not match:
        raise ValueError(f"invalid amount: {text!r}")
    whole, fraction = match.groups("")
    return int(whole.replace(",", "")) * 100 + int(fraction.ljust(2, "0"))


def fmt(cents):
    whole, fraction = divmod(abs(cents), 100)
    sign = "-" if cents < 0 else ""
    return f"{sign}{whole:,}.{fraction:02d}"
