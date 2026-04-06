from pathlib import Path
from textwrap import dedent

import duckdb
import iep  # ty:ignore[unresolved-import]
from duckdb import DuckDBPyConnection, DuckDBPyRelation

import climatetrace

_COLUMNS: list[str] = [
    "unique_id",
    "country_code",
    "parent_company_name",
    "facility_name",
    "longitude",
    "latitude",
    "nace_code",
]
_ISO3_TO_ISO2 = {
    "AFG": "AF",
    "ALB": "AL",
    "DZA": "DZ",
    "AND": "AD",
    "AGO": "AO",
    "ARG": "AR",
    "ARM": "AM",
    "AUS": "AU",
    "AUT": "AT",
    "AZE": "AZ",
    "BHS": "BS",
    "BHR": "BH",
    "BGD": "BD",
    "BLR": "BY",
    "BEL": "BE",
    "BLZ": "BZ",
    "BEN": "BJ",
    "BTN": "BT",
    "BOL": "BO",
    "BIH": "BA",
    "BWA": "BW",
    "BRA": "BR",
    "BRN": "BN",
    "BGR": "BG",
    "BFA": "BF",
    "BDI": "BI",
    "CPV": "CV",
    "KHM": "KH",
    "CMR": "CM",
    "CAN": "CA",
    "CAF": "CF",
    "TCD": "TD",
    "CHL": "CL",
    "CHN": "CN",
    "COL": "CO",
    "COM": "KM",
    "COD": "CD",
    "COG": "CG",
    "CRI": "CR",
    "CIV": "CI",
    "HRV": "HR",
    "CUB": "CU",
    "CYP": "CY",
    "CZE": "CZ",
    "DNK": "DK",
    "DJI": "DJ",
    "DOM": "DO",
    "ECU": "EC",
    "EGY": "EG",
    "SLV": "SV",
    "GNQ": "GQ",
    "ERI": "ER",
    "EST": "EE",
    "SWZ": "SZ",
    "ETH": "ET",
    "FJI": "FJ",
    "FIN": "FI",
    "FRA": "FR",
    "GAB": "GA",
    "GMB": "GM",
    "GEO": "GE",
    "DEU": "DE",
    "GHA": "GH",
    "GRC": "GR",
    "GTM": "GT",
    "GIN": "GN",
    "GNB": "GW",
    "GUY": "GY",
    "HTI": "HT",
    "HND": "HN",
    "HUN": "HU",
    "ISL": "IS",
    "IND": "IN",
    "IDN": "ID",
    "IRN": "IR",
    "IRQ": "IQ",
    "IRL": "IE",
    "ISR": "IL",
    "ITA": "IT",
    "JAM": "JM",
    "JPN": "JP",
    "JOR": "JO",
    "KAZ": "KZ",
    "KEN": "KE",
    "PRK": "KP",
    "KOR": "KR",
    "KWT": "KW",
    "KGZ": "KG",
    "LAO": "LA",
    "LVA": "LV",
    "LBN": "LB",
    "LSO": "LS",
    "LBR": "LR",
    "LBY": "LY",
    "LIE": "LI",
    "LTU": "LT",
    "LUX": "LU",
    "MDG": "MG",
    "MWI": "MW",
    "MYS": "MY",
    "MDV": "MV",
    "MLI": "ML",
    "MLT": "MT",
    "MRT": "MR",
    "MUS": "MU",
    "MEX": "MX",
    "MDA": "MD",
    "MNG": "MN",
    "MNE": "ME",
    "MAR": "MA",
    "MOZ": "MZ",
    "MMR": "MM",
    "NAM": "NA",
    "NPL": "NP",
    "NLD": "NL",
    "NZL": "NZ",
    "NIC": "NI",
    "NER": "NE",
    "NGA": "NG",
    "MKD": "MK",
    "NOR": "NO",
    "OMN": "OM",
    "PAK": "PK",
    "PAN": "PA",
    "PNG": "PG",
    "PRY": "PY",
    "PER": "PE",
    "PHL": "PH",
    "POL": "PL",
    "PRT": "PT",
    "QAT": "QA",
    "ROU": "RO",
    "RUS": "RU",
    "RWA": "RW",
    "SAU": "SA",
    "SEN": "SN",
    "SRB": "RS",
    "SLE": "SL",
    "SGP": "SG",
    "SVK": "SK",
    "SVN": "SI",
    "SOM": "SO",
    "ZAF": "ZA",
    "SSD": "SS",
    "ESP": "ES",
    "LKA": "LK",
    "SDN": "SD",
    "SUR": "SR",
    "SWE": "SE",
    "CHE": "CH",
    "SYR": "SY",
    "TWN": "TW",
    "TJK": "TJ",
    "TZA": "TZ",
    "THA": "TH",
    "TGO": "TG",
    "TTO": "TT",
    "TUN": "TN",
    "TUR": "TR",
    "TKM": "TM",
    "UGA": "UG",
    "UKR": "UA",
    "ARE": "AE",
    "GBR": "GB",
    "USA": "US",
    "URY": "UY",
    "UZB": "UZ",
    "VEN": "VE",
    "VNM": "VN",
    "YEM": "YE",
    "ZMB": "ZM",
    "ZWE": "ZW",
}

_SECTOR_MAPPING: dict[str, str] = {
    "aluminium": "24.42",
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
    }
    emissions = climatetrace.climatetrace.load_emissions(connection=connection)
    ownership = climatetrace.climatetrace.load_ownership(connection=connection)
    data = emissions.select(
        dedent(
            """source_id,
            source_name,
            source_type,
            iso3_country,
            sector,
            subsector,
            lat,
            lon"""
        )
    ).distinct()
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
                FROM ownership"""
            ),
        ),
        condition="source_id",
        how="left",
    )
    values = ", ".join(f"('{k}', '{v}')" for k, v in _ISO3_TO_ISO2.items())
    iso_mapping = connection.sql(
        f"SELECT * FROM (VALUES {values}) t(iso3_country, iso2_country)"
    )
    data = data.join(iso_mapping, condition="iso3_country", how="left")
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
    }
    data = (
        iep.facility.facility.load(connection=connection)
        .select("* REPLACE(NULLIF(nameOfFeature, parentCompanyName) AS nameOfFeature)")
        .select(
            ", ".join(f"{k} as {v}" for k, v in columns.items()),
        )
    )
    return data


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
        other_cols = ", ".join(c for c in _COLUMNS if c != "parent_company_name")
        return connection.sql(
            dedent(
                f"""WITH words AS (
                    SELECT
                        unique_id,
                        unnest(string_split(parent_company_name, ' ')) AS word,
                        generate_subscripts(string_split(parent_company_name, ' '), 1) AS pos
                    FROM {view}
                ),
                filtered AS (
                    SELECT unique_id, string_agg(word, ' ' ORDER BY pos) AS parent_company_name
                    FROM words
                    WHERE regexp_replace(word, '[^a-z0-9]', '', 'gi') NOT IN (SELECT word FROM _elf)
                    GROUP BY unique_id
                )
                SELECT
                    {other_cols},
                    filtered.parent_company_name
                FROM {view}
                LEFT JOIN filtered USING (unique_id)"""
            )
        )

    return {
        "climatetrace": strip_legal_suffixes("_ct"),
        "iep": strip_legal_suffixes("_iep"),
    }
