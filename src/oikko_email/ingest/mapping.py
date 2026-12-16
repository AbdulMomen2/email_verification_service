"""Detect which column holds which field, from header words and cell contents.

Header synonyms cover English, Spanish, French, German and Portuguese exports
from CRMs and lead tools. Content sniffing makes detection work when headers are
missing, generic ("Column 3") or unexpected. Callers can always override.
"""

import re
import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass, field

from oikko_email.ingest.reader import DOMAIN_LIKE, EMAIL_LIKE, Table

CORE_FIELDS = ("email", "full_name", "first_name", "last_name", "company", "domain", "website")
# Optional person data (spec 2.1 `middle_name`, `alias` and `extra`). They are detected
# from headers only and serve as tie-breakers, never as pattern inputs.
EXTRA_FIELDS = (
    "middle_name", "alias", "title", "country", "company_size", "industry", "linkedin_url",
    "phone",
)  # fmt: skip
FIELDS = CORE_FIELDS + EXTRA_FIELDS

SYNONYMS = {
    "email": (
        "email", "e mail", "mail", "email address", "e mail address", "work email",
        "business email", "official business email", "contact email", "correo",
        "correo electronico", "courriel", "adresse e mail", "e mail adresse", "emailadresse",
    ),
    "first_name": (
        "first name", "firstname", "first", "given name", "fname", "forename", "prenom",
        "nombre", "vorname", "primeiro nome",
    ),
    "last_name": (
        "last name", "lastname", "last", "surname", "family name", "lname", "nom",
        "nom de famille", "apellido", "apellidos", "nachname", "sobrenome",
    ),
    "full_name": (
        "name", "full name", "fullname", "contact", "contact name", "person", "person name",
        "lead name", "owner name", "decision maker", "nombre completo", "nom complet",
        "vollstandiger name", "nome completo", "prospect",
    ),
    "company": (
        "company", "company name", "organization", "organisation", "account", "account name",
        "employer", "business", "business name", "firm", "empresa", "societe", "entreprise",
        "firma", "unternehmen", "organization name",
    ),
    "domain": ("domain", "company domain", "email domain", "domain name", "dominio", "domaine"),
    "website": (
        "website", "url", "site", "web", "homepage", "company website", "web site",
        "company url", "sitio web", "site web", "webseite",
    ),
    "middle_name": ("middle name", "middlename", "middle", "middle initial", "segundo nombre"),
    "alias": ("alias", "nickname", "call name", "preferred name", "known as", "dak nam"),
    "title": (
        "title", "job title", "position", "designation", "role", "job role", "cargo", "poste",
        "titre", "funktion", "berufsbezeichnung",
    ),
    "country": ("country", "pais", "pays", "land", "country code", "nation"),
    "company_size": (
        "company size", "employees", "employee count", "headcount", "size", "staff count",
        "number of employees", "taille", "mitarbeiter",
    ),
    "industry": ("industry", "sector", "vertical", "industrie", "branche", "sector industrial"),
    "linkedin_url": ("linkedin", "linkedin url", "linkedin profile", "profile url"),
    "phone": ("phone", "telephone", "phone number", "mobile", "tel", "telefono", "telefon"),
}  # fmt: skip

COMPANY_WORDS = re.compile(
    r"\b(inc|llc|ltd|limited|corp|corporation|co|company|gmbh|sa|sas|bv|plc|pty|group|"
    r"logistics|trucking|transport|services|solutions|holdings|partners|associates|"
    r"technologies|systems|international|enterprises|industries|agency|consulting)\b\.?",
    re.I,
)
PROFILE = re.compile(
    r"^(?:https?://)?(?:[a-z]{1,3}\.)?(?:linkedin|facebook|instagram|twitter|x|youtube|tiktok)\.com/",
    re.I,
)
TITLE_WORDS = re.compile(
    r"\b(ceo|cfo|coo|cto|cmo|founder|co-?founder|owner|president|chief|officer|director|manager|"
    r"partner|principal|vp|head|supervisor|engineer|representative|executive|administrator)\b",
    re.I,
)
COUNTRY_NAMES = frozenset(
    """united states|usa|us|united kingdom|uk|canada|australia|new zealand|ireland|germany|france|
    spain|italy|portugal|netherlands|belgium|switzerland|austria|sweden|norway|denmark|finland|
    poland|czechia|romania|greece|turkey|india|bangladesh|pakistan|sri lanka|singapore|malaysia|
    indonesia|philippines|vietnam|thailand|japan|china|hong kong|taiwan|south korea|brazil|mexico|
    argentina|colombia|chile|peru|south africa|nigeria|kenya|egypt|israel|saudi arabia|
    united arab emirates""".replace("\n", "")
    .replace("  ", "")
    .split("|")
)
NAME_TOKEN = re.compile(r"^[^\W\d_][^\W\d_'’.-]*(?:[-'’][^\W\d_]+)*\.?$")


