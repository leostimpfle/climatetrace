from textwrap import dedent

import duckdb

from climatetrace.link.linker import link

if __name__ == "__main__":
    connection = duckdb.connect()
    linker = link(connection=connection)
    prediction = linker.inference.predict(
        threshold_match_probability=0.5
    ).as_duckdbpyrelation()
    prediction.query(
        virtual_table_name=prediction.alias,
        sql_query=dedent(
            f"""WITH ranked AS (
                SELECT
                    *,
                    ROW_NUMBER() OVER (PARTITION BY unique_id_l ORDER BY match_weight DESC) AS rank_l,
                    ROW_NUMBER() OVER (PARTITION BY unique_id_r ORDER BY match_weight DESC) AS rank_r
                FROM {prediction.alias}
            )
            SELECT 
                unique_id_l,
                unique_id_r,
                match_probability,
                match_weight,
            FROM ranked 
            WHERE rank_l = 1 AND rank_r = 1
            ORDER BY unique_id_l, match_weight DESC"""
        ),
    ).to_csv("links.csv")
    # linker.visualisations.m_u_parameters_chart().save(
    #     r"/Users/leonardstimpfle/Downloads/ps.html"
    # )
    # linker.visualisations.match_weights_chart().save(
    #     r"/Users/leonardstimpfle/Downloads/ct.html"
    # )
