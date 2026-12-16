"""From the mapped columns of a row to a finder request."""

from oikko_email.finder.engine import PersonQuery

NAMES = ("full_name", "first_name", "last_name", "middle_name", "alias")
COMPANY = ("domain", "website", "company", "email")
EXTRA = ("title", "country", "company_size", "industry", "linkedin_url", "phone")


def query_of(values: dict[str, str]) -> PersonQuery:
    return PersonQuery(
        **{name: values.get(name, "") for name in (*NAMES, *COMPANY)},
        extra={name: values[name] for name in EXTRA if values.get(name)},
    )
