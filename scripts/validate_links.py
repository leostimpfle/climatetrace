import duckdb
import gem
import iep

import climatetrace

links = duckdb.read_csv("links.csv")
climatetrace.climatetrace.load_emissions().create("climatetrace")
iep.facility.pollutant_release._load_raw().create("iep")
gem.power.tracker().create("gem")

# climate trace uses E-PRTR/IEP
# ct.filter("starts_with(native_source_id, 'eprtr')")


# %% Cross-walk direct matching via Global Energy Monitor
path_to_matching = r"/Users/leonardstimpfle/code/ifd/ifd/_input/facilities.csv"
matching = duckdb.sql(
    f"""WITH matching AS (
        SELECT
            *
        FROM read_csv('{path_to_matching}')
    ),
    with_gem_location_id AS (
        SELECT 
            plant_id,
            gem_location_id,
            gem_unit_phase_id
        FROM matching l
        INNER JOIN (
            SELECT gem_location_id, gem_unit_phase_id FROM gem
        ) r
        ON l.identifier = r.gem_unit_phase_id
        WHERE source = 'gem' AND code = 'gem_unit_phase_id'
    ),
    with_facility_inspire_id AS (
        SELECT * FROM with_gem_location_id
        LEFT JOIN (
            SELECT plant_id, identifier AS Facility_INSPIRE_ID FROM matching
            WHERE source = 'iep' AND code = 'Facility_INSPIRE_ID'
        )
        USING (plant_id)
    )
    SELECT DISTINCT
        Facility_INSPIRE_ID,
        gem_location_id 
    FROM with_facility_inspire_id
    WHERE Facility_INSPIRE_ID NOT NULL 
    QUALIFY COUNT(DISTINCT gem_location_id) OVER (PARTITION BY Facility_INSPIRE_ID) = 1
    """
)
gem_power_plants = (
    duckdb.table("gem")
    .select("gem_location_id, plant_project_name AS source_name")
    .distinct()
)
climatetrace_plants = (
    duckdb.table("climatetrace").select("source_id, source_name").distinct()
)
deterministic_matches = climatetrace_plants.join(
    gem_power_plants, condition="source_name", how="inner"
).join(matching, condition="gem_location_id", how="inner")


# %%
comparison = links.select(
    "unique_id_l AS source_id, unique_id_r AS probabilistic"
).join(
    deterministic_matches.select("source_id, Facility_INSPIRE_ID AS deterministic"),
    condition="source_id",
    how="outer",
)

comparison.filter("deterministic NOT NULL AND probabilistic != deterministic")
