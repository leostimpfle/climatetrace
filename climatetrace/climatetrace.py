from pathlib import Path
from typing import Final

import duckdb
from duckdb import DuckDBPyConnection, DuckDBPyRelation

_INPUT: Final[Path] = Path(__file__).parents[1] / "input" / "climatetrace"
_VERSION: Final[str] = "v5_6_0"


def load_ownership(
    connection: DuckDBPyConnection = duckdb.default_connection(),
) -> DuckDBPyRelation:
    file_name = f"*emissions_sources_ownership_{_VERSION}.csv"
    path = Path(_INPUT, "*", "*", "DATA", file_name)
    return connection.read_csv(path)


def load_emissions(
    connection: DuckDBPyConnection = duckdb.default_connection(),
) -> DuckDBPyRelation:
    file_name = f"*emissions_sources_{_VERSION}.csv"
    path = Path(_INPUT, "*", "*", "DATA", file_name)
    return connection.read_csv(
        path,
        dtype={"other1": "VARCHAR", "other2": "VARCHAR", "other3": "VARCHAR"},
        na_values=["field_not_included", ""],
    )
