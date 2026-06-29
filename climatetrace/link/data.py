from pathlib import Path
from textwrap import dedent
from typing import Final

import duckdb
import iep  # ty:ignore[unresolved-import]
from duckdb import DuckDBPyConnection, DuckDBPyRelation

import climatetrace
from climatetrace.utils import map_iso3_to_iso2

_SECTOR_MAPPING: Final[dict[str, str]] = {
    "aluminum": "24.42",
    "cement": "23.51",
    "chemicals": "20.1",
    "electricity-generation": "35.11",
    "iron-and-steel": "24.10",
    "lime": "23.52",
    "pulp-and-paper": "17.1",
    "other-metals": "24",
    "other-chemicals": "20",
    "petrochemical-steam-cracking": "20",
    "glass": "23.1",
}

_EMISSION_YEARS: Final[range] = range(2021, 2024 + 1)

_COLUMNS: Final[list[str]] = [
    "unique_id",
    "country_code",
    "parent_company_name",
    "facility_name",
    "longitude",
    "latitude",
    "nace_code",
    "tco2",
]


def load_climatetrace(
    connection: DuckDBPyConnection = duckdb.default_connection(),
) -> DuckDBPyRelation:
    columns: dict[str, str] = {
        "source_id": "unique_id",
        "lower(COALESCE(source_operator, immediate_source_owner))": "parent_company_name",
        r"regexp_replace(lower(source_name), '\s+\w+\s+(plant|station)$', '', 'i') ": "facility_name",
        "lat": "latitude",
        "lon": "longitude",
        "iso2_country": "country_code",
        "nace_code": "nace_code",
        "tco2": "tco2",
    }
    emissions = climatetrace.climatetrace.load_emissions(connection=connection)
    ownership = climatetrace.climatetrace.load_ownership(connection=connection)
    annual_emissions = (
        f"SUM(emissions_quantity) FILTER(gas = 'co2' AND YEAR(start_time) = {year})"
        for year in _EMISSION_YEARS
    )
    data = emissions.aggregate(
        dedent(
            f"""source_id,
            source_name,
            source_type,
            iso3_country,
            sector,
            subsector,
            lat,
            lon,
            [{", ".join(annual_emissions)}] AS tco2"""
        )
    )
    data = data.select(
        dedent(
            f"""*,
            CASE subsector
                {" ".join(f"WHEN '{k}' THEN '{v}'" for k, v in _SECTOR_MAPPING.items())}
            END AS nace_code"""
        )
    )
    data = data.join(
        ownership.query(
            virtual_table_name="ownership",
            sql_query=dedent(
                """SELECT DISTINCT ON (source_id)
                    source_id,
                    source_operator,
                    immediate_source_owner
                FROM ownership
                ORDER BY source_id, source_operator, immediate_source_owner  
                """
            ),
        ),
        condition="source_id",
        how="left",
    )
    data = map_iso3_to_iso2(data=data, connection=connection)
    return data.select(", ".join(f"{k} AS {v}" for k, v in columns.items()))


def load_iep(
    connection: DuckDBPyConnection = duckdb.default_connection(),
) -> DuckDBPyRelation:
    columns: dict[str, str] = {
        "Facility_INSPIRE_ID": "unique_id",
        "lower(parentCompanyName)": "parent_company_name",
        "lower(nameOfFeature)": "facility_name",
        "pointGeometryLat": "latitude",
        "pointGeometryLon": "longitude",
        "countryCode": "country_code",
        "NACEMainEconomicActivityCode": "nace_code",
        "tco2": "tco2",
    }
    data = iep.facility.facility._load_raw(connection=connection)
    function = iep.facility.function.load(connection=connection)
    data = data.filter(
        # exclude LCPs
        "ProductionFacility_thematicIdScheme IS NULL OR NOT contains(ProductionFacility_thematicIdScheme, 'LCP')"
    ).join(
        function.aggregate(
            r"""Facility_INSPIRE_ID,
            MIN(NULLIF(regexp_extract(NACEMainEconomicActivityCode, '(\d{2}.\d{2})'), '')) AS NACEMainEconomicActivityCode
            """
        ),
        condition="Facility_INSPIRE_ID",
        how="left",
    )
    annual_emissions = (
        dedent(
            f"""SUM(totalPollutantQuantityKg) FILTER(
                medium = 'AIR' AND pollutantCode = 'CO2' AND reportingYear = {year}
            )/1000"""
        )
        for year in _EMISSION_YEARS
    )
    emissions = iep.facility.pollutant_release.load(
        deduplicate=False, sanitise=False, connection=connection
    ).aggregate(f"""Facility_INSPIRE_ID, [{", ".join(annual_emissions)}] AS tco2""")
    data = data.join(emissions, condition="Facility_INSPIRE_ID", how="left")
    return data.select(
        ", ".join(f"{k} as {v}" for k, v in columns.items()),
    )


def load_legal_entity(
    connection: DuckDBPyConnection = duckdb.default_connection(),
) -> DuckDBPyRelation:
    raw = connection.read_csv(
        Path(__file__).parents[2] / "input" / "2023-09-28-elf-code-list-v1.5.csv"
    )
    return raw.query(
        "raw",
        dedent(
            """SELECT DISTINCT regexp_replace(lower(TRIM(word)), '[^a-z0-9]', '', 'g') AS word
            FROM (
                SELECT UNNEST(string_split(val, ' ')) AS word
                FROM (
                    SELECT UNNEST(string_split("Entity Legal Form name Local name", ';')) AS val FROM raw
                    UNION
                    SELECT UNNEST(string_split("Entity Legal Form name Transliterated name (per ISO 01-140-10)", ';')) AS val FROM raw
                    UNION
                    SELECT UNNEST(string_split("Abbreviations Local language", ';')) AS val FROM raw
                    UNION
                    SELECT UNNEST(string_split("Abbreviations transliterated", ';')) AS val FROM raw
                )
            )
            WHERE regexp_replace(lower(TRIM(word)), '[^a-z0-9]', '', 'g') != ''"""
        ),
    )


def load(
    connection: DuckDBPyConnection = duckdb.default_connection(),
) -> dict[str, DuckDBPyRelation]:
    load_climatetrace(connection=connection).create_view("_ct", replace=True)
    load_iep(connection=connection).create_view("_iep", replace=True)
    load_legal_entity(connection=connection).create("_elf")

    def strip_legal_suffixes(view: str) -> DuckDBPyRelation:
        columns = ["parent_company_name", "facility_name"]
        ctes = ",\n".join(
            dedent(
                f"""words_{c} AS (
                    SELECT
                        unique_id,
                        unnest(string_split({c}, ' ')) AS word,
                        generate_subscripts(string_split({c}, ' '), 1) AS pos
                    FROM {view}
                ),
                filtered_{c} AS (
                    SELECT unique_id, string_agg(word, ' ' ORDER BY pos) AS {c}
                    FROM words_{c}
                    WHERE regexp_replace(word, '[^a-z0-9]', '', 'gi') NOT IN (SELECT word FROM _elf)
                    GROUP BY unique_id
                )"""
            )
            for c in columns
        )
        joins = "\n".join(f"LEFT JOIN filtered_{c} USING (unique_id)" for c in columns)
        return connection.sql(
            dedent(
                f"""WITH {ctes}
                SELECT
                    {", ".join(c for c in _COLUMNS if c not in columns)},
                    {", ".join(f"filtered_{c}.{c}" for c in columns)}
                FROM {view}
                {joins}"""
            )
        )

    return {
        "left_climatetrace": strip_legal_suffixes("_ct"),
        "right_iep": strip_legal_suffixes("_iep"),
    }
