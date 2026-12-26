"""Collect the papers that a Multiwfn run asks its user to cite."""

from __future__ import annotations

import re
from typing import List

from .menu_parser import parse_item_line

# "How to cite Multiwfn.pdf" (2024-Aug-27): citing both is mandatory.
REQUIRED = (
    "Tian Lu, Feiwu Chen, Multiwfn: A Multifunctional Wavefunction Analyzer, "
    "J. Comput. Chem., 33, 580-592 (2012) DOI: 10.1002/jcc.22885",
    "Tian Lu, A comprehensive electron wavefunction analysis toolbox for chemists, Multiwfn, "
    "J. Chem. Phys., 161, 082503 (2024) DOI: 10.1063/5.0216272",
)
NOTICE = (
    "Collected automatically and possibly incomplete. Check the console log and "
    '"How to cite Multiwfn.pdf" of your Multiwfn for the functions you used. '
    "Multiwfn asks to be cited in the main text, not only in the supporting information."
)
FILE_NAME = "CITATIONS.txt"

_REFERENCE = re.compile(
    r"\bdoi\b|doi\.org|\d+,\s*\w+(-\w+)?\s*\((19|20)\d\d\)", re.IGNORECASE
)
_REQUEST = re.compile(r"\bcit(e|ed|ation|ations)\b", re.IGNORECASE)
_CANDIDATE = re.compile(r"[cC][iI][tT]|[dD][oO][iI]|\((?:19|20)\d\d\)")
_LABEL_REFERENCE = re.compile(r"\([^()]*[A-Za-z.]\s*,\s*\d+\s*,\s*\d+")
_REQUIRED_MARKS = (
    "580-592 (2012)",
    "10.1002/jcc.22885",
    "10.1063/5.0216272",
    "082503 (2024)",
)
_MAX_FOLLOWING = 4


class CitationCollector:
    """Feed it console output; ``found`` holds the references beyond the required two."""

    def __init__(self):
        self.found: List[str] = []
        self._partial = ""
        self._following = 0

    def feed(self, text: str) -> bool:
        """Take more output; True when a new reference was found."""
        lines = (self._partial + text).split("\n")
        self._partial = lines.pop()
        before = len(self.found)
        for line in lines:
            self._line(line.rstrip("\r").rsplit("\r", 1)[-1])
        return len(self.found) > before

    def add_option(self, label: str) -> bool:
        """Some options name their paper in the menu, e.g. "(JCC, 43, 539)"."""
        return bool(_LABEL_REFERENCE.search(label)) and self._add(
            f"Named in the menu: {label}"
        )

    def _line(self, line: str) -> None:
        if not self._following and not _CANDIDATE.search(line):
            return  # nearly every line: large printouts must stay cheap
        text = line.strip()
        if not text or parse_item_line(line):
            self._following = 0
            return
        is_reference = bool(_REFERENCE.search(text))
        if _REQUEST.search(text) and (not is_reference or text.endswith(":")):
            # "Please cite the following paper:" announces the lines after it.
            self._following = _MAX_FOLLOWING
            return
        if is_reference:
            self._add(text)
        elif self._following:
            self._add(text)
        self._following = max(0, self._following - 1)

    def _add(self, text: str) -> bool:
        if text in self.found:
            return False
        if any(mark in text for mark in _REQUIRED_MARKS) and not _REQUEST.search(text):
            return False
        if text.startswith(("See ", "Multiwfn ")):
            return False
        self.found.append(text)
        return True

    def as_text(self) -> str:
        parts = ["Required whenever Multiwfn is used:", ""]
        parts += [f"- {reference}" for reference in REQUIRED]
        parts += ["", "Shown by Multiwfn during this run:", ""]
        parts += [f"- {reference}" for reference in self.found] or ["- (none so far)"]
        return "\n".join([*parts, "", NOTICE, ""])
