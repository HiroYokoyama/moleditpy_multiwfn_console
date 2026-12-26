"""Read Multiwfn's numbered menus from its console output.

Nothing here knows a Multiwfn option number: menus change between builds that
carry the same version string, so items are always identified by their label.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import List, Optional, Sequence, Tuple

_ITEM = re.compile(r'^\s{0,6}(-?\d{1,4})\s+([A-Za-z("].*)$')
# Second (and third) column of a menu line: at least two spaces, then a number and text.
_COLUMN = re.compile(r'\s{2,}(-?\d{1,4})\s+(?=[A-Za-z("])')
# "1 C   0.1234": a row of results, not a menu item.
_DATA_ROW = re.compile(r"^\(?[A-Za-z]{1,2}\s*\)?\s+-?\d+\.\d")
_TITLE = re.compile(r"^\s*[=*\-]{4,}\s*(.*?[A-Za-z].*?)\s*[=*\-]{4,}\s*$")
_EOF = re.compile(
    r"^(forrtl:.*end-of-file|Fortran runtime error: End of file)",
    re.IGNORECASE | re.MULTILINE,
)
_RETURN = re.compile(r"^(return|exit|quit|back)\b", re.IGNORECASE)
_MAX_TRAILING_LINES = 2
# -silent does not hold back every window; these options are run, not read.
_WINDOW = re.compile(r"\b(view|visuali[sz]e|show|plot|draw|graph|gui)\b", re.IGNORECASE)


@dataclass(frozen=True)
class MenuItem:
    key: str
    label: str

    @property
    def is_return(self) -> bool:
        return bool(_RETURN.match(self.label))

    @property
    def may_open_window(self) -> bool:
        return bool(_WINDOW.search(self.label))


@dataclass
class Menu:
    title: str = ""
    items: List[MenuItem] = field(default_factory=list)

    @property
    def keys(self) -> Tuple[str, ...]:
        return tuple(item.key for item in self.items)

    def by_key(self, key: str) -> Optional[MenuItem]:
        key = key.strip()
        return next((item for item in self.items if item.key == key), None)

    def find(self, label: str, key: str = "") -> Optional[MenuItem]:
        """Return the item with this label, or None when it is absent or ambiguous.

        ``key`` only separates items whose labels are identical; it never
        selects an item with a different label.
        """
        wanted = normalise_label(label)
        hits = [i for i in self.items if wanted and normalise_label(i.label) == wanted]
        if hits:
            return (
                hits[0]
                if len(hits) == 1
                else next((i for i in hits if i.key == key), None)
            )
        wanted = label_stem(label)
        hits = [i for i in self.items if wanted and label_stem(i.label) == wanted]
        return hits[0] if len(hits) == 1 else None


def normalise_label(label: str) -> str:
    return " ".join(label.split()).casefold()


def label_stem(label: str) -> str:
    """The label without the values it shows, and with everything that names the option."""
    text = re.sub(
        r"\([^()]*(\bcurrent(ly)?\b|=|\bdefined\b)[^()]*\)", " ", label, flags=re.I
    )
    text = re.split(r",?\s*\bcurrent\s*:", text, maxsplit=1, flags=re.I)[0]
    text = re.sub(r":\s+(-?\d|yes\b|no\b).*$", "", text, flags=re.I)
    return normalise_label(text)


def parse_item_line(line: str) -> List[MenuItem]:
    match = _ITEM.match(line.rstrip())
    if not match or _DATA_ROW.match(match.group(2)):
        return []
    items = []
    key, rest = match.groups()
    start = 0
    for column in _COLUMN.finditer(rest):
        before = rest[start : column.start()].rstrip()
        if before.endswith((":", "=", ",")):
            continue  # a value such as "current:   3 Bohr"
        items.append(MenuItem(key, before))
        key, start = column.group(1), column.end()
    items.append(MenuItem(key, rest[start:].strip()))
    return items


def last_menu(text: str) -> Optional[Menu]:
    """The menu Multiwfn is waiting at, or None when it is asking for something else."""
    lines = strip_eof_error(text).split("\n")
    while lines and not lines[-1].strip():
        lines.pop()

    items: List[MenuItem] = []  # collected bottom-up
    title = ""
    seen = set()
    first = len(lines)
    gap = 0
    for index in range(len(lines) - 1, -1, -1):
        line = lines[index]
        row = parse_item_line(line)
        if row and not seen.intersection(i.key for i in row):
            items[:0] = row
            seen.update(i.key for i in row)
            first = index
            gap = 0
            continue
        if row or not line.strip():
            if items:
                break
            if row:
                break
            continue
        gap += 1
        if gap > _MAX_TRAILING_LINES:
            break
    if len(items) < 2:
        return None

    # The title is the first decorated line in the menu, or the nearest text above it.
    above = [ln for ln in lines[max(0, first - 3) : first] if ln.strip()]
    candidates = list(reversed(above)) + lines[first:]
    for line in candidates:
        match = _TITLE.match(line)
        if match:
            title = match.group(1).strip()
            break
    if not title and above:
        title = above[-1].strip()
    return Menu(title, items)


def ended_by_eof(text: str) -> bool:
    """True when the program stopped only because its input ran out."""
    return bool(_EOF.search(text))


def strip_eof_error(text: str) -> str:
    match = _EOF.search(text)
    if match is None:
        return text
    # Windows prints a localised "forrtl: the pipe has been ended" line first,
    # and gfortran names the source line first.
    first = re.search(r"^(forrtl:|At line \d+ of file)", text, re.MULTILINE)
    return text[: min(match.start(), first.start()) if first else match.start()]


def new_output(text: str, parent_text: str) -> str:
    """The part of ``text`` printed after everything in ``parent_text``.

    Both come from runs fed the same input up to the parent, so the lines
    match one to one apart from the clock.
    """
    lines = strip_eof_error(text).split("\n")
    skip = strip_eof_error(parent_text).count("\n")
    return "\n".join(lines[skip:])


def error_message(text: str) -> str:
    for line in text.splitlines():
        if line.strip().lower().startswith("error"):
            return line.strip()
    return ""


def version_line(text: str) -> str:
    for line in text.splitlines()[:15]:
        if line.strip().lower().startswith("version"):
            return line.strip()
    return ""


@dataclass
class ProbeResult:
    """What one menu item leads to."""

    status: str  # menu | input | unavailable | returned | timeout | crash
    menu: Optional[Menu] = None
    detail: str = ""
    text: str = ""


def classify(
    text: str,
    parent_text: str,
    ancestors: Sequence[Menu],
    timed_out: bool,
    exit_ok: bool,
) -> ProbeResult:
    fresh = new_output(text, parent_text) if parent_text else strip_eof_error(text)
    menu = last_menu(fresh)
    error = error_message(fresh)
    if menu is not None:
        if any(menu.keys == a.keys and menu.title == a.title for a in ancestors):
            return ProbeResult("returned", detail=error, text=text)
        return ProbeResult("menu", menu=menu, text=text)
    if timed_out:
        return ProbeResult("timeout", text=text)
    if not ended_by_eof(text) and not exit_ok:
        return ProbeResult("crash", detail=_tail(fresh), text=text)
    if error:
        return ProbeResult("unavailable", detail=error, text=text)
    return ProbeResult("input", detail=_tail(fresh), text=text)


def _tail(text: str, count: int = 6) -> str:
    return "\n".join([ln.strip() for ln in text.splitlines() if ln.strip()][-count:])
