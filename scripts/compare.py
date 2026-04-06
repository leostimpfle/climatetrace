import altair
import duckdb
import iep

import climatetrace

if __name__ == "__main__":
    connection = duckdb.connect()
    links = connection.read_csv("links.csv")
    data_climatetrace = (
        climatetrace.climatetrace.load_emissions(connection=connection)
        .join(links, condition="source_id = unique_id_l", how="inner")
        .filter("gas = 'co2'")
        .aggregate(
            "unique_id_l, unique_id_r, source_name AS source_name_l, subsector, YEAR(start_time) AS year, SUM(emissions_quantity) AS tco2_l"
        )
    )
    data_iep = (
        iep.facility.pollutant_release.load(
            layout="long", sanitise=False, deduplicate=False, connection=connection
        )
        .filter("pollutantCode = 'CO2' AND medium = 'AIR'")
        .join(
            iep.facility.facility.load(connection=connection).select(
                "lower(Facility_INSPIRE_ID) AS Facility_INSPIRE_ID, nameOfFeature"
            ),
            condition="Facility_INSPIRE_ID",
            how="left",
        )
        .join(
            links,
            condition="lower(Facility_INSPIRE_ID) = lower(unique_id_r)",
            how="inner",
        )
        .aggregate(
            "unique_id_l, unique_id_r, nameOfFeature AS source_name_r, reportingYear AS year, SUM(totalPollutantQuantityKg)/1000 AS tco2_r"
        )
    )
    data_climatetrace.join(
        data_iep, condition="year, unique_id_l, unique_id_r", how="inner"
    ).create("data")

    altair.Chart(
        connection.table("data").filter("tco2_r > 1e4 and tco2_l > 1e4")
    ).mark_point().encode(
        x=altair.X(
            "tco2_r:Q",
            axis=altair.Axis(title="Industrial Emissions Portal", format="~s"),
            scale=altair.Scale(type="log", nice=False),
        ),
        y=altair.Y(
            "tco2_l:Q",
            axis=altair.Axis(title="Climate Trace", format="~s"),
            scale=altair.Scale(type="log", nice=False),
        ),
        color="subsector:N",
        tooltip=[
            "year",
            "unique_id_l",
            "unique_id_r",
            "source_name_l",
            "source_name_r",
            "subsector",
            altair.Tooltip("tco2_r:Q", title="tCO2 (IEP)", format=".2~s"),
            altair.Tooltip("tco2_l:Q", title="tCO2 (Climate Trace)", format=".2~s"),
        ],
    ).properties(height=800, width=800).save(
        r"/Users/leonardstimpfle/Downloads/ct-vs-iep.html"
    )
    # facility_inspire_id = (
    #     facilities.filter("contains(lower(parentCompanyName), 'aalborg portland')")
    #     .select("Facility_INSPIRE_ID")
    #     .fetchone()[0]
    # )

    # facility_inspire_id = "PL.MŚ/000000349.FACILITY"
    # facility_inspire_id = "NO.EEA/0805.0028.01.FACILITY"
    # facility_inspire_id = "NL.RIVM/000049006.FACILITY"
    # facility_inspire_id = "https://data.ied_registry.omgeving.vlaanderen.be/id/productionfacility/BE.VL.000000067.FACILITY"
    # facility_inspire_id = "https://data.ied_registry.omgeving.vlaanderen.be/id/productionfacility/BE.VL.000000194.FACILITY"
    # # facility_inspire_id = "https://data.ied_registry.omgeving.vlaanderen.be/id/productionfacility/BE.VL.000000605.FACILITY"
    # # facility_inspire_id = "https://data.ied_registry.omgeving.vlaanderen.be/id/productionfacility/BE.VL.000000640.FACILITY"
    # # facility_inspire_id = (
    # #     "https://registry.gdi-de.org/id/de.st.lau.pf.anlagen-ied-euregistry/100125"
    # # )
    # connection.table("data").filter(f"unique_id_r = '{facility_inspire_id}'").select(
    #     "year, tco2_l/tco2_r"
    # ).order("year")
