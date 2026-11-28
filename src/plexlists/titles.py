"""Title normalization shared by matching and runtime estimates."""

from __future__ import annotations

import re
import unicodedata


def _ascii(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return s.lower().replace("&", "and")


def norm(s: str) -> str:
    """Lowercase ASCII letters and digits only: 'Déjà Q!' -> 'dejaq'."""
    return re.sub(r"[^a-z0-9]", "", _ascii(s))


def words(s: str) -> str:
    """Like norm, keeping the words apart, padded: 'Déjà Q!' -> ' deja q '. One
    padded title inside another is a whole-word match: ' patrol 1 ' isn't in ' patrol 12 '."""
    return " " + " ".join(re.findall(r"[a-z0-9]+", _ascii(s))) + " "


_PART_RE = re.compile(
    r"[\s,:\-]*(?:\((\d+)\)|\(?\bpart\s+(\d+|i{1,3}|one|two|three)\)?)\s*$", re.IGNORECASE
)
# A part number before a subtitle: "A New World, Part 1: Reunions".
_MID_PART_RE = re.compile(r"[\s,:\-]+part\s+(\d+|i{1,3}|one|two|three)\s*:\s*\S.*$", re.IGNORECASE)
_PART_WORDS = {"i": 1, "ii": 2, "iii": 3, "one": 1, "two": 2, "three": 3}


def split_part(title: str) -> tuple[str, int | None]:
    """'Descent (1)' / 'Descent, Part II' / 'Descent: Part One' -> ('Descent', 1|2).
    A subtitle after the part number goes: 'A New World, Part 1: Reunions' -> ('A New World', 1).
    """
    m = _PART_RE.search(title)
    if m:
        raw = (m.group(1) or m.group(2)).lower()
    elif (m := _MID_PART_RE.search(title)) and m.start() > 0:
        raw = m.group(1).lower()
    else:
        return title.strip(), None
    return title[: m.start()].strip(), int(raw) if raw.isdigit() else _PART_WORDS[raw]
