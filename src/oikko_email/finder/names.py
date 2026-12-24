"""Turn a person's name into the spellings an email address may use (spec 4.1).

A name becomes a list of `Variant`s: the most likely reading first, each other reading
with a `penalty` between 0 and 0.3 that lowers the rank of its addresses (NAME-13).
"""

import re
import unicodedata
from dataclasses import dataclass
from itertools import product

from anyascii import anyascii

from oikko_email import settings
from oikko_email.finder.name_data import (
    ABDUL,
    COMPOUND_SURNAMES,
    COUNTRIES,
    EAST_ASIA,
    EAST_ASIAN_SURNAMES,
    HONORIFICS,
    IBERIAN_SURNAMES,
    KOREAN_SURNAMES,
    MUHAMMAD,
    MUHAMMAD_SHORT,
    NICKNAMES,
    PARTICLES,
    PORTUGUESE,
    PORTUGUESE_SURNAMES,
    SPANISH,
    SPELLINGS,
    SUFFIXES,
)

GERMAN = str.maketrans(
    {"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss", "Ä": "ae", "Ö": "oe", "Ü": "ue",
     "å": "aa", "Å": "aa", "ø": "oe", "Ø": "oe"}
)  # fmt: skip
MAX_VARIANTS = 24
HAN = re.compile(r"[㐀-鿿]")
KANA = re.compile(r"[぀-ヿ]")
HANGUL = re.compile(r"[가-힣]")
# Scripts written mostly without vowels, or with implied ones. A letter-by-letter
# transliteration ("রহিম" → "rhim") is not how the person spells the name.
UNSPELLED = re.compile(r"[֐-ࣿऀ-෿฀-໿က-႟ក-៿]")
PATRONYMIC = re.compile(r"(ovich|evich|yevich|ovna|evna|yevna|ichna)$")
TO_FORMAL: dict[str, list[str]] = {}
for _formal, _short in NICKNAMES.items():
    for _nick in _short:
        TO_FORMAL.setdefault(_nick, []).append(_formal)
SAME_NAME = {name: group for group in SPELLINGS for name in group}


class NeedsLatinName(ValueError):
    """The name is in a script that cannot be spelled out without knowing the name."""


@dataclass(frozen=True)
class Variant:
    first: str
    last: str  # empty for people who use one name
    middle: str = ""
    penalty: float = 0.0
    kind: str = "primary"


@dataclass(frozen=True)
class PersonName:
    variants: tuple[Variant, ...]
    native: str = ""  # as given, when it was not in Latin letters

    @property
    def first(self) -> str:
        return self.variants[0].first

    @property
    def last(self) -> str:
        return self.variants[0].last

    @property
    def middle(self) -> str:
        return self.variants[0].middle

    @property
    def display(self) -> str:
        return " ".join(part for part in (self.first, self.middle, self.last) if part)


def ascii_fold(text: str, *, german: bool = False) -> str:
    """Latin letters without accents; other alphabets transliterated."""
    if german:
        text = text.translate(GERMAN)
    text = unicodedata.normalize("NFKD", text)
    return anyascii("".join(char for char in text if not unicodedata.combining(char)))


def _token(text: str) -> str:
    return re.sub(r"[^a-z]", "", text.lower())


def country_code(value: str | None) -> str:
    value = (value or "").strip()
    return COUNTRIES.get(value.lower(), value.upper() if len(value) == 2 else "")


