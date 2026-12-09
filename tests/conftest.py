from pathlib import Path
import pytest
from mhbo_warehouse.io.schemas import load_snapshot, load_plan

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def example():
    return load_snapshot(ROOT / "examples/three_robots.scenario.json"), load_plan(
        ROOT / "examples/three_robots.valid.plan.json"
    )


@pytest.fixture
def conflict_plan():
    return load_plan(ROOT / "examples/three_robots.conflict.plan.json")
