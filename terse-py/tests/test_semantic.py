"""Tests for TERSE v2.1 semantic analysis."""

import pytest
import unicodedata
from datetime import date

from terse_py.semantic import (
    CROSS_LANGUAGE_RESERVED,
    check_identifier,
    normalize_name,
    parse_value,
    resolve_reference,
    validate_document,
)
from terse_py.ast_nodes import (
    BoolValue,
    DateTimeValue,
    FloatValue,
    IntValue,
    ReferenceNode,
    StringValue,
)
from terse_py.errors import SourceSpan
from terse_py.parser import Parser


_SPAN = SourceSpan(line=1, col=1, length=0)


class TestNormalization:
    """Test name normalization rules."""

    def test_spaces_to_underscores(self):
        assert normalize_name("New York") == "New_York"

    def test_hyphens_to_underscores(self):
        assert normalize_name("high-quality item") == "high_quality_item"

    def test_apostrophes_removed(self):
        assert normalize_name("O'Brien") == "OBrien"

    def test_combined(self):
        assert normalize_name("Jean-Paul's notes") == "Jean_Pauls_notes"

    def test_hyphen_basic(self):
        assert normalize_name("Stop-sign") == "Stop_sign"
        assert normalize_name("X-Y-Z") == "X_Y_Z"

    def test_digit_prefix(self):
        assert normalize_name("2024 Trial Results") == "_2024_Trial_Results"

    def test_underscore_digit_prefix(self):
        assert normalize_name("00_first") == "_00_first"

    def test_no_change_needed(self):
        assert normalize_name("step_00_first") == "step_00_first"

    def test_dont_enter(self):
        assert normalize_name("Don't enter") == "Dont_enter"

    def test_empty(self):
        assert normalize_name("") == ""

    def test_single_word(self):
        assert normalize_name("health") == "health"

    def test_trial_results(self):
        assert normalize_name("Trial 2024 Results") == "Trial_2024_Results"


class TestNormalizationUAX31:
    """UAX #31 / handleization tests added in Phase 1.5."""

    def test_normalize_unicode_letters(self):
        # 'Cafe' + combining acute accent (NFD form) NFKC-normalizes to 'Café'
        cafe_decomposed = "Cafe" + "́"
        assert normalize_name(cafe_decomposed) == "Café"

        # Hiragana sushi + hyphen + Latin "shi" (hyphen → underscore)
        assert normalize_name("すし-shi") == "すし_shi"

        # Greek letters with hyphens (hyphens → underscores)
        assert normalize_name("αβ-γδ") == "αβ_γδ"

        # NFKC equivalence: precomposed and decomposed forms produce the same handle
        precomposed = "Café"
        decomposed = unicodedata.normalize("NFD", precomposed)
        assert normalize_name(precomposed) == normalize_name(decomposed)

    def test_normalize_at_sign(self):
        assert normalize_name("foo@bar") == "foo_at_bar"

    def test_normalize_space_to_underscore(self):
        assert normalize_name("Player 1") == "Player_1"

    def test_normalize_hyphen_to_underscore(self):
        assert normalize_name("foo-bar") == "foo_bar"

    def test_normalize_strips_special_chars(self):
        assert normalize_name("foo*bar!") == "foobar"
        assert normalize_name("foo.bar") == "foobar"
        assert normalize_name("foo's") == "foos"

    def test_normalize_leading_digit(self):
        assert normalize_name("3items") == "_3items"

    def test_normalize_empty_after_strip_returns_empty(self):
        # All-non-identifier inputs collapse to empty; check_identifier raises TERSE021
        assert normalize_name("***") == ""
        assert normalize_name("!!!") == ""
        diags = check_identifier("***", _SPAN)
        assert any(d.code == "TERSE021" and d.severity == "error" for d in diags)

    def test_normalize_deterministic(self):
        # Same input must produce the same output across many calls
        inputs = [
            "Café",
            "Player 1",
            "foo@bar",
            "Cafe" + "́",
            "Jean-Paul's notes",
            "3items",
        ]
        for s in inputs:
            first = normalize_name(s)
            for _ in range(99):
                assert normalize_name(s) == first


