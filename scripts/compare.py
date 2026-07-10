from textwrap import dedent
from typing import Final

import altair
import duckdb
import iep
import maketables
import pyfixest

import climatetrace
from climatetrace.utils import OUTPUT, WIDTH, map_iso3_to_iso2

SECTORS: Final[tuple[str, ...]] = (
    "electricity-generation",
    "aluminum",
    "cement",
    "glass",
    "iron-and-steel",
    "lime",
    "other-metals",
    "petrochemical-steam-cracking",
    "pulp-and-paper",
)

LABELS: Final[dict[str, str]] = {
    "emissions_l": r"$\operatorname{Emissions}^\text{ct}_{ft}$",
    "d_emissions_l": r"$\Delta\operatorname{Emissions}^\text{ct}_{ft}$",
    "emissions_r": r"$\operatorname{Emissions}^\text{iep}_{ft}$",
    "d_emissions_r": r"$\Delta\operatorname{Emissions}^\text{iep}_{ft}$",
    "log(emissions_l)": r"$\ln\operatorname{Emissions}^\text{ct}_{ft}$",
    "log(emissions_r)": r"$\ln\operatorname{Emissions}^\text{iep}_{ft}$",
    "C(sector, contr.treatment('Power'))[T.Manufacturing]": r"$1_f^\text{Manufacturing}$",
    "unique_id_l": r"Facility fixed effects",
    "source_id": r"Facility fixed effects",
} | {
    f"C(subsector, contr.treatment('electricity-generation'))[T.{s}]": rf"$1_f^\text{{{s}}}$"
    for s in SECTORS
}