def _plain(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text.lower()).split())


def _header_score(field_name: str, header: str) -> float:
    plain = _plain(header)
    if not plain:
        return 0.0
    synonyms = SYNONYMS[field_name]
    if plain in synonyms:
        return 1.0
    words = set(plain.split())
    best = 0.0
    for synonym in synonyms:
        tokens = set(synonym.split())
        if tokens <= words:
            best = max(best, 0.7 if len(tokens) > 1 else 0.5)
    return best


def _content_scores(values: list[str]) -> dict[str, float] | None:
    values = [value for value in values if value][:200]
    if not values:
        return None
    n = len(values)

    def share(predicate) -> float:
        return sum(1 for value in values if predicate(value)) / n

    def is_email(value: str) -> bool:
        return bool(EMAIL_LIKE.fullmatch(value))

    def is_url(value: str) -> bool:
        return (
            bool(DOMAIN_LIKE.match(value))
            and not is_email(value)
            and " " not in value
            and not PROFILE.match(value)
        )

    def is_company(value: str) -> bool:
        return bool(COMPANY_WORDS.search(value)) and not is_email(value)

    def name_tokens(value: str) -> list[str] | None:
        tokens = value.replace(",", " ").split()
        if not tokens or len(tokens) > 4 or any(not NAME_TOKEN.match(token) for token in tokens):
            return None
        # "Austin, Texas, United States" and "Chief Executive Officer" are not people.
        place = value.rsplit(",", 1)[-1].strip().lower() in COUNTRY_NAMES
        return None if place or TITLE_WORDS.search(value) else tokens

    def is_full_name(value: str) -> bool:
        tokens = name_tokens(value)
        return bool(tokens) and len(tokens) >= 2 and not is_company(value)

    def is_single_name(value: str) -> bool:
        tokens = name_tokens(value)
        return bool(tokens) and len(tokens) == 1 and len(value) <= 30

    url = share(is_url)
    has_scheme = share(lambda value: value.lower().startswith(("http", "www.")))
    has_path = share(lambda value: is_url(value) and "/" in value.split("://")[-1].rstrip("/"))
    # One value repeated all the way down is a label ("Trade show 2026"), not people.
    distinct = len({value.lower() for value in values}) / n
    varied = 1.0 if n < 5 else min(1.0, distinct * 4) if distinct > 1 / n else 0.0
    return {
        "email": share(is_email),
        "website": url * (0.6 + 0.4 * has_scheme),
        "domain": url * (1 - has_scheme) * (1 - has_path),
        "company": share(is_company) * varied,
        "full_name": share(is_full_name) * varied,
        "first_name": share(is_single_name),
        "last_name": share(is_single_name),
        "title": share(lambda value: bool(TITLE_WORDS.search(value)) and len(value) <= 80),
        "country": share(lambda value: value.lower() in COUNTRY_NAMES),
        "linkedin_url": share(lambda value: "linkedin.com/" in value.lower()),
    }


@dataclass
class Mapping:
    """Column index for each field (None when absent), with detection confidence."""

    fields: dict[str, int | None] = field(default_factory=lambda: dict.fromkeys(FIELDS))
    confidence: dict[str, float] = field(default_factory=dict)

    @property
    def can_verify(self) -> bool:
        return self.fields["email"] is not None

    @property
    def can_find(self) -> bool:
        # A first name alone is allowed: single-name people (spec NAME-10).
        has_name = self.fields["full_name"] is not None or self.fields["first_name"] is not None
        has_company = any(
            self.fields[name] is not None for name in ("domain", "website", "company", "email")
        )
        return has_name and has_company

    def modes(self) -> list[str]:
        modes = []
        if self.can_verify:
            modes.append("verify")
        if self.can_find:
            modes += ["find", "find_then_verify"]
        return modes

    def to_dict(self, columns: list[str]) -> dict:
        return {
            "fields": {
                name: (None if index is None else {"index": index, "column": columns[index]})
                for name, index in self.fields.items()
            },
            "confidence": {name: round(value, 2) for name, value in self.confidence.items()},
            "modes": self.modes(),
        }

    @classmethod
    def from_columns(cls, columns: list[str], chosen: dict[str, str | int | None]) -> "Mapping":
        """Build a mapping from user choices given as column names or indexes."""
        mapping = cls()
        for name, value in chosen.items():
            if name not in FIELDS:
                raise ValueError(f"Unknown field {name}")
            if value is None or value == "":
                mapping.fields[name] = None
            elif isinstance(value, int):
                if not 0 <= value < len(columns):
                    raise ValueError(f"Column index {value} is out of range")
                mapping.fields[name] = value
            elif value in columns:
                mapping.fields[name] = columns.index(value)
            else:
                raise ValueError(f"Column {value!r} is not in the input")
            mapping.confidence[name] = 1.0
        return mapping


