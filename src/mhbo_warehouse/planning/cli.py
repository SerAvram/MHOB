"""Planning subcommand; the original two-positional validator remains intact."""

import argparse
import json
from pathlib import Path
from time import monotonic
from mhbo_warehouse.errors import ModelError, LimitReached
from mhbo_warehouse.io.schemas import load_snapshot, dump_plan, encode
from mhbo_warehouse.io.planning import load_catalogs, load_genotype, dump_catalogs
from .budgets import SearchBudget, SearchLimits, DecoderLimits, decoder_limits_from_args
from .baseline import canonical_genotype
from .catalogs import generate_catalogs, verify_catalogs
from .context import prepare_context
from .evaluation import evaluate
from .repair import bounded_repair
from .results import DecodeResult, Status, issue


def main(argv):
    p = argparse.ArgumentParser(
        description="Construct a full plan using B or an explicit D0 genotype"
    )
    p.add_argument("scenario")
    p.add_argument("--algorithm", choices=("B", "D0", "M0", "D-ABC"), default="B")
    p.add_argument("--output", required=True)
    p.add_argument("--catalogs-input")
    p.add_argument("--catalogs-output")
    p.add_argument("--genotype")
    p.add_argument("--report")
    p.add_argument("--k-max", type=int, default=8)
    p.add_argument("--r-max", type=int, default=8)
    p.add_argument("--max-checks", type=int, default=5_000_000)
    p.add_argument("--max-reservations", type=int, default=1_000_000)
    p.add_argument("--max-labels", type=int, default=100_000)
    p.add_argument("--max-live-labels", type=int, default=100_000)
    p.add_argument("--max-alternatives", type=int, default=1_000_000)
    p.add_argument("--max-evals", type=int, default=100)
    # Per-decoder local caps are independent of the global SearchBudget caps.
    p.add_argument("--decoder-checks", type=int)
    p.add_argument("--decoder-labels", type=int)
    p.add_argument("--decoder-alternatives", type=int)
    p.add_argument("--decoder-timing-labels", type=int)
    p.add_argument("--decoder-timing-alternatives", type=int)
    p.add_argument("--decoder-validator-checks", type=int)
    p.add_argument("--deadline-seconds", type=float)
    p.add_argument("--seed", type=int)
    p.add_argument("--config")
    p.add_argument("--incumbent")
    args = p.parse_args(argv)
    if args.algorithm in ("M0", "D-ABC"):
        from mhbo_warehouse.optimization.cli import run

        return run(args)
    budget = None
    try:
        if args.deadline_seconds is not None and (
            args.deadline_seconds < 0
            or not __import__("math").isfinite(args.deadline_seconds)
        ):
            raise ModelError("Deadline seconds must be finite and nonnegative")
        if args.r_max < 0:
            raise ModelError("r-max must be nonnegative")
        if args.algorithm == "D0" and not args.genotype:
            raise ModelError("D0 requires a contextual --genotype")
        if args.algorithm == "B" and args.genotype:
            raise ModelError("B builds its own canonical genotype")
        outputs = [
            Path(x).resolve()
            for x in (args.output, args.catalogs_output, args.report)
            if x
        ]
        inputs = [
            Path(x).resolve()
            for x in (args.scenario, args.catalogs_input, args.genotype)
            if x
        ]
        if len(set(outputs)) != len(outputs) or set(outputs) & set(inputs):
            raise ModelError("Output paths must be distinct from each other and inputs")
        decoder_limits = decoder_limits_from_args(args)
        budget = SearchBudget(
            max_checks=args.max_checks,
            max_reservations=args.max_reservations,
            deadline=None
            if args.deadline_seconds is None
            else monotonic() + args.deadline_seconds,
            limits=SearchLimits(
                evals=args.max_evals,
                labels=args.max_labels,
                live_labels=args.max_live_labels,
                alternatives=args.max_alternatives,
            ),
        )
        snapshot = load_snapshot(args.scenario)
        if args.catalogs_input:
            catalogs = load_catalogs(args.catalogs_input)
            imported_status = verify_catalogs(
                prepare_context(snapshot, budget), catalogs, budget
            )
            result = (
                None
                if imported_status == Status.VALID
                else DecodeResult(
                    imported_status,
                    issues=issue("Imported catalog is stale", imported_status.value),
                )
            )
        else:
            generated = generate_catalogs(snapshot, budget, args.k_max)
            catalogs = generated.catalogs
            result = (
                None
                if catalogs
                else DecodeResult(generated.status, issues=generated.issues)
            )
        if catalogs and result is None:
            if args.algorithm == "D0":
                request = load_genotype(args.genotype)
                if (
                    request.catalog_id != catalogs.catalog_id
                    or request.snapshot_fingerprint != catalogs.snapshot_fingerprint
                ):
                    result = DecodeResult(
                        Status.CONTEXT_MISMATCH,
                        issues=issue(
                            "Genotype request refers to another catalog",
                            "CONTEXT_MISMATCH",
                        ),
                    )
                else:
                    result = evaluate(snapshot, catalogs, request.genotype, budget, decoder_limits)
            else:
                x = canonical_genotype(snapshot, catalogs)
                result = evaluate(snapshot, catalogs, x, budget, decoder_limits)
                result = bounded_repair(
                    snapshot, catalogs, x, result, budget, args.r_max, decoder_limits
                )
        if result.status == Status.VALID:
            # Temporary sibling + replace: never publish a partial JSON plan.
            out = Path(args.output)
            temp = out.with_name(out.name + ".writing")
            try:
                dump_plan(result.plan, temp)
                temp.replace(out)
            finally:
                temp.unlink(missing_ok=True)
            if args.catalogs_output:
                dump_catalogs(catalogs, args.catalogs_output)
        payload = encode(result)
        payload.pop("plan", None)
        payload["counters"] = budget.report()
        payload["limits"] = encode(budget.limits)
        payload["decoder_limits"] = encode(decoder_limits)
        payload["algorithm"] = args.algorithm
        payload["output_written"] = result.status == Status.VALID
        payload["catalog_id"] = catalogs.catalog_id if catalogs else None
        payload["configuration"] = {
            "k_max": args.k_max,
            "r_max": args.r_max,
            "max_checks": args.max_checks,
            "max_reservations": args.max_reservations,
            "deadline_seconds": args.deadline_seconds,
            "decoder_limits": encode(decoder_limits),
        }
        rendered = json.dumps(payload, ensure_ascii=False, indent=2)
        print(rendered)
        if args.report:
            Path(args.report).write_text(rendered + "\n", encoding="utf-8")
        return (
            0
            if result.status == Status.VALID
            else 3
            if result.status == Status.LIMIT
            else 2
            if result.status
            in (Status.INVALID_INPUT, Status.INVALID_GENOTYPE, Status.CONTEXT_MISMATCH)
            else 1
        )
    except (ModelError, OSError, LimitReached) as exc:
        print(
            json.dumps(
                {
                    "status": "SEARCH_LIMIT"
                    if isinstance(exc, LimitReached)
                    else "INVALID_INPUT",
                    "issues": [
                        {
                            "code": "SEARCH_LIMIT"
                            if isinstance(exc, LimitReached)
                            else "INVALID_INPUT",
                            "message": str(exc),
                        }
                    ],
                    "counters": None if budget is None else budget.report(),
                },
                ensure_ascii=False,
            )
        )
        return 3 if isinstance(exc, LimitReached) else 2
