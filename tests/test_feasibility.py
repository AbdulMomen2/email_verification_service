import json
from io import StringIO
from pathlib import Path

import pytest

from oikko_email.cli import main
from oikko_email.feasibility import FIELDS, summarize


def test_scorecard_separates_routes_and_historical_observations(capsys):
    fixture = Path(__file__).parent / "fixtures" / "stage0-observations.csv"
    assert main(["feasibility-scorecard", str(fixture)]) == 0
    first, second, historical = json.loads(capsys.readouterr().out)
    assert (first["false_accepts"], first["mean_latency_ms"], first["observed_cost_usd"]) == (
        1,
        30,
        "0.02",
    )
    assert second["unknown_rate"] == 0.5
    assert historical["cohort"] == "historical"
    assert historical["catch_all"] == 1


def test_scorecard_rejects_duplicate_observations():
    row = "case-1,custom,controlled,good,a,accepted,20,0"
    with pytest.raises(ValueError, match="duplicate observation"):
        summarize(StringIO("\n".join([",".join(FIELDS), row, row])))
