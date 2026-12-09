from optimization.conftest import tiny, tiny_catalogs, budget
from mhbo_warehouse.optimization.abc_config import ABCConfig

__all__ = ["tiny", "tiny_catalogs", "budget", "config"]


def config(**kw):
    return ABCConfig(
        **(
            dict(
                n_sources=2,
                n_onlookers=3,
                trial_limit=2,
                max_cycles=2,
                e_init=4,
                r_max=1,
                boundary_test=True,
            )
            | kw
        )
    )
