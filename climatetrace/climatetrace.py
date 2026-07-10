from enum import IntEnum
from pathlib import Path
from typing import Final

import duckdb
from duckdb import DuckDBPyConnection, DuckDBPyRelation

_INPUT: Final[Path] = Path(__file__).parents[1] / "input" / "climatetrace"


class Version(IntEnum):
    v5_5_0 = 19952746
    v5_6_0 = 20414751
    v5_7_0 = 20830133


_VERSION: Final[Version] = Version.v5_7_0


def load_ownership(
    version: Version = _VERSION,
    connection: DuckDBPyConnection = duckdb.default_connection(),
) -> DuckDBPyRelation:
    file_name = f"*emissions_sources_ownership_{version.name}.csv"
    path = Path(_INPUT, "*", "*", "DATA", file_name)
    return connection.read_csv(path)


def load_emissions(
    version: Version = _VERSION,
    connection: DuckDBPyConnection = duckdb.default_connection(),
) -> DuckDBPyRelation:
    file_name = f"*emissions_sources_{version.name}.csv"
    path = Path(_INPUT, "*", "*", "DATA", file_name)
    return connection.read_csv(
        path,
        dtype={"other1": "VARCHAR", "other2": "VARCHAR", "other3": "VARCHAR"},
        na_values=["field_not_included", ""],
    )
