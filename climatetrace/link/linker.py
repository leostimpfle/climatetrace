import duckdb
import splink
import splink.comparison_level_library as cll
import splink.comparison_library as cl
from duckdb import DuckDBPyConnection

from .data import load


def link(connection: DuckDBPyConnection = duckdb.default_connection()) -> splink.Linker:
    data = load(connection=connection)
    settings = splink.SettingsCreator(
        link_type="link_only",
        comparisons=[
            cl.JaroWinklerAtThresholds(
                col_name="facility_name",
                score_threshold_or_thresholds=[0.90, 0.80],
            ),
            cl.JaroWinklerAtThresholds(
                col_name="parent_company_name",
                score_threshold_or_thresholds=[0.95, 0.80],
            ),
            cl.DistanceInKMAtThresholds(
                long_col="longitude", lat_col="latitude", km_thresholds=[1, 10, 50, 100]
            ),
            cl.CustomComparison(
                output_column_name="nace_code",
                comparison_levels=[
                    cll.NullLevel("nace_code"),
                    cll.ExactMatchLevel("nace_code"),
                    cll.CustomLevel(
                        sql_condition="nace_code_l[:4] = nace_code_r[:4]",
                        label_for_charts="NACE 3-digit",
                    ),
                    cll.CustomLevel(
                        sql_condition="nace_code_l[:2] = nace_code_r[:2]",
                        label_for_charts="NACE 2-digit",
                    ),
                    cll.ElseLevel(),
                ],
            ),
        ],
        blocking_rules_to_generate_predictions=[splink.block_on("country_code")],
    )
    linker = splink.Linker(
        input_table_or_tables=list(data.values()),  # ty:ignore[invalid-argument-type]
        input_table_aliases=list(data),
        settings=settings,
        db_api=splink.DuckDBAPI(connection=connection),
    )
    linker.training.estimate_probability_two_random_records_match(
        deterministic_matching_rules=[
            splink.block_on(
                "country_code",
                "parent_company_name",
                "ROUND(longitude, 2)",
                "ROUND(latitude, 2)",
            ),
            splink.block_on(
                "country_code",
                "parent_company_name",
                "facility_name",
            ),
        ],
        recall=0.6,
    )
    linker.training.estimate_u_using_random_sampling(max_pairs=1e7)
    for rule in [
        splink.block_on("country_code", "nace_code"),
        splink.block_on("country_code", "parent_company_name"),
        splink.block_on("country_code", "facility_name"),
        splink.block_on("country_code", "ROUND(longitude, 0)", "ROUND(latitude, 0)"),
    ]:
        linker.training.estimate_parameters_using_expectation_maximisation(
            blocking_rule=rule,
        )

    return linker
