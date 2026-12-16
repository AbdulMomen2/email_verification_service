import json
from pathlib import Path

import pytest

from oikko_email.benchmark import load_cases
from oikko_email.cli import main

FIXTURE = Path(__file__).parent / "fixtures" / "benchmark.csv"


def test_fixture_benchmark_has_no_false_valid_or_false_invalid(capsys):
    assert main(["benchmark", str(FIXTURE), "--fixture"]) == 0
    report = json.loads(capsys.readouterr().out)
    overall = report["overall"]
    assert overall["n"] == 12
    assert overall["false_valid"] == 0
    assert overall["false_invalid"] == 0
    assert overall["accuracy_on_decided"] == 1.0
    assert overall["statuses"]["risky"] == 2  # accept-all with no evidence: low score
    assert overall["statuses"]["unknown"] == 2
    assert report["mistakes"] == []


def test_benchmark_rejects_unlabeled_rows(tmp_path):
    bad = tmp_path / "cases.csv"
    bad.write_text("email,truth\na@b.com,maybe\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Row 2"):
        load_cases(bad)
