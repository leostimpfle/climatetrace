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
            f"""SELECT DISTINCT ON (unique_id_l)
                unique_id_l,
                unique_id_r,
                match_probability,
                match_weight,
            FROM {prediction.alias}
            ORDER BY unique_id_l, match_weight DESC"""
        ),
    ).to_csv("links.csv")
    # linker.visualisations.m_u_parameters_chart().save(
    #     r"/Users/leonardstimpfle/Downloads/ps.html"
    # )
    # linker.visualisations.match_weights_chart().save(
    #     r"/Users/leonardstimpfle/Downloads/ct.html"
    # )
