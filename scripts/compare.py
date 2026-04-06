from pathlib import Path
from typing import Final

import altair
import duckdb
import iep
import maketables
import pyfixest

import climatetrace

OUTPUT: Final[Path] = Path(__file__).parents[1] / "latex"
SECTORS: Final[tuple[str, ...]] = (
    "electricity-generation",
    "aluminium",
    "cement",
    "iron-and-steel",
    # "lime",
    # "other-metals",
    "petrochemical-steam-cracking",
    "pulp-and-paper",
)

_LABELS: Final[dict[str, str]] = {
    "tco2_l": r"$\operatorname{Emissions}^\text{ct}_{ft}$",
    "tco2_r": r"$\operatorname{Emissions}^\text{iep}_{ft}$",
    "log(tco2_l)": r"$\ln\operatorname{Emissions}^\text{ct}_{ft}$",
    "log(tco2_r)": r"$\ln\operatorname{Emissions}^\text{iep}_{ft}$",
    "C(sector, contr.treatment('Power'))[T.Manufacturing]": r"$1_f^\text{Manufacturing}$",
    "unique_id_l": r"Facility fixed effects",
} | {
    f"C(subsector, contr.treatment('electricity-generation'))[T.{s}]": rf"$1_f^\text{{{s}}}$"
    for s in SECTORS
}
_WIDTH: Final[int] = 600
_HEIGHT: Final[int] = 600

