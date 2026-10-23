"""Download power/manufacturing emissions and uncertainty for interactive use.

Set _PROJECT and _CREDENTIALS, then run this file. DuckDB downloads the data;
google-auth reads each table's current release label. Existing files are reused.
"""

import os
from pathlib import Path
from typing import Final

import duckdb
from google.auth.transport.requests import AuthorizedSession
from google.oauth2.service_account import Credentials

_PROJECT: Final[str] = "climate-trace-512414"
_CREDENTIALS: Final[Path] = Path(
    "/Users/leonardstimpfle/code/climatetrace/scripts/"
    "climate-trace-512414-81279dfd174a.json"
)
_OUTPUT_DIR: Final[Path] = Path(__file__).parents[1] / "input"
# The source's sector column can be null. Use its subsector names instead.
# Mapping from Climate TRACE's detailed data schema v5.10.0.
_SUBSECTORS: Final[dict[str, tuple[str, ...]]] = {
    "power": ("electricity-generation", "heat-plants", "other-energy-use"),
    "manufacturing": (
        "aluminum",
        "cement",
        "chemicals",
        "food-beverage-tobacco",
        "glass",
        "iron-and-steel",
        "lime",
        "other-chemicals",
        "other-manufacturing",
        "other-metals",
        "petrochemical-steam-cracking",
        "pulp-and-paper",
        "textiles-leather-apparel",
        "wood-and-wood-products",
    ),
}


os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = _CREDENTIALS.expanduser().as_posix()
credentials = Credentials.from_service_account_file(
    _CREDENTIALS.expanduser().as_posix(),
    scopes=["https://www.googleapis.com/auth/cloud-platform"],
)
connection = duckdb.connect()
connection.install_extension("bigquery", repository="community")
connection.load_extension("bigquery")
connection.execute("SET preserve_insertion_order = false")
connection.execute("SET bq_max_read_streams = 4")

# Filter before transfer: sector is sometimes null, so use the subsector mapping.
subsector_values = ", ".join(
    f"'{subsector}'" for subsectors in _SUBSECTORS.values() for subsector in subsectors
)
filters = {
    "emissions_sources": f"subsector IN ({subsector_values}) AND gas = 'co2'",
    "emissions_sources_uncertainty": f"subsector IN ({subsector_values})",
}
_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
tables = {}
releases = {}
with AuthorizedSession(credentials) as session:
    for table, row_filter in filters.items():
        source = f"trace-data-383422.climate_trace.{table}"
        response = session.get(
            "https://bigquery.googleapis.com/bigquery/v2/projects/trace-data-383422"
            f"/datasets/climate_trace/tables/{table}",
            timeout=30,
        )
        response.raise_for_status()
        release = response.json()["labels"]["release"]
        releases[table] = release

        # Retain all uncertainty gases, as in the existing download; emissions are CO2.
        gas_suffix = "_co2" if table == "emissions_sources" else ""
        output = (
            _OUTPUT_DIR
            / f"{source}_{release}_{'-'.join(_SUBSECTORS)}{gas_suffix}.parquet"
        )
        if not output.exists():
            query = f"""
                SELECT * FROM bigquery_scan(
                    '{source}',
                    billing_project = '{_PROJECT}',
                    filter = $${row_filter}$$
                )
            """
            remote = connection.sql(query)
            print(f"Downloading {release} to {output}...", flush=True)
            remote.to_parquet(output.as_posix(), compression="zstd")
        else:
            print(f"Using existing {output}", flush=True)
        tables[table] = connection.read_parquet(output.as_posix())

if len(set(releases.values())) != 1:
    raise ValueError(f"Emissions and uncertainty releases differ: {releases}")

# Both local relations remain available for interactive analysis.
emissions = tables["emissions_sources"]
uncertainty = tables["emissions_sources_uncertainty"]
