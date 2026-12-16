import csv
import json

from oikko_email.cli import main


def test_run_list_any_layout_with_fixture(tmp_path, capsys):
    source = tmp_path / "people.tsv"
    source.write_text(
        "Contact\tCompany site\tWork email\n"
        "Jane Doe\twww.fixture.example.org\t\n"
        "Mary Major\tcatchall.example.org\t\n"
        "Tom Known\tfixture.example.org\tknown@fixture.example.org\n",
        encoding="utf-8",
    )
    output = tmp_path / "out"
    assert main(["run-list", str(source), "--output", str(output), "--fixture"]) == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["mode"] == "find_missing"
    assert summary["counts"] == {"valid": 2, "risky": 1}
    with (output / "full.csv").open(encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert [row["Contact"] for row in rows] == ["Jane Doe", "Mary Major", "Tom Known"]
    assert rows[0]["oikko_found_email"] == "jane.doe@fixture.example.org"
    assert rows[2]["oikko_find_status"] == "existing_email"


def test_run_list_verify_mode_and_column_override(tmp_path, capsys):
    source = tmp_path / "emails.csv"
    source.write_text("a,b\nknown@fixture.example.org,x\nmissing@fixture.example.org,y\n")
    output = tmp_path / "out"
    assert (
        main(["run-list", str(source), "--output", str(output), "--fixture", "--map", "email=a"])
        == 0
    )
    summary = json.loads(capsys.readouterr().out)
    assert summary["counts"] == {"valid": 1, "invalid": 1}
    assert (output / "valid.csv").exists() and (output / "invalid.csv").exists()


def test_find_email_command(capsys):
    assert main(["find-email", "John Doe", "--domain", "people.example.org", "--fixture"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert (result["status"], result["email"]) == ("valid", "jdoe@people.example.org")
