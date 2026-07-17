"""Regression tests for UAX #31 identifier characters in source position.

Closes a test-coverage hole exposed when a real production state file
(interactive fiction) failed to load because the lexer's name-character
acceptance was hardcoded to ASCII letters, even though the spec mandates
UAX #31 (``XID_Start ∪ '_'`` for first char, ``XID_Continue ∪ '_'``
thereafter, plus the spec's explicit space/hyphen/apostrophe sugar).

Before the fix, ``terse-py validate`` of a file containing
``## Station Director Tomás Quresh`` emitted ``TERSE028 invalid character
'�' in name`` at the lexer layer — never reaching the normalization
layer where UAX #31 was already correctly implemented.

These tests cover the full path: source bytes → lexer → parser → tree.
The previously-existing ``TestNormalizationUAX31`` tests in
``test_semantic.py`` only exercised ``normalize_name()`` against Python
strings already in memory; they could not catch a lexer-level rejection.
"""

from pathlib import Path

import pytest

import terse_py as terse
from terse_py.tokens import is_name_char


# ---------- is_name_char primitive ----------


class TestIsNameCharPrimitive:
    """Direct tests of the predicate used throughout the lexer."""

    def test_ascii_letter(self):
        assert is_name_char("a")
        assert is_name_char("Z")

    def test_digit(self):
        assert is_name_char("5")

    def test_explicit_sugar(self):
        # Per spec, multi-word display names use space; hyphen and
        # apostrophe are also explicit sugar (e.g. ``first-name``,
        # ``o'brien``).
        assert is_name_char(" ")
        assert is_name_char("-")
        assert is_name_char("'")
        assert is_name_char("_")

    def test_latin_diacritic(self):
        assert is_name_char("á")  # U+00E1
        assert is_name_char("ñ")
        assert is_name_char("ü")

    def test_cjk(self):
        assert is_name_char("主")  # U+4E3B
        assert is_name_char("人")
        assert is_name_char("日")

    def test_greek(self):
        assert is_name_char("α")
        assert is_name_char("β")

    def test_combining_mark(self):
        # Combining acute accent — XID_Continue but not XID_Start.
        assert is_name_char("́")

    def test_rejects_punctuation(self):
        assert not is_name_char("!")
        assert not is_name_char("?")
        assert not is_name_char("$")
        assert not is_name_char("%")
        assert not is_name_char("@")
        assert not is_name_char(".")
        assert not is_name_char(",")
        assert not is_name_char(";")
        assert not is_name_char("(")
        assert not is_name_char(")")


# ---------- Validate-level: source with non-ASCII names produces no TERSE028 ----------


def _has_terse028(source: str) -> bool:
    return any(d.code == "TERSE028" for d in terse.validate(source))


class TestValidateAcceptsUnicodeNames:
    """Source containing UAX #31 characters must not produce a TERSE028
    ``invalid character in name`` diagnostic from the lexer."""

    def test_latin_diacritic_object(self):
        assert not _has_terse028("# C\n## Tomás Quresh(role: director)\n")

    def test_cjk_object(self):
        assert not _has_terse028("# C\n## 主人(role: protagonist)\n")

    def test_greek_object(self):
        assert not _has_terse028("# C\n## αlpha(role: variable)\n")

    def test_combining_marks_object(self):
        # ``café`` written as 'c' + 'a' + 'f' + 'e' + U+0301 (combining acute).
        # Must lex without complaint; NFKC normalization at the semantic
        # layer collapses to the precomposed form.
        source = "# C\n## café(kind: bistro)\n"
        assert not _has_terse028(source)

    def test_mixed_ascii_and_unicode_in_one_name(self):
        assert not _has_terse028("# C\n## Dr Tomás(role: curator)\n")

    def test_unicode_container_name(self):
        # Non-ASCII at the container (top-level) name position too.
        assert not _has_terse028("# Personajes\n## Tomás(yes)\n")


# ---------- End-to-end: real UTF-8 file load through terse.load() ----------


class TestFileLoadWithUnicodeNames:
    """The actual regression scenario: a UTF-8 file with non-ASCII
    container/object names loads via the public ``terse.load()`` API
    and surfaces correctly in the tree."""

    def test_load_utf8_file_with_unicode_names(self, tmp_path: Path):
        source = (
            "# Characters\n"
            "## Tomás Quresh(role: director)\n"
            "## 主人(role: protagonist)\n"
            "## αlpha(role: variable)\n"
        )
        f = tmp_path / "state.terse"
        f.write_text(source, encoding="utf-8")

        tree = terse.load(str(f))

        characters = tree.Characters
        names = {child.display_name for child in characters.children}
        assert "Tomás Quresh" in names
        assert "主人" in names
        assert "αlpha" in names

    def test_parse_string_with_unicode_names(self):
        source = "# Characters\n## Tomás Quresh(role: director)\n"
        tree = terse.parse(source)
        names = {child.display_name for child in tree.Characters.children}
        assert "Tomás Quresh" in names

    def test_round_trip_preserves_unicode(self):
        # parse → dumps must preserve the original Unicode display name.
        # Display names are NEVER replaced with normalized handles in
        # serialized output.
        source = "# Characters\n## Tomás Quresh(role: director)\n"
        tree = terse.parse(source)
        emitted = terse.dumps(tree)
        assert "Tomás Quresh" in emitted
        # And re-parses cleanly.
        tree2 = terse.parse(emitted)
        names = {child.display_name for child in tree2.Characters.children}
        assert "Tomás Quresh" in names

    def test_attribute_value_with_unicode_round_trips(self):
        # Non-ASCII inside a quoted attribute value (already worked,
        # pin it here so the lexer fix doesn't accidentally regress it).
        source = '# C\n## Person(greeting: "你好")\n'
        tree = terse.parse(source)
        emitted = terse.dumps(tree)
        assert "你好" in emitted
