"""M0 artifact boundary: unique run ID + atomic plan/report + durable status sidecar."""

from dataclasses import replace
import json
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import monotonic
from uuid import uuid4
import math
from mhbo_warehouse.errors import ModelError, LimitReached
from mhbo_warehouse.io.schemas import load_snapshot, load_plan, encode, dump_plan
from mhbo_warehouse.io.planning import load_catalogs, dump_catalogs
from mhbo_warehouse.planning.catalogs import generate_catalogs
from mhbo_warehouse.planning.budgets import SearchBudget, SearchLimits, DecoderLimits, decoder_limits_from_args
from .config import load_config
from .mhbo import optimize_mhbo_w


def atomic_write(path, writer):
    target = Path(path)
    with NamedTemporaryFile(
        dir=target.parent, prefix=target.name + ".", suffix=".writing", delete=False
    ) as f:
        temp = Path(f.name)
    try:
        writer(temp)
        temp.replace(target)
    finally:
        temp.unlink(missing_ok=True)


def run(args):
    is_abc = args.algorithm == "D-ABC"
    if is_abc:
        from .abc_config import load_abc_config
        from .abc import optimize_dabc
    algorithm = "D-ABC" if is_abc else "M0"
    run_id = uuid4().hex
    payload = dict(
        run_id=run_id,
        algorithm=algorithm,
        status="INVALID_INPUT",
        output_written=False,
        output_plan_id=None,
        execution_checked=False,
    )
    budget = None
    decoder_limits = DecoderLimits()
    config = None
    safe_paths = False
    sidecar = Path(args.output + ".status.json")
    try:
        outputs = [
            Path(x).resolve()
            for x in (args.output, str(sidecar), args.report, args.catalogs_output)
            if x
        ]
        inputs = [
            Path(x).resolve()
            for x in (
                args.scenario,
                args.catalogs_input,
                args.genotype,
                args.config,
                args.incumbent,
            )
            if x
        ]
        if len(set(outputs)) != len(outputs) or set(outputs) & set(inputs):
            raise ModelError("Output, status, report and input paths must be distinct")
        safe_paths = True
        # Overwrite status at start, never let a previous SUCCESS describe this run.
        atomic_write(
            sidecar,
            lambda p: p.write_text(
                json.dumps({**payload, "status": "RUNNING"}), encoding="utf-8"
            ),
        )
        if args.config is None or args.seed is None:
            raise ModelError(f"{algorithm} requires explicit --config and --seed")
        if args.genotype:
            raise ModelError(
                "M0 constructs its population; use --incumbent for a warm hint"
            )
        if args.deadline_seconds is not None and (
            not math.isfinite(args.deadline_seconds) or args.deadline_seconds < 0
        ):
            raise ModelError("Invalid deadline")
        if is_abc and args.incumbent:
            raise ModelError(
                "D-ABC uses canonical/random seeds; --incumbent is not supported"
            )
        config = load_abc_config(args.config) if is_abc else load_config(args.config)
        budget = SearchBudget(
            max_checks=args.max_checks,
            max_reservations=args.max_reservations,
            deadline=None
            if args.deadline_seconds is None
            else monotonic() + args.deadline_seconds,
            limits=SearchLimits(
                evals=args.max_evals,
                decodes=args.max_evals,
                labels=args.max_labels,
                live_labels=args.max_live_labels,
                alternatives=args.max_alternatives,
            ),
        )
        config.check_budget(budget)
        decoder_limits = decoder_limits_from_args(args)
        snapshot = load_snapshot(args.scenario)
        incumbent = load_plan(args.incumbent) if args.incumbent else None
        catalogs = load_catalogs(args.catalogs_input) if args.catalogs_input else None
        if catalogs is None:
            generated = generate_catalogs(snapshot, budget, args.k_max)
            if generated.catalogs is None:
                payload.update(
                    status=generated.status.value,
                    issues=encode(generated.issues),
                    termination_reason="CATALOG_GENERATION",
                )
            else:
                catalogs = generated.catalogs
        if catalogs is not None:
            result = (
                optimize_dabc(snapshot, catalogs, budget, config, args.seed, limits=decoder_limits)
                if is_abc
                else optimize_mhbo_w(
                    snapshot, catalogs, budget, config, args.seed, incumbent=incumbent, limits=decoder_limits
                )
            )
            payload.update(
                result.report(),
                catalog_id=catalogs.catalog_id,
                snapshot_fingerprint=catalogs.snapshot_fingerprint,
            )
            if result.status == "VALID" and result.plan is not None:
                artifact_plan = replace(
                    result.plan, plan_id=("dabc-" if is_abc else "m0-") + run_id
                )
                atomic_write(args.output, lambda p: dump_plan(artifact_plan, p))
                payload.update(
                    output_written=True, output_plan_id=artifact_plan.plan_id
                )
                if args.catalogs_output:
                    atomic_write(
                        args.catalogs_output, lambda p: dump_catalogs(catalogs, p)
                    )
    except (ModelError, OSError, LimitReached) as exc:
        payload.update(
            status="SEARCH_LIMIT" if isinstance(exc, LimitReached) else "INVALID_INPUT",
            issues=[dict(message=str(exc))],
            termination_reason=str(exc),
        )
    payload["counters"] = budget.report() if budget else None
    payload["config"] = encode(config) if config else None
    payload["search_limits"] = encode(budget.limits) if budget else None
    payload["decoder_limits"] = encode(decoder_limits)
    payload["technical_limits"] = dict(
        max_checks=args.max_checks,
        max_reservations=args.max_reservations,
        deadline_seconds=args.deadline_seconds,
        k_max=args.k_max,
    )
    payload["status_file"] = str(sidecar)
    rendered = json.dumps(encode(payload), ensure_ascii=False, indent=2) + "\n"
    if safe_paths:
        try:
            atomic_write(sidecar, lambda p: p.write_text(rendered, encoding="utf-8"))
            if args.report:
                atomic_write(
                    args.report, lambda p: p.write_text(rendered, encoding="utf-8")
                )
        except OSError as exc:
            payload.update(
                status="INVALID_INPUT",
                issues=[dict(message="Artifact write: " + str(exc))],
            )
            rendered = json.dumps(encode(payload), ensure_ascii=False, indent=2) + "\n"
    print(rendered, end="")
    status = payload["status"]
    if status == "VALID":
        return 0
    if status in ("INVALID_INPUT", "INVALID_GENOTYPE", "CONTEXT_MISMATCH"):
        return 2
    if status == "SEARCH_LIMIT" or (
        "limit" in payload.get("termination_reason", "").lower()
        or "deadline" in payload.get("termination_reason", "").lower()
    ):
        return 3
    return 1
