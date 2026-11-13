from pathlib import Path
from textwrap import dedent
from typing import Final

import altair
import duckdb
import iep
import maketables
import pandas as pd
import pyfixest
from duckdb import DuckDBPyRelation

import climatetrace
from climatetrace.utils import OUTPUT, WIDTH, map_iso3_to_iso2

# Glass and lime are excluded because agreement with IEP suggests shared inputs.
SECTORS: Final[tuple[str, ...]] = (
    "electricity-generation",
    "aluminum",
    "cement",
    "iron-and-steel",
    "other-metals",
    "petrochemical-steam-cracking",
    "pulp-and-paper",
)
RATIO_AXIS: Final[altair.Axis] = altair.Axis(
    title="Climate Trace / Indusrial Emissions Portal",
    format=".2f",
    tickCount=7,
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


def custom_model_stats(
    fits: list,
    include_within_r2: bool = False,
    include_average: bool = True,
) -> dict[str, list[str]]:
    """Build footer rows in the intended display order."""
    models = [fit for fits_by_split in fits for fit in fits_by_split.to_list()]
    stats = {
        "Facilities": [f"{fit._G[0]:,.0f}" for fit in models],
        "Observations": [f"{fit._N:,.0f}" for fit in models],
        r"$R^2$": [f"{fit._r2:.2f}" for fit in models],
    }
    if include_within_r2:
        stats[r"Within $R^2$"] = [f"{fit._r2_within:.2f}" for fit in models]
    stats |= {"RMSE": [f"{fit._rmse:,.2f}" for fit in models]}
    if include_average:
        stats |= {
            r"$\overline{\operatorname{Emissions}}_{ft}^{\text{iep}}$": [
                f"{fit._X[:, -1].mean():,.2f}" for fit in models
            ]
        }
    return stats


def diagonal(data: DuckDBPyRelation) -> altair.Chart:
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


VERSION: Final = climatetrace.climatetrace.Version.v5_12_0
MATCH_PROBABILITY_THRESHOLD: Final[float] = 0.8
YEARS: Final[tuple[int, ...]] = (2021, 2022, 2023, 2024)


def prepare_climatetrace(
    links: DuckDBPyRelation,
    version: climatetrace.climatetrace.Version,
    connection: duckdb.DuckDBPyConnection,
    *,
    include_uncertainty: bool = False,
    matched_only: bool = False,
) -> tuple[DuckDBPyRelation, DuckDBPyRelation]:
    """Return annual comparison emissions and their monthly source rows."""
    monthly = (
        climatetrace.climatetrace.load_emissions(version=version, connection=connection)
        .filter(f"sector = 'power' OR subsector IN {SECTORS}")
        .join(
            links,
            condition="source_id = unique_id_l",
            how="inner" if matched_only else "left",
        )
        .filter("gas IN ('co2', 'nox')")
    )
    if include_uncertainty:
        monthly = monthly.join(
            climatetrace.climatetrace.load_emissions_uncertainty(
                version=version,
                connection=connection,
            ).select(
                "source_id, start_time, end_time, gas, "
                "emissions_quantity AS emissions_uncertainty"
            ),
            condition="source_id, start_time, end_time, gas",
            how="left",
        )
    uncertainty_aggregation = ""
    if include_uncertainty:
        uncertainty_aggregation = """
            , CASE WHEN COUNT(emissions_uncertainty) = COUNT(*)
                THEN SQRT(SUM(POWER(emissions_uncertainty, 2))) END AS emissions_uncertainty
            , CASE WHEN COUNT(emissions_uncertainty) = COUNT(*)
                THEN SUM(emissions_uncertainty) END AS emissions_uncertainty_correlated
        """
    annual = monthly.aggregate(
        f"""source_id AS unique_id_l,
            unique_id_r,
            iso3_country,
            source_name AS source_name_l,
            UPPER(SUBSTRING(sector, 1, 1)) || SUBSTRING(sector, 2) AS sector,
            subsector,
            match_probability,
            gas,
            YEAR(start_time) AS year,
            SUM(emissions_quantity) AS emissions_l
            {uncertainty_aggregation}
            """
    )

    return map_iso3_to_iso2(annual, connection=connection), monthly


def prepare_iep(
    links: DuckDBPyRelation, connection: duckdb.DuckDBPyConnection
) -> DuckDBPyRelation:
    """Prepare annual IEP emissions for the supplied facility links."""
    return (
        # iep.facility.pollutant_release.load(
        #     sanitise=False, deduplicate=False, connection=connection
        # )
        iep.facility.pollutant_release._load_raw(connection=connection)
        .join(
            iep.facility.facility._load_raw(connection=connection),
            condition="Facility_INSPIRE_ID",
            how="left",
        )
        .filter("pollutantCode IN ('CO2', 'NOX') AND medium = 'AIR'")
        # UK and Norway do not report to IEP over Climate Trace's sample period
        .filter("CountryCode NOT IN ('GB', 'NO')")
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
    )


if __name__ == "__main__":
    connection = duckdb.connect()

    # Load links.csv
    print("Loading links.csv...")
    links_path = Path(__file__).with_name("links.csv")
    links = connection.read_csv(links_path.as_posix()).filter(
        f"match_probability > {MATCH_PROBABILITY_THRESHOLD}"
    )

    data_climatetrace, monthly = prepare_climatetrace(
        links, VERSION, connection, include_uncertainty=True
    )
    prepare_iep(links, connection).create("iep")

    data_climatetrace.join(
        connection.table("iep"),
        condition="year, unique_id_l, unique_id_r, gas",
        how="left",
    ).create("data")

    match_share = connection.sql(
        dedent(
            """WITH facility_year AS (
                SELECT
                    ct.unique_id_l,
                    ct.sector,
                    ct.subsector,
                    ct.year,
                    ct.emissions_l,
                    ct.emissions_r
                FROM data AS ct
                WHERE ct.gas = 'co2'
                    -- Restrict the denominator to facilities in countries that
                    -- report to the IEP. A facility that is matched to an IEP
                    -- reporting obligation is in scope by definition, so keep it
                    -- even when the country comparison fails: iso2_country comes
                    -- from a left join on a fixed ISO3->ISO2 map and can be NULL
                    -- or use a different convention than IEP's countryCode, and
                    -- such facilities would otherwise drop out of this table
                    -- while remaining in the regression sample.
                    AND (
                        EXISTS (
                            SELECT 1
                            FROM iep AS i
                            WHERE i.unique_id_l = ct.unique_id_l
                        )
                        OR ct.iso2_country IN (
                            SELECT DISTINCT country_code FROM iep
                        )
                    )
            ),
            facility AS (
                SELECT
                    unique_id_l,
                    sector,
                    subsector,
                    SUM(emissions_l) AS emissions_l,
                    BOOL_OR(
                        emissions_l IS NOT NULL AND emissions_r IS NOT NULL
                    ) AS matched
                FROM facility_year
                GROUP BY unique_id_l, sector, subsector
            )
            SELECT
                COALESCE(sector, 'All sectors') AS "Sector",
                COALESCE(subsector, 'Total') AS "Climate Trace Subsector",
                COUNT(*) AS Total,
                COUNT(*) FILTER (matched) AS "Matched",
                COUNT(*) FILTER (matched) / COUNT(*) AS "Matched facilities",
                COALESCE(SUM(emissions_l) FILTER (matched), 0)
                    / SUM(emissions_l) AS "Matched emissions"
            FROM facility
            GROUP BY GROUPING SETS ((sector, subsector), ())
            ORDER BY GROUPING(sector), sector, GROUPING(subsector), subsector"""
        )
    )
    match_share_data = match_share.df()
    match_share_data["Sector"] = pd.Categorical(
        match_share_data["Sector"],
        categories=["All sectors", "Power", "Manufacturing"],
        ordered=True,
    )
    match_share_table = maketables.DTable(
        match_share_data,
        vars=["Total", "Matched", "Matched facilities", "Matched emissions"],
        stats=["mean"],
        bycol=["Sector", "Climate Trace Subsector"],
        hide_stats=True,
        observed=True,
        rgroup_sep="",
        labels={
            "Total": "Facilities",
            "Matched": "Matched",
            "Matched facilities": "Matched Facilities",
            "Matched emissions": "Matched Emissions",
        },
        format_spec={
            "Total": ",.0f",
            "Matched": ",.0f",
            "Matched facilities": ".1%",
            "Matched emissions": ".1%",
        },
        notes=None,  # ty: ignore[invalid-argument-type]
    )
    match_share_table.df = match_share_table.df.T
    match_share_table.rgroup_display = True
    match_share_path = OUTPUT / "tables" / "match-share.tex"
    match_share_tex = match_share_table.make(
        type="tex",
        tex_style={
            "tab_width": None,
            "data_align": "c",
            "first_row_addlinespace": None,
            "data_addlinespace": None,
            "rgroup_addlinespace": "1ex",
        },
    )
    match_share_path.write_text(match_share_tex.replace("%", r"\%"), encoding="utf-8")

    # %% scatter plots
    opacity: Final[float] = 0.9
    size: Final[float] = 10
    stroke_width = 1
    data_full = (
        connection.table("data")
        .select("*, emissions_l / emissions_r AS ct_iep_ratio")
        .filter(f"subsector IN {SECTORS} AND emissions_r > 1e5 and emissions_l > 1e5")
    )
    full_scatter = altair.Chart(data_full).mark_point(
        opacity=opacity, size=size, strokeWidth=stroke_width
    ).encode(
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
    ).properties(width=WIDTH, height=WIDTH) + diagonal(data_full)

    full_bland_altman = altair.Chart(data_full).mark_point(
        opacity=opacity, size=size, strokeWidth=stroke_width
    ).encode(
        x=altair.X(
            "emissions_r:Q",
            axis=altair.Axis(title="Industrial Emissions Portal", format="~s"),
            scale=altair.Scale(type="log", nice=False),
        ),
        y=altair.Y(
            "ct_iep_ratio:Q",
            axis=RATIO_AXIS,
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
            altair.Tooltip("ct_iep_ratio:Q", title="CT / IEP", format=".2f"),
        ],
    ).properties(width=WIDTH, height=WIDTH) + altair.Chart(
        altair.Data(values=[{"ct_iep_ratio": 1}])
    ).mark_rule(color="black", strokeDash=[4, 4], opacity=0.6).encode(
        y="ct_iep_ratio:Q"
    )
    full = (
        (full_scatter | full_bland_altman)
        .resolve_scale(color="shared")
        .configure_legend(orient="top", direction="horizontal")
        # .properties(height=WIDTH, width=WIDTH)
    )
    full.save(OUTPUT / "figures" / "compare-scatter-full.html")
    full.save(OUTPUT / "figures" / "compare-scatter-full.pdf")

    data_industry = (
        connection.table("data")
        .select("*, emissions_l / emissions_r AS ct_iep_ratio")
        .filter(
            f"sector = 'Manufacturing' AND subsector IN {SECTORS} AND emissions_r > 1e5 and emissions_l > 1e5"
        )
    )
    manufacturing_scatter = altair.Chart(data_industry).mark_point(
        opacity=opacity, size=size, strokeWidth=stroke_width
    ).encode(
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
    ).properties(width=WIDTH, height=WIDTH) + diagonal(data_full)

    manufacturing_bland_altman = altair.Chart(data_industry).mark_point(
        opacity=opacity, size=size, strokeWidth=stroke_width
    ).encode(
        x=altair.X(
            "emissions_r:Q",
            axis=altair.Axis(title="Industrial Emissions Portal", format="~s"),
            scale=altair.Scale(type="log", nice=False),
        ),
        y=altair.Y(
            "ct_iep_ratio:Q",
            axis=RATIO_AXIS,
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
            altair.Tooltip("ct_iep_ratio:Q", title="CT / IEP", format=".2f"),
        ],
    ).properties(width=WIDTH, height=WIDTH) + altair.Chart(
        altair.Data(values=[{"ct_iep_ratio": 1}])
    ).mark_rule(color="black", strokeDash=[4, 4], opacity=0.6).encode(
        y="ct_iep_ratio:Q"
    )
    manufacturing = (
        (manufacturing_scatter | manufacturing_bland_altman)
        .resolve_scale(color="shared")
        .configure_legend(orient="top", direction="horizontal")
        # .properties(height=WIDTH, width=WIDTH)
    )
    manufacturing.save(OUTPUT / "figures" / "compare-scatter-manufacturing.html")
    manufacturing.save(OUTPUT / "figures" / "compare-scatter-manufacturing.pdf")

    # %% facility examples
    source_ids: tuple[int, ...] = (
        1896644,  #'Aalborg Portland Holding A/S Aalborg 1'),
        42546247,  # 'Sant Vicent dels Horts Cement Plant'),
        4402949,  # 'Maritsa Iztok-2 power station'),
        18648342,  # 'BASF Antwerpen, NV Antwerp '),
        1566806,  #'ArcelorMittal Asturias (Aviles) steel plant'),
        25450821,  # 'Fiume Santo power station'),
        1566429,  # 'Voestalpine Stahl Linz steel plant'),
        447950,  #'Siekierki power station')
    )
    tmp = connection.sql(
        f"""WITH restricted AS (
            SELECT
                source_name_l AS Facility,
                year AS Period,
                subsector,
                emissions_l AS "Climate Trace",
                emissions_r AS "Industrial Emissions Portal"
            FROM data
            WHERE unique_id_l IN {source_ids}
            AND gas = 'co2'
            AND Period < 2025
        ),
        long AS (
            UNPIVOT restricted
            ON "Climate Trace", "Industrial Emissions Portal" 
            INTO
                NAME Source 
                VALUE tCO2
        )
        SELECT *, MAKE_DATE(Period, 1, 1) AS date FROM long 
        """
    )
    altair.Chart(tmp).mark_line(
        point=altair.OverlayMarkDef(size=60, filled=False),
        strokeWidth=2,
    ).encode(
        x=altair.X("Period:O").axis(title=None, labelAngle=0),
        y=altair.Y("tCO2:Q").axis(title=None, format="~s"),
        color="Source:N",
        strokeDash="Source:N",
        # shape="Source:N",
        # row=altair.Row("subsector:N", title=None),
        # column=altair.Column("Facility:N", title=None),
        facet=altair.Facet("Facility:N", columns=2, title=None),
        # detail="Facility:N",
    ).configure_legend(orient="top", direction="horizontal").resolve_scale(
        y="independent"
    ).configure_axis(
        grid=True,
    ).configure_view(stroke=None).properties(width=300, height=200).save(
        OUTPUT / "figures" / "individual-facilities.pdf"
    )
    # %% regressions
    sample = (
        connection.table("data").filter("gas = 'co2'").filter(f"subsector IN {SECTORS}")
    )
    high_confidence_sample = sample.filter("match_probability >= 0.99")
    fits_high_confidence = [
        pyfixest.feols(
            data=high_confidence_sample,
            fml="emissions_l ~ emissions_r",
            split="sector",
            vcov={"CRV1": "unique_id_l"},
        ),
        pyfixest.feols(
            data=high_confidence_sample,
            fml="log(emissions_l) ~ log(emissions_r)",
            split="sector",
            vcov={"CRV1": "unique_id_l"},
        ),
    ]
    maketables.ETable(
        fits_high_confidence,
        model_heads=[
            f"{s}".capitalize()
            for fit in fits_high_confidence
            for s in fit.tidy()["Sample"].drop_duplicates()
        ],
        labels=LABELS,
        cat_template="",
        model_stats=[],
        custom_model_stats=custom_model_stats(fits_high_confidence),
        notes=None,  # ty:ignore[invalid-argument-type]
    ).save(
        type="tex",
        replace=True,
        file_name=(OUTPUT / "tables" / "regression-high-confidence.tex").as_posix(),
    )
    fits_level = [
        pyfixest.feols(
            data=sample,
            fml="emissions_l ~ emissions_r",
            fsplit="sector",
            vcov={"CRV1": "unique_id_l"},
        ),
        # pyfixest.feols(
        #     data=sample,
        #     fml="log(emissions_l) ~ log(emissions_r)",
        #     fsplit="sector",
        #     vcov={"CRV1": "unique_id_l"},
        # ),
    ]
    maketables.ETable(
        fits_level,
        model_heads=[
            f"{s}".capitalize()
            for fit in fits_level
            for s in fit.tidy()["Sample"].drop_duplicates()
        ],
        labels=LABELS,
        cat_template="",
        model_stats=[],
        custom_model_stats=custom_model_stats(fits_level),
        # drop=["Intercept"],
        notes=None,  # ty:ignore[invalid-argument-type]
    ).save(
        type="tex",
        replace=True,
        file_name=(OUTPUT / "tables" / "regression-levels.tex").as_posix(),
    )
    fits_log = [
        pyfixest.feols(
            data=sample,
            fml="log(emissions_l) ~ log(emissions_r)",
            fsplit="sector",
            vcov={"CRV1": "unique_id_l"},
        ),
    ]
    maketables.ETable(
        fits_log,
        model_heads=[
            f"{s}".capitalize()
            for fit in fits_log
            for s in fit.tidy()["Sample"].drop_duplicates()
        ],
        labels=LABELS,
        cat_template="",
        model_stats=[],
        custom_model_stats=custom_model_stats(fits_log, include_average=False),
        # drop=["Intercept"],
        notes=None,  # ty:ignore[invalid-argument-type]
    ).save(
        type="tex",
        replace=True,
        file_name=(OUTPUT / "tables" / "regression-logs.tex").as_posix(),
    )
    fits_fe = [
        pyfixest.feols(
            data=sample,
            fml="emissions_l ~ emissions_r | unique_id_l",
            fsplit="sector",
            vcov={"CRV1": "unique_id_l"},
        ),
        pyfixest.feols(
            data=sample,
            fml="log(emissions_l) ~ log(emissions_r) | unique_id_l",
            fsplit="sector",
            vcov={"CRV1": "unique_id_l"},
        ),
    ]

    maketables.ETable(
        fits_fe,
        model_heads=[
            f"{s}".capitalize()
            for fit in fits_fe
            for s in fit.tidy()["Sample"].drop_duplicates()
        ],
        labels=LABELS,
        cat_template="",
        model_stats=[],
        custom_model_stats=custom_model_stats(
            fits_fe, include_within_r2=True, include_average=False
        ),
        notes=None,  # ty:ignore[invalid-argument-type]
    ).save(
        type="tex",
        replace=True,
        file_name=(OUTPUT / "tables" / "regression-fixed-effects.tex").as_posix(),
    )

    # %% uncertainty analysis
    uncertainty_labels = {
        "log(absolute_error)": r"$\ln\Delta^\text{abs}_f$",
        "log(uncertainty_share)": r"$\ln\operatorname{Uncertainty}_f$",
        "log(emissions_uncertainty)": r"$\ln\operatorname{Uncertainty}_f$",
        "log(emissions_l)": r"$\ln\operatorname{Emissions}_f^\text{ct}$",
        "log(emissions_r)": r"$\ln\operatorname{Emissions}_f^\text{iep}$",
        "sector": "Sector fixed effects",
        "sector_technology": "Sector-technology fixed effects",
    }

    # Calculate discrepancies and uncertainty shares before averaging across years.
    annual_sample = (
        connection.table("data")
        .filter(
            f"year IN {YEARS} AND emissions_l > 0 AND emissions_r > 0 "
            "AND emissions_uncertainty IS NOT NULL AND gas = 'co2'"
        )
        .select(
            """*,
        emissions_l - emissions_r AS error,
        ABS(emissions_l - emissions_r) AS absolute_error,
        emissions_uncertainty / emissions_l AS uncertainty_share"""
        )
    )
    annual_sample.create_view("annual_sample")

    # Keep all technology/fuel components observed in the matched comparison years.
    # Comma-separated mixtures can appear in different orders in source_type.
    technologies = connection.sql(
        """SELECT m.source_id AS unique_id_l,
        STRING_AGG(DISTINCT TRIM(t.technology), ', ' ORDER BY TRIM(t.technology)) AS source_type
        FROM monthly AS m
        INNER JOIN annual_sample AS a
            ON m.source_id = a.unique_id_l AND m.unique_id_r = a.unique_id_r
            AND YEAR(m.start_time) = a.year AND m.gas = a.gas
        CROSS JOIN UNNEST(STRING_SPLIT(
            COALESCE(NULLIF(TRIM(m.source_type), ''), 'unknown'), ','
        )) AS t(technology)
        GROUP BY m.source_id"""
    )

    # One row per facility. These are means of annual measures, not uncertainties
    # of multi-year means. Mean absolute error does not cancel signed discrepancies.
    sample = (
        annual_sample.aggregate(
            """unique_id_l, unique_id_r, gas,
            ANY_VALUE(source_name_l) AS source_name_l,
            ANY_VALUE(source_name_r) AS source_name_r,
            ANY_VALUE(iso3_country) AS iso3_country,
            ANY_VALUE(iso2_country) AS iso2_country,
            ANY_VALUE(sector) AS sector, ANY_VALUE(subsector) AS subsector,
            MIN(match_probability) AS match_probability,
            COUNT(DISTINCT year) AS n_years,
            STRING_AGG(DISTINCT year::VARCHAR, ', ' ORDER BY year::VARCHAR) AS years,
            AVG(emissions_l) AS emissions_l, AVG(emissions_r) AS emissions_r,
            AVG(error) AS error, AVG(absolute_error) AS absolute_error,
            AVG(emissions_uncertainty) AS emissions_uncertainty,
            AVG(emissions_uncertainty_correlated) AS emissions_uncertainty_correlated,
            AVG(uncertainty_share) AS uncertainty_share"""
        )
        .join(technologies, condition="unique_id_l", how="left")
        .select("*, subsector || ' / ' || source_type AS sector_technology")
    )
    sample.create_view("facility_sample")
    balanced_sample = sample.filter(f"n_years = {len(YEARS)}")

    # Descriptive comparisons between technology groups, equally weighting facilities.
    technology_summary = sample.aggregate(
        """sector, subsector, source_type, sector_technology,
        COUNT(*) AS facilities,
        AVG(n_years) AS mean_years,
        AVG(emissions_l) AS mean_emissions_l, AVG(emissions_r) AS mean_emissions_r,
        AVG(absolute_error) AS mean_absolute_error,
        AVG(uncertainty_share) AS mean_uncertainty_share"""
    ).order("sector, subsector, source_type")

    regression_sample = sample.filter("absolute_error > 0 AND uncertainty_share > 0")

    # Manufacturing: between-facility association, with and without a size control.
    fit = pyfixest.feols(
        # fml="log(absolute_error) ~ log(uncertainty_share) + sw(1, log(emissions_r))",
        # fml="log(absolute_error) ~ log(emissions_uncertainty) + sw(1, log(emissions_r))",
        fml="log(absolute_error) ~ log(emissions_uncertainty) | sector_technology ",
        # fml="log(absolute_error) ~ log(uncertainty_share) | sector",
        data=regression_sample,  # .filter("sector = 'Manufacturing'"),
        vcov="HC1",
        fsplit="sector",
    )
    fit.summary()

    models = fit.to_list()
    table = maketables.ETable(
        [fit],
        labels=uncertainty_labels,
        cat_template="",
        model_heads=[
            f"{s}".capitalize()
            for fit in models
            for s in fit.tidy()["Sample"].drop_duplicates()
        ],
        model_stats=[],
        custom_model_stats={
            # Each observation is one facility after collapsing across years.
            "Facilities": [f"{model._N:,.0f}" for model in models],
            "Observations": [f"{model._N:,.0f}" for model in models],
            r"$R^2$": [f"{model._r2:.2f}" for model in models],
            "RMSE": [f"{model._rmse:,.2f}" for model in models],
        },
        notes=None,  # ty:ignore[invalid-argument-type]
    )
    table.save(
        type="tex",
        replace=True,
        file_name=(OUTPUT / "tables" / "regression-uncertainty.tex").as_posix(),
    )

    # Additional fixed effects compare facilities in the same technology group.
    fit_technology = pyfixest.feols(
        fml="log(absolute_error) ~ log(uncertainty_share) + log(emissions_r) | sector_technology",
        data=regression_sample,
        vcov="HC1",
        fsplit="sector",
    )
    fit_technology.summary()