def parse_name(
    full: str | None = None,
    first: str | None = None,
    last: str | None = None,
    *,
    middle: str | None = None,
    alias: str | None = None,
    country: str | None = None,
) -> PersonName | None:
    """The person's name, or None when there is no usable name.

    Raises NeedsLatinName for scripts that leave vowels out."""
    given, family = (first or "").strip(), (last or "").strip()
    full = (full or "").strip()
    if full and not (given and family):
        raw = full
    else:
        raw = " ".join(part for part in (given, (middle or "").strip(), family) if part)
    if UNSPELLED.search(raw):
        raise NeedsLatinName(raw)
    code = country_code(country)
    nicknames = [_token(ascii_fold(alias))] if alias and alias.strip() else []
    quoted = re.search(r"[\"“(']([^\"”)']+)[\"”)']", raw)
    if quoted and quoted.group(0) != raw:
        nicknames.append(_token(ascii_fold(quoted.group(1))))
        raw = raw.replace(quoted.group(0), " ")

    if HAN.search(raw) or KANA.search(raw) or HANGUL.search(raw):
        variants = _east_asian_script(raw, code)
        return _finish(variants, nicknames, native=raw) if variants else None

    latin = ascii_fold(raw) == raw or not re.search(r"[^\x00-ɏḀ-ỿ’‘`´]", raw)
    if given and family and not full:
        words = _words(given)
        if not words:
            return None
        # In a last-name column, what follows a comma is credentials ("Baker, CPA"), and a
        # leading initial is a middle name ("E. Markelwith").
        family_words = family.split(",")[0].split()
        initials = []
        while len(family_words) > 1 and len(family_words[0].strip(".")) == 1:
            initials.append(family_words.pop(0))
        middle_words = words[1:] + _words(middle or "") + _words(" ".join(initials))
        surname = [w for w in family_words if _token(ascii_fold(w)) not in SUFFIXES]
        # "Jane Ann" in a first-name column: the second word is a middle name.
        readings = _readings([words[0], *middle_words, *surname], code, surname_size=len(surname))
    else:
        if "," in raw:
            before, after = (part.strip() for part in raw.split(",", 1))
            # "Doe, Jane" (CRM order) unless only titles follow the comma.
            titles = all(_token(word) in SUFFIXES for word in re.split(r"[\s,]+", after) if word)
            raw = before if titles else f"{after} {before}"
        words = _words(raw)
        if not words:
            return None
        readings = _readings(words, code)
    return _finish(readings, nicknames, native="" if latin else full or raw)


def _words(text: str) -> list[str]:
    """The words of a name without titles before it and degrees after it."""
    words = [word.strip(".,") for word in text.split() if word.strip(".,")]
    words = [word for word in words if _token(ascii_fold(word))]
    while len(words) > 1 and _token(ascii_fold(words[0])) in HONORIFICS:
        words.pop(0)
    while len(words) > 2 and _token(ascii_fold(words[-1])) in SUFFIXES:
        words.pop()
    # "Sarah Lane MD" has one word left to drop only when a full name remains.
    return words


Reading = tuple[str, str, str, float, str]  # first, middle, last, penalty, kind


