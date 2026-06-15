from dataclasses import dataclass
from pathlib import Path
from typing import Final

import duckdb
import pytest
from duckdb import DuckDBPyRelation


@dataclass
class _Link:
    source_id: int
    facility_inspire_id: str


_LINKS: Final[tuple[_Link, ...]] = (
    _Link(facility_inspire_id="DK.CAED/000105786.FACILITY", source_id=1896644),
)


@pytest.fixture
def links() -> DuckDBPyRelation:
    path = Path(__file__).parents[1] / "scripts" / "links.csv"
    return duckdb.read_csv(path)


@pytest.mark.parametrize("expected", _LINKS)
def test_links(expected: _Link, links: DuckDBPyRelation) -> None:
    actual = (
        links.filter(f"unique_id_l = '{expected.source_id}'")
        .select("unique_id_r")
        .fetchone()
    )
    assert actual is not None
    assert actual[0] == expected.facility_inspire_id
