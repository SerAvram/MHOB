"""v0.6.2: independent local decoder cap with default-backward compatibility."""
from copy import deepcopy
from pathlib import Path
import json
import pytest
from types import SimpleNamespace
from mhbo_warehouse.errors import ModelError
from mhbo_warehouse.planning.budgets import decoder_limits_from_args, DecoderLimits
from mhbo_warehouse.experiments.core import validate_config, prepare, run_one, verified_manifest, read_json

ROOT=Path(__file__).resolve().parents[2]


def config():
    c=read_json(ROOT/'experiments/configs/pilot_v061.json')
    c['generators']=[{'family':'bottleneck','robot_counts':[4],'design':'controlled_v1'}]
    c['contention_targets']=['medium']
    c['replicates']=1
    return c


def test_decoder_default_unchanged():
    assert decoder_limits_from_args(SimpleNamespace())==DecoderLimits()
    assert DecoderLimits().checks==5_000_000


@pytest.mark.parametrize('override',[
    {'decoder_checks':8_000_000},
    {'decoder_timing_labels':25000,'decoder_validator_checks':3000000},
    {'decoder_labels':75000,'decoder_alternatives':600000},
])
def test_overrides_only_specified_fields(override):
    d=decoder_limits_from_args(SimpleNamespace(**override))
    for a,v in override.items():
        assert getattr(d,a.removeprefix('decoder_'))==v
    assert d.checks==(override['decoder_checks'] if 'decoder_checks' in override else 5_000_000)


@pytest.mark.parametrize('bad',[0,-1,True,1.5])
def test_decoder_bad_cli_limit(bad):
    with pytest.raises(ModelError):decoder_limits_from_args(SimpleNamespace(decoder_checks=bad))


@pytest.mark.parametrize('d',[
    {'checks':25_000_000},
    {'validator_checks':2_000_000,'timing_labels':25_000},
    {'labels':75000},
])
def test_v2_valid_decoder_contract(d):
    c=config();c['max_checks']=30_000_000;c['decoder_limits']=d
    validate_config(c)


@pytest.mark.parametrize('d',[
    {'unknown':1}, {'checks':0}, {'checks':True},
    {'checks':100_000_000}, {'labels':200_000},
    {'alternatives':2_000_000}, [],
])
def test_v2_reject_decoder_contract(d):
    c=config();c['decoder_limits']=d
    with pytest.raises(ValueError,match='[Dd]ecoder'):
        validate_config(c)


def test_frozen_run_forwards_decoder_cap_to_all_algorithms(tmp_path):
    c=config()
    c['decoder_limits']={'checks':250}
    cfg=tmp_path/'test-config.json';cfg.write_text(json.dumps(c),encoding='utf-8')
    out=tmp_path/'runs';m=prepare(ROOT,cfg,out)
    verified_manifest(ROOT,out)
    for job in m['jobs']:
        ran,rec=run_one(ROOT,out,m,job)
        assert ran
        report=read_json(out/'runs'/job['id']/'report.json')
        assert report['decoder_limits']['checks']==250
        # The global debit must never exceed its maximum even when local cap is hit.
        assert rec['resource_checks']<=c['max_checks']
    verified_manifest(ROOT,out)
