"""Frozen records reject mutable nested containers at construction."""

from dataclasses import fields
from mhbo_warehouse.errors import ModelError


class ImmutableRecord:
    __slots__ = ()

    def __post_init__(self):
        def check(value):
            if isinstance(value, (list, dict, set, bytearray)):
                raise ModelError("Use immutable tuples in domain records")
            if isinstance(value, tuple):
                for item in value:
                    check(item)

        for field in fields(self):
            check(getattr(self, field.name))
