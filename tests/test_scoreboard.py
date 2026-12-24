"""The scoreboard scores every tool the same way, on truth from real sends only."""

import json

import httpx
import pytest

from oikko_email.cli import main
from oikko_email.finder.engine import PersonQuery
from oikko_email.proof import scoreboard as board

PEOPLE = [
    PersonQuery(full_name="Jane Doe", domain="a.example"),
    PersonQuery(full_name="John Roe", domain="b.example"),
    PersonQuery(full_name="Ann Lee", domain="c.example"),
]


def client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_hunter_answers_are_mapped_and_never_asked_twice(tmp_path):
    asked = []

    def handler(request):
        asked.append(request.url.params["full_name"])
        assert request.headers["X-API-KEY"] == "k" and "api_key" not in request.url.params
        name = request.url.params["full_name"]
        if name == "Ann Lee":
            return httpx.Response(200, json={"data": {"email": None, "verification": None}})
        status = "valid" if name == "Jane Doe" else "accept_all"
        email = name.split()[0].lower() + "@" + request.url.params["domain"]
        return httpx.Response(
            200, json={"data": {"email": email, "verification": {"status": status}}}
        )

    out = tmp_path / "hunter.jsonl"
    with client(handler) as http:
        counts = board.fetch(PEOPLE, out, board.hunter_lookup(http, "k"), workers=1)
        assert counts == {"valid": 1, "guess": 1, "none": 1}
        assert board.fetch(PEOPLE, out, board.hunter_lookup(http, "k")) == {}
    assert len(asked) == 3
    assert oct(out.stat().st_mode & 0o777) == "0o600"


def test_anymailfinder_and_a_failed_lookup_stays_to_do(tmp_path):
    def handler(request):
        body = json.loads(request.content)
        assert request.headers["Authorization"] == "k"
        if body["full_name"] == "John Roe":
            return httpx.Response(500)
        if body["full_name"] == "Ann Lee":
            return httpx.Response(200, json={"email": None, "email_status": "not_found"})
        return httpx.Response(
            200, json={"email": "jane@a.example", "valid_email": "jane@a.example",
                       "email_status": "valid"}
        )  # fmt: skip

    out = tmp_path / "amf.jsonl"
    with client(handler) as http:
        counts = board.fetch(PEOPLE, out, board.anymailfinder_lookup(http, "k"), workers=1)
    assert counts == {"valid": 1, "none": 1, "error_500": 1}
    assert {a.name for a in board.read_answers(out)} == {"Jane Doe", "Ann Lee"}


def test_instantly_truth_follows_pages_and_keeps_the_strongest_answer(tmp_path):
    pages = [
        {"items": [{"id": "1", "email": "Jane@a.example", "timestamp_last_contact": "t"},
                   {"id": "2", "email": "john@b.example", "status": -1}],
         "next_starting_after": "2"},
        {"items": [{"id": "3", "email": "jane@a.example", "email_reply_count": 1},
                   {"id": "4", "email": "never@c.example"}],
         "next_starting_after": None},
    ]  # fmt: skip

    def handler(request):
        assert request.headers["Authorization"] == "Bearer k"
        body = json.loads(request.content)
        return httpx.Response(200, json=pages[1 if body.get("starting_after") else 0])

    with client(handler) as http:
        counts = board.collect_truth(board.instantly_leads(http, "k"), tmp_path / "truth.jsonl")
    assert counts == {"delivered": 1, "bounced": 1}
    assert board.read_truth(tmp_path / "truth.jsonl") == {
        "jane@a.example": "delivered",
        "john@b.example": "bounced",
    }


def test_score_counts_bounces_of_valid_answers_and_agreement():
    ours = [
        board.Answer("Jane Doe", "a.example", "jane@a.example", "valid"),
        board.Answer("John Roe", "b.example", "john@b.example", "valid"),
        board.Answer("Ann Lee", "c.example", "ann@c.example", "guess"),
    ]
    other = [
        board.Answer("Jane Doe", "a.example", "j.doe@a.example", "valid"),
        board.Answer("John Roe", "b.example", None, "none"),
    ]
    truth = {"jane@a.example": "delivered", "john@b.example": "bounced", "ann@c.example": "sent"}
    report = board.score(ours, truth, 3)
    assert (report["found"], report["valid"], report["guess"]) == (3, 2, 1)
    assert (report["valid_sent"], report["valid_bounced"], report["valid_bounce_rate"]) == (
        2,
        1,
        0.5,
    )
    assert report["guess_bounce_rate"] == 0.0
    pair = board.agreement({"ours": ours, "other": other})["other_vs_ours"]
    assert pair == {"both_valid": 1, "same_address": 0, "only_other_valid": 0, "only_ours_valid": 1}


def test_ours_from_a_proof_run_uses_the_latest_answer(tmp_path):
    log = tmp_path / "finder.jsonl"
    log.write_text(
        json.dumps({"key": "0", "company": "a.example", "result": {"status": "unknown",
                    "email": "jane@a.example"}}) + "\n"
        + json.dumps({"key": "0", "company": "a.example", "result": {"status": "valid",
                      "email": "jane@a.example"}}) + "\n"
        + json.dumps({"key": "2", "company": "c.example", "result": {"status": "not_found"}})
        + "\n"
    )  # fmt: skip
    answers = board.ours_from_proof(PEOPLE, log)
    assert [(a.name, a.verdict) for a in answers] == [("Jane Doe", "valid"), ("Ann Lee", "none")]


def test_a_key_file_others_can_read_is_refused(tmp_path, capsys):
    key = tmp_path / "key.txt"
    key.write_text("k\n")
    key.chmod(0o644)
    with pytest.raises(SystemExit):
        main(["scoreboard", "truth", "--key-file", str(key), "--out", str(tmp_path / "t")])
    assert "chmod 600" in capsys.readouterr().err
    assert not (tmp_path / "t").exists()


@pytest.mark.parametrize("verdict", board.VERDICTS)
def test_every_verdict_is_scored(verdict):
    report = board.score([board.Answer("a b", "d.example", "x@d.example", verdict)], {}, 1)
    assert report[verdict] == 1
