"""lawline.data.quality: reading a provision's number from its own heading, and flagging a stored label that differs.
The texts below copy the layouts found in the corpus (bare-acts dump, knowledge-base dump, India Code markers)."""
import pytest
from lawline.data.quality import heading_number, section_mismatch

RTI_8 = "8. Exemption from disclosure of information.—(1) Notwithstanding anything contained in this Act, there shall be no obligation"


@pytest.mark.parametrize("text,want", [
    (RTI_8, "8"),
    ("1[89. Relief when salary is paid in arrears or in advance, etc.—(1) Where by reason of any portion", "89"),
    ("2[10A. Saving of certain orders.—Any order made", "10A"),
    ("12 [ 36AD. Punishments for certain activities.—(1) No person shall", "36AD"),
    ("The Right to Information Act, 2005\n8. Exemption from disclosure of information.—(1)", "8"),
    ("The Income-Tax Act, 1961\n264. Revision of other orders.-\n(1) In the case of any order", "264"),
    ("The Goa, Daman and Diu Reorganisation Act, 1987\nPart IV\nHigh Court\n20. Common High Court for Maharashtra", "20"),
    ("The Dam Safety Act, 2021\nChapter VIII\nEmegency Action Plan\n35. Obligation of owner of specified dam.-\n(1)", "35"),
    ("PRELIMINARY\n1. Short title, extent and commencement.—(1) This Act may be called", "1"),
    ("498A. Husband or relative of husband of a woman subjecting her to cruelty.—Whoever", "498A"),
    ("5. “Definitions”—In this Act", "5"),
    ("3. (1) The Central Government may", "3"),
    ("7.—Nothing in this section", "7"),
    ("", None),
    (None, None),
])
def test_heading_number(text, want):
    assert heading_number(text) == want


@pytest.mark.parametrize("text", [
    "Article 21. Protection of life and personal liberty.—No person shall be deprived",
    "SCHEDULE\n1. Fruit.\n2. Vegetables.",
    "Schedule I\n1. Any matter",
    "Form A\n1. Name of the applicant",
    "Annexure\n1. Statement",
    "Whoever commits murder shall be punished with death, or imprisonment for life, and shall also be liable to fine.",
    "Section 302 of the Indian Penal Code. Punishment for murder. Whoever commits murder shall be punished",
    "The Act\nChapter II\nsome words\nmore words\nyet more\nstill more\n9. Too far down to be the heading.",
])
def test_no_heading_gives_none(text):
    assert heading_number(text) is None


def test_running_text_before_any_heading_stops_the_search():
    assert heading_number("This line is running text of the body and not a heading at all.\n9. Something") is None


def test_section_mismatch():
    assert section_mismatch("7", RTI_8) == "8"                 # stored as 7, the text is section 8
    assert section_mismatch("8", RTI_8) is None
    assert section_mismatch("10a", "2[10A. Saving of certain orders.—Any order") is None      # case of the suffix is not a mismatch
    assert section_mismatch(" 10A ", "10A. Saving.—Any order") is None
    assert section_mismatch("11", "Whoever does anything shall be punished with fine of a thousand rupees.") is None
    assert section_mismatch(None, RTI_8) is None
    assert section_mismatch("21", "Article 21. Protection of life and personal liberty.—No person") is None


# ------------------------------------------------------------------------------------------------ known false readings
# Each layout below is copied from the corpus, where section_mismatch reports a number the provision does not carry.
# About a fifth of the 1,168 statute mismatches found over data/processed/corpus.jsonl on 6 December 2026 are of these kinds.
def test_bare_number_heading_line_is_not_confused_with_sub_section_one():
    text = "Companies Act, 2013 \n147.\n\nPunishment for contravention.\n1.     If any of the\n\nprovisions of sections 139 to 146"
    assert section_mismatch("147", text) is None


def test_space_before_the_dot_is_still_a_heading():
    text = "Companies Act, 2013 \n188  . Related party\n\ntransactions\n1.     Except with the\n\nconsent of the Board"
    assert section_mismatch("188", text) is None


@pytest.mark.parametrize("first", ["The Schedule", "The First Schedule"])
def test_a_schedule_introduced_with_the_is_not_a_section(first):
    text = first + "\n[See Section 2]\n1. Fruit.\n2. Vegetables.\n3. Eggs."
    assert heading_number(text) is None


def test_footnote_digit_glued_to_the_number():
    assert section_mismatch("53B", "653B. Appeal to Appellate Tribunal .—(1) The Central Government or the State Government") is None
