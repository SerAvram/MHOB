import json
from pathlib import Path
import subprocess
import sys
import pytest
from mhbo_warehouse.io.schemas import dump_snapshot, load_plan, encode
from mhbo_warehouse.validation.validator import validate
from mhbo_warehouse.optimization.abc_config import load_abc_config
from mhbo_warehouse.errors import ModelError
from .conftest import config


def cli(tmp_path, tiny, extra=(), cfg=None):
    source = tmp_path / "scenario.json"
    settings = tmp_path / "dabc.json"
    dump_snapshot(tiny, source)
    settings.write_text(json.dumps(encode(cfg or config())))
    out = tmp_path / "plan.json"
    report = tmp_path / "report.json"
    cmd = [
        sys.executable,
        "-m",
        "mhbo_warehouse",
        "plan",
        str(source),
        "--algorithm",
        "D-ABC",
        "--seed",
        "42",
        "--config",
        str(settings),
        "--output",
        str(out),
        "--report",
        str(report),
        *extra,
    ]
    r = subprocess.run(cmd, capture_output=True, text=True)
    return r, json.loads(r.stdout), out, report


def test_roundtrip_repeated_cli(tmp_path, tiny):
    a, p, out, report = cli(tmp_path, tiny)
    assert a.returncode == 0, p
    before = load_plan(out)
    assert validate(tiny, before).status == "VALID"
    assert before.plan_id == "dabc-" + p["run_id"]
    assert p["algorithm"] == "D-ABC" and p["config_id"] and p["python_version"]
    assert json.loads(report.read_text()) == json.loads(
        Path(str(out) + ".status.json").read_text()
    )
    a, q, out, _ = cli(tmp_path, tiny)
    assert a.returncode == 0 and q["run_id"] != p["run_id"]
    assert load_plan(out).robots == before.robots and q["events"] == p["events"]
    assert (
        q["search_counts"] == p["search_counts"] and q["catalog_id"] == p["catalog_id"]
    )


def test_budget_fail_stale_artifact(tmp_path, tiny):
    a, p, out, _ = cli(tmp_path, tiny)
    before = out.read_bytes()
    b, q, out, report = cli(tmp_path, tiny, ("--max-evals", "0"))
    assert b.returncode == 3 and q["status"] == "NO_FEASIBLE_CANDIDATE"
    assert (
        not q["output_written"]
        and out.read_bytes() == before
        and q["run_id"] != p["run_id"]
    )
    assert load_plan(out).plan_id != q["output_plan_id"]


def test_invalid_config_cli(tmp_path, tiny):
    a, p, out, _ = cli(
        tmp_path, tiny, ("--max-evals", "1"), config(boundary_test=False)
    )
    assert a.returncode == 2 and p["status"] == "INVALID_INPUT" and not out.exists()


def test_input_output_alias(tmp_path, tiny):
    source = tmp_path / "scenario.json"
    dump_snapshot(tiny, source)
    before = source.read_bytes()
    r, p, _, _ = cli(tmp_path, tiny, ("--output", str(source)))
    assert r.returncode == 2 and source.read_bytes() == before


@pytest.mark.parametrize("data", [[], {"magic": 1}, {"n_sources": True}, None])
def test_load_config_rejects(tmp_path, data):
    f = tmp_path / "bad.json"
    f.write_text(json.dumps(data))
    with pytest.raises(ModelError):
        load_abc_config(f)