if __name__ == "__main__":
    connection = duckdb.connect()

    # Load links.csv
    print("Loading links.csv...")
    links = connection.read_csv("links.csv")

    # Load Climate Trace data
    print("Loading Climate Trace data...")
    (
        climatetrace.climatetrace.load_emissions(connection=connection)
        # Exclude facilities whose Climate Trace data comes from E-PRTR/IEP
        # .filter("NOT starts_with(native_source_id, 'eprtr')")
        .filter(f"subsector IN {SECTORS}")
        .join(links, condition="source_id = unique_id_l", how="left")
        .filter(f"gas IN ('co2', 'nox')")
        .aggregate(
            """source_id AS unique_id_l,
            unique_id_r,
            iso3_country,
            source_name AS source_name_l,
            subsector,
            gas,
            YEAR(start_time) AS year,
            SUM(emissions_quantity) AS emissions_l
            """
        )
        .create("climatetrace")
    )

    # Map ISO3 to ISO2
    print("Mapping country codes...")
    data_climatetrace = map_iso3_to_iso2(
        data=connection.table("climatetrace"), connection=connection
    )

    # Load IEP data
    print("Loading IEP data...")
    (
        iep.facility.pollutant_release.load(
            sanitise=False, deduplicate=False, connection=connection
        )
        .filter("pollutantCode IN ('CO2', 'NOX') AND medium = 'AIR'")
        .join(
            iep.facility.facility.load(connection=connection)
            .select(
                "*, MAX(reportingYear) OVER (PARTITION BY Facility_INSPIRE_ID) AS last_reported_year"
            )
            .filter("reportingYear = last_reported_year")
            .select(
                "Facility_INSPIRE_ID AS Facility_INSPIRE_ID, nameOfFeature, countryCode"
            ),
            condition="Facility_INSPIRE_ID",
            how="left",
        )
        .join(
            links,
            condition="Facility_INSPIRE_ID = unique_id_r",
            how="inner",
        )
        .aggregate(
            """unique_id_l,
            unique_id_r,
            countryCode AS country_code,
            nameOfFeature AS source_name_r,
            reportingYear AS year,
            lower(pollutantCode) AS gas,
            SUM(totalPollutantQuantityKg)/1000 AS emissions_r 
            """
        )
        .create("iep")
    )

    # Filter IEP data (remove GB and NO)
    data_iep = connection.table("iep").filter("country_code NOT IN ('GB', 'NO')")

    # Create match view
    print("Creating match view...")
    data_climatetrace.join(
        data_iep.select("country_code").distinct(),
        condition="iso2_country = country_code",
        how="inner",
    ).create_view("_match", replace=True)
    connection.sql(
        dedent(
            """SELECT
                COALESCE(subsector, 'Total') AS "Climate Trace Subsector",
                COUNT(DISTINCT unique_id_l) FILTER (
                    emissions_l > 0.0
                ) AS Total,
                --COUNT(DISTINCT unique_id_r) AS Matched,
                COUNT(DISTINCT unique_id_r) FILTER (
                    unique_id_r IN (SELECT DISTINCT unique_id_r FROM iep WHERE year BETWEEN 2021 AND 2024 AND emissions_r > 0)
                ) AS "Matched",
                COUNT(
                    DISTINCT unique_id_r
                ) FILTER (
                    unique_id_r IN (SELECT DISTINCT unique_id_r FROM iep WHERE year BETWEEN 2021 AND 2024 AND emissions_r > 0)
                )/ COUNT(
                    DISTINCT unique_id_l
                ) FILTER (emissions_l > 0) AS "Matched facilities",
                COALESCE(
                    SUM(emissions_l) FILTER(unique_id_r IN (SELECT DISTINCT unique_id_r FROM iep WHERE year BETWEEN 2021 AND 2024 AND emissions_r > 0)),
                    0
                ) / SUM(emissions_l) AS "Matched emissions"
            FROM _match
            WHERE gas = 'co2'
            GROUP BY ROLLUP(subsector)
            ORDER BY GROUPING(subsector), subsector"""
        )
    ).df().to_latex(
        OUTPUT / "tables" / "match-share.tex",
        formatters={
            "Matched": lambda x: f"{x:,.0f}",
            "Matched (with emissions)": lambda x: f"{x:,.0f}",
            "Total": lambda x: f"{x:,.0f}",
            "Matched facilities": lambda x: f"{x * 100:.1f}\\%",
            "Matched emissions": lambda x: f"{x * 100:.1f}\\%",
        },
        escape=True,
        index=False,
        column_format="lccccc",
    )
    data_climatetrace.join(
        data_iep, condition="year, unique_id_l, unique_id_r, gas", how="left"
    ).select(
        "*, CASE WHEN subsector = 'electricity-generation' THEN 'Power' ELSE 'Manufacturing' END AS sector"
    ).create("data")

    # %%
    def diagonal(data):
        return (
            altair.Chart(data)
            .transform_aggregate(
                x_min="min(emissions_r)",
                x_max="max(emissions_r)",
                y_min="min(emissions_l)",
                y_max="max(emissions_l)",
            )
            .transform_calculate(
                lo="min(datum.x_min, datum.y_min)",
                hi="max(datum.x_max, datum.y_max)",
            )
            .transform_fold(["lo", "hi"], as_=["key", "v"])
            .mark_line(color="black", strokeDash=[4, 4], opacity=0.5)
            .encode(x="v:Q", y="v:Q")
        )

    data_full = connection.table("data").filter(
        f"subsector IN {SECTORS} AND emissions_r > 1e5 and emissions_l > 1e5"
    )
    (
        altair.Chart(data_full)
        .mark_point()
        .encode(
            x=altair.X(
                "emissions_r:Q",
                axis=altair.Axis(title="Industrial Emissions Portal", format="~s"),
                scale=altair.Scale(type="log", nice=False),
            ),
            y=altair.Y(
                "emissions_l:Q",
                axis=altair.Axis(title="Climate Trace", format="~s"),
                scale=altair.Scale(type="log", nice=False),
            ),
            color=altair.Color("sector:N", title="Sector"),
            shape=altair.Shape("sector:N", title="Sector"),
            tooltip=[
                "year",
                "unique_id_l",
                "unique_id_r",
                "source_name_l",
                "source_name_r",
                "subsector",
                altair.Tooltip("emissions_r:Q", title="tCO2 (IEP)", format=".2~s"),
                altair.Tooltip(
                    "emissions_l:Q", title="tCO2 (Climate Trace)", format=".2~s"
                ),
            ],
        )
        + diagonal(data_full)
    ).configure_legend(orient="top", direction="horizontal").properties(
        height=WIDTH, width=WIDTH
    ).save(OUTPUT / "figures" / "compare-scatter-full.pdf")

    data_industry = connection.table("data").filter(
        f"sector = 'Manufacturing' AND subsector IN {SECTORS} AND emissions_r > 1e5 and emissions_l > 1e5"
    )
    (
        altair.Chart(data_industry)
        .mark_point()
        .encode(
            x=altair.X(
                "emissions_r:Q",
                axis=altair.Axis(title="Industrial Emissions Portal", format="~s"),
                scale=altair.Scale(type="log", nice=False),
            ),
            y=altair.Y(
                "emissions_l:Q",
                axis=altair.Axis(title="Climate Trace", format="~s"),
                scale=altair.Scale(type="log", nice=False),
            ),
            color=altair.Color("subsector:N", title="Subsector"),
            shape=altair.Shape("subsector:N", title="Subsector"),
            tooltip=[
                "year",
                "unique_id_l",
                "unique_id_r",
                "source_name_l",
                "source_name_r",
                "subsector",
                altair.Tooltip("emissions_r:Q", title="tCO2 (IEP)", format=".2~s"),
                altair.Tooltip(
                    "emissions_l:Q", title="tCO2 (Climate Trace)", format=".2~s"
                ),
            ],
        )
        + diagonal(data_industry)
    ).configure_legend(orient="top", direction="horizontal").properties(
        height=WIDTH, width=WIDTH
    ).save(OUTPUT / "figures" / "compare-scatter-manufacturing.pdf")

    # %% regressions
    sample = (
        connection.table("data")
        .filter("gas = 'co2'")
        .select(
            dedent(
                """*,
                emissions_l - LAG(emissions_l, 1) OVER (PARTITION BY unique_id_l ORDER BY year) AS d_emissions_l,
                emissions_r - LAG(emissions_r, 1) OVER (PARTITION BY unique_id_l ORDER BY year) AS d_emissions_r
                """
            )
        )
        .filter(f"subsector IN {SECTORS}")
        .df()
    )
    fits_linear = pyfixest.feols(
        data=sample,
        fml="emissions_l ~ emissions_r",
        fsplit="sector",
        vcov={"CRV1": "unique_id_l"},
    )
    fits_log = pyfixest.feols(
        data=sample,
        fml="log(emissions_l) ~ log(emissions_r)",
        fsplit="sector",
        vcov={"CRV1": "unique_id_l"},
    )
    fits_fd = pyfixest.feols(
        data=sample,
        fml="d_emissions_l ~ d_emissions_r",
        fsplit="sector",
        vcov={"CRV1": "unique_id_l"},
    )
    maketables.ETable(
        [fits_linear, fits_log, fits_fd],
        labels=LABELS,
        cat_template="",
        model_stats=["N", "n_clusters", "r2"],
        drop=["Intercept"],
    ).save(
        type="tex",
        replace=True,
        file_name=(OUTPUT / "tables" / "regression-simple.tex").as_posix(),
    )

    fits_linear = pyfixest.feols(
        data=sample,
        fml="emissions_l ~ emissions_r | unique_id_l",
        fsplit="sector",
        vcov={"CRV1": "unique_id_l"},
    )
    fits_log = pyfixest.feols(
        data=sample,
        fml="log(emissions_l) ~ log(emissions_r) | unique_id_l",
        fsplit="sector",
        vcov={"CRV1": "unique_id_l"},
    )
    fits_fd = pyfixest.feols(
        data=sample,
        fml="d_emissions_l ~ d_emissions_r | unique_id_l",
        fsplit="sector",
        vcov={"CRV1": "unique_id_l"},
    )
    maketables.ETable(
        [fits_linear, fits_log, fits_fd],
        labels=LABELS,
        cat_template="",
        model_stats=["N", "n_clusters", "r2", "r2_within"],
    ).save(
        type="tex",
        replace=True,
        file_name=(OUTPUT / "tables" / "regression-fixed-effects.tex").as_posix(),
    )
