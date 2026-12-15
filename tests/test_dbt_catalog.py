import re
from pathlib import Path

from icufeed.config import load


def test_dbt_signal_catalog_matches_config():
    sql = (Path(__file__).parents[1] / "dbt" / "models" / "staging" / "stg_signal_catalog.sql").read_text()
    in_dbt = {name: int(s) for name, s in re.findall(r"\('(\w+)', (\d+)\)", sql)}
    assert in_dbt == {s.name: s.interval_s for s in load().signals.values()}