if __name__ == "__main__":
    connection = duckdb.connect()
    links = connection.read_csv("links.csv")
    (
        climatetrace.climatetrace.load_emissions(connection=connection)
        .join(links, condition="source_id = unique_id_l", how="left")
        .filter("gas = 'co2'")
        .aggregate(
            "source_id AS unique_id_l, unique_id_r, iso3_country, source_name AS source_name_l, subsector, YEAR(start_time) AS year, SUM(emissions_quantity) AS tco2_l"
        )
        .create("climatetrace")
    )
    data_climatetrace = connection.table("climatetrace")
    data_iep = (
        iep.facility.pollutant_release.load(
            layout="long", sanitise=False, deduplicate=False, connection=connection
        )
        .filter("pollutantCode = 'CO2' AND medium = 'AIR'")
        .join(
            iep.facility.facility.load(connection=connection).select(
                "lower(Facility_INSPIRE_ID) AS Facility_INSPIRE_ID, nameOfFeature"
            ),
            condition="Facility_INSPIRE_ID",
            how="left",
        )
        .join(
            links,
            condition="lower(Facility_INSPIRE_ID) = lower(unique_id_r)",
            how="inner",
        )
        .aggregate(
            "unique_id_l, unique_id_r, nameOfFeature AS source_name_r, reportingYear AS year, SUM(totalPollutantQuantityKg)/1000 AS tco2_r"
        )
    )
    data_climatetrace.join(
        data_iep, condition="year, unique_id_l, unique_id_r", how="inner"
    ).select(
        "*, CASE WHEN subsector = 'electricity-generation' THEN 'Power' ELSE 'Manufacturing' END AS sector"
    ).create("data")

    # %%
    def diagonal(data):
        return (
            altair.Chart(data)
            .transform_aggregate(
                x_min="min(tco2_r)",
                x_max="max(tco2_r)",
                y_min="min(tco2_l)",
                y_max="max(tco2_l)",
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
        f"subsector IN {SECTORS} AND tco2_r > 1e5 and tco2_l > 1e5"
    )
    (
        altair.Chart(data_full)
        .mark_point()
        .encode(
            x=altair.X(
                "tco2_r:Q",
                axis=altair.Axis(title="Industrial Emissions Portal", format="~s"),
                scale=altair.Scale(type="log", nice=False),
            ),
            y=altair.Y(
                "tco2_l:Q",
                axis=altair.Axis(title="Climate Trace", format="~s"),
                scale=altair.Scale(type="log", nice=False),
            ),
            color=altair.Color("sector:N", title="Sector"),
            tooltip=[
                "year",
                "unique_id_l",
                "unique_id_r",
                "source_name_l",
                "source_name_r",
                "subsector",
                altair.Tooltip("tco2_r:Q", title="tCO2 (IEP)", format=".2~s"),
                altair.Tooltip("tco2_l:Q", title="tCO2 (Climate Trace)", format=".2~s"),
            ],
        )
        + diagonal(data_full)
    ).configure_legend(orient="top", direction="horizontal").properties(
        height=_WIDTH, width=_WIDTH
    ).save(OUTPUT / "figures" / "scatter-full.pdf")

    data_industry = connection.table("data").filter(
        f"sector = 'Manufacturing' AND subsector IN {SECTORS} AND tco2_r > 1e5 and tco2_l > 1e5"
    )
    (
        altair.Chart(data_industry)
        .mark_point()
        .encode(
            x=altair.X(
                "tco2_r:Q",
                axis=altair.Axis(title="Industrial Emissions Portal", format="~s"),
                scale=altair.Scale(type="log", nice=False),
            ),
            y=altair.Y(
                "tco2_l:Q",
                axis=altair.Axis(title="Climate Trace", format="~s"),
                scale=altair.Scale(type="log", nice=False),
            ),
            color=altair.Color("subsector:N", title="Subsector"),
            tooltip=[
                "year",
                "unique_id_l",
                "unique_id_r",
                "source_name_l",
                "source_name_r",
                "subsector",
                altair.Tooltip("tco2_r:Q", title="tCO2 (IEP)", format=".2~s"),
                altair.Tooltip("tco2_l:Q", title="tCO2 (Climate Trace)", format=".2~s"),
            ],
        )
        + diagonal(data_industry)
    ).configure_legend(orient="top", direction="horizontal").properties(
        height=_WIDTH, width=_WIDTH
    ).save(OUTPUT / "figures" / "scatter-manufacturing.pdf")

    # %%
    fits_linear = pyfixest.feols(
        data=connection.table("data")
        .filter(f"subsector IN {SECTORS} AND tco2_r > 1e3 and tco2_l > 1e3")
        .df(),
        fml="tco2_l ~ tco2_r",
        fsplit="sector",
        vcov={"CRV1": "unique_id_l"},
    )
    fits_log = pyfixest.feols(
        data=connection.table("data")
        .filter(f"subsector IN {SECTORS} AND tco2_r > 1e3 and tco2_l > 1e3")
        .df(),
        fml="log(tco2_l) ~ log(tco2_r)",
        fsplit="sector",
        vcov={"CRV1": "unique_id_l"},
    )
    maketables.ETable(
        [fits_linear, fits_log],
        labels=_LABELS,
        cat_template="",
        model_stats=["N", "n_clusters", "r2"],
        drop=["Intercept"],
    ).save(
        type="tex",
        replace=True,
        file_name=(OUTPUT / "tables" / "regression-simple.tex").as_posix(),
    )

    fits_linear = pyfixest.feols(
        data=connection.table("data")
        .filter(f"subsector IN {SECTORS} AND tco2_r > 1e3 and tco2_l > 1e3")
        .df(),
        fml="tco2_l ~ tco2_r | unique_id_l",
        fsplit="sector",
        vcov={"CRV1": "unique_id_l"},
    )
    fits_log = pyfixest.feols(
        data=connection.table("data")
        .filter(f"subsector IN {SECTORS} AND tco2_r > 1e3 and tco2_l > 1e3")
        .df(),
        fml="log(tco2_l) ~ log(tco2_r) | unique_id_l",
        fsplit="sector",
        vcov={"CRV1": "unique_id_l"},
    )
    maketables.ETable(
        [fits_linear, fits_log],
        labels=_LABELS,
        cat_template="",
        model_stats=["N", "n_clusters", "r2", "r2_within"],
    ).save(
        type="tex",
        replace=True,
        file_name=(OUTPUT / "tables" / "regression-fixed-effects.tex").as_posix(),
    )
