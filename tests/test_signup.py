import pytest

from oikko_email.api.workspace_app import may_sign_up


@pytest.mark.parametrize(
    ("allowed", "email", "result"),
    [
        ("", "anyone@x.example", True),
        (" , ", "anyone@x.example", True),
        ("jane@a.example, b.example", "Jane@A.example ", True),
        ("jane@a.example,b.example", "joe@b.example", True),
        ("jane@a.example,b.example", "joe@a.example", False),
        ("b.example", "joe@sub.b.example", False),
        ("b.example", "joe@notb.example", False),
    ],
)
def test_accounts_by_invitation(monkeypatch, allowed, email, result):
    monkeypatch.setenv("OIKKO_SIGNUP_ALLOW", allowed)
    assert may_sign_up(email) is result
