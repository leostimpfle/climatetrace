"""Compare fixed effect estimates across releases on common facility-years.

Run from the repository root: PYTHONPATH=. python scripts/compare_versions.py
"""

from functools import reduce
from pathlib import Path

import altair
import duckdb
import pyarrow as pa
import pyfixest
from compare import (
    MATCH_PROBABILITY_THRESHOLD,
    SECTORS,
    prepare_climatetrace,
    prepare_iep,
)

from climatetrace.climatetrace import Version
from climatetrace.utils import OUTPUT, WIDTH

if __name__ == "__main__":
    connection = duckdb.connect()
    links_path = Path(__file__).with_name("links.csv")
    links = connection.read_csv(links_path.as_posix()).filter(
        f"match_probability > {MATCH_PROBABILITY_THRESHOLD}"
    )
    prepare_iep(links, connection).create("iep")
    # Only matched IDs are needed for this analysis; retain the same link weights.
    matched_links = links.filter("unique_id_r IS NOT NULL")
    panels = []
    for version in Version:
        print(f"Preparing {version.name}...")
        annual, _ = prepare_climatetrace(
            matched_links, version, connection, matched_only=True
        )
        panel = (
            annual.filter(f"gas = 'co2' AND subsector IN {SECTORS}")
            .select("unique_id_l, unique_id_r, year, gas, sector, emissions_l")
            .select(f"*, '{version.name}' AS version")
        )
        panels.append(panel)
    all_versions = reduce(lambda left, right: left.union(right), panels)
    panel = all_versions.query(
        virtual_table_name=all_versions.alias,
        sql_query=f"""WITH matched AS (
            SELECT ct.*, iep.emissions_r
            FROM "{all_versions.alias}" AS ct
            INNER JOIN iep USING (unique_id_l, unique_id_r, year, gas)
        )
        SELECT *,
            BOOL_AND(emissions_l > 0 AND emissions_r > 0) OVER w AS positive
        FROM matched
        WHERE emissions_l IS NOT NULL AND emissions_r IS NOT NULL
        WINDOW w AS (PARTITION BY unique_id_l, unique_id_r, year, gas, sector)
        QUALIFY COUNT(DISTINCT version) OVER w = {len(Version)}""",
    )
    panel.create("regression_panel")
    panel = connection.table("regression_panel")
    if panel.limit(1).count("*").fetchone()[0] == 0:
        raise ValueError("No facility-years shared by all releases.")

    rows = []
    for version in Version:
        version_sample = panel.filter(f"version = '{version.name}'")
        for specification, formula, term in [
            ("Levels", "emissions_l ~ emissions_r | unique_id_l", "emissions_r"),
            (
                "Logs",
                "log(emissions_l) ~ log(emissions_r) | unique_id_l",
                "log(emissions_r)",
            ),
        ]:
            # Restrict logs to positive emissions in EVERY release, keeping its
            # estimation sample common across releases as well.
            sample = (
                version_sample.filter("positive")
                if specification == "Logs"
                else version_sample
            )
            fits = pyfixest.feols(
                formula, data=sample, fsplit="sector", vcov={"CRV1": "unique_id_l"}
            )
            for model in fits.to_list():
                model.get_inference()
                index = model._coefnames.index(term)
                rows.append(
                    {
                        "fml": formula,
                        "Coefficient": term,
                        "Estimate": float(model._beta_hat[index]),
                        "Std. Error": float(model._se[index]),
                        "t value": float(model._tstat[index]),
                        "Pr(>|t|)": float(model._pvalue[index]),
                        "ci_lower": float(model._conf_int[0, index]),
                        "ci_upper": float(model._conf_int[1, index]),
                        "Sample": str(model._sample_split_value).capitalize(),
                        "version": version.name,
                        "specification": specification,
                    }
                )
    results = connection.from_arrow(pa.Table.from_pylist(rows))
    results_path = OUTPUT / "tables" / "regression-fixed-effects-versions.csv"
    results.write_csv(results_path.as_posix())
    plot_data = results.to_arrow_table()
    points = altair.Chart(plot_data).encode(
        x=altair.X("Estimate:Q", title=None),
        y=altair.Y(
            "version:O",
            sort=[v.name for v in Version],
            title=None,
            axis=altair.Axis(
                labelExpr='replace(replace(replace(datum.label, "v", ""), "_", "."), "_", ".")'
            ),
        ),
        yOffset=altair.YOffset("specification:N", sort=["Levels", "Logs"]),
        color=altair.Color(
            "specification:N",
            title="Specification",
            sort=["Levels", "Logs"],
            scale=altair.Scale(domain=["Levels", "Logs"]),
        ),
        tooltip=[
            "version",
            "specification",
            "Estimate",
            "ci_lower",
            "ci_upper",
            "Sample",
        ],
    )
    chart = (
        (
            points.mark_rule(strokeWidth=1.5).encode(x="ci_lower:Q", x2="ci_upper:Q")
            + points.mark_point(filled=False, size=50, opacity=1.0).encode(
                shape=altair.Shape(
                    "specification:N",
                    title="Specification",
                    sort=["Levels", "Logs"],
                    scale=altair.Scale(domain=["Levels", "Logs"]),
                )
            )
            + altair.Chart(altair.Data(values=[{"reference": 0.0}, {"reference": 1.0}]))
            .mark_rule(strokeDash=[4, 4], color="gray")
            .encode(x="reference:Q")
        )
        .properties(width=WIDTH / 1.5, height=WIDTH / 1.5)
        .facet(
            column=altair.Column(
                "Sample:N", title=None, sort=["All", "Manufacturing", "Power"]
            )
        )
        .resolve_scale(x="shared")
    )
    chart.save(
        OUTPUT / "figures" / "climate-trace-version-regression-fixed-effects.pdf"
    )
