"""Text cleaning shared by tools: HTML to text, sentences, quote matching."""

from __future__ import annotations

import html
import re
import unicodedata
from html.parser import HTMLParser

_BLOCK_TAGS = {"p", "li", "h1", "h2", "h3", "h4", "h5", "h6", "div", "br", "tr", "ul", "ol"}
_SKIP_TAGS = {"script", "style"}
_URL = re.compile(r"https?://[^\s\"'<>)]+")


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.links: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _SKIP_TAGS:
            self._skip += 1
        if tag == "a":
            href = dict(attrs).get("href")
            if href and href.startswith("http"):
                self.links.append(href)
        if tag == "br":
            self.parts.append("\n")
        if tag == "li":
            self.parts.append("\n- ")

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIP_TAGS and self._skip:
            self._skip -= 1
        if tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.parts.append(data)


def _parse(raw: str) -> _TextExtractor:
    parser = _TextExtractor()
    # Some APIs (Greenhouse) return HTML that is itself entity-escaped.
    text = html.unescape(raw) if "&lt;" in raw else raw
    parser.feed(text)
    parser.close()
    return parser


def html_to_text(raw: str | None) -> str:
    """Plain text with one line per block. Safe on plain text input."""
    if not raw:
        return ""
    text = "".join(_parse(raw).parts).replace("\xa0", " ")
    lines = (" ".join(line.split()) for line in text.splitlines())
    return "\n".join(line for line in lines if line)


def links_in(raw: str | None) -> list[str]:
    """Absolute links in HTML or plain text, in order, without duplicates."""
    if not raw:
        return []
    found = _parse(raw).links + _URL.findall(raw)
    return list(dict.fromkeys(u.rstrip(".,;") for u in found))


def sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])|\n", text)
    return [s.strip(" -*•\t") for s in parts if s.strip(" -*•\t")]


# UTF-8 text that was read as Windows-1252 somewhere upstream: "3â€“6 years" for "3–6 years".
_MOJIBAKE = re.compile("[Â-ô][\u0080-¿Œ-Ÿˆ˜–-™]{1,3}")


def repair_mojibake(text: str) -> str:
    """Undo UTF-8 read as Windows-1252, run by run; runs that do not decode are kept."""

    def fix(m: re.Match[str]) -> str:
        try:
            return m.group(0).encode("cp1252").decode("utf-8")
        except UnicodeError:
            return m.group(0)

    return _MOJIBAKE.sub(fix, text)


_MARKDOWN_ESCAPE = re.compile(r"\\([\\`*_{}\[\]()#+\-.!|>~])")
_DASHES = re.compile("[‐-―−]")


def normalise(text: str) -> str:
    """Lowercase, ASCII-folded, single-spaced text for loose quote matching."""
    text = repair_mojibake(text)
    text = _MARKDOWN_ESCAPE.sub(r"\1", text)  # scraped markdown writes "EG \- Remote"
    text = _DASHES.sub("-", text)  # "3–6 years" and "3-6 years" are the same quote
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    text = re.sub(r"[‘’“”'\"`]", "", text.lower())
    return " ".join(re.sub(r"[^a-z0-9+#$%/.,:-]+", " ", text).split())


def quote_in(quote: str, text: str) -> bool:
    """True if the quote appears in the text, ignoring case, spacing and punctuation style."""
    q = normalise(quote).strip(" .,:")
    return bool(q) and q in normalise(text)


def phrase_in(phrase: str, text: str) -> bool:
    """Like quote_in, but whole words only: "Nadia F." is not in "Nadia Fictional"."""
    q = normalise(phrase).strip(" .,:")
    if not q:
        return False
    return re.search(rf"(?<![a-z0-9]){re.escape(q)}(?![a-z0-9])", normalise(text)) is not None


def term_pattern(term: str) -> re.Pattern[str]:
    """Whole-word, case-insensitive pattern for a term."""
    return re.compile(rf"(?<!\w){re.escape(term)}(?!\w)", re.IGNORECASE)


def as_data(tag: str, text: str, limit: int = 12000) -> str:
    """Wrap scraped text so prompts treat it as data. Closing tags inside are neutralised."""
    clean = text[:limit].replace(f"</{tag}>", f"</ {tag}>")
    return f"<{tag}>\n{clean}\n</{tag}>"
