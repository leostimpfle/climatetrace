from pathlib import Path
from typing import Final

import duckdb
import iep
import maketables
import pyfixest

from climatetrace.utils import OUTPUT, map_iso3_to_iso2

LABELS: Final[dict[str, str]] = {
    "log(absolute_error)": r"$\ln\Delta^\text{abs}_f$",
    "log(uncertainty_share)": r"$\ln\operatorname{Uncertainty}_f$",
    "log(emissions_uncertainty)": r"$\ln\operatorname{Uncertainty}_f$",
    "log(emissions_l)": r"$\ln\operatorname{Emissions}_f^\text{ct}$",
    "log(emissions_r)": r"$\ln\operatorname{Emissions}_f^\text{iep}$",
    "sector": "Sector fixed effects",
}

ROOT: Final[Path] = Path(__file__).parents[1]
VERSION: Final[str] = "v5_11_0"
EMISSIONS_FILE: Final[Path] = (
    ROOT
    / "input"
    / f"trace-data-383422.climate_trace.emissions_sources_{VERSION}_power-manufacturing_co2.parquet"
)
UNCERTAINTY_FILE: Final[Path] = (
    ROOT
    / "input"
    / f"trace-data-383422.climate_trace.emissions_sources_uncertainty_{VERSION}_power-manufacturing.parquet"
)
MATCH_PROBABILITY_THRESHOLD: Final[float] = 0.8
YEARS: Final[tuple[int, ...]] = (2021, 2022, 2023, 2024)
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

connection = duckdb.connect()
links = connection.read_csv((ROOT / "scripts" / "links.csv").as_posix()).filter(
    f"match_probability > {MATCH_PROBABILITY_THRESHOLD}"
)

# Both tables now come from the same BigQuery release.
uncertainty = connection.read_parquet(UNCERTAINTY_FILE.as_posix()).filter("gas = 'co2'")
uncertainty_columns = uncertainty.select(
    "source_id, start_time, end_time, gas, "
    "capacity AS capacity_uncertainty, "
    "capacity_factor AS capacity_factor_uncertainty, "
    "activity AS activity_uncertainty, "
    "emissions_factor AS emissions_factor_uncertainty, "
    "emissions_quantity AS emissions_uncertainty"
)

# Join uncertainty before aggregating emissions, using the original time interval.
emissions = connection.read_parquet(EMISSIONS_FILE.as_posix()).select(
    """* EXCLUDE (sector),
    CASE WHEN subsector IN ('electricity-generation', 'heat-plants', 'other-energy-use')
        THEN 'power' ELSE 'manufacturing' END AS sector"""
)
# BigQuery's sector field can be null; recover it from the selected subsectors.
monthly = (
    emissions.filter(f"sector = 'power' OR subsector IN {SECTORS}")
    # Exclude CT records sourced from the validation inventory.
    .filter("NOT starts_with(lower(COALESCE(native_source_id, '')), 'eprtr')")
    .filter("gas = 'co2'")
    .join(links, condition="source_id = unique_id_l", how="inner")
    .join(
        uncertainty_columns,
        condition="source_id, start_time, end_time, gas",
        how="left",
    )
)
monthly.create_view("monthly")

# CT temporal disaggregation preserves annual variance as the sum of monthly variances.
# For native monthly estimates, this assumes zero covariance between monthly errors.
# Retain the fully correlated sum as a sensitivity benchmark; see uncertainty_methodology.md.
# Leave both annual measures missing if any monthly uncertainty is missing.
annual = monthly.aggregate(
    """source_id AS unique_id_l, unique_id_r, iso3_country,
    source_name AS source_name_l,
    UPPER(SUBSTRING(sector, 1, 1)) || SUBSTRING(sector, 2) AS sector,
    subsector, match_probability, gas, YEAR(start_time) AS year,
    SUM(emissions_quantity) AS emissions_l,
    CASE WHEN COUNT(emissions_uncertainty) = COUNT(*)
        THEN SQRT(SUM(POWER(emissions_uncertainty, 2))) END AS emissions_uncertainty,
    CASE WHEN COUNT(emissions_uncertainty) = COUNT(*)
        THEN SUM(emissions_uncertainty) END AS emissions_uncertainty_correlated"""
)
data_climatetrace = map_iso3_to_iso2(annual, connection=connection)

iep_data = (
    iep.facility.pollutant_release._load_raw(connection=connection)
    .join(
        iep.facility.facility._load_raw(connection=connection),
        condition="Facility_INSPIRE_ID",
        how="left",
    )
    .filter("pollutantCode = 'CO2' AND medium = 'AIR'")
    .filter("CountryCode NOT IN ('GB', 'NO')")
    .join(links, condition="Facility_INSPIRE_ID = unique_id_r", how="inner")
    .aggregate(
        """unique_id_l, unique_id_r, countryCode AS country_code,
        nameOfFeature AS source_name_r, reportingYear AS year,
        lower(pollutantCode) AS gas,
        SUM(totalPollutantQuantityKg)/1000 AS emissions_r"""
    )
)
data = data_climatetrace.join(
    iep_data, condition="year, unique_id_l, unique_id_r, gas", how="left"
)
data.create("data")
data = connection.table("data")

# Calculate discrepancies and uncertainty shares before averaging across years.
annual_sample = data.filter(
    f"year IN {YEARS} AND emissions_l > 0 AND emissions_r > 0 "
    "AND emissions_uncertainty IS NOT NULL"
).select(
    """*,
    emissions_l - emissions_r AS error,
    ABS(emissions_l - emissions_r) AS absolute_error,
    emissions_uncertainty / emissions_l AS uncertainty_share"""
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
    # fml="log(absolute_error) ~ log(emissions_uncertainty) | sector_technology",
    # fml="log(absolute_error) ~ log(uncertainty_share) | sector",
    data=regression_sample,  # .filter("sector = 'Manufacturing'"),
    vcov="HC1",
    fsplit="sector",
)
fit.summary()

models = fit.to_list()
table = maketables.ETable(
    [fit],
    labels=LABELS,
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
