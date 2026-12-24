import re
from decimal import Decimal, DecimalException
from itertools import zip_longest

DECIMAL = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
TOKEN = re.compile(r"\S+")
TOLERANCE = Decimal("1e-6")


def decimal_token(token):
    return "." in token and DECIMAL.fullmatch(token) is not None


def token_matches(actual, expected):
    if actual == expected:
        return True
    if not decimal_token(expected) or not DECIMAL.fullmatch(actual):
        return False
    try:
        want = Decimal(expected)
        return abs(Decimal(actual) - want) <= TOLERANCE * max(1, abs(want))
    except DecimalException:
        return False


def compare_output(actual, expected):
    pairs = zip_longest(TOKEN.finditer(actual), TOKEN.finditer(expected))
    return all(a is not None and b is not None and token_matches(a[0], b[0]) for a, b in pairs)