def detect_mapping(table: Table) -> Mapping:
    sample = table.rows[:200]
    scores: list[tuple[float, str, int]] = []
    for index, header in enumerate(table.columns):
        values = [row[index] for row in sample if index < len(row)]
        content = _content_scores(values)
        for name in FIELDS:
            header_score = _header_score(name, header) if table.has_header else 0.0
            if content is None:
                # An empty column (e.g. emails still to find) is known by its header alone.
                score = 0.8 * header_score
            elif name in EXTRA_FIELDS:
                score = 0.8 * header_score
                if not table.has_header:
                    score = 0.45 * content.get(name, 0.0)
            else:
                score = 0.55 * header_score + 0.45 * content[name]
                # Content must agree before a header-only email match is trusted.
                if name == "email" and content["email"] < 0.3:
                    score = min(score, 0.3)
            if name in {"first_name", "last_name"} and header_score < 0.5:
                score = min(score, 0.25)
            scores.append((score, name, index))
    mapping = Mapping()
    used: set[int] = set()
    for score, name, index in sorted(scores, reverse=True):
        if score < 0.35 or index in used or mapping.fields[name] is not None:
            continue
        mapping.fields[name] = index
        mapping.confidence[name] = min(score / 0.9, 1.0)
        used.add(index)
    if not table.has_header:
        _infer_from_neighbours(mapping, sample, len(table.columns), used)
    # "Name" next to "Company" usually means the person, never both first and full name.
    if mapping.fields["first_name"] is not None and mapping.fields["last_name"] is not None:
        if mapping.fields["full_name"] is not None and mapping.confidence["full_name"] < 0.8:
            mapping.fields["full_name"] = None
            mapping.confidence.pop("full_name", None)
    return mapping


def _infer_from_neighbours(
    mapping: Mapping, sample: list[list[str]], width: int, used: set[int]
) -> None:
    """Without headers, first, last and company names only make sense next to other columns."""
    columns = {i: [row[i].strip() for row in sample] for i in range(width) if i not in used}

    def choose(name: str, index: int, confidence: float) -> None:
        mapping.fields[name] = index
        mapping.confidence[name] = confidence
        columns.pop(index, None)

    if (full := mapping.fields["full_name"]) is not None:
        names = [row[full].strip().lower() for row in sample]

        def agreement(index: int, at_end: bool) -> float:
            pairs = [(n, v.lower()) for n, v in zip(names, columns[index], strict=True) if v]
            hits = sum(n != v and (n.endswith(v) if at_end else n.startswith(v)) for n, v in pairs)
            return hits / len(names) if names else 0.0

        for name, at_end in (("first_name", False), ("last_name", True)):
            best = max(columns, key=lambda index: agreement(index, at_end), default=None)
            if best is not None and agreement(best, at_end) >= 0.8:
                choose(name, best, 0.8)
    if mapping.fields["company"] is None:
        scores = {
            i: (_content_scores(values) or {}).get("company", 0) for i, values in columns.items()
        }
        best = max(scores, key=scores.get, default=None)
        if best is not None and scores[best] >= 0.2:
            choose("company", best, 0.5)


@dataclass(frozen=True)
class Record:
    source_row: int
    values: dict[str, str]
    cells: list[str]


def records(table: Table, mapping: Mapping) -> Iterator[Record]:
    """Yield mapped values per row; `source_row` is 1-based and counts the header."""
    offset = 2 if table.has_header else 1
    for number, row in enumerate(table.rows):
        yield record_of(number + offset, row, mapping)


def record_of(source_row: int, row: list[str], mapping: Mapping) -> Record:
    values = {
        name: row[index].strip() if index is not None and index < len(row) else ""
        for name, index in mapping.fields.items()
    }
    return Record(source_row, values, row)
