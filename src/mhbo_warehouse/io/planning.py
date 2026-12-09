"""Strict versioned persistence of immutable catalogs and contextual genotypes."""

from dataclasses import dataclass
from pathlib import Path
import json
from mhbo_warehouse.domain.immutable import ImmutableRecord
from mhbo_warehouse.domain.plans import Genotype
from mhbo_warehouse.planning.catalogs import RouteCatalogs
from .schemas import _read, encode


@dataclass(frozen=True, slots=True)
class GenotypeRequest(ImmutableRecord):
    snapshot_fingerprint: str
    catalog_id: str
    genotype: Genotype


def load_catalogs(path):
    return _read(path, "catalogs", RouteCatalogs)


def load_genotype(path):
    return _read(path, "request", GenotypeRequest)


def _dump(value, path, kind):
    Path(path).write_text(
        json.dumps(
            {"schema_version": 1, kind: encode(value)}, ensure_ascii=False, indent=2
        )
        + "\n",
        encoding="utf-8",
    )


def dump_catalogs(value, path):
    _dump(value, path, "catalogs")


def dump_genotype(value, path):
    _dump(value, path, "request")
