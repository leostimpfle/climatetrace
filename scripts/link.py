from pathlib import Path
from textwrap import dedent

import duckdb

from climatetrace.link.linker import link
from climatetrace.utils import OUTPUT

if __name__ == "__main__":
    connection = duckdb.connect()
    linker = link(connection=connection, path=Path(__file__).parent / "links.json")
    prediction = linker.inference.predict(
        threshold_match_probability=0.25
    ).as_duckdbpyrelation()
    prediction.query(
        virtual_table_name=prediction.alias,
        sql_query=dedent(
            f"""WITH ranked AS (
                SELECT
                    *,
                    ROW_NUMBER() OVER (
                        PARTITION BY unique_id_l
                        ORDER BY match_weight DESC, unique_id_r
                    ) AS rank_l,
                    ROW_NUMBER() OVER (
                        PARTITION BY unique_id_r
                        ORDER BY match_weight DESC, unique_id_l
                    ) AS rank_r
                FROM {prediction.alias}
            )
            SELECT 
                unique_id_l,
                unique_id_r,
                match_probability AS match_probability,
                match_weight AS match_weight,
            FROM ranked 
            WHERE rank_l = 1 AND rank_r = 1
            ORDER BY unique_id_l, match_weight DESC"""
        ),
    ).to_csv("links.csv")
    estimates = linker.visualisations.parameter_estimate_comparisons_chart()
    estimates.save(OUTPUT / "figures" / "link-expectation-maximisation.pdf")  # ty:ignore[unresolved-attribute]
    parameters = linker.visualisations.m_u_parameters_chart()
    parameters.save(OUTPUT / "figures" / "link-parameter-estimates.pdf")  # ty:ignore[unresolved-attribute]
    match_weights = linker.visualisations.match_weights_chart()
    match_weights.save(OUTPUT / "figures" / "link-match-weights.pdf")  # ty:ignore[unresolved-attribute]

    # %%
    # tmp = (
    #     connection.table("climatetrace")
    #     .select("unique_id, country_code")
    #     .join(
    #         load_emissions(connection=connection)
    #         .filter("gas = 'co2'")
    #         .aggregate("source_id, subsector, SUM(emissions_quantity) AS tco2"),
    #         condition="unique_id = source_id",
    #         how="left",
    #     )
    #     .join(
    #         prediction.select("unique_id_l, unique_id_r"),
    #         condition="unique_id = unique_id_l",
    #         how="left",
    #     )
    #     .join(
    #         prediction.select("country_code_r").distinct(),
    #         condition="country_code = country_code_r",
    #         how="inner",
    #     )
    #     .aggregate(
    #         "country_code, subsector, COALESCE(SUM(tco2) FILTER(unique_id_r NOT NULL), 0) AS tco2_matched, SUM(tco2) AS tco2_total"
    #     )
    # )
    # altair.Chart(
    #     tmp.filter("tco2_total > 0.0 AND tco2_matched > 0.0")
    # ).mark_point().encode(
    #     x=altair.X("tco2_total:Q").scale(type="log"),
    #     y=altair.Y("tco2_matched:Q").scale(type="log"),
    #     color="subsector:N",
    #     tooltip=["country_code", "subsector"],
    # ).properties(width=400, height=400).save(
    #     r"/Users/leonardstimpfle/Downloads/match-share.html"
    # )

    # %% check individual predictions
    # fid = "DK.CAED/000106229.FACILITY"
    # source_id = 25451525
    # p = linker.inference.predict(threshold_match_probability=0.8)
    # filtered = (
    #     p.as_duckdbpyrelation()
    #     .filter(f"unique_id_l = {source_id}")
    #     # .filter(f"unique_id_r = '{fid}'")
    #     .order("match_probability DESC")
    #     .df()
    #     .to_dict("records")
    # )
    # linker.visualisations.waterfall_chart(records=filtered)
