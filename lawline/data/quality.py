"""Checks on the stored statute text that the application can make at the moment it shows a provision.

The bare-acts dump labels some sections by their position rather than by their number: its "section 7" of the Right
to Information Act holds the text of section 8, and most of the Income-tax Act, 1961 is shifted the same way (about
3 % of the sections taken from that dump; the Acts worst affected are listed in docs/DATA_SOURCES.md). The text
itself is right and carries its own number in its heading ("8. Exemption from disclosure of information.—"), so the
application reads the number from the heading and says so when it differs from the label, instead of presenting a
citation it cannot stand behind. Nothing in the corpus or the indices is rewritten.
"""
from __future__ import annotations
import re

# "8. Exemption..." / "1[89. Relief when salary..." / "2[10A. Saving ..."  (India Code marks amended text with n[ ... ])
# A heading may also be the number alone on its line ("147."), or have a space before the dot ("188  . Related party").
_HEADING = re.compile(r"^\W{0,3}(?:\d{1,3}\s*\[\s*)?(\d{1,4}[A-Z]{0,3})\s*\.\s*(?:[\[(]?[A-Z\"“‘'(]|—|-|$)")
_NOT_A_SECTION = re.compile(r"^(?:the\s+)?(?:(?:first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth)\s+)?(?:article|schedule|annexure?|appendix|form)\b", re.I)


def heading_number(text: str) -> str | None:
    """The section number a provision's own heading gives, or None when no heading line is recognisable.
    Only the first few lines are read: the heading comes before the body, after at most an Act title and a chapter."""
    for line in (text or "").split("\n")[:6]:
        line = line.strip()
        if _NOT_A_SECTION.match(line):
            return None                        # a schedule or a treaty article: its numbered paragraphs are not section numbers
        if not line or re.match(r"^(the\s|chapter\b|part\b|preliminary\b|section\s+\d+\s+of\s+the\b)", line, re.I):
            continue
        m = _HEADING.match(line)
        if m:
            return m.group(1).upper()
        if len(line.split()) > 6:              # a line of running text: there is no heading to read
            return None
    return None


def section_mismatch(section: str | None, text: str) -> str | None:
    """The number the text carries when it differs from the number the provision is stored under, else None.
    None also when the text has no recognisable heading: absence of evidence is not a mismatch."""
    found = heading_number(text)
    if not found or section is None:
        return None
    stored = str(section).strip().upper()
    if found == stored:
        return None
    # India Code marks amended text "6[53B. Appeal ..."; some copies lost the bracket and read "653B. Appeal ...".
    # One or two digits in front of the stored number are that marker, not another section. Not applied to one-character
    # numbers, where "15." ending in the stored "5" would be a coincidence too easily.
    if len(stored) >= 2 and found.endswith(stored) and found[:-len(stored)].isdigit() and len(found) - len(stored) <= 2:
        return None
    return found
