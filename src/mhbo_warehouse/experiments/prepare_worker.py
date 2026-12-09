"""One bounded preparation process; parent enforces a hard per-scenario timeout."""
import sys
import resource
from pathlib import Path
from time import perf_counter, monotonic
from mhbo_warehouse.scenarios import generate_scenario
from mhbo_warehouse.scenarios.geometry import validate_geometry
from mhbo_warehouse.scenarios.diagnostics import inspect_catalogs
from mhbo_warehouse.io.schemas import load_snapshot, encode
from mhbo_warehouse.io.planning import dump_catalogs
from mhbo_warehouse.planning.context import prepare_context
from mhbo_warehouse.planning.budgets import SearchBudget, SearchLimits
from mhbo_warehouse.planning.catalogs import generate_catalogs
from mhbo_warehouse.errors import ModelError, LimitReached
from .core import read_json, atomic_json


def execute(request, outdir):
    outdir=Path(outdir); report=dict(status='IN_PROGRESS',stage='generation',timings={})
    started=perf_counter(); budget=None
    def checkpoint():
        report['elapsed_seconds']=perf_counter()-started
        report['peak_rss_kib']=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        if budget: report['budget']=budget.report()
        atomic_json(outdir/'preparation.json',report)
    checkpoint()
    try:
        body=generate_scenario(**request['generator'])
        atomic_json(outdir/'scenario.json',body)
        report['timings']['generation_seconds']=perf_counter()-started
        report['stage']='structural_validation'; checkpoint()
        p=request['limits']
        budget=SearchBudget(max_checks=p['max_checks'],max_reservations=p['max_reservations'],deadline=monotonic()+p['timeout_seconds'],limits=SearchLimits(route_searches=p['route_searches'],route_expansions=p['route_expansions'],combinations=p['combinations']))
        t=perf_counter(); s=load_snapshot(outdir/'scenario.json')
        context=prepare_context(s,budget)
        validate_geometry(s,budget)
        report['timings']['structural_validation_seconds']=perf_counter()-t
        report['structural_validation_checks']=budget.checks
        catalog_start_checks=budget.checks
        report['snapshot_fingerprint']=context.fingerprint
        report['stage']='catalogs'; checkpoint(); t=perf_counter()
        result=generate_catalogs(s,budget,request['k_max'],context=context)
        report['timings']['catalog_build_seconds']=perf_counter()-t
        report['catalog_build_checks']=budget.checks-catalog_start_checks
        report['status']=result.status.value
        report['issues']=encode(result.issues)
        if result.catalogs is not None and report['status']=='VALID':
            dump_catalogs(result.catalogs,outdir/'catalog.json')
            report['catalog_id']=result.catalogs.catalog_id
            report['diagnostics']=inspect_catalogs(s,result.catalogs)
            report['diagnostics']['contention_target']=request['generator']['contention_target']
            report['diagnostics']['target_mismatch']=report['diagnostics']['observed_contention']!=request['generator']['contention_target']
        report['stage']='complete'
    except LimitReached as exc:
        report.update(status='SEARCH_LIMIT',error=str(exc))
    except (ModelError,ValueError,KeyError,TypeError,OSError) as exc:
        report.update(status='INVALID_INPUT',error=str(exc))
    checkpoint()
    return report

if __name__=='__main__':
    execute(read_json(sys.argv[1]),sys.argv[2])
