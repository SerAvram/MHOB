from pathlib import Path
import json
import subprocess
import sys
import pytest
from mhbo_warehouse.io.schemas import load_snapshot, load_plan, dump_snapshot, dump_plan
from mhbo_warehouse.errors import ModelError

ROOT = Path(__file__).resolve().parents[2]


def test_round_trip(example, tmp_path):
    s, p = example
    dump_snapshot(s, tmp_path / "scenario.json")
    dump_plan(p, tmp_path / "plan.json")
    assert load_snapshot(tmp_path / "scenario.json") == s
    assert load_plan(tmp_path / "plan.json") == p


@pytest.mark.parametrize(
    "filename,expected",
    [("three_robots.valid.plan.json", 0), ("three_robots.conflict.plan.json", 1)],
)
def test_cli(filename, expected):
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "mhbo_warehouse",
            str(ROOT / "examples/three_robots.scenario.json"),
            str(ROOT / "examples" / filename),
        ],
        capture_output=True,
        text=True,
    )
    assert result.returncode == expected, result.stderr
    data = json.loads(result.stdout)
    assert data["status"] == ("VALID" if expected == 0 else "VALIDATION_FAILED")


def test_cli_limit():
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "mhbo_warehouse",
            str(ROOT / "examples/three_robots.scenario.json"),
            str(ROOT / "examples/three_robots.valid.plan.json"),
            "--max-checks",
            "0",
        ],
        capture_output=True,
        text=True,
    )
    assert (
        result.returncode == 3 and json.loads(result.stdout)["status"] == "SEARCH_LIMIT"
    )


def test_cli_bad_file(tmp_path):
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "mhbo_warehouse",
            str(tmp_path / "absent"),
            str(tmp_path / "absent"),
        ],
        capture_output=True,
        text=True,
    )
    assert (
        result.returncode == 2
        and json.loads(result.stdout)["status"] == "INVALID_INPUT"
    )


@pytest.mark.parametrize(
    "change",
    [
        lambda d: d.update(valid=True),
        lambda d: d["plan"].update(valid=True),
        lambda d: d.update(schema_version=True),
        lambda d: d["plan"]["robots"][0]["operations"][0].update(start=0.0),
    ],
)
def test_strict_schema_no_valid_flag(change, tmp_path):
    d = json.loads((ROOT / "examples/three_robots.valid.plan.json").read_text())
    change(d)
    path = tmp_path / "bad.json"
    path.write_text(json.dumps(d))
    with pytest.raises(ModelError):
        load_plan(path)


def test_duplicate_json_key(tmp_path):
    path = tmp_path / "bad.json"
    path.write_text('{"schema_version":1,"schema_version":1,"plan":{}}')
    with pytest.raises(ModelError):
        load_plan(path)
