from pathlib import Path
import json
import subprocess
import sys
from mhbo_warehouse.io.schemas import dump_snapshot, load_plan, encode
from mhbo_warehouse.optimization.config import load_config
from mhbo_warehouse.validation.validator import validate
from .conftest import config


def cli(tmp_path, tiny, extra=(), cfg=None):
    source = tmp_path / "scenario.json"
    settings = tmp_path / "mhbo.json"
    dump_snapshot(tiny, source)
    settings.write_text(json.dumps(encode(cfg or config(g_max=1))), encoding="utf-8")
    output = tmp_path / "plan.json"
    report = tmp_path / "report.json"
    argv = [
        sys.executable,
        "-m",
        "mhbo_warehouse",
        "plan",
        str(source),
        "--algorithm",
        "M0",
        "--config",
        str(settings),
        "--seed",
        "42",
        "--output",
        str(output),
        "--report",
        str(report),
        *extra,
    ]
    r = subprocess.run(argv, capture_output=True, text=True)
    data = json.loads(r.stdout)
    return r, data, output, report


def test_cli_m0_roundtrip_and_run_ids(tmp_path, tiny):
    r, p, out, report = cli(tmp_path, tiny)
    assert r.returncode == 0, p
    plan = load_plan(out)
    assert validate(tiny, plan).status == "VALID"
    assert p["output_plan_id"] == plan.plan_id == "m0-" + p["run_id"]
    assert json.loads(report.read_text()) == json.loads(
        Path(str(out) + ".status.json").read_text()
    )
    before = plan
    r, p2, out, _ = cli(tmp_path, tiny)
    assert r.returncode == 0 and p2["run_id"] != p["run_id"]
    assert load_plan(out).robots == before.robots
    assert p2["model_best"] == p["model_best"]


def test_stale_output_identified_on_budget_failure(tmp_path, tiny):
    r, p, out, _ = cli(tmp_path, tiny)
    saved = out.read_bytes()
    r, p, out, report = cli(tmp_path, tiny, ("--max-evals", "0"))
    assert r.returncode == 3 and not p["output_written"] and p["output_plan_id"] is None
    assert out.read_bytes() == saved
    assert load_plan(out).plan_id != "m0-" + p["run_id"]
    assert (
        json.loads(Path(str(out) + ".status.json").read_text())["status"]
        == "NO_FEASIBLE_CANDIDATE"
    )


def test_cli_invalid_config_updates_status(tmp_path, tiny):
    r, p, out, _ = cli(
        tmp_path, tiny, ("--max-evals", "1"), config(boundary_test=False)
    )
    assert r.returncode == 2 and p["status"] == "INVALID_INPUT" and not out.exists()
    assert (
        json.loads(Path(str(out) + ".status.json").read_text())["run_id"] == p["run_id"]
    )


def test_cli_rejects_input_output_alias(tmp_path, tiny):
    source = tmp_path / "scenario.json"
    dump_snapshot(tiny, source)
    before = source.read_bytes()
    settings = tmp_path / "c.json"
    settings.write_text(json.dumps(encode(config())))
    r = subprocess.run(
        [
            sys.executable,
            "-m",
            "mhbo_warehouse",
            "plan",
            str(source),
            "--algorithm",
            "M0",
            "--seed",
            "1",
            "--config",
            str(settings),
            "--output",
            str(source),
        ],
        capture_output=True,
        text=True,
    )
    assert r.returncode == 2 and source.read_bytes() == before


def test_config_unknown_field(tmp_path):
    from mhbo_warehouse.errors import ModelError
    import pytest

    p = tmp_path / "bad.json"
    p.write_text(json.dumps(encode(config()) | {"magic_fitness": 100}))
    with pytest.raises(ModelError):
        load_config(p)
