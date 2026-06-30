import duckdb
import gem
import iep
import maketables
import pyfixest

import climatetrace
from climatetrace.utils import OUTPUT
from scripts.compare import LABELS

links = duckdb.read_csv("links.csv")
climatetrace.climatetrace.load_emissions().create("climatetrace")
iep.facility.pollutant_release._load_raw().create("iep")
gem.power.tracker().create("gem_power")
gem.cement.tracker().create("gem_cement")


# %% Cross-walk direct matching via Global Energy Monitor
path_to_matching = r"/Users/leonardstimpfle/code/ifd/ifd/_input/facilities.csv"
matching = duckdb.sql(
    f"""WITH matching AS (
        SELECT
            *,
            CASE
                WHEN source = 'gem' AND code = 'gem_plant_id' THEN identifier
            END AS gem_plant_id
        FROM read_csv('{path_to_matching}')
    ),
    with_gem_identifier AS (
        SELECT 
            l.plant_id,
            COALESCE(r.gem_location_id, l.gem_plant_id) AS gem_plant_id,
            r.gem_unit_phase_id
        FROM matching l
        LEFT JOIN gem_power r
        ON l.identifier = r.gem_unit_phase_id
        WHERE source = 'gem'
    ),
    with_facility_inspire_id AS (
        SELECT * FROM with_gem_identifier 
        RIGHT JOIN (
            SELECT plant_id, identifier AS Facility_INSPIRE_ID FROM matching
            WHERE source = 'iep' AND code = 'Facility_INSPIRE_ID'
        )
        USING (plant_id)
    )
    SELECT DISTINCT
        Facility_INSPIRE_ID,
        gem_plant_id 
    FROM with_facility_inspire_id
    WHERE Facility_INSPIRE_ID NOT NULL 
    QUALIFY COUNT(DISTINCT gem_plant_id) OVER (PARTITION BY Facility_INSPIRE_ID) = 1
    """
)
gem_plants = (
    duckdb.table("gem_power")
    .select("gem_location_id AS gem_plant_id, plant_project_name AS source_name")
    .distinct()
    .union(
        duckdb.table("gem_cement")
        .select("gem_plant_id, gem_asset_name_english AS source_name")
        .distinct()
    )
)
climatetrace_plants = (
    duckdb.table("climatetrace")
    .filter("gas = 'co2'")
    .aggregate("source_id, source_name, MEDIAN(emissions_quantity) AS emissions")
    .distinct()
)
deterministic_matches = climatetrace_plants.join(
    gem_plants, condition="source_name", how="inner"
).join(matching, condition="gem_plant_id", how="inner")


# %%
comparison = links.select(
    "unique_id_l AS source_id, unique_id_r AS probabilistic"
).join(
    deterministic_matches.select(
        "source_id, source_name, emissions, Facility_INSPIRE_ID AS deterministic"
    ),
    condition="source_id",
    how="outer",
)

comparison.aggregate(
    "source_id, MAX(emissions) AS emissions, BOOL_OR(probabilistic = deterministic) AS match"
).filter("NOT match AND emissions > 0.0").order("emissions DESC")
# comparison.filter("deterministic NOT NULL AND probabilistic != deterministic")

# %% sensitivity of regression results

data_climatetrace = (
    duckdb.table("climatetrace")
    .filter("(sector = 'power' OR subsector = 'cement') AND gas = 'co2'")
    .join(
        links.select("unique_id_l AS source_id, unique_id_r AS Facility_INSPIRE_ID"),
        condition="source_id",
        how="inner",
    )
    .aggregate(
        "YEAR(start_time) AS reportingYear, sector, subsector, source_id, SUM(emissions_quantity) AS emissions_l"
    )
)
data_iep = (
    duckdb.table("iep")
    .filter("pollutantCode = 'CO2' AND medium = 'AIR'")
    .join(
        links.select("unique_id_l AS source_id, unique_id_r AS Facility_INSPIRE_ID"),
        condition="Facility_INSPIRE_ID",
        how="inner",
    )
    .aggregate(
        "source_id, reportingYear, SUM(totalPollutantQuantityKg)/1e3 AS emissions_r"
    )
)
data = (
    data_climatetrace.join(data_iep, condition="reportingYear, source_id", how="left")
    .join(
        comparison.aggregate(
            "source_id, BOOL_OR(probabilistic = deterministic) AS validated"
        ),
        condition="source_id",
        how="left",
    )
    .select("* REPLACE(COALESCE(validated, FALSE) AS validated)")
)
fits = []
for sector in [
    "sector = 'power'",
    "subsector = 'cement'",
]:
    for formula in [
        "emissions_l ~ emissions_r | source_id",
        "log(emissions_l) ~ log(emissions_r) | source_id",
    ]:
        for sample in ["TRUE", "validated"]:
            fit = pyfixest.feols(
                data=data.filter(f"{sector} AND {sample}"),
                fml=formula,
                vcov={"CRV1": "source_id"},
            )
            fits.append(fit)

maketables.ETable(
    fits,
    model_heads=["Power"] * 4 + ["Cement"] * 4,
    head_order="hd",
    labels=LABELS,
    cat_template="",
    model_stats=["N", "n_clusters", "r2", "r2_within"],
).save(
    type="tex",
    replace=True,
    file_name=(OUTPUT / "tables" / "regression-link-validation.tex").as_posix(),
)

# %% Check non-unique gem_location_ids in mapping. This is now directly tested in ifd
# duckdb.sql(
#     f"""WITH matching AS (
#         SELECT
#             *
#         FROM read_csv('{path_to_matching}')
#     ),
#     with_gem_location_id AS (
#         SELECT
#             l.*,
#             r.gem_location_id
#         FROM matching l
#         INNER JOIN gem r
#         ON l.identifier = r.gem_unit_phase_id
#         WHERE source = 'gem' AND code = 'gem_unit_phase_id'
#     ),
#     duplicate AS (
#         SELECT
#             plant_id,
#             facility,
#             gem_location_id,
#             MAX(identifier) AS gem_unit_phase_id
#         FROM with_gem_location_id
#         GROUP BY plant_id, facility, gem_location_id
#         QUALIFY COUNT(DISTINCT gem_location_id) OVER(PARTITION BY plant_id) > 1
#         ORDER BY facility, gem_location_id, gem_unit_phase_id
#     )
# --     SELECT * FROM with_gem_location_id WHERE plant_id = 945
#     SELECT * FROM duplicate
#     """
# )
