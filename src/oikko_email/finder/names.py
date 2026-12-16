"""Turn messy person names into ASCII name parts for email patterns."""

import re
import unicodedata
from dataclasses import dataclass

HONORIFICS = frozenset({"mr", "mrs", "ms", "miss", "mx", "dr", "prof", "sir", "dame", "rev", "fr"})
SUFFIXES = frozenset(
    {"jr", "sr", "ii", "iii", "iv", "v", "phd", "md", "mba", "cpa", "esq", "pe", "rn", "dds", "jd"}
)
PARTICLES = frozenset(
    {"van", "von", "de", "del", "della", "da", "di", "la", "le", "st", "bin", "al"}
)
# Common English nicknames. Formal names are tried first; nicknames rank lower.
NICKNAMES = {
    "alexander": ("alex",), "andrew": ("andy", "drew"), "anthony": ("tony",),
    "benjamin": ("ben",), "charles": ("charlie", "chuck"), "christopher": ("chris",),
    "daniel": ("dan", "danny"), "david": ("dave",), "deborah": ("debbie", "deb"),
    "donald": ("don",), "edward": ("ed", "ted"), "elizabeth": ("liz", "beth"),
    "gregory": ("greg",), "james": ("jim", "jimmy"), "jennifer": ("jen", "jenny"),
    "jessica": ("jess",), "jonathan": ("jon",), "joseph": ("joe",), "joshua": ("josh",),
    "katherine": ("kate", "kathy"), "kathleen": ("kathy",), "kenneth": ("ken",),
    "lawrence": ("larry",), "margaret": ("maggie", "meg"), "matthew": ("matt",),
    "michael": ("mike",), "nicholas": ("nick",), "patricia": ("pat", "trish"),
    "patrick": ("pat",), "peter": ("pete",), "raymond": ("ray",), "rebecca": ("becky",),
    "richard": ("rick", "rich"), "robert": ("rob", "bob"), "ronald": ("ron",),
    "samuel": ("sam",), "stephen": ("steve",), "steven": ("steve",), "susan": ("sue",),
    "thomas": ("tom",), "timothy": ("tim",), "victoria": ("vicky",), "william": ("will", "bill"),
    "zachary": ("zach",),
}  # fmt: skip
GERMAN = str.maketrans(
    {"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss", "Ä": "ae", "Ö": "oe", "Ü": "ue"}
)


class NameError_(ValueError):
    pass


def ascii_fold(text: str, *, german: bool = False) -> str:
    if german:
        text = text.translate(GERMAN)
    text = unicodedata.normalize("NFKD", text)
    return (
        "".join(c for c in text if not unicodedata.combining(c)).encode("ascii", "ignore").decode()
    )


def _token(text: str) -> str:
    return re.sub(r"[^a-z]", "", text.lower())


@dataclass(frozen=True)
class PersonName:
    first: str
    last: str
    middle: str = ""
    first_variants: tuple[str, ...] = ()
    last_variants: tuple[str, ...] = ()
    nicknames: tuple[str, ...] = ()

    @property
    def display(self) -> str:
        return " ".join(part for part in (self.first, self.middle, self.last) if part)


def parse_name(
    full: str | None = None, first: str | None = None, last: str | None = None
) -> PersonName | None:
    """Return name parts, or None when a usable first and last name cannot be found."""
    full = (full or "").strip()
    first = (first or "").strip()
    last = (last or "").strip()
    nickname = ""
    if not (first and last) and full:
        quoted = re.search(r"[\"“(']([^\"”)']+)[\"”)']", full)
        if quoted:
            nickname = quoted.group(1)
            full = full.replace(quoted.group(0), " ")
        if "," in full:
            before, after = (part.strip() for part in full.split(",", 1))
            # "Doe, Jane" (CRM order) unless the part after the comma is only a suffix.
            if _token(after) not in SUFFIXES and after:
                full = f"{after} {before}"
            else:
                full = before
        words = [word.strip(".") for word in full.split() if word.strip(".")]
        while words and _token(words[0]) in HONORIFICS:
            words.pop(0)
        while words and _token(words[-1]) in SUFFIXES:
            words.pop()
        if len(words) < 2:
            return None
        first = words[0]
        rest = words[1:]
        # Keep particles with the surname: "Ludwig van Beethoven" → last "van beethoven".
        split = len(rest) - 1
        while split > 0 and _token(rest[split - 1]) in PARTICLES:
            split -= 1
        middle = " ".join(rest[:split])
        last = " ".join(rest[split:])
    else:
        middle = ""
        first = first.split()[0] if first.split() else ""
        last = " ".join(word for word in last.split() if _token(word) not in SUFFIXES)
    firsts = _variants(first)
    lasts = _variants(last)
    if not firsts or not lasts:
        return None
    nicknames = list(NICKNAMES.get(firsts[0], ()))
    if nickname and _token(ascii_fold(nickname)) not in nicknames:
        nicknames.insert(0, _token(ascii_fold(nickname)))
    return PersonName(
        firsts[0],
        lasts[0],
        _token(ascii_fold(middle.split()[0])) if middle.split() else "",
        tuple(firsts),
        tuple(lasts),
        tuple(name for name in nicknames if name and name != firsts[0]),
    )


def _variants(part: str) -> list[str]:
    """ASCII spellings: 'García-López' → garcialopez, garcia, lopez; 'Müller' → muller, mueller."""
    if not part:
        return []
    values: list[str] = []
    for german in (False, True):
        folded = ascii_fold(part, german=german).lower()
        joined = _token(folded)
        if joined:
            values.append(joined)
        pieces = [_token(piece) for piece in re.split(r"[\s\-]+", folded) if _token(piece)]
        if len(pieces) > 1:
            values += [pieces[0], pieces[-1], "-".join(pieces)]
            # "van beethoven" → "beethoven" (particles are often dropped).
            core = [piece for piece in pieces if piece not in PARTICLES]
            if core and core != pieces:
                values.append("".join(core))
    return list(dict.fromkeys(values))
