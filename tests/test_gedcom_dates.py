import pytest

from cronicl.core.dates import from_gedcom, gedcom_date_phrase, to_gedcom


@pytest.mark.parametrize(
    "text, expected",
    [
        ("1850", "1850"),
        ("1850-03", "MAR 1850"),
        ("1850-03-15", "15 MAR 1850"),
        ("0900-01-02", "2 JAN 900"),
        ("ABT 1850-03", "ABT MAR 1850"),
        ("cal 1850", "CAL 1850"),
        ("BEF 1920-12-31", "BEF 31 DEC 1920"),
        ("BET 1880 AND 1890-05", "BET 1880 AND MAY 1890"),
        ("FROM 1900 TO 1950", "FROM 1900 TO 1950"),
        ("FROM 1900-06", "FROM JUN 1900"),
        ("TO 1950", "TO 1950"),
    ],
)
def test_to_gedcom_writes_gedcom_dates_that_read_back_the_same(text, expected):
    assert to_gedcom(text) == expected
    value, ok = from_gedcom(expected)
    assert ok and value == " ".join(text.upper().split())


@pytest.mark.parametrize("text", [None, "", "unknown", "  unknown "])
def test_nothing_or_unknown_writes_no_date(text):
    assert to_gedcom(text) is None


@pytest.mark.parametrize("text", ["around the turn of the century", "19x0"])
def test_unreadable_dates_become_a_date_phrase(text):
    assert to_gedcom(text) == f"({text})"
    assert from_gedcom(f"({text})") == (text, False)  # and read back as the same text


def test_the_legacy_approximate_form_is_about():
    assert to_gedcom("~1850") == "ABT 1850"


@pytest.mark.parametrize(
    "text, expected",
    [
        ("12 FEB 1700/01", "1701-02-12"),
        ("FEB 1699/00", "1700-02"),
        ("ABT 1700/01", "ABT 1701"),
        ("BET 1700/01 AND 1705", "BET 1701 AND 1705"),
        ("@#DGREGORIAN@ 1 JAN 1900", "1900-01-01"),
        ("BET @#DGREGORIAN@ 1900 AND @#DGREGORIAN@ 1910", "BET 1900 AND 1910"),
        ("INT 12 FEB 1850 (the twelfth)", "1850-02-12"),
        ("int 1850", "1850"),
    ],
)
def test_dual_gregorian_and_interpreted_dates_convert(text, expected):
    assert from_gedcom(text) == (expected, True)


@pytest.mark.parametrize("text", ["@#DJULIAN@ 12 FEB 1700", "@#DHEBREW@ 1 TSH 5700", "BET @#DJULIAN@ 1700 AND 1710"])
def test_other_calendars_are_kept_as_written(text):
    assert from_gedcom(text) == (text, False)


def test_the_phrase_of_an_interpreted_date():
    assert gedcom_date_phrase("INT 1850 (Eighteen Fifty)") == "Eighteen Fifty"
    assert gedcom_date_phrase("1850") is None and gedcom_date_phrase("(phrase)") is None
