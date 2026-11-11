from functools import reduce

import altair

from climatetrace.utils import OUTPUT, WIDTH

altair.data_transformers.disable_max_rows()

import duckdb
from duckdb import DuckDBPyConnection, DuckDBPyRelation

from climatetrace.climatetrace import Version, load_emissions

# %% load
connection = duckdb.connect()
REFERENCE = Version.v4_1_0
ROW = (
    "sector",
    "subsector",
    "iso3_country",
    "source_name",
    "source_id",
    "start_time",
    "end_time",
    "gas",
)
connection.execute(
    f"""CREATE TYPE version AS ENUM ({", ".join(f"'{v.name}'" for v in Version)})"""
)


def load(version: Version, connection: DuckDBPyConnection) -> DuckDBPyRelation:
    return (
        load_emissions(version=version, connection=connection)
        .filter("sector IN ('power', 'manufacturing')")
        .filter("gas IN ('co2')")
        .select(
            f"'{version.name}'::version AS version, {', '.join(ROW)}, emissions_quantity"
        )
    )


reduce(
    lambda left, right: left.union(right),
    (load(version=version, connection=connection) for version in Version),
).select(
    f"""*,
    DENSE_RANK() OVER (ORDER BY {", ".join(ROW)}) AS facility_time,
    {", ".join(f"version = '{version.name}' AS {version.name}" for version in Version)}"""
).create("data")

# %% CDF of relative differences
cdf = connection.sql(
    f"""WITH
    delta AS (
        SELECT
            l.version,
            l.emissions_quantity AS other,
            r.emissions_quantity AS reference,
            LEAST(other/reference - 1, 1.0) AS delta_rel
        FROM data l 
        JOIN data r 
            USING ({", ".join(ROW)})
        WHERE r.version = '{REFERENCE.name}'
            AND l.version != r.version
            AND r.emissions_quantity > 0.0
    ),
    quantiles AS (
        SELECT
            version,
            approx_quantile(
                delta_rel,
                [i / 1000.0 FOR i IN range(1001)]::FLOAT[]
            ) AS vals 
        FROM delta 
        GROUP BY version
    )
    SELECT
        version,
        unnest(vals) AS relative_difference,
        (generate_subscripts(vals, 1) - 1) / 1000.0 AS cumulative_share
    FROM quantiles
    """
)

altair.Chart(cdf).mark_line(interpolate="step-after").encode(
    x=altair.X("relative_difference:Q").axis(format=".0%", title="Relative difference"),
    y=altair.Y("cumulative_share:Q").axis(title="Cumulative share", format=".0%"),
    color=altair.Color(
        "version:O",
        sort=[v.name for v in Version],
        scale=altair.Scale(scheme="blues"),
        title="Version",
    ),
).properties(width=WIDTH, height=WIDTH).save(
    OUTPUT / "figures" / "climate-trace-version-cdf.pdf"
)

# %% Pairwise correlations of levels and consecutive-month changes
connection.sql(
    """WITH
    series AS (
        SELECT
            facility_time,
            version,
            emissions_quantity,
            -- Demean using each version's own facility history before pairing.
            emissions_quantity - avg(emissions_quantity) OVER (
                PARTITION BY version, sector, subsector, iso3_country, source_id, gas
            ) AS within_emissions,
            CASE
                WHEN date_diff('month', lag(start_time) OVER w, start_time) = 1
                THEN emissions_quantity - lag(emissions_quantity) OVER w
            END AS change,
            CASE
                WHEN date_diff('month', lag(start_time) OVER w, start_time) = 1
                THEN LEAST(
                    emissions_quantity
                    / nullif(lag(emissions_quantity) OVER w, 0) - 1,
                    1.0
                )
            END AS relative_change
        FROM data 
        WINDOW w AS (
            PARTITION BY version, sector, subsector, iso3_country, source_id, gas
            ORDER BY start_time, end_time
        )
    )
    SELECT
        l.version AS version_x,
        r.version AS version_y,
        corr(l.emissions_quantity, r.emissions_quantity) AS "Levels",
        --corr(l.within_emissions, r.within_emissions) AS "Levels (within facility)",
        corr(l.change, r.change) AS "Changes (absolute)",
        --corr(l.relative_change, r.relative_change) AS "Changes (relative)"
    FROM series l
    JOIN series r USING (facility_time)
    GROUP BY l.version, r.version
    """
).create("pairwise_correlations")

# %%
altair.Chart(connection.table("pairwise_correlations")).transform_fold(
    [
        "Levels",
        # "Levels (within facility)",
        "Changes (absolute)",
        # "Changes (relative)",
    ],
    as_=["measure", "correlation"],
).mark_rect().encode(
    x=altair.X(
        "version_x:O",
        sort=[v.name for v in Version],
        title=None,
        axis=altair.Axis(
            # labelAngle=-45,
            labelExpr='replace(replace(replace(datum.label, "v", ""), "_", "."), "_", ".")',
        ),
    ),
    y=altair.Y(
        "version_y:O",
        sort=[v.name for v in Version],
        title=None,
        axis=altair.Axis(
            labelExpr='replace(replace(replace(datum.label, "v", ""), "_", "."), "_", ".")'
        ),
    ),
    color=altair.Color(
        "correlation:Q",
        scale=altair.Scale(domain=[0, 1], scheme="redblue"),
        title="Correlation",
    ),
    tooltip=[
        "version_x:N",
        "version_y:N",
        "measure:N",
        altair.Tooltip("correlation:Q", format=".3f"),
    ],
).properties(width=WIDTH / 1.5, height=WIDTH / 1.5).facet(
    facet=altair.Facet(
        "measure:N",
        sort=[
            "Levels ",
            # "Levels (within facility)",
            "Changes (absolute)",
            # "Changes (relative)",
        ],
        title=None,
    ),
    columns=2,
).save(OUTPUT / "figures" / "climate-trace-version-correlation.pdf")

# %%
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

version_order = [v.name for v in Version]
version_label_expr = 'replace(replace(replace(datum.label, "v", ""), "_", "."), "_", ".")'
altair.Chart(
    connection.table("data")
    .filter(f"source_id IN {source_ids}")
    .select("*, MAX(source_name) OVER (PARTITION BY source_id) AS facility")
).mark_line().encode(
    x=altair.X("start_time:T").axis(title=None),
    y=altair.Y("emissions_quantity:Q").axis(format="~s", title=None),
    color=altair.Color(
        "version:O",
        sort=version_order,
        scale=altair.Scale(domain=version_order),
        legend=altair.Legend(labelExpr=version_label_expr),
        title="Version",
    ),
    strokeDash=altair.StrokeDash(
        "version:O",
        sort=version_order,
        scale=altair.Scale(domain=version_order),
        legend=altair.Legend(labelExpr=version_label_expr),
        title="Version",
    ),
    facet=altair.Facet("facility", columns=2, title=None),
).resolve_scale(y="independent").properties(width=300, height=200).save(
    OUTPUT / "figures" / "climate-trace-version-individual-facilities.pdf"
)
