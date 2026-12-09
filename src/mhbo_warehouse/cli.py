"""Headless JSON validator. Exit codes: 0 valid, 1 violation, 2 input, 3 budget."""

import sys
import argparse
import json
from mhbo_warehouse.errors import ModelError
from mhbo_warehouse.io.schemas import load_snapshot, load_plan, encode
from mhbo_warehouse.validation.validator import validate
from mhbo_warehouse.validation.results import ValidationBudget, ValidationStatus


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "plan":
        from mhbo_warehouse.planning.cli import main as plan_main

        return plan_main(argv[1:])
    parser = argparse.ArgumentParser(
        description="Validate a complete warehouse temporal plan (no planning)"
    )
    parser.add_argument("scenario")
    parser.add_argument("plan")
    parser.add_argument("--max-checks", type=int, default=1_000_000)
    parser.add_argument("--max-reservations", type=int, default=100_000)
    parser.add_argument("--include-reservations", action="store_true")
    args = parser.parse_args(argv)
    try:
        result = validate(
            load_snapshot(args.scenario),
            load_plan(args.plan),
            ValidationBudget(args.max_checks, args.max_reservations),
        )
        out = encode(result)
        if not args.include_reservations:
            out.pop("reservations")
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return {
            ValidationStatus.VALID: 0,
            ValidationStatus.FAILED: 1,
            ValidationStatus.INVALID_INPUT: 2,
            ValidationStatus.LIMIT: 3,
        }[result.status]
    except ModelError as exc:
        print(
            json.dumps(
                {
                    "status": "INVALID_INPUT",
                    "issues": [{"code": "INVALID_INPUT", "message": str(exc)}],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