def _readings(words: list[str], code: str, surname_size: int | None = None) -> list[Reading]:
    """The ways to split these words into first, middle and last name, most likely first."""
    tokens = [_token(ascii_fold(word)) for word in words]
    prefix = ""
    if tokens[0] in MUHAMMAD_SHORT and len(words) > 1:
        prefix, words, tokens = tokens[0], words[1:], tokens[1:]
    elif tokens[0] in MUHAMMAD and len(words) - (surname_size or 1) >= 2:
        prefix, words, tokens = tokens[0], words[1:], tokens[1:]
    # "Abdul Rahman" is one given name.
    if tokens[0] in ABDUL and len(words) > 2:
        words, tokens = [words[0] + words[1], *words[2:]], [tokens[0] + tokens[1], *tokens[2:]]
    if len(words) == 1:
        readings = [(words[0], "", "", 0.0, "primary")]
        if prefix:
            readings.append((prefix, "", words[0], 0.1, "prefix"))
        return readings

    # Keep particles with the surname: "Ludwig van Beethoven" → "van Beethoven".
    split = len(words) - (surname_size or 1)
    # A capital single letter is an initial ("John E. Smith"), not the particle "e" or "y".
    while split > 1 and tokens[split - 1] in PARTICLES and not words[split - 1].isupper():
        split -= 1
    first, between, last = words[0], words[1:split], words[split:]
    middle = " ".join(between)
    readings = [(first, middle, " ".join(last), 0.0, "primary")]

    if len(tokens) == 3 and PATRONYMIC.search(tokens[2]):
        # "Петров Иван Сергеевич": family name, given name, patronymic.
        readings = [(words[1], words[2], words[0], 0.0, "primary")]
    elif surname_size is None and between and tokens[split - 1] in IBERIAN_SURNAMES:
        readings = _two_surnames(words, split, tokens, code)
    elif surname_size and surname_size > 1 and tokens[split] in IBERIAN_SURNAMES:
        readings = _two_surnames(words, split + 1, tokens, code)
    elif between:
        readings.append((first + between[0], "", " ".join(last), 0.12, "compound"))

    if tokens[0] in EAST_ASIAN_SURNAMES and surname_size is None and len(words) <= 3:
        # "Wang Wei", "Kim Min Jun": the family name may come first.
        swapped = ("".join(words[1:]), "", words[0], 0.0 if code in EAST_ASIA else 0.1, "order")
        if code in EAST_ASIA and tokens[-1] not in EAST_ASIAN_SURNAMES | {tokens[0]}:
            readings = [(*swapped[:3], 0.0, "primary"), (*readings[0][:3], 0.1, "order")]
        else:
            readings.append((*swapped[:3], 0.05 if code in EAST_ASIA else 0.1, "order"))
        if len(words) == 3:  # "Min Jun" → initials "mj"
            readings.append((tokens[1][0] + tokens[2][0], "", words[0], 0.12, "order"))
    elif code in EAST_ASIA and len(words) == 2 and surname_size is None:
        readings.append((words[1], "", words[0], 0.08, "order"))
    if prefix:
        spelled = prefix not in MUHAMMAD_SHORT
        surname = readings[0][2]
        readings.append((prefix, words[0], surname, 0.08 if spelled else 0.15, "prefix"))
        readings.append((prefix + words[0], "", surname, 0.2, "prefix"))
    return readings


def _two_surnames(words: list[str], split: int, tokens: list[str], code: str) -> list[Reading]:
    """Spec NAME-5. Spanish names put the father's surname first and use that one;
    Portuguese names put it last."""
    first, middle = words[0], " ".join(words[1 : split - 1])
    one, two = words[split - 1], " ".join(words[split:])
    portuguese = code in PORTUGUESE or (
        code not in SPANISH and tokens[split - 1] in PORTUGUESE_SURNAMES
    )
    main, other = (two, one) if portuguese else (one, two)
    known = code in SPANISH | PORTUGUESE or tokens[-1] in IBERIAN_SURNAMES
    readings = [(first, middle, main, 0.0, "primary"), (first, middle, other, 0.05, "surname")]
    if not known:  # "Jose Garcia Smith": Garcia may be a middle name
        readings = [(first, f"{middle} {one}".strip(), two, 0.0, "primary"),
                    (first, middle, one, 0.05, "surname")]  # fmt: skip
    readings.append((first, middle, f"{one}{two}".replace(" ", ""), 0.1, "surname"))
    readings.append((first, middle, f"{one}-{two}".replace(" ", ""), 0.15, "surname"))
    if middle:  # "Juan Carlos García López" → juancarlos
        readings.append((first + middle.replace(" ", ""), "", main, 0.12, "compound"))
    return readings


