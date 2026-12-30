"""Rounding to whole numbers that is not misled by the last digit (template).

After many payments a firm may hold 8.999999999999998 instead of 9. Python's
own ``floor`` would give 8, and the firm would hire one worker too few.
"""
import math


def _near(value):
    nearest = round(value)
    return nearest if abs(value - nearest) <= 1e-9 * max(1, abs(value)) else None


def floor(value):
    near = _near(value)
    return math.floor(value) if near is None else near


def ceil(value):
    near = _near(value)
    return math.ceil(value) if near is None else near
