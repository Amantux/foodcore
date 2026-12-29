"""``foodcore.units.normalise`` — the Unicode-safe food-NAME normaliser.

One new function, and one contract it must not break: ``tokenise`` stays
ASCII-only for unit parsing. These tests pin both.
"""
from foodcore.units import normalise, tokenise


def test_normalise_strips_accents():
    assert normalise("Café") == "cafe"


def test_normalise_casefolds_and_strips_accents():
    assert normalise("JALAPEÑO") == "jalapeno"


def test_normalise_decomposed_equals_precomposed():
    # 'café' as e + COMBINING ACUTE ACCENT folds identically to the precomposed
    # 'é': this is the whole point of NFKD + drop-combining-marks.
    assert normalise("cafe\u0301") == normalise("caf\u00e9")


def test_normalise_casefolds_eszett_to_ss():
    assert normalise("Straßen") == "strassen"


def test_normalise_collapses_whitespace():
    assert normalise("a  b\tc") == "a b c"


def test_normalise_empty_and_blank():
    assert normalise("") == ""
    assert normalise("   ") == ""


def test_normalise_preserves_punctuation():
    # search_foods matches by substring, so commas must survive: "flour, wheat"
    # has to find "Flour, wheat, white".
    assert normalise("Flour, wheat, white") == "flour, wheat, white"


def test_tokenise_unchanged_ascii_only():
    # Pin: the unit parser still drops non-ASCII and stays byte-identical.
    assert tokenise("Café") == ("caf",)