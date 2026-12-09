"""Isolated prioritized decoding. No repair, genotype mutation, or live commands."""

from mhbo_warehouse.domain.plans import (
    FleetTemporalPlan,
    RobotTemporalPlan,
    ResourceOperation as O,
    OperationKind as K,
    Genotype,
)
from mhbo_warehouse.errors import ModelError, LimitReached
from mhbo_warehouse.io.schemas import check_types
from mhbo_warehouse.resources.reservations import ReservationTable
from mhbo_warehouse.validation.validator import validate
from .budgets import DecoderLimits
from .context import prepare_context, claims, fingerprint
from .catalogs import verify_catalogs
from .timing import timing
from .results import DecodeResult, Status, issue


def decode_d0(snapshot, catalogs, genotype, budget, limits=DecoderLimits()):
    try:
        budget.charge("decodes")
        with (
            budget.measure("d0"),
            budget.scope(
                labels=limits.labels,
                checks=limits.checks,
                alternatives=limits.alternatives,
            ),
        ):
            if (
                catalogs.snapshot_fingerprint != fingerprint(snapshot)
                or catalogs.catalog_version != snapshot.catalog_version
            ):
                return DecodeResult(
                    Status.CONTEXT_MISMATCH,
                    issues=issue("Stale snapshot/catalog", "CONTEXT_MISMATCH"),
                )
            c = prepare_context(snapshot, budget)
            status = verify_catalogs(c, catalogs, budget)
            if status != Status.VALID:
                return DecodeResult(
                    status, issues=issue("Catalog context mismatch", status.value)
                )
            try:
                check_types(genotype, Genotype, budget)
            except ModelError as exc:
                return DecodeResult(
                    Status.INVALID_GENOTYPE, issues=issue(str(exc), "INVALID_GENOTYPE")
                )
            if (
                genotype.robot_ids != c.active_ids
                or len(genotype.kappa) != len(c.active_ids)
                or tuple(sorted(genotype.pi)) != c.active_ids
                or any(
                    not 1 <= k <= len(catalogs.for_robot(rid))
                    for rid, k in zip(genotype.robot_ids, genotype.kappa)
                )
            ):
                return DecodeResult(
                    Status.INVALID_GENOTYPE,
                    issues=issue("Invalid kappa/pi/robot IDs", "INVALID_GENOTYPE"),
                )
            temporary = {}
            for rid in c.active_ids:
                state = c.start(rid).state
                temporary[rid] = claims(
                    snapshot,
                    rid,
                    (
                        O(
                            "temporary:" + rid,
                            K.PARK,
                            state.tick,
                            None,
                            vertex=state.vertex,
                        ),
                    ),
                    budget,
                )
            completed = []
            plans = []
            for rid in genotype.pi:
                budget.consume(0)
                # Rebuild a private view, excluding only this robot's temporary hold.
                temporary.pop(rid)
                table = ReservationTable(
                    c.permanent.reservations
                    + tuple(completed)
                    + tuple(r for other in sorted(temporary) for r in temporary[other])
                )
                k = genotype.kappa[genotype.robot_ids.index(rid)]
                result = timing(
                    c, catalogs.for_robot(rid)[k - 1], table, budget, limits
                )
                if result.status != Status.VALID:
                    return DecodeResult(
                        result.status,
                        genotype=genotype,
                        issues=result.issues,
                        failed_robot=rid,
                        blocker=result.blocker,
                        feasibility_only=not snapshot.assignments,
                    )
                plans.append(result.plan)
                prefix = next(
                    (
                        p.operations
                        for p in snapshot.locked_prefixes
                        if p.robot_id == rid
                    ),
                    (),
                )
                completed.extend(
                    claims(snapshot, rid, result.plan.operations[len(prefix) :], budget)
                )
            for r in sorted(snapshot.robots, key=lambda x: x.id):
                if r.id not in c.active_ids:
                    state = c.start(r.id).state
                    prefix = next(
                        (
                            p.operations
                            for p in snapshot.locked_prefixes
                            if p.robot_id == r.id
                        ),
                        (),
                    )
                    plans.append(
                        RobotTemporalPlan(
                            r.id,
                            prefix
                            + (
                                O(
                                    "idle-park",
                                    K.PARK,
                                    state.tick,
                                    None,
                                    vertex=r.parking,
                                ),
                            ),
                        )
                    )
            plan_id = "d0-" + fingerprint((catalogs.catalog_id, genotype))[:20]
            plan = FleetTemporalPlan(
                snapshot.id,
                snapshot.context_version,
                plan_id,
                tuple(sorted(plans, key=lambda p: p.robot_id)),
                genotype,
            )
            budget.charge("validations")
            budget.counts["full_validations"] = (
                budget.counts.get("full_validations", 0) + 1
            )
            with (
                budget.measure("validate"),
                budget.scope(checks=limits.validator_checks),
            ):
                checked = validate(snapshot, plan, budget)
            if checked.status.value != "VALID":
                return DecodeResult(
                    Status(checked.status.value),
                    genotype=genotype,
                    issues=checked.issues,
                    feasibility_only=not snapshot.assignments,
                )
            return DecodeResult(
                Status.VALID,
                plan,
                genotype,
                checked.metrics,
                feasibility_only=not snapshot.assignments,
            )
    except LimitReached as exc:
        return DecodeResult(Status.LIMIT, issues=issue(str(exc), "SEARCH_LIMIT"))
    except (ModelError, StopIteration, AttributeError) as exc:
        return DecodeResult(Status.INVALID_INPUT, issues=issue(str(exc)))
