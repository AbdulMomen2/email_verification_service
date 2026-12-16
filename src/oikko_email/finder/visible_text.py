"""What a visitor can see on a page: visible text and mail links.

Addresses that appear only in comments, scripts or hidden elements are often planted to
catch scrapers (spam traps), so they are never used (spec EVD-6, TRAP-2).
"""

import re
from html.parser import HTMLParser

SKIPPED = frozenset({"script", "style", "template", "noscript", "head", "svg", "select"})
VOID = frozenset(
    {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source",
     "track", "wbr"}
)  # fmt: skip
HIDDEN_STYLE = re.compile(
    r"display\s*:\s*none|visibility\s*:\s*hidden|opacity\s*:\s*0(?![.\d])|font-size\s*:\s*0"
    r"|(?:left|top|text-indent)\s*:\s*-\d{3,}",
    re.I,
)
HIDDEN_CLASS = re.compile(
    r"(?:^|\s)(?:hidden|d-none|sr-only|visually-hidden|screen-reader-text)(?:\s|$)"
)


class VisibleText(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.links: list[tuple[str, str]] = []  # mailto target, anchor text
        self.title = ""
        self._stack: list[tuple[str, bool]] = []
        self._anchor: tuple[str, list[str]] | None = None
        self._in_title = False

    @property
    def _hidden(self) -> bool:
        return bool(self._stack) and self._stack[-1][1]

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag == "title":
            self._in_title = True
        values = {name: value or "" for name, value in attrs}
        if tag in VOID:
            self.parts.append(" ")
            return
        hidden = (
            self._hidden
            or tag in SKIPPED
            or "hidden" in values
            or values.get("aria-hidden") == "true"
            or bool(HIDDEN_STYLE.search(values.get("style", "")))
            or bool(HIDDEN_CLASS.search(values.get("class", "")))
        )
        self._stack.append((tag, hidden))
        self.parts.append(" ")
        href = values.get("href", "")
        if tag == "a" and not hidden and href.lower().startswith("mailto:"):
            self._anchor = (href[7:].split("?")[0], [])

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False
        if tag == "a" and self._anchor:
            target, text = self._anchor
            self.links.append((target, " ".join("".join(text).split())))
            self._anchor = None
        # Close up to the matching tag; unclosed <p> and <li> are common.
        for index in range(len(self._stack) - 1, -1, -1):
            if self._stack[index][0] == tag:
                del self._stack[index:]
                break
        self.parts.append(" ")

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data
        elif not self._hidden:
            self.parts.append(data)
            if self._anchor:
                self._anchor[1].append(data)

    @property
    def text(self) -> str:
        return "".join(self.parts)


def read_page(html: str) -> VisibleText:
    page = VisibleText()
    page.feed(html)
    page.close()
    return page
