import json
import subprocess
import sys
from dataclasses import replace
from mhbo_warehouse.io.schemas import dump_snapshot, load_plan
from mhbo_warehouse.io.planning import (
    dump_catalogs,
    load_catalogs,
    dump_genotype,
    load_genotype,
    GenotypeRequest,
)
from mhbo_warehouse.planning.catalogs import generate_catalogs
from mhbo_warehouse.planning.baseline import canonical_genotype
from mhbo_warehouse.planning.budgets import SearchBudget
from mhbo_warehouse.validation.validator import validate


def cli(*args):
    p = subprocess.run(
        [sys.executable, "-m", "mhbo_warehouse", *map(str, args)],
        capture_output=True,
        text=True,
    )
    return p, json.loads(p.stdout)


def test_cli_generated_plan_then_original_validator(line, tmp_path):
    scenario = tmp_path / "s.json"
    out = tmp_path / "p.json"
    cat = tmp_path / "c.json"
    report = tmp_path / "r.json"
    dump_snapshot(line, scenario)
    p, r = cli(
        "plan", scenario, "--output", out, "--catalogs-output", cat, "--report", report
    )
    assert p.returncode == 0 and r["status"] == "VALID"
    assert r["counters"]["counts"]["evals"] == 1
    assert json.loads(report.read_text()) == r and load_catalogs(cat)
    p, r = cli(scenario, out)
    assert p.returncode == 0 and r["status"] == "VALID"


def test_catalog_genotype_round_trip_and_cli_d0(line, tmp_path):
    scenario = tmp_path / "s.json"
    cat = tmp_path / "c.json"
    gx = tmp_path / "x.json"
    out = tmp_path / "p.json"
    dump_snapshot(line, scenario)
    cats = generate_catalogs(line, SearchBudget()).catalogs
    x = GenotypeRequest(
        cats.snapshot_fingerprint, cats.catalog_id, canonical_genotype(line, cats)
    )
    dump_catalogs(cats, cat)
    dump_genotype(x, gx)
    assert load_catalogs(cat) == cats and load_genotype(gx) == x
    p, r = cli(
        "plan",
        scenario,
        "--algorithm",
        "D0",
        "--catalogs-input",
        cat,
        "--genotype",
        gx,
        "--output",
        out,
    )
    assert p.returncode == 0 and validate(line, load_plan(out)).status.value == "VALID"
    dump_genotype(replace(x, catalog_id="stale"), gx)
    out.unlink()
    p, r = cli(
        "plan",
        scenario,
        "--algorithm",
        "D0",
        "--catalogs-input",
        cat,
        "--genotype",
        gx,
        "--output",
        out,
    )
    assert p.returncode == 2 and r["status"] == "CONTEXT_MISMATCH" and not out.exists()


def test_cli_budget_failure_does_not_write(line, tmp_path):
    scenario = tmp_path / "s.json"
    out = tmp_path / "p.json"
    dump_snapshot(line, scenario)
    p, r = cli("plan", scenario, "--output", out, "--max-evals", "0")
    assert p.returncode == 3 and r["status"] == "SEARCH_LIMIT" and not out.exists()


def test_cli_failure_does_not_overwrite_existing_result(line, tmp_path):
    scenario = tmp_path / "s.json"
    out = tmp_path / "p.json"
    dump_snapshot(line, scenario)
    out.write_text("old valid artifact")
    p, r = cli("plan", scenario, "--output", out, "--max-evals", "0")
    assert (
        p.returncode == 3
        and not r["output_written"]
        and out.read_text() == "old valid artifact"
    )


def test_cli_rejects_aliasing_input_output(line, tmp_path):
    scenario = tmp_path / "s.json"
    dump_snapshot(line, scenario)
    before = scenario.read_bytes()
    p, r = cli("plan", scenario, "--output", scenario)
    assert p.returncode == 2 and scenario.read_bytes() == before


def test_cli_missing_input(tmp_path):
    p, r = cli("plan", tmp_path / "missing.json", "--output", tmp_path / "plan.json")
    assert p.returncode == 2 and r["status"] == "INVALID_INPUT"


def test_cli_unknown_robot_in_imported_catalog_is_controlled(line, tmp_path):
    scenario = tmp_path / "s.json"
    cat = tmp_path / "c.json"
    out = tmp_path / "p.json"
    dump_snapshot(line, scenario)
    cats = generate_catalogs(line, SearchBudget()).catalogs
    dump_catalogs(
        replace(cats, robots=(replace(cats.robots[0], robot_id="absent"),)), cat
    )
    p, r = cli("plan", scenario, "--catalogs-input", cat, "--output", out)
    assert p.returncode == 2 and r["status"] == "INVALID_INPUT" and not out.exists()
