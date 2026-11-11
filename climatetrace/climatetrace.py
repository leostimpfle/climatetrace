from enum import IntEnum
from pathlib import Path
from typing import Final

import duckdb
from duckdb import DuckDBPyConnection, DuckDBPyRelation


class Version(IntEnum):
    # v4_0_0 = 15014791
    v4_1_0 = 15262681
    v4_2_0 = 15312289
    v4_3_1 = 15691479
    v4_4_0 = 16539422
    v4_5_0 = 16928431
    v4_6_0 = 17179606
    v4_7_1 = 17457994
    v4_8_0 = 17704674
    # v5_0_0 = 17717221
    v5_1_0 = 17945086
    v5_2_0 = 18379672
    v5_3_0 = 18761295
    v5_4_1 = 19101456
    v5_5_0 = 19952746
    v5_6_0 = 20414751
    v5_7_0 = 20830133
    v5_8_0 = 21678103
    v5_9_0 = 22113016
    v5_10_0 = 22919723
    v5_11_0 = 23743539
    v5_12_0 = 23789204


_VERSION: Final[Version] = Version.v5_12_0
_INPUT: Final[Path] = Path(__file__).parents[1] / "input" / "climatetrace"
_DEFAULT_CONNECTION: Final[DuckDBPyConnection] = duckdb.default_connection()


def _load(path: Path, connection: DuckDBPyConnection, **kwargs) -> DuckDBPyRelation:
    try:
        return connection.read_parquet(path.with_suffix(".parquet").as_posix())
    except duckdb.IOException:
        return connection.read_csv(path.with_suffix(".csv").as_posix(), **kwargs)


def load_ownership(
    version: Version = _VERSION, connection: DuckDBPyConnection = _DEFAULT_CONNECTION
) -> DuckDBPyRelation:
    file_name = f"*_emissions_sources_ownership_{version.name}.*"
    path = Path(_INPUT, "*", file_name)
    return _load(path=path, connection=connection)


def load_emissions(
    version: Version = _VERSION, connection: DuckDBPyConnection = _DEFAULT_CONNECTION
) -> DuckDBPyRelation:
    file_name = f"*_emissions_sources_{version.name}.*"
    options = {
        "dtype": {f"other{i}": "VARCHAR" for i in range(1, 11)},
        "na_values": ["field_not_included", ""],
    }
    path = Path(_INPUT, "*", file_name)
    return _load(path=path, connection=connection, **options)


def load_emissions_confidence(
    version: Version = _VERSION, connection: DuckDBPyConnection = _DEFAULT_CONNECTION
) -> DuckDBPyRelation:
    file_name = f"*_emissions_sources_confidence_{version.name}.*"
    path = Path(_INPUT, "*", file_name)
    return _load(path=path, connection=connection)


def load_emissions_uncertainty(
    version: Version = _VERSION, connection: DuckDBPyConnection = _DEFAULT_CONNECTION
) -> DuckDBPyRelation:
    file_name = f"*_emissions_sources_uncertainty_{version.name}.*"
    path = Path(_INPUT, "*", file_name)
    return _load(path=path, connection=connection)
