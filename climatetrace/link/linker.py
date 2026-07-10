import json
from pathlib import Path

import duckdb
import splink
import splink.comparison_level_library as cll
import splink.comparison_library as cl
from duckdb import DuckDBPyConnection

from climatetrace.link.data import load


def link(
    connection: DuckDBPyConnection = duckdb.default_connection(),
    decimals: int | None = 10,
    path: Path | None = None,
    seed: int = 123,
    max_iterations: int = 50,
) -> splink.Linker:
    data = load(connection=connection)
    settings = splink.SettingsCreator(
        link_type="link_only",
        retain_intermediate_calculation_columns=True,
        retain_matching_columns=True,
        max_iterations=max_iterations,
        comparisons=[
            cl.CustomComparison(
                output_column_name="facility_name",
                comparison_levels=[
                    cll.NullLevel("facility_name"),
                    cll.CustomLevel(
                        "contains(facility_name_l, facility_name_r) OR contains(facility_name_r, facility_name_l)"
                    ),
                    cll.JaroWinklerLevel(
                        col_name="facility_name", distance_threshold=0.9
                    ),
                    cll.JaroWinklerLevel(
                        col_name="facility_name", distance_threshold=0.8
                    ),
                    cll.ElseLevel(),
                ],
            ),
            cl.JaroWinklerAtThresholds(
                col_name="parent_company_name",
                score_threshold_or_thresholds=[0.95, 0.80],
            ),
            cl.DistanceInKMAtThresholds(
                long_col="longitude",
                lat_col="latitude",
                km_thresholds=[0.5, 1, 2.5, 5, 10, 25, 50, 100],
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
            cl.CustomComparison(
                output_column_name="emissions",
                comparison_levels=[
                    cll.CustomLevel(
                        label_for_charts="Null",
                        sql_condition="list_count(tco2_l) = 0 OR list_count(tco2_r) = 0",
                    ).configure(is_null_level=True),
                    *(
                        cll.CustomLevel(
                            label_for_charts=f"Average difference <= {order:.0%}",
                            sql_condition=f"list_avg(list_transform(list_zip(tco2_l, tco2_r), x -> (x[1] - x[2])/GREATEST(x[1], x[2]))) < {order}",
                        )
                        for order in [0.25, 0.5]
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
            splink.block_on(
                "country_code",
                "nace_code",
                "ROUND(longitude, 2)",
                "ROUND(latitude, 2)",
            ),
        ],
        recall=0.6,
    )
    linker.training.estimate_u_using_random_sampling(max_pairs=1e7, seed=seed)
    for rule in [
        splink.block_on("country_code", "nace_code"),
        splink.block_on("country_code", "parent_company_name"),
        splink.block_on("country_code", "facility_name"),
        splink.block_on("country_code", "ROUND(longitude, 0)", "ROUND(latitude, 0)"),
    ]:
        linker.training.estimate_parameters_using_expectation_maximisation(
            blocking_rule=rule,
        )

    if decimals is not None:
        _round_model_parameters(linker=linker, decimals=decimals)
    if path is not None:
        _to_json(linker=linker, path=path, drop_linker_uid=True)
    return linker


def _to_json(linker: splink.Linker, path: Path, drop_linker_uid: bool = True) -> None:
    model_dict = linker.misc.save_model_to_json()
    if drop_linker_uid:
        model_dict.pop("linker_uid")
    with open(path, "w") as f:
        json.dump(model_dict, f, indent=4)


def _round_model_parameters(linker: splink.Linker, decimals: int) -> None:
    """Round model parameters to ensure deterministic output.

    Splink's EM algorithm uses parallel SQL aggregations which accumulate
    floating-point values in non-deterministic order due to thread scheduling.
    This causes differences at ~1e-12 to 1e-16 precision. Rounding the parameters
    after fitting eliminates this variation.
    """
    settings = linker._settings_obj
    # Round probability_two_random_records_match (lambda)
    settings._probability_two_random_records_match = round(
        settings._probability_two_random_records_match, decimals
    )
    # Round m and u probabilities for each comparison level
    for comparison in settings.comparisons:
        for level in comparison.comparison_levels:
            if level.is_null_level:
                continue
            if isinstance(level.m_probability, float):
                level.m_probability = round(level.m_probability, decimals)
            if isinstance(level.u_probability, float):
                level.u_probability = round(level.u_probability, decimals)