class TestCheckIdentifier:
    """check_identifier diagnostics."""

    def test_check_identifier_reserved_warning(self):
        for name in ("class", "function", "def"):
            diags = check_identifier(name, _SPAN)
            codes = [d.code for d in diags]
            assert "TERSE020" in codes, f"expected TERSE020 for reserved word '{name}'"
            warnings = [d for d in diags if d.code == "TERSE020"]
            assert all(d.severity == "warning" for d in warnings)

    def test_check_identifier_no_warning_for_normal(self):
        for name in ("Alice", "player_1", "Café", "Trial 2024 Results"):
            diags = check_identifier(name, _SPAN)
            assert diags == [], f"unexpected diagnostics for '{name}': {diags}"

    def test_check_identifier_empty_after_strip_raises_terse021(self):
        diags = check_identifier("***", _SPAN)
        assert len(diags) == 1
        assert diags[0].code == "TERSE021"
        assert diags[0].severity == "error"

    def test_cross_language_reserved_includes_all_three(self):
        # Python
        assert "class" in CROSS_LANGUAGE_RESERVED
        assert "def" in CROSS_LANGUAGE_RESERVED
        # TypeScript / ECMAScript
        assert "function" in CROSS_LANGUAGE_RESERVED
        assert "interface" in CROSS_LANGUAGE_RESERVED
        # C#
        assert "namespace" in CROSS_LANGUAGE_RESERVED
        assert "sbyte" in CROSS_LANGUAGE_RESERVED


class TestTypeCoercion:
    """Test value type parsing priority."""

    def test_bool_true(self):
        v = parse_value("true")
        assert isinstance(v, BoolValue)
        assert v.value is True

    def test_bool_false(self):
        v = parse_value("false")
        assert isinstance(v, BoolValue)
        assert v.value is False

    def test_int(self):
        v = parse_value("25")
        assert isinstance(v, IntValue)
        assert v.value == 25

    def test_positive_int(self):
        v = parse_value("+3")
        assert isinstance(v, IntValue)
        assert v.value == 3

    def test_negative_int(self):
        v = parse_value("-5")
        assert isinstance(v, IntValue)
        assert v.value == -5

    def test_float(self):
        v = parse_value("0.94")
        assert isinstance(v, FloatValue)
        assert v.value == pytest.approx(0.94)

    def test_float_with_whole(self):
        v = parse_value("3.14")
        assert isinstance(v, FloatValue)
        assert v.value == pytest.approx(3.14)

    def test_datetime(self):
        v = parse_value("03/15/2024")
        assert isinstance(v, DateTimeValue)
        assert v.value == date(2024, 3, 15)
        assert v.raw == "03/15/2024"

    def test_quoted_string(self):
        v = parse_value('"hello"')
        assert isinstance(v, StringValue)
        assert v.value == "hello"

    def test_unquoted_text_fallback(self):
        v = parse_value("doom")
        assert isinstance(v, StringValue)
        assert v.value == "doom"

    def test_priority_bool_over_string(self):
        # "true" should parse as bool, not string
        v = parse_value("true")
        assert isinstance(v, BoolValue)

    def test_priority_int_over_float(self):
        # "25" should parse as int, not float
        v = parse_value("25")
        assert isinstance(v, IntValue)

    def test_escaped_string(self):
        v = parse_value(r'"She said \"hello\""')
        assert isinstance(v, StringValue)
        assert v.value == 'She said "hello"'


class TestReferenceResolution:
    """Test reference path resolution."""

    def test_resolve_simple(self):
        doc = Parser("# Places\n## Resort\nbeautiful").parse()
        ref = ReferenceNode(
            raw_path="Places.Resort",
            segments=["Places", "Resort"],
            normalized_segments=["Places", "Resort"],
        )
        result = resolve_reference(ref, doc)
        assert result is not None

    def test_resolve_nested(self):
        source = "# Characters\n## Kell\nhealth(hp: 25)"
        doc = Parser(source).parse()
        ref = ReferenceNode(
            raw_path="Characters.Kell",
            segments=["Characters", "Kell"],
            normalized_segments=["Characters", "Kell"],
        )
        result = resolve_reference(ref, doc)
        assert result is not None

    def test_unresolved_reference(self):
        doc = Parser("# Characters\n## Kell").parse()
        ref = ReferenceNode(
            raw_path="Places.Resort",
            segments=["Places", "Resort"],
            normalized_segments=["Places", "Resort"],
        )
        result = resolve_reference(ref, doc)
        assert result is None


class TestValidation:
    """Test semantic validation rules."""

    def test_duplicate_same_display_object_merges_silently(self):
        # Spec 05 §2a Resolution: two objects with the same display name
        # MERGE (last-write-wins on attrs), exactly like containers -- no
        # diagnostic is emitted.
        source = "# Inventory\nsword(damage: 10)\nsword(damage: 20)"
        doc = Parser(source).parse()
        diagnostics = validate_document(doc)
        errors = [d for d in diagnostics if d.severity == "error"]
        assert errors == []

    def test_no_duplicate_error_for_unique_objects(self):
        source = "# Inventory\nsword(damage: 10)\nshield(defense: 5)"
        doc = Parser(source).parse()
        diagnostics = validate_document(doc)
        errors = [d for d in diagnostics if d.severity == "error"]
        assert len(errors) == 0
