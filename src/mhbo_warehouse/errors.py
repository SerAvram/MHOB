"""Controlled input and computational-limit failures."""


class ModelError(ValueError):
    """Malformed input; different from a well-formed but inadmissible plan."""


class LimitReached(RuntimeError):
    """A validation result is unknown because its budget was exhausted."""
