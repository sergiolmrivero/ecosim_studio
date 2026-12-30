"""Base class of the equations (template).

An equation is a function of its arguments only: no access to agents or to the
model, no random numbers, no change of its arguments.
"""


class Equations:
    """Equations of the model; one subclass for each owner."""
