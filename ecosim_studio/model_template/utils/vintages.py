"""Loans and machines from past periods, when a run starts (template)."""


def vintages(total, duration, growth=0.0):
    """Split a stock into what was borrowed or bought in each past period.

    In every period the same real amount was added, prices grew at the rate
    ``growth``, and each addition is written off in ``duration`` equal parts.
    Returns [(age, original amount, amount still outstanding)], the newest
    first; the outstanding amounts add up to ``total``.
    Caiani et al. (2016), equations A.41 to A.43.
    """
    if duration < 1:
        raise ValueError('The duration must be at least one period')
    left = [(duration - age) / duration for age in range(duration)]
    size = [(1 + growth) ** -age for age in range(duration)]
    newest = total / sum(a * b for a, b in zip(left, size))
    return [(age, newest * size[age], newest * size[age] * left[age]) for age in range(duration)]