def _east_asian_script(raw: str, code: str) -> list[Reading]:
    """Names in Chinese, Japanese or Korean script: family name first."""
    words = raw.split()
    japanese = bool(KANA.search(raw)) or code == "JP"
    if len(words) == 1:
        text = words[0]
        if len(text) < 2:
            return []
        size = 2 if text[:2] in COMPOUND_SURNAMES or (japanese and len(text) >= 4) else 1
        words = [text[:size], text[size:]]
    family, rest = words[0], "".join(words[1:])
    # Kanji get Chinese readings from the transliterator, so Japanese names in kanji are a
    # weak guess; a Latin spelling works much better.
    doubt = 0.2 if japanese and HAN.search(raw) else 0.0
    surname = KOREAN_SURNAMES.get(family) or anyascii(family)
    syllables = [anyascii(char).lower() for char in rest]
    given = "".join(syllables)
    readings = [(given, "", surname, doubt, "primary" if not doubt else "reading")]
    if HANGUL.search(raw) and surname.lower() != anyascii(family).lower():
        readings.append((given, "", anyascii(family), 0.1, "reading"))
    if len(syllables) == 2 and not japanese:
        readings.append((syllables[0][0] + syllables[1][0], "", surname, doubt + 0.12, "order"))
        readings.append(("-".join(syllables), "", surname, doubt + 0.1, "reading"))
    return readings


Spelled = list[tuple[str, float, str]]


def _spellings(part: str, *, surname: bool) -> Spelled:
    """ASCII spellings of one name part: 'García-López' → garcialopez, garcia-lopez, ..."""
    values: Spelled = []
    for german in (False, True):
        folded = ascii_fold(part, german=german).lower()
        extra = 0.05 if german else 0.0
        joined = _token(folded)
        if not joined:
            continue
        values.append((joined, extra, "spelling"))
        pieces = [_token(piece) for piece in re.split(r"[\s\-]+", folded) if _token(piece)]
        if len(pieces) > 1:
            core = [piece for piece in pieces if piece not in PARTICLES]
            if len(core) < len(pieces) and core:  # "van Beethoven" → "beethoven"
                values.append(("".join(core), extra + 0.05, "particle"))
                continue
            values.append(("-".join(pieces), extra + 0.05, "hyphen"))
            values.append((pieces[0], extra + 0.08, "hyphen"))
            if surname:
                values.append((pieces[-1], extra + 0.08, "hyphen"))
            else:  # "Jean-Pierre" → jp
                values.append(("".join(p[0] for p in pieces), extra + 0.12, "hyphen"))
    for value, extra, _ in list(values):
        group = SAME_NAME.get(value, ())
        values += [(other, extra + 0.15, "spelling") for other in group if other != value]
    return values


def _finish(readings: list[Reading], nicknames: list[str], native: str) -> PersonName | None:
    limit = settings.get("ranking.max_normalisation_penalty", 0.3)
    best: dict[tuple[str, str, str], Variant] = {}

    def add(first: str, last: str, middle: str, penalty: float, kind: str) -> None:
        key = (first, last, middle)
        penalty = round(min(penalty, limit), 3)
        if first and (key not in best or best[key].penalty > penalty):
            best[key] = Variant(first, last, middle, penalty, kind)

    for first, middle, last, penalty, kind in readings:
        firsts = _spellings(first, surname=False)
        lasts = _spellings(last, surname=True) if last else [("", 0.0, "spelling")]
        if not firsts or (last and not lasts):
            continue
        short = _token(ascii_fold(middle.split()[0])) if middle.split() else ""
        formal = firsts[0][0]
        for nickname in nicknames:
            firsts.append((nickname, 0.02, "nickname"))
        related = [*NICKNAMES.get(formal, ()), *TO_FORMAL.get(formal, ())]
        firsts += [(name, 0.1 + 0.02 * i, "nickname") for i, name in enumerate(related)]
        for (one, p1, k1), (two, p2, k2) in product(firsts, lasts):
            changed = k1 if p1 else k2 if p2 else kind
            add(one, two, short, penalty + p1 + p2, changed)
    ranked = sorted(best.values(), key=lambda variant: variant.penalty)
    return PersonName(tuple(ranked[:MAX_VARIANTS]), native) if ranked else None
