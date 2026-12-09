"""Strict versioned JSON codec. Only known dataclasses; no pickle or dynamic imports."""

from dataclasses import fields, is_dataclass, MISSING
from decimal import Decimal
from enum import Enum
from fractions import Fraction
from types import UnionType
from typing import get_args, get_origin, get_type_hints
from pathlib import Path
import json
from mhbo_warehouse.errors import ModelError
from mhbo_warehouse.motion.timebase import decimal
from mhbo_warehouse.domain.snapshots import PlanningSnapshot
from mhbo_warehouse.domain.plans import FleetTemporalPlan


def decode(data, annotation, path="root"):
    origin, args = get_origin(annotation), get_args(annotation)
    if origin is UnionType:
        if data is None and type(None) in args:
            return None
        for option in args:
            if option is type(None):
                continue
            try:
                return decode(data, option, path)
            except ModelError:
                pass
        raise ModelError(f"{path}: no matching union type")
    if origin is tuple:
        if not isinstance(data, (list, tuple)):
            raise ModelError(f"{path}: expected array")
        if len(args) == 2 and args[1] is Ellipsis:
            return tuple(decode(x, args[0], f"{path}[{i}]") for i, x in enumerate(data))
        if len(data) != len(args):
            raise ModelError(f"{path}: wrong tuple length")
        return tuple(
            decode(x, t, f"{path}[{i}]") for i, (x, t) in enumerate(zip(data, args))
        )
    if annotation is Decimal:
        return decimal(data)
    if isinstance(annotation, type) and issubclass(annotation, Enum):
        try:
            return annotation(data)
        except (ValueError, TypeError) as exc:
            raise ModelError(f"{path}: invalid enumeration") from exc
    if isinstance(annotation, type) and is_dataclass(annotation):
        if not isinstance(data, dict):
            raise ModelError(f"{path}: expected object")
        hints = get_type_hints(annotation)
        names = {f.name for f in fields(annotation)}
        if data.keys() - names:
            raise ModelError(f"{path}: unknown fields {sorted(data.keys() - names)}")
        values = {k: decode(v, hints[k], f"{path}.{k}") for k, v in data.items()}
        for f in fields(annotation):
            if (
                f.name not in values
                and f.default is MISSING
                and f.default_factory is MISSING
            ):
                raise ModelError(f"{path}: missing {f.name}")
        try:
            return annotation(**values)
        except (ValueError, TypeError) as exc:
            raise ModelError(f"{path}: {exc}") from exc
    if type(data) is not annotation:
        raise ModelError(f"{path}: expected {annotation.__name__}")
    return data


def encode(value):
    if is_dataclass(value):
        return {f.name: encode(getattr(value, f.name)) for f in fields(value)}
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, Fraction):
        return {"numerator": value.numerator, "denominator": value.denominator}
    if isinstance(value, (tuple, list)):
        return [encode(x) for x in value]
    if isinstance(value, dict):
        return {k: encode(v) for k, v in value.items()}
    return value


def check_types(value, annotation, budget, path="root"):
    """Reject mutable/ill-typed direct Python inputs as well as malformed JSON."""
    budget.consume()
    origin, args = get_origin(annotation), get_args(annotation)
    if origin is UnionType:
        if value is None and type(None) in args:
            return
        options = [t for t in args if t is not type(None)]
        # All core optional unions have exactly one non-None member.
        if len(options) == 1:
            return check_types(value, options[0], budget, path)
        raise ModelError(f"{path}: unsupported union")
    if origin is tuple:
        if type(value) is not tuple:
            raise ModelError(f"{path}: immutable tuple required")
        if len(args) == 2 and args[1] is Ellipsis:
            for i, item in enumerate(value):
                check_types(item, args[0], budget, f"{path}[{i}]")
        else:
            if len(value) != len(args):
                raise ModelError(f"{path}: wrong tuple length")
            for i, (item, t) in enumerate(zip(value, args)):
                check_types(item, t, budget, f"{path}[{i}]")
        return
    if type(value) is not annotation:
        raise ModelError(f"{path}: expected {annotation.__name__}")
    if annotation is Decimal and not value.is_finite():
        raise ModelError(f"{path}: non-finite decimal")
    if is_dataclass(value):
        hints = get_type_hints(type(value))
        for f in fields(value):
            check_types(
                getattr(value, f.name), hints[f.name], budget, f"{path}.{f.name}"
            )


def _read(path: str | Path, kind: str, cls):
    try:
        text = Path(path).read_text(encoding="utf-8")

        def pairs(items):
            result = {}
            for k, v in items:
                if k in result:
                    raise ModelError(f"Duplicate JSON key {k}")
                result[k] = v
            return result

        data = json.loads(text, object_pairs_hook=pairs)
        if (
            not isinstance(data, dict)
            or set(data) != {"schema_version", kind}
            or type(data["schema_version"]) is not int
            or data["schema_version"] != 1
        ):
            raise ModelError("Expected schema_version=1 and one payload")
        return decode(data[kind], cls)
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ModelError(str(exc)) from exc


def load_snapshot(path: str | Path) -> PlanningSnapshot:
    return _read(path, "snapshot", PlanningSnapshot)


def load_plan(path: str | Path) -> FleetTemporalPlan:
    return _read(path, "plan", FleetTemporalPlan)


def dump_snapshot(snapshot: PlanningSnapshot, path: str | Path):
    Path(path).write_text(
        json.dumps(
            {"schema_version": 1, "snapshot": encode(snapshot)},
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )


def dump_plan(plan: FleetTemporalPlan, path: str | Path):
    Path(path).write_text(
        json.dumps(
            {"schema_version": 1, "plan": encode(plan)}, ensure_ascii=False, indent=2
        )
        + "\n",
        encoding="utf-8",
    )
