"""The answer key replays ranking offline and fails a change that ranks worse."""

import json

from oikko_email.cli import main
from oikko_email.proof import answer_key

KEY = [
    {"full_name": "Jane Doe", "domain": "a.example", "email": "jane@a.example", "title": "Owner"},
    {"full_name": "John Roe", "domain": "b.example", "email": "jroe@b.example", "title": "Owner"},
    {"full_name": "Ann Lee", "domain": "c.example", "email": "zz9@c.example", "title": "Owner"},
]


def test_report_counts_where_the_confirmed_address_lands():
    report = answer_key.check([dict(e) for e in KEY])
    assert report["entries"] == 3
    assert report["top1"] == round(1 / 3, 3) and report["top3"] == round(2 / 3, 3)
    assert report["within_reach"] == round(2 / 3, 3)
    assert report["top1_by_band"] == {"owner": "1/3"}


def test_the_command_fails_below_the_bar(tmp_path, capsys):
    path = tmp_path / "key.jsonl"
    answer_key.write(path, KEY)
    assert oct(path.stat().st_mode & 0o777) == "0o600"
    assert main(["answer-key", str(path), "--min-top3", "0.5"]) == 0
    assert main(["answer-key", str(path), "--min-top3", "0.9"]) == 1
    assert json.loads(capsys.readouterr().out.split("}\n{")[0] + "}")["entries"] == 3
