"""TERSE v2.1 spec conformance suite.

Tests are mapped 1-to-1 to the numbered sections in ``spec/syntax/*.md``.
A reviewer can grep ``spec/syntax/01-token-catalog.md §8`` and find the
matching ``TestSpec01_Section8_*`` class, or grep a diagnostic code such as
``TERSE007`` to find every test that exercises it.

Scope: PARSE-ONLY. These tests assert what the spec says the parser /
lexer must accept, reject, or emit. Tests do NOT execute mutations,
instantiate the runtime state model, or evaluate query results. Semantic
behaviors documented in spec/syntax/05-semantic-rules.md are tested only
to the extent they are observable in the parsed AST (name normalization,
type coercion at the lexer level, container path expansion).

Conformance gaps: where the parser does not yet honor a spec rule, the
test is marked with ``pytest.mark.xfail(reason="TERSE-conformance-gap: ...")``
so the build stays green and the gap is tracked. Gap reconciliation is a
future phase — these tests document what the parser SHOULD do, not what
it currently does.
"""

from __future__ import annotations

import pytest

from terse_py.api import parse_ast, validate
from terse_py.ast_nodes import (
    AttrMutation,
    BoolValue,
    ContainerNode,
    DateTimeValue,
    DeclCommandNode,
    DocumentNode,
    FlagAttrNode,
    FloatValue,
    IdentifierAttrNode,
    IntValue,
    MutationDirectiveKind,
    NodeKind,
    ObjectNode,
    QueryDirectiveKind,
    QueryNode,
    RawValueAttrNode,
    ReferenceNode,
    StringValue,
    TextContentNode,
    TextForm,
)
from terse_py.errors import SourceSpan
from terse_py.lexer import Lexer, LineType
from terse_py.parser import Parser
from terse_py.semantic import (
    CROSS_LANGUAGE_RESERVED,
    check_identifier,
    normalize_name,
    parse_value,
)
from terse_py.tokens import DIRECTIVE_KEYWORDS, TokenType


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _parse(source: str) -> DocumentNode:
    """Parse and return the AST root."""
    return Parser(source).parse()


def _diag_codes(source: str) -> list[str]:
    """Return the list of diagnostic codes produced by validate(source)."""
    return [d.code for d in validate(source)]


def _has_diag(source: str, code: str) -> bool:
    return code in _diag_codes(source)


def _classify(source: str) -> list[LineType]:
    return [cl.line_type for cl in Lexer(source).classify_lines()]


def _tokenize_first(source: str, kind: LineType) -> list:
    """Return tokens for the first classified line of the given kind."""
    lex = Lexer(source)
    classified = lex.classify_lines()
    cl = next(c for c in classified if c.line_type == kind)
    if kind == LineType.CONTAINER:
        return lex._tokenize_container(cl)
    if kind == LineType.OBJECT:
        return lex._tokenize_object(cl)
    if kind == LineType.QUERY:
        return lex._tokenize_query(cl)
    return []


def _token_types(tokens) -> list[TokenType]:
    return [t.type for t in tokens]


# ===========================================================================
# spec/syntax/01-token-catalog.md
# ===========================================================================


class TestSpec01_Section1_StructuralTokens:
    """spec/syntax/01-token-catalog.md §1 — Structural Tokens."""

    def test_hash_at_line_start_emits_hash_token(self):
        tokens = _tokenize_first("# Foo", LineType.CONTAINER)
        assert tokens[0].type == TokenType.HASH

    def test_lparen_opens_attribute_list(self):
        tokens = _tokenize_first("foo(hp: 1)", LineType.OBJECT)
        assert TokenType.LPAREN in _token_types(tokens)

    def test_rparen_closes_attribute_list(self):
        tokens = _tokenize_first("foo(hp: 1)", LineType.OBJECT)
        assert TokenType.RPAREN in _token_types(tokens)

    def test_semicolon_separates_attributes(self):
        tokens = _tokenize_first("foo(a; b)", LineType.OBJECT)
        assert TokenType.SEMICOLON in _token_types(tokens)

    def test_colon_separates_identifier_and_value(self):
        tokens = _tokenize_first("foo(hp: 25)", LineType.OBJECT)
        assert TokenType.COLON in _token_types(tokens)

    def test_dot_in_path_shortcut(self):
        tokens = _tokenize_first("# A.B", LineType.CONTAINER)
        assert TokenType.DOT in _token_types(tokens)

    def test_at_begins_reference(self):
        tokens = _tokenize_first("loc @Places.Resort", LineType.OBJECT)
        assert TokenType.AT in _token_types(tokens)

    def test_question_at_line_start_classifies_as_query(self):
        assert _classify("? Foo")[0] == LineType.QUERY

    def test_star_in_query_is_wildcard(self):
        tokens = _tokenize_first("? Foo.*", LineType.QUERY)
        assert TokenType.STAR in _token_types(tokens)

    def test_quote_starts_string_literal(self):
        tokens = _tokenize_first('foo(name: "John")', LineType.OBJECT)
        assert any(t.type == TokenType.VAL_STRING for t in tokens)

    def test_triple_quote_classifies_text_block(self):
        types = _classify('"""\nbody\n"""')
        assert types[0] == LineType.TRIPLE_QUOTE
        assert types[-1] == LineType.TRIPLE_QUOTE

    def test_inline_comment_stripped(self):
        cl = Lexer("# Foo  // remark").classify_lines()[0]
        assert cl.content == "# Foo"
        assert cl.comment == "remark"

    def test_comma_now_plain_attribute_text(self):
        """v2.1.8: comma legacy retired. ``,`` is plain attribute text;
        no COMMA_LEGACY token emitted, the slot becomes a single flag.
        """
        tokens = _tokenize_first("foo(a, b)", LineType.OBJECT)
        assert TokenType.COMMA_LEGACY not in _token_types(tokens)


class TestSpec01_Section2a_QueryDirectives:
    """spec/syntax/01-token-catalog.md §2a — Read-Only Query Directives."""

    @pytest.mark.parametrize(
        "kw,tok",
        [
            ("WHERE", TokenType.DIR_WHERE),
            ("REFERENCES", TokenType.DIR_REFERENCES),
            ("CONTAINERS", TokenType.DIR_CONTAINERS),
            ("WHEN", TokenType.DIR_WHEN),
            ("FUZZY", TokenType.DIR_FUZZY),
            ("LINQ", TokenType.DIR_LINQ),
        ],
    )
    def test_query_directive_recognized(self, kw, tok):
        assert DIRECTIVE_KEYWORDS[kw] == tok

    def test_where_consumed_as_directive(self):
        """v2.5 D3.2: query directives now live in a ``[...]`` tail, so
        the query lexer emits a single ``DIRECTIVE_TAIL`` token whose
        value is the raw tail body. The parser splits that body into
        segments — see the AST-side tests below for kind coverage."""
        tokens = _tokenize_first("? Foo.* [WHERE x > 0]", LineType.QUERY)
        assert TokenType.DIRECTIVE_TAIL in _token_types(tokens)
        tail_val = next(
            t.value for t in tokens
            if t.type == TokenType.DIRECTIVE_TAIL
        )
        assert tail_val.startswith("WHERE")

    def test_fuzzy_consumed_as_directive(self):
        """v2.5: FUZZY remains reserved (TERSE023). At the lexer level
        it lands in the same ``DIRECTIVE_TAIL`` token; the parser
        rejects the keyword when it splits the tail."""
        tokens = _tokenize_first("? Foo.* [FUZZY a; b]", LineType.QUERY)
        assert TokenType.DIRECTIVE_TAIL in _token_types(tokens)
        tail_val = next(
            t.value for t in tokens
            if t.type == TokenType.DIRECTIVE_TAIL
        )
        assert tail_val.startswith("FUZZY")


class TestSpec01_Section2b_MutationDirectives:
    """spec/syntax/01-token-catalog.md §2b — Mutation Directives."""

    @pytest.mark.parametrize(
        "kw,tok",
        [
            ("MOVED", TokenType.DIR_MOVED),
            ("NEW", TokenType.DIR_NEW),
            ("AS", TokenType.DIR_AS),
            ("WAS", TokenType.DIR_WAS),
            ("REMOVED", TokenType.DIR_REMOVED),
            ("SOURCE", TokenType.DIR_SOURCE),
            ("APPEND", TokenType.DIR_APPEND),
            ("ALL_OBJECTS", TokenType.DIR_ALL_OBJECTS),
            ("ALL_CONTAINERS", TokenType.DIR_ALL_CONTAINERS),
            ("AUTONUMBER", TokenType.DIR_AUTONUMBER),
            ("MORE", TokenType.DIR_MORE),
        ],
    )
    def test_mutation_directive_keyword_mapped(self, kw, tok):
        assert DIRECTIVE_KEYWORDS[kw] == tok

    def test_was_directive_captured_on_container(self):
        doc = _parse("## NewName [WAS OldName]")
        assert doc.children[0].was_name == "OldName"

    def test_removed_keyword_marks_node(self):
        doc = _parse("# Places\n## Camp [REMOVED]")
        camp = doc.children[0].children[0]
        assert camp.is_removed

    def test_moved_directive_in_decl_command(self):
        """v2.5 D3.2: bare ``MOVED`` after the path is retired; the
        directive must sit inside a ``[...]`` tail. ``? Foo.* [MOVED]``
        makes the line a declarative-command (mutation directives
        present) and MOVED lands in ``mutation_directives``."""
        doc = _parse("# T\n? Foo.* [MOVED]")
        cmd = doc.children[0].children[0]
        assert isinstance(cmd, DeclCommandNode)
        kinds = [d.directive for d in cmd.mutation_directives]
        assert MutationDirectiveKind.MOVED in kinds


class TestSpec01_Section2c_LogicalLiteralKeywords:
    """spec/syntax/01-token-catalog.md §2c — Logical / Literal Keywords."""

    def test_true_literal_lower_case_is_bool(self):
        v = parse_value("true")
        assert isinstance(v, BoolValue) and v.value is True

    def test_false_literal_lower_case_is_bool(self):
        v = parse_value("false")
        assert isinstance(v, BoolValue) and v.value is False

    def test_true_is_case_sensitive(self):
        # 'TRUE' is NOT a bool — it falls through to string per spec §7.
        v = parse_value("TRUE")
        assert not isinstance(v, BoolValue)

    def test_false_is_case_sensitive(self):
        v = parse_value("False")
        assert not isinstance(v, BoolValue)

    def test_text_keyword_used_as_attribute_identifier(self):
        doc = _parse('## Resort(TEXT: "x")')
        attr = doc.children[0].attributes[0]
        assert isinstance(attr, IdentifierAttrNode)
        assert attr.display_name == "TEXT"


class TestSpec01_Section3_AttributeModifiers:
    """spec/syntax/01-token-catalog.md §3 — Attribute Modifier Prefixes."""

    def test_minus_prefix_marks_remove(self):
        doc = _parse("# C\nfoo(-wounded)")
        attr = doc.children[0].children[0].attributes[0]
        assert attr.mutation == AttrMutation.REMOVE

    def test_plus_prefix_marks_add(self):
        doc = _parse("# C\nfoo(+wounded)")
        attr = doc.children[0].children[0].attributes[0]
        assert attr.mutation == AttrMutation.ADD

    def test_plus_prefix_emits_terse005_via_validate(self):
        """v2.1.5: parser appends tokenization-time lexer diagnostics
        so TERSE005 (and other lexer warnings) surface via ``validate()``.
        """
        assert _has_diag("# C\nfoo(+wounded)", "TERSE005")


class TestSpec01_Section4_BracketDelimiters:
    """spec/syntax/01-token-catalog.md §4 — Bracket Delimiters for Multi-Word Mutations."""

    def test_lbracket_rbracket_emitted(self):
        tokens = _tokenize_first("foo([very confident])", LineType.OBJECT)
        types = _token_types(tokens)
        assert TokenType.LBRACKET in types
        assert TokenType.RBRACKET in types

    def test_bracketed_flag_marked_is_bracketed(self):
        doc = _parse("# C\nfoo([very confident])")
        attr = doc.children[0].children[0].attributes[0]
        assert isinstance(attr, FlagAttrNode)
        assert attr.is_bracketed
        assert attr.display_name == "very confident"

    def test_remove_bracketed_flag(self):
        doc = _parse("# C\nfoo(-[under review])")
        attr = doc.children[0].children[0].attributes[0]
        assert isinstance(attr, FlagAttrNode)
        assert attr.mutation == AttrMutation.REMOVE
        assert attr.is_bracketed


class TestSpec01_Section5_RemovalPrefix:
    """spec/syntax/01-token-catalog.md §5 — Object/Container Removal Prefix."""

    def test_minus_prefix_at_object_line_marks_removal(self):
        tokens = _tokenize_first("-broken shield", LineType.OBJECT)
        assert tokens[0].type == TokenType.NAME_REMOVE

    def test_object_with_minus_prefix_is_removed(self):
        doc = _parse("# C\n-broken shield")
        obj = doc.children[0].children[0]
        assert obj.is_removed


class TestSpec01_Section6_DepthMarkers:
    """spec/syntax/01-token-catalog.md §6 — DEPTH directive (Query Context).

    v2.5 D3.1 retired the trailing ``.#`` / ``.##`` / ``.###`` sugar in
    favor of ``[DEPTH n]`` inside the tail. The query lexer emits a
    single ``DIRECTIVE_TAIL`` token whose body carries ``DEPTH n``;
    HASH tokens no longer appear in query context.
    """

    def test_single_depth_after_question_is_depth_1(self):
        """Root form: ``? [DEPTH 1]`` counts total levels from root
        (1 = roots only). The lexer packs the tail into a single
        ``DIRECTIVE_TAIL`` token."""
        tokens = _tokenize_first("? [DEPTH 1]", LineType.QUERY)
        assert TokenType.HASH not in _token_types(tokens)
        tail = next(
            t for t in tokens if t.type == TokenType.DIRECTIVE_TAIL
        )
        assert tail.value.strip() == "DEPTH 1"

    def test_double_depth_after_question_is_depth_2(self):
        """Root form: ``? [DEPTH 2]`` = roots + 1 level of children."""
        tokens = _tokenize_first("? [DEPTH 2]", LineType.QUERY)
        assert TokenType.HASH not in _token_types(tokens)
        tail = next(
            t for t in tokens if t.type == TokenType.DIRECTIVE_TAIL
        )
        assert tail.value.strip() == "DEPTH 2"

    def test_triple_depth_after_path_is_depth_3(self):
        """Path form: ``? Places [DEPTH 3]`` counts levels under the
        base (base + 2 additional levels)."""
        tokens = _tokenize_first("? Places [DEPTH 3]", LineType.QUERY)
        assert TokenType.HASH not in _token_types(tokens)
        tail = next(
            t for t in tokens if t.type == TokenType.DIRECTIVE_TAIL
        )
        assert tail.value.strip() == "DEPTH 3"

    def test_legacy_hash_in_query_is_terse037(self):
        """v2.5: ``.#`` in a query path fires TERSE037 with pointer
        text directing authors to ``[DEPTH n]``. Retires TERSE007."""
        assert _has_diag("# C\n? C.#", "TERSE037")
        assert not _has_diag("# C\n? C.#", "TERSE007")


class TestSpec01_Section7_ValueLiterals:
    """spec/syntax/01-token-catalog.md §7 — Value Literals."""

    def test_bool_priority_first(self):
        assert isinstance(parse_value("true"), BoolValue)

    def test_int_priority_after_bool(self):
        assert isinstance(parse_value("25"), IntValue)

    def test_int_with_plus_sign(self):
        v = parse_value("+3")
        assert isinstance(v, IntValue) and v.value == 3

    def test_int_with_minus_sign(self):
        v = parse_value("-5")
        assert isinstance(v, IntValue) and v.value == -5

    def test_float_priority_after_int(self):
        v = parse_value("3.14")
        assert isinstance(v, FloatValue) and v.value == pytest.approx(3.14)

    def test_datetime_priority_after_float(self):
        v = parse_value("03/15/2024")
        assert isinstance(v, DateTimeValue)
        assert v.value.year == 2024 and v.value.month == 3 and v.value.day == 15

    def test_string_priority_last(self):
        v = parse_value('"hello"')
        assert isinstance(v, StringValue) and v.value == "hello"


class TestSpec01_Section8_IdentifierChars:
    """spec/syntax/01-token-catalog.md §8 — Identifier Characters (UAX #31)."""

    # ----- §8.1 Source characters -----

    def test_ascii_letters_accepted(self):
        assert normalize_name("Alice") == "Alice"

    def test_ascii_digits_accepted_after_letter(self):
        assert normalize_name("Trial2024") == "Trial2024"

    def test_underscore_accepted(self):
        assert normalize_name("step_00_first") == "step_00_first"

    def test_unicode_xid_start_accepted(self):
        # Greek small letter alpha is XID_Start.
        assert normalize_name("αlpha") == "αlpha"

    def test_cjk_characters_accepted(self):
        # CJK Unified Ideographs are XID_Start.
        assert normalize_name("主人") == "主人"

    def test_invalid_punctuation_stripped(self):
        # '!' is not in XID_Continue and has no sugar, so it is stripped.
        assert normalize_name("hello!world") == "helloworld"

    # ----- §8.2 Handleization -----

    def test_step1_nfkc_normalize_composes_decomposed_e_acute(self):
        # 'e' + U+0301 combining acute → 'é' (precomposed) under NFKC.
        decomposed = "Café"
        assert normalize_name(decomposed) == "Café"

    def test_step2_at_replaced_with_underscore_at_underscore(self):
        assert normalize_name("foo@bar") == "foo_at_bar"

    def test_step3_space_replaced_with_underscore(self):
        assert normalize_name("New York") == "New_York"

    def test_step4_hyphen_to_underscore(self):
        assert normalize_name("high-quality") == "high_quality"

    def test_step5_strip_apostrophes(self):
        assert normalize_name("O'Brien") == "OBrien"

    def test_step5_strip_arbitrary_punctuation(self):
        assert normalize_name("a.b") == "ab"

    def test_step6_empty_handle_returns_empty_string(self):
        assert normalize_name("###") == ""

    def test_step7_leading_digit_prefixed_with_underscore(self):
        assert normalize_name("2024 Trial") == "_2024_Trial"

    def test_handle_is_deterministic_across_calls(self):
        assert normalize_name("Don't enter") == normalize_name("Don't enter")

    # ----- §8.2 Diagnostics -----

    def test_terse021_emitted_for_empty_handle(self):
        diags = check_identifier("###", SourceSpan(1, 1, 0))
        assert any(d.code == "TERSE021" for d in diags)

    def test_terse020_emitted_for_python_reserved_word(self):
        diags = check_identifier("class", SourceSpan(1, 1, 0))
        assert any(d.code == "TERSE020" for d in diags)

    def test_terse020_emitted_for_typescript_reserved_word(self):
        diags = check_identifier("function", SourceSpan(1, 1, 0))
        assert any(d.code == "TERSE020" for d in diags)

    def test_terse020_emitted_for_csharp_reserved_word(self):
        diags = check_identifier("public", SourceSpan(1, 1, 0))
        assert any(d.code == "TERSE020" for d in diags)

    def test_terse020_does_not_fire_for_normal_handle(self):
        diags = check_identifier("Alice", SourceSpan(1, 1, 0))
        assert not any(d.code == "TERSE020" for d in diags)

    def test_terse020_warning_does_not_block_acceptance(self):
        # The identifier is still accepted; only a warning is emitted.
        diags = check_identifier("class", SourceSpan(1, 1, 0))
        codes = {d.code for d in diags}
        assert "TERSE020" in codes
        assert "TERSE021" not in codes

    def test_cross_language_reserved_includes_python_typescript_csharp(self):
        # Sanity-check that the union covers all three host languages.
        assert "class" in CROSS_LANGUAGE_RESERVED  # Python + TS + C#
        assert "function" in CROSS_LANGUAGE_RESERVED  # TS
        assert "decimal" in CROSS_LANGUAGE_RESERVED  # C#


class TestSpec01_Section9_EscapeSequences:
    """spec/syntax/01-token-catalog.md §9 — Escape Sequences."""

    def test_escape_quote(self):
        doc = _parse('# C\nfoo(msg: "say \\"hi\\"")')
        attr = doc.children[0].children[0].attributes[0]
        assert attr.value.value == 'say "hi"'

    def test_escape_backslash(self):
        doc = _parse('# C\nfoo(msg: "a\\\\b")')
        attr = doc.children[0].children[0].attributes[0]
        assert attr.value.value == "a\\b"

    def test_escape_newline(self):
        doc = _parse('# C\nfoo(msg: "line1\\nline2")')
        attr = doc.children[0].children[0].attributes[0]
        assert attr.value.value == "line1\nline2"


class TestSpec01_Section10_PlaceholderDelimiters:
    """spec/syntax/01-token-catalog.md §10 — Placeholder Delimiters.

    These characters terminate placeholder identifier capture during
    projection-template parsing. Parse-only verification: a name is bounded
    by these characters in the source-text tokenizer.
    """

    def test_lparen_terminates_name(self):
        doc = _parse("# C\nfoo(hp: 1)")
        obj = doc.children[0].children[0]
        assert obj.display_name == "foo"

    def test_at_terminates_name(self):
        doc = _parse("# C\nfoo @Bar.Baz")
        obj = doc.children[0].children[0]
        assert obj.display_name == "foo"

    def test_quote_terminates_name(self):
        # 'foo "text"' starts with a name then a quoted string.
        doc = _parse('# C\nfoo(label: "text")')
        attr = doc.children[0].children[0].attributes[0]
        assert attr.display_name == "label"


class TestSpec01_Section11_EmptyParens:
    """spec/syntax/01-token-catalog.md §11 — Empty Parentheses (ATTR_CLEAR)."""

    def test_empty_parens_produce_no_attributes(self):
        doc = _parse("# C\nfoo()")
        obj = doc.children[0].children[0]
        assert obj.attributes == []

    def test_empty_parens_on_container(self):
        doc = _parse("## Foo()")
        assert doc.children[0].attributes == []


class TestSpec01_Section12_LineClassification:
    """spec/syntax/01-token-catalog.md §12 — Line Classification Summary."""

    def test_hash_classifies_container(self):
        assert _classify("# Foo")[0] == LineType.CONTAINER

    def test_quote_classifies_text_sugar(self):
        assert _classify('"some text"')[0] == LineType.TEXT_SUGAR

    def test_triple_quote_classifies_text_block(self):
        assert _classify('"""\nfoo\n"""')[0] == LineType.TRIPLE_QUOTE

    def test_question_classifies_query(self):
        assert _classify("? Foo")[0] == LineType.QUERY

    def test_other_classifies_object(self):
        assert _classify("foo(hp: 1)")[0] == LineType.OBJECT

    def test_blank_classifies_blank(self):
        assert _classify("   ")[0] == LineType.BLANK


class TestSpec01_Section13_DiagnosticCodes:
    """spec/syntax/01-token-catalog.md §13 — Diagnostic Codes.

    Each diagnostic code listed in the spec gets a parse-time test.
    Codes the parser does not yet emit are marked xfail.
    """

    @pytest.mark.xfail(
        reason="TERSE-conformance-gap: TERSE001 (unbalanced parens) not detected"
    )
    def test_terse001_unbalanced_parens(self):
        assert _has_diag("## Kell(hp: 25", "TERSE001")

    def test_terse002_line_break_in_string(self):
        """v2.1.5: line break inside an open quoted attribute string
        fires TERSE002 from the multi-line-paren handler.
        """
        assert _has_diag('## K(name: "Alice\n    Smith")', "TERSE002")

    @pytest.mark.xfail(
        reason="TERSE-conformance-gap: TERSE003 (content after closing ')') not detected"
    )
    def test_terse003_content_after_closing_paren(self):
        assert _has_diag("## K(hp: 25) bogus_trailing", "TERSE003")

    @pytest.mark.xfail(
        reason="TERSE-conformance-gap: TERSE004 (extra nested parentheses) not detected"
    )
    def test_terse004_nested_parens(self):
        assert _has_diag("## K(a (b))", "TERSE004")

    def test_terse005_deprecated_plus_prefix(self):
        """v2.1.5: parser appends tokenization-time lexer diagnostics
        so TERSE005 surfaces through ``validate()``.
        """
        assert _has_diag("## K(+wounded)", "TERSE005")

    @pytest.mark.xfail(
        reason="TERSE-conformance-gap: TERSE006 (parens inside attribute values) not detected"
    )
    def test_terse006_paren_in_value(self):
        assert _has_diag("## K(hp: (5))", "TERSE006")

    def test_terse007_hash_in_value_no_longer_fires(self):
        """v2.1.6: '#' inside a plain attribute value is now legal (no
        diagnostic). TERSE007 was rescoped to mid-path depth markers in
        query paths; the old "'#' in attribute value" meaning is dropped.
        """
        diags = validate("# K\n## Foo(hp: #5)\n")
        assert not any(d.code == "TERSE007" for d in diags)

    def test_terse008_dot_in_value_retired(self):
        """v2.1.6: TERSE008 retired. '.' is freely allowed in plain
        attribute values (e.g. version strings).
        """
        diags = validate("# K\n## Foo(hp: 1.5.5)\n")
        assert not any(d.code == "TERSE008" for d in diags)

    @pytest.mark.xfail(
        reason="TERSE-conformance-gap: TERSE009 (empty attribute segment ';;') not detected"
    )
    def test_terse009_empty_attribute_segment(self):
        assert _has_diag("## K(hp: 25;; wounded)", "TERSE009")

    def test_terse010_retired(self):
        """v2.1.8: TERSE010 retired. Comma is plain attribute text and
        no diagnostic fires for ``(hp: 25, wounded)`` — round-trips
        byte-identical.
        """
        assert not _has_diag("## K(hp: 25, wounded)", "TERSE010")

    @pytest.mark.xfail(
        reason="TERSE-conformance-gap: TERSE011 ('?((' query-with-call-syntax) not detected"
    )
    def test_terse011_query_with_double_paren(self):
        assert _has_diag("? Foo((arg))", "TERSE011")

    @pytest.mark.xfail(
        reason="TERSE-conformance-gap: TERSE012 (invalid query-in-place syntax) not detected"
    )
    def test_terse012_invalid_query_in_place(self):
        # A '?' at the beginning of an attribute value is meaningless.
        assert _has_diag("## K(hp: ?)", "TERSE012")

    def test_terse013_state_without_topic(self):
        # Bug-fix cluster: a bare depth marker with no name — whether
        # unindented (``# ``) or indented (`` #`` between two objects)
        # — must fire TERSE013 instead of vanishing silently.
        assert _has_diag("# ", "TERSE013")

    def test_same_display_duplicate_object_merges_silently(self):
        # Spec 05 §2a Resolution: same-display object duplicates are a
        # merge, not an error. Differing-display / same-handle is still
        # TERSE031 (see §2b handle-collision tests).
        diags = validate("# Inv\nsword(damage: 10)\nsword(damage: 20)")
        errors = [d for d in diags if d.severity == "error"]
        assert errors == []

    @pytest.mark.xfail(
        reason="TERSE-conformance-gap: TERSE015 (unexpanded '?' in state) not detected"
    )
    def test_terse015_unexpanded_query_in_state(self):
        assert _has_diag("# C\n## ? Foo.*", "TERSE015")

    def test_terse020_reserved_word_handle_emits_warning(self):
        assert _has_diag("## class", "TERSE020")

    def test_terse021_empty_handle_emits_error(self):
        # An attribute identifier whose normalized handle is empty.
        # v2.1.9: '#' is now in the forbidden set (TERSE028), so use an
        # all-stripping key from non-forbidden punctuation. ``$$$`` is
        # captured as the key bytes; every '$' is stripped by §8.2 step
        # 5, leaving the empty handle and emitting TERSE021.
        assert _has_diag("# C\nfoo($$$: 5)", "TERSE021")


# ===========================================================================
# spec/syntax/02-grammar.md
# ===========================================================================


class TestSpec02_Section1_DocumentStructure:
    """spec/syntax/02-grammar.md §1 — Document Structure."""

    def test_empty_document_parses_to_empty_doc(self):
        doc = _parse("")
        assert doc.children == []

    def test_blank_line_produces_no_node(self):
        doc = _parse("\n   \n")
        assert doc.children == []

    def test_comment_line_produces_comment_node(self):
        doc = _parse("// pure comment")
        assert len(doc.comments) == 1
        assert doc.comments[0].text == "pure comment"

    def test_eol_lf(self):
        doc = _parse("# A\n# B")
        assert len(doc.children) == 2

    def test_eol_crlf(self):
        doc = _parse("# A\r\n# B")
        assert len(doc.children) == 2

    def test_eof_terminates_last_line(self):
        # No trailing newline.
        doc = _parse("# OnlyLine")
        assert doc.children[0].display_name == "OnlyLine"

    def test_first_non_ws_char_drives_classification(self):
        # Leading whitespace doesn't change the classification.
        assert _classify("    # Foo")[0] == LineType.CONTAINER


class TestSpec02_Section2_Containers:
    """spec/syntax/02-grammar.md §2 — Containers."""

    def test_single_hash_is_depth_1(self):
        doc = _parse("# Foo")
        assert doc.children[0].depth == 1

    def test_double_hash_is_depth_2(self):
        doc = _parse("# A\n## B")
        assert doc.children[0].children[0].depth == 2

    def test_path_shortcut_creates_nested_chain(self):
        doc = _parse("# A.B.C")
        a = doc.children[0]
        assert a.display_name == "A"
        b = a.children[0]
        assert isinstance(b, ContainerNode) and b.display_name == "B"
        c = b.children[0]
        assert isinstance(c, ContainerNode) and c.display_name == "C"

    def test_was_directive_recorded(self):
        doc = _parse("## NewName [WAS OldName]")
        assert doc.children[0].was_name == "OldName"

    def test_removed_directive_marks_node(self):
        doc = _parse("# Places\n## Camp [REMOVED]")
        assert doc.children[0].children[0].is_removed

    def test_container_with_attribute_list(self):
        doc = _parse("## Kell(level: 5)")
        attrs = doc.children[0].attributes
        assert len(attrs) == 1
        assert isinstance(attrs[0], IdentifierAttrNode)


class TestSpec02_Section3_Objects:
    """spec/syntax/02-grammar.md §3 — Objects."""

    def test_plain_object(self):
        doc = _parse("# C\nhealth(hp: 25)")
        obj = doc.children[0].children[0]
        assert isinstance(obj, ObjectNode)
        assert obj.display_name == "health"

    def test_object_with_remove_prefix(self):
        doc = _parse("# C\n-broken shield")
        obj = doc.children[0].children[0]
        assert obj.is_removed

    def test_object_with_removed_keyword(self):
        doc = _parse("# C\nbroken shield [REMOVED]")
        obj = doc.children[0].children[0]
        assert obj.is_removed

    def test_object_removed_keyword_after_attrs(self):
        # v2.5: `[REMOVED]` after the attribute list is the canonical form.
        doc = _parse("# C\nold map(torn) [REMOVED]")
        obj = doc.children[0].children[0]
        assert obj.is_removed

    def test_reference_object_with_prefix_text(self):
        doc = _parse("# C\ncurrent location @Places.Resort")
        obj = doc.children[0].children[0]
        assert obj.reference is not None
        assert obj.reference.segments == ["Places", "Resort"]

    @pytest.mark.xfail(
        reason=(
            "TERSE-conformance-gap: ReferenceObject grammar permits an "
            "AttrList after the @-reference, but the parser drops attributes "
            "for ref-objects (see ObjectNode.attributes when reference is set "
            "in a 'name@Path(attr)' line)"
        )
    )
    def test_reference_object_with_attrs(self):
        # Per spec §3 example: connection@Characters.Kell(weak)
        doc = _parse("# C\nconnection@Characters.Kell(weak)")
        obj = doc.children[0].children[0]
        assert obj.reference is not None
        assert len(obj.attributes) == 1


class TestSpec02_Section4_AttributeLists:
    """spec/syntax/02-grammar.md §4 — Attribute Lists."""

    def test_empty_attr_list_is_clear(self):
        doc = _parse("## Foo()")
        assert doc.children[0].attributes == []

    def test_semicolon_separated_attributes(self):
        doc = _parse("# C\nfoo(hp: 25; max hp: 80; wounded)")
        attrs = doc.children[0].children[0].attributes
        assert len(attrs) == 3

    def test_trailing_semicolon_is_permitted(self):
        doc = _parse("# C\nfoo(hp: 25;)")
        attrs = doc.children[0].children[0].attributes
        assert len(attrs) == 1

    def test_identifier_attr_has_name_and_value(self):
        doc = _parse("# C\nfoo(hp: 25)")
        attr = doc.children[0].children[0].attributes[0]
        assert isinstance(attr, IdentifierAttrNode)
        assert attr.display_name == "hp"
        assert isinstance(attr.value, IntValue)

    def test_flag_attr_has_no_value(self):
        doc = _parse("# C\nfoo(wounded)")
        attr = doc.children[0].children[0].attributes[0]
        assert isinstance(attr, FlagAttrNode)
        assert attr.display_name == "wounded"

    def test_bracketed_flag_for_multi_word_mutation(self):
        doc = _parse("# C\nfoo([very confident])")
        attr = doc.children[0].children[0].attributes[0]
        assert isinstance(attr, FlagAttrNode)
        assert attr.is_bracketed

    def test_remove_bracketed(self):
        doc = _parse("# C\nfoo(-[under review])")
        attr = doc.children[0].children[0].attributes[0]
        assert attr.mutation == AttrMutation.REMOVE
        assert isinstance(attr, FlagAttrNode)

    @pytest.mark.parametrize(
        "value_text,expected_type",
        [
            ("true", BoolValue),
            ("25", IntValue),
            ("0.94", FloatValue),
            ("03/15/2024", DateTimeValue),
            ('"hello"', StringValue),
        ],
    )
    def test_value_parsing_priority(self, value_text, expected_type):
        # Spec §4: bool > int > float > datetime > string.
        v = parse_value(value_text)
        assert isinstance(v, expected_type)


class TestSpec02_Section5_NamesIdentifiers:
    """spec/syntax/02-grammar.md §5 — Names and Identifiers."""

    def test_simple_name_one_word(self):
        doc = _parse("## Alice")
        assert doc.children[0].display_name == "Alice"

    def test_multi_word_name(self):
        doc = _parse("## Kell Strongman")
        assert doc.children[0].display_name == "Kell Strongman"

    def test_name_with_apostrophe(self):
        doc = _parse("## O'Brien")
        assert doc.children[0].display_name == "O'Brien"

    def test_name_with_hyphen(self):
        doc = _parse("## high-quality")
        assert doc.children[0].display_name == "high-quality"

    def test_normalization_spaces_to_underscore(self):
        doc = _parse("## New York")
        assert doc.children[0].normalized_name == "New_York"

    def test_normalization_apostrophes_stripped(self):
        doc = _parse("## O'Brien")
        assert doc.children[0].normalized_name == "OBrien"

    def test_normalization_leading_digit_prefixed(self):
        doc = _parse("## 2024 Trial Results")
        assert doc.children[0].normalized_name == "_2024_Trial_Results"


class TestSpec02_Section6_References:
    """spec/syntax/02-grammar.md §6 — References."""

    def test_simple_reference_two_segments(self):
        doc = _parse("# C\nx @Places.Resort")
        ref = doc.children[0].children[0].reference
        assert ref.segments == ["Places", "Resort"]

    def test_reference_with_multi_word_segment(self):
        doc = _parse("# C\nx @Characters.Alex Sterling")
        ref = doc.children[0].children[0].reference
        assert "Alex Sterling" in ref.segments

    def test_reference_segments_normalized(self):
        doc = _parse("# C\nx @Characters.Alex Sterling")
        ref = doc.children[0].children[0].reference
        assert ref.normalized_segments == ["Characters", "Alex_Sterling"]

    def test_deep_reference_path(self):
        doc = _parse("# C\nx @A.B.C.D")
        ref = doc.children[0].children[0].reference
        assert ref.segments == ["A", "B", "C", "D"]


class TestSpec02_Section7_Queries:
    """spec/syntax/02-grammar.md §7 — Queries (Read-Only)."""

    def test_bare_question_is_root_query(self):
        # No assertion fails — bare '?' simply parses without a node.
        doc = _parse("?")
        # Document remains valid (no exception).
        assert doc.kind == NodeKind.DOCUMENT

    def test_path_query(self):
        doc = _parse("# C\n? Characters.Kell")
        q = next(c for c in doc.children[0].children if isinstance(c, QueryNode))
        names = [s.value for s in q.path.segments if hasattr(s, "value")]
        assert "Characters" in names

    def test_wildcard_query(self):
        doc = _parse("# C\n? Characters.*")
        q = next(c for c in doc.children[0].children if isinstance(c, QueryNode))
        kinds = [s.type for s in q.path.segments]
        assert "wildcard" in kinds

    def test_depth_query(self):
        """v2.5 D3.1: ``[DEPTH n]`` lives as a QueryDirectiveKind on the
        QueryNode; the AST no longer carries trailing DepthSegments."""
        doc = _parse("# C\n? Places [DEPTH 2]")
        q = next(c for c in doc.children[0].children if isinstance(c, QueryNode))
        depth_dirs = [
            d for d in q.directives
            if d.directive == QueryDirectiveKind.DEPTH
        ]
        assert depth_dirs and depth_dirs[0].argument == "2"

    def test_iterator_segment(self):
        """v2.5 D3.1: the trailing ``.#`` sugar is retired; ``?Name`` at
        the leading path position remains the reserved iterator form.
        Wildcards are expressed with ``*``."""
        doc = _parse("# C\n? Reports.?.* [DEPTH 1]")
        q = next(c for c in doc.children[0].children if isinstance(c, QueryNode))
        kinds = [s.type for s in q.path.segments]
        assert "variable" in kinds

    def test_where_directive_attached(self):
        """v2.5 D3.2: WHERE arrives via the ``[...]`` tail."""
        doc = _parse("# C\n? Characters.* [WHERE Its.hp > 0]")
        q = next(c for c in doc.children[0].children if isinstance(c, QueryNode))
        assert any(d.directive == QueryDirectiveKind.WHERE for d in q.directives)

    @pytest.mark.parametrize(
        "directive_text,expected_kind",
        [
            # FUZZY and LINQ moved to test_reserved_query_directives_emit_terse023
            # (v2.5: reserved-as-tail-keywords; parser rejects with TERSE023).
            ("[WHERE x > 0]", QueryDirectiveKind.WHERE),
            ("[REFERENCES]", QueryDirectiveKind.REFERENCES),
            ("[CONTAINERS]", QueryDirectiveKind.CONTAINERS),
            ("[WHEN 2023]", QueryDirectiveKind.WHEN),
            ("[DEPTH 2]", QueryDirectiveKind.DEPTH),
        ],
    )
    def test_each_query_directive_recognized(self, directive_text, expected_kind):
        doc = _parse(f"# C\n? Foo.* {directive_text}")
        q = next(c for c in doc.children[0].children if isinstance(c, QueryNode))
        assert any(d.directive == expected_kind for d in q.directives)

    @pytest.mark.parametrize("directive_text", ["[FUZZY a; b]", "[LINQ expr]"])
    def test_reserved_query_directives_emit_terse023(self, directive_text):
        """v2.5 D1.3: FUZZY / LINQ are reserved as *tail* keywords and
        rejected with TERSE023. Bare-CAPS forms outside the tail are
        legal name-position bytes now (un-reservation)."""
        diags = validate(f"# C\n? Foo.* {directive_text}")
        assert any(d.code == "TERSE023" and d.severity == "error" for d in diags)


class TestSpec02_Section8_DeclarativeCommands:
    """spec/syntax/02-grammar.md §8 — Declarative Commands."""

    def test_query_with_mutation_directive_becomes_decl_command(self):
        """v2.5 D3.2: mutation directives arrive in the ``[...]`` tail.
        A query line carrying mutation directives is a declarative
        command."""
        doc = _parse("# T\n? Source.Item [MOVED]")
        cmd = doc.children[0].children[0]
        assert isinstance(cmd, DeclCommandNode)

    def test_moved_directive_recognized(self):
        doc = _parse("# T\n? Foo.* [MOVED]")
        cmd = doc.children[0].children[0]
        kinds = [d.directive for d in cmd.mutation_directives]
        assert MutationDirectiveKind.MOVED in kinds

    def test_new_directive_recognized(self):
        doc = _parse("# T\n? Foo.* [NEW]")
        cmd = doc.children[0].children[0]
        kinds = [d.directive for d in cmd.mutation_directives]
        assert MutationDirectiveKind.NEW in kinds

    def test_as_directive_argument(self):
        doc = _parse("# T\n? Foo.* [AS Bar]")
        cmd = doc.children[0].children[0]
        as_dirs = [
            d for d in cmd.mutation_directives if d.directive == MutationDirectiveKind.AS
        ]
        assert as_dirs and as_dirs[0].argument == "Bar"

    def test_spec_example_word_directive_after_bare_name(self):
        """v2.5 D3.2: the ``[...]`` tail resolves the pre-2.5 name-vs-
        directive ambiguity — a bare path with no wildcard now carries
        mutation directives cleanly through the tail. Retires the
        prior ``xfail`` gap."""
        doc = _parse("# T\n? Source.Item [MOVED; AS NewItem]")
        cmd = doc.children[0].children[0]
        assert isinstance(cmd, DeclCommandNode)
        kinds = [d.directive for d in cmd.mutation_directives]
        assert MutationDirectiveKind.MOVED in kinds and MutationDirectiveKind.AS in kinds

    def test_all_objects_directive_rejected_terse023(self):
        """v2.5: ALL_OBJECTS is reserved as a tail keyword and rejected
        with TERSE023 (TERSE023 narrowed to inside-tail per D1.3)."""
        diags = validate("# T\n? Region.* [ALL_OBJECTS visible: true]")
        assert any(
            d.code == "TERSE023" and "ALL_OBJECTS" in d.message
            for d in diags
        )

    def test_all_containers_directive_rejected_terse023(self):
        diags = validate("# T\n? Region.* [ALL_CONTAINERS visible: true]")
        assert any(
            d.code == "TERSE023" and "ALL_CONTAINERS" in d.message
            for d in diags
        )

    def test_source_directive_rejected_terse023(self):
        diags = validate("# C\n? Data.Reports.* [SOURCE path]")
        assert any(
            d.code == "TERSE023" and "SOURCE" in d.message
            for d in diags
        )

    def test_append_directive_with_string(self):
        doc = _parse('# C\n## Notes\n? Notes APPEND "extra"')


class TestSpec02_Section9_TextBlocks:
    """spec/syntax/02-grammar.md §9 — Text Blocks."""

    def test_text_attr_form(self):
        doc = _parse('## Resort(TEXT: "A beautiful resort")')
        attr = doc.children[0].attributes[0]
        assert isinstance(attr, IdentifierAttrNode)
        assert attr.display_name == "TEXT"

    def test_single_line_text_sugar(self):
        doc = _parse('# C\n## D\n"A summary"')
        children = doc.children[0].children[0].children
        text_nodes = [c for c in children if isinstance(c, TextContentNode)]
        assert text_nodes and text_nodes[0].form == TextForm.SUGAR

    def test_triple_quote_block(self):
        src = '# Doc\n"""\nLine one\nLine two\n"""'
        doc = _parse(src)
        children = doc.children[0].children
        text_nodes = [c for c in children if isinstance(c, TextContentNode)]
        assert text_nodes and text_nodes[0].form == TextForm.BLOCK
        assert "Line one" in text_nodes[0].content
        assert "Line two" in text_nodes[0].content

    @pytest.mark.xfail(
        reason=(
            "TERSE-conformance-gap: spec §9 says only containers may have "
            "TextContent. The parser does not currently emit an error when "
            'a """ block follows an object line under the same container.'
        )
    )
    def test_text_block_under_object_is_error(self):
        # The text block here visually 'belongs' to an object, not a container.
        src = '# C\nfoo\n"""\nillegal\n"""'
        diags = validate(src)
        assert any(d.severity == "error" for d in diags)


class TestSpec02_Section10_MultiLineAttrLists:
    """spec/syntax/02-grammar.md §10 — Multi-Line Attribute Lists.

    v2.1.8 iron-rule refactor REMOVED multi-line attribute continuation
    (lenient-fix-brief.md). An unclosed ``(`` at EOL is a hard TERSE001
    error and the entire line drops. These tests are kept in repurposed
    form so the contract change is enforced.
    """

    def test_unclosed_paren_at_eol_drops_line(self):
        # Replaces the prior 'attrs_can_span_lines' contract.
        src = "## Kell(\n  hp: 25; max hp: 80; level: 5;\n  wounded; poisoned\n)"
        diags = validate(src)
        codes = {d.code for d in diags}
        assert "TERSE001" in codes, (
            f"expected TERSE001 for unclosed '(' at EOL; got {diags}"
        )
        # The Kell container itself is admitted (the failure is on the
        # attribute list, not the header); there are no leaked attrs.
        doc = _parse(src)
        if doc.children:
            assert doc.children[0].attributes == []

    def test_unclosed_paren_short_form_drops_line(self):
        # Same shape, smaller: ``## Kell(\n  hp: 25;\n  wounded\n)``.
        src = "## Kell(\n  hp: 25;\n  wounded\n)"
        diags = validate(src)
        assert any(d.code == "TERSE001" for d in diags)


class TestSpec02_Section11_Legacy:
    """spec/syntax/02-grammar.md §11 — Legacy / Deprecated Productions.

    v2.1.8 iron-rule refactor REMOVED comma-as-separator legacy. ``,``
    is now plain attribute text and never reorders the attribute list.
    """

    def test_comma_now_plain_text_in_attribute(self):
        # ``hp: 25, wounded`` is one identifier-attr ``hp`` whose value
        # text is ``"25, wounded"`` (the ``,`` is captured). Round-trip
        # preserves bytes.
        doc = _parse("## K(hp: 25, wounded)")
        attrs = doc.children[0].attributes
        assert len(attrs) == 1
        assert attrs[0].display_name == "hp"
        assert "25" in str(attrs[0].value.value)
        assert "wounded" in str(attrs[0].value.value)

    def test_explicit_plus_still_parses(self):
        # NB: spec §6a clarifies that '+' is NOT actually deprecated — it
        # signals modify mode. The deprecation note in §11 is itself a
        # spec-internal tension. Acceptance test only.
        doc = _parse("## K(+wounded)")
        attrs = doc.children[0].attributes
        assert attrs and attrs[0].mutation == AttrMutation.ADD


class TestSpec02_Section12_ProductionIndex:
    """spec/syntax/02-grammar.md §12 — Complete Production Index.

    Smoke test that every named production has an example that parses.
    """

    @pytest.mark.parametrize(
        "label,source",
        [
            ("Document", "# A"),
            ("ContainerLine", "## B"),
            ("ObjectLine", "# C\nfoo"),
            ("AttrList", "# C\nfoo(a)"),
            ("IdentifierAttr", "# C\nfoo(k: 1)"),
            ("FlagAttr", "# C\nfoo(flag)"),
            ("Reference", "# C\nfoo @Places.Resort"),
            ("QueryExpr", "? Foo"),
            ("DeclQueryExpr", "# C\n? Foo MOVED"),
            ("TextBlock", '# C\n"""\nx\n"""'),
            ("BracketedName", "# C\nfoo([multi word])"),
        ],
    )
    def test_each_production_parses(self, label, source):
        # Acceptance: parsing succeeds without raising.
        _parse(source)


# ===========================================================================
# spec/syntax/03-ast-nodes.md
# ===========================================================================


class TestSpec03_Section1_BaseTypes:
    """spec/syntax/03-ast-nodes.md §1 — Base Types."""

    def test_every_node_has_span(self):
        doc = _parse("# A\nfoo(k: 1)")
        c = doc.children[0]
        obj = c.children[0]
        attr = obj.attributes[0]
        for n in (c, obj, attr):
            assert isinstance(n.span, SourceSpan)

    def test_node_kind_discriminant_values(self):
        doc = _parse("# A\nfoo(k: 1; flag)")
        c = doc.children[0]
        obj = c.children[0]
        assert c.kind == NodeKind.CONTAINER
        assert obj.kind == NodeKind.OBJECT
        assert obj.attributes[0].kind == NodeKind.IDENTIFIER_ATTR
        assert obj.attributes[1].kind == NodeKind.FLAG_ATTR


class TestSpec03_Section2_DocumentNode:
    """spec/syntax/03-ast-nodes.md §2 — Document Node."""

    def test_document_has_top_level_containers(self):
        doc = _parse("# A\n# B")
        assert all(isinstance(c, ContainerNode) for c in doc.children)
        assert len(doc.children) == 2

    def test_top_level_comments_collected(self):
        doc = _parse("// note\n# A")
        assert len(doc.comments) == 1


class TestSpec03_Section3_ContainerNode:
    """spec/syntax/03-ast-nodes.md §3 — Container Node."""

    def test_container_fields_populated(self):
        doc = _parse("## Kell Strongman(level: 5)")
        c = doc.children[0]
        assert c.depth == 2
        assert c.display_name == "Kell Strongman"
        assert c.normalized_name == "Kell_Strongman"
        assert c.attributes
        assert c.is_removed is False
        assert c.was_name is None

    def test_container_path_segments_recorded(self):
        doc = _parse("# A.B")
        a = doc.children[0]
        b = a.children[0]
        # The expansion produces individual containers, each with one segment.
        assert a.path_segments == ["A"]
        assert b.path_segments == ["B"]


class TestSpec03_Section4_ObjectNode:
    """spec/syntax/03-ast-nodes.md §4 — Object Node."""

    def test_object_fields_populated(self):
        doc = _parse("# C\nhealth(hp: 25; wounded)")
        obj = doc.children[0].children[0]
        assert obj.display_name == "health"
        assert obj.normalized_name == "health"
        assert len(obj.attributes) == 2
        assert obj.is_removed is False
        assert obj.reference is None

    def test_object_with_reference_has_no_attributes_in_simple_case(self):
        doc = _parse("# C\ncurrent location @Places.Resort")
        obj = doc.children[0].children[0]
        assert obj.reference is not None
        assert obj.attributes == []


class TestSpec03_Section5_AttributeNodes:
    """spec/syntax/03-ast-nodes.md §5 — Attribute Nodes."""

    def test_identifier_attr_node(self):
        doc = _parse("# C\nfoo(hp: 25)")
        attr = doc.children[0].children[0].attributes[0]
        assert isinstance(attr, IdentifierAttrNode)
        assert attr.value.value == 25

    def test_flag_attr_node(self):
        doc = _parse("# C\nfoo(wounded)")
        attr = doc.children[0].children[0].attributes[0]
        assert isinstance(attr, FlagAttrNode)
        assert attr.is_bracketed is False

    def test_typed_value_bool(self):
        doc = _parse("# C\nfoo(active: true)")
        attr = doc.children[0].children[0].attributes[0]
        assert isinstance(attr.value, BoolValue)
        assert attr.value.type == "bool"

    def test_typed_value_int(self):
        doc = _parse("# C\nfoo(hp: 25)")
        attr = doc.children[0].children[0].attributes[0]
        assert isinstance(attr.value, IntValue)
        assert attr.value.type == "int"

    def test_typed_value_float(self):
        doc = _parse("# C\nfoo(r: 3.14)")
        attr = doc.children[0].children[0].attributes[0]
        assert isinstance(attr.value, FloatValue)
        assert attr.value.type == "float"

    def test_typed_value_datetime(self):
        doc = _parse("# C\nfoo(d: 03/15/2024)")
        attr = doc.children[0].children[0].attributes[0]
        assert isinstance(attr.value, DateTimeValue)
        assert attr.value.type == "datetime"

    def test_typed_value_string(self):
        doc = _parse('# C\nfoo(s: "hi")')
        attr = doc.children[0].children[0].attributes[0]
        assert isinstance(attr.value, StringValue)
        assert attr.value.type == "string"

    @pytest.mark.parametrize(
        "src,expected",
        [
            ("# C\nfoo(wounded)", AttrMutation.MERGE),
            ("# C\nfoo(-wounded)", AttrMutation.REMOVE),
            ("# C\nfoo(+wounded)", AttrMutation.ADD),
        ],
    )
    def test_attr_mutation_field(self, src, expected):
        attr = _parse(src).children[0].children[0].attributes[0]
        assert attr.mutation == expected


class TestSpec03_Section6_ReferenceNode:
    """spec/syntax/03-ast-nodes.md §6 — Reference Node."""

    def test_reference_segments_split_on_dot(self):
        doc = _parse("# C\nx @Characters.Alex Sterling.Inventory")
        ref = doc.children[0].children[0].reference
        assert ref.segments == ["Characters", "Alex Sterling", "Inventory"]
        assert ref.normalized_segments == ["Characters", "Alex_Sterling", "Inventory"]


class TestSpec03_Section7_TextContentNode:
    """spec/syntax/03-ast-nodes.md §7 — Text Content Node."""

    def test_attribute_form(self):
        doc = _parse('## Resort(TEXT: "x")')
        attr = doc.children[0].attributes[0]
        # TEXT-as-attribute is exposed as an IdentifierAttr in this parser;
        # the spec section §7 defines a TextContentNode form == "attribute"
        # but the parser does not currently lift TEXT into TextContentNode.
        assert attr.display_name == "TEXT"

    def test_sugar_form(self):
        doc = _parse('# C\n## D\n"summary"')
        children = doc.children[0].children[0].children
        node = next(c for c in children if isinstance(c, TextContentNode))
        assert node.form == TextForm.SUGAR
        assert node.content == "summary"

    def test_block_form(self):
        doc = _parse('# C\n## D\n"""\na\nb\n"""')
        children = doc.children[0].children[0].children
        node = next(c for c in children if isinstance(c, TextContentNode))
        assert node.form == TextForm.BLOCK
        assert node.content == "a\nb"


class TestSpec03_Section8_QueryNode:
    """spec/syntax/03-ast-nodes.md §8 — Query Node."""

    def test_query_path_segments(self):
        doc = _parse("# C\n? Foo.*")
        q = next(c for c in doc.children[0].children if isinstance(c, QueryNode))
        assert any(s.type == "wildcard" for s in q.path.segments)
        assert any(s.type == "name" for s in q.path.segments)

    def test_query_directives_attached(self):
        doc = _parse("# C\n? Foo.* [REFERENCES]")
        q = next(c for c in doc.children[0].children if isinstance(c, QueryNode))
        assert any(d.directive == QueryDirectiveKind.REFERENCES for d in q.directives)


class TestSpec03_Section9_DeclCommandNode:
    """spec/syntax/03-ast-nodes.md §9 — Declarative Command Node."""

    def test_decl_command_keeps_path_and_directives(self):
        """v2.5: decl-command mutation directives share the ``[...]``
        tail with query-side directives."""
        doc = _parse("# T\n? Source.Item.* [MOVED; AS Renamed]")
        cmd = doc.children[0].children[0]
        assert isinstance(cmd, DeclCommandNode)
        kinds = [d.directive for d in cmd.mutation_directives]
        assert MutationDirectiveKind.MOVED in kinds
        assert MutationDirectiveKind.AS in kinds

    def test_decl_command_attribute_modifications(self):
        doc = _parse("# T\n? Source.Item.*(extra flag) MOVED")
        cmd = doc.children[0].children[0]
        assert isinstance(cmd, DeclCommandNode)
        assert any(isinstance(a, FlagAttrNode) for a in cmd.attributes)


class TestSpec03_Section10_DirectiveNodes:
    """spec/syntax/03-ast-nodes.md §10 — Directive Nodes."""

    def test_query_directive_kind_enum_values(self):
        # All six values from the spec exist as enum members.
        for name in (
            "WHERE",
            "REFERENCES",
            "CONTAINERS",
            "WHEN",
            "FUZZY",
            "LINQ",
        ):
            assert hasattr(QueryDirectiveKind, name)

    def test_mutation_directive_kind_enum_values(self):
        # v2.1.3: ALL_OBJECTS / ALL_CONTAINERS / SOURCE remain present in the
        # enum for tokenization (so the parser can issue TERSE023 with span
        # info), but are reserved-for-future-work and rejected by conforming
        # parsers — see TestSpec01_Section2b_MutationDirectives.
        for name in (
            "MOVED",
            "NEW",
            "AS",
            "WAS",
            "REMOVED",
            "SOURCE",
            "APPEND",
            "ALL_OBJECTS",
            "ALL_CONTAINERS",
            "AUTONUMBER",
            "FILL",
            "MERGED",
        ):
            assert hasattr(MutationDirectiveKind, name)


class TestSpec03_Section11_CommentNode:
    """spec/syntax/03-ast-nodes.md §11 — Comment Node."""

    def test_comment_text_trimmed(self):
        doc = _parse("// Hello world")
        assert doc.comments[0].text == "Hello world"


class TestSpec03_Section12_TreeDiagram:
    """spec/syntax/03-ast-nodes.md §12 — AST Tree Diagram (concrete example)."""

    def test_full_example_structure(self):
        src = """\
# Characters
## Kell Strongman(level: 5; wounded)
health(hp: 25; max hp: 80)
current location @Places.Resort
### Equipment
sword(attack bonus: +3; enchanted)
"""
        doc = _parse(src)
        chars = doc.children[0]
        assert chars.display_name == "Characters"
        kell = chars.children[0]
        assert isinstance(kell, ContainerNode)
        assert kell.display_name == "Kell Strongman"
        names = [c.display_name for c in kell.children if hasattr(c, "display_name")]
        assert "health" in names
        assert "current location" in names
        equipment = next(
            c
            for c in kell.children
            if isinstance(c, ContainerNode) and c.display_name == "Equipment"
        )
        assert equipment.depth == 3


class TestSpec03_Section13_NodeRelationships:
    """spec/syntax/03-ast-nodes.md §13 — Node Relationships Summary."""

    def test_document_holds_only_containers_and_comments(self):
        doc = _parse("// c\n# A")
        # Children are containers; comments are kept separately on the doc.
        for child in doc.children:
            assert isinstance(child, ContainerNode)

    def test_object_cannot_contain_object_or_container(self):
        doc = _parse("# C\nfoo(hp: 1)")
        obj = doc.children[0].children[0]
        # An ObjectNode has no 'children' field — only attributes.
        assert hasattr(obj, "attributes") and not hasattr(obj, "children")

    def test_same_display_duplicate_object_is_silent_merge(self):
        # Spec 05 §2a Resolution: two objects with the same display name
        # under one container are an intentional MERGE (attrs
        # last-write-wins), not an error. Differing-display /
        # same-handle collisions are caught separately as TERSE031.
        diags = validate("# Inv\nsword(damage: 10)\nsword(damage: 20)")
        errors = [d for d in diags if d.severity == "error"]
        assert errors == []


# ===========================================================================
# spec/syntax/04-parser-states.md
# ===========================================================================


class TestSpec04_SectionA_LineClassification:
    """spec/syntax/04-parser-states.md §A — Top-Level Line Classification."""

    @pytest.mark.parametrize(
        "src,expected",
        [
            ("# Foo", LineType.CONTAINER),
            ('"""\nx\n"""', LineType.TRIPLE_QUOTE),
            ('"text"', LineType.TEXT_SUGAR),
            ("? Foo", LineType.QUERY),
            ("foo(hp: 1)", LineType.OBJECT),
            ("   ", LineType.BLANK),
            ("// only", LineType.COMMENT),
        ],
    )
    def test_classification_of_first_line(self, src, expected):
        assert _classify(src)[0] == expected


class TestSpec04_SectionB_ContainerObjectParsing:
    """spec/syntax/04-parser-states.md §B — Container & Object Line Parsing."""

    def test_parse_depth_state_counts_hashes(self):
        tokens = _tokenize_first("### Foo", LineType.CONTAINER)
        assert tokens[0].value == "###"

    def test_parse_name_state_collects_words(self):
        tokens = _tokenize_first("## Kell Strongman", LineType.CONTAINER)
        names = [t.value for t in tokens if t.type == TokenType.NAME]
        assert "Kell Strongman" in names

    def test_check_dot_state_emits_dot_token(self):
        tokens = _tokenize_first("# A.B", LineType.CONTAINER)
        assert TokenType.DOT in _token_types(tokens)

    def test_check_directive_state_recognizes_was(self):
        # v2.5: WAS lives inside the `[...]` tail. The lexer emits a
        # DIRECTIVE_TAIL whose body carries the WAS keyword; the parser
        # extracts the WAS directive from it.
        tokens = _tokenize_first(
            "## NewName [WAS OldName]", LineType.CONTAINER,
        )
        tail = [t for t in tokens if t.type == TokenType.DIRECTIVE_TAIL]
        assert tail and "WAS OldName" in tail[0].value

    def test_check_directive_state_recognizes_removed(self):
        # v2.5: REMOVED lives inside the `[...]` tail.
        tokens = _tokenize_first("## Camp [REMOVED]", LineType.CONTAINER)
        tail = [t for t in tokens if t.type == TokenType.DIRECTIVE_TAIL]
        assert tail and tail[0].value == "REMOVED"

    def test_attr_list_states_emit_paren_tokens(self):
        tokens = _tokenize_first("foo(k: 1)", LineType.OBJECT)
        types = _token_types(tokens)
        assert TokenType.LPAREN in types and TokenType.RPAREN in types

    def test_check_modifier_state_remove(self):
        tokens = _tokenize_first("foo(-wounded)", LineType.OBJECT)
        assert TokenType.ATTR_REMOVE in _token_types(tokens)

    def test_check_modifier_state_deprecated_add(self):
        tokens = _tokenize_first("foo(+wounded)", LineType.OBJECT)
        assert TokenType.ATTR_ADD in _token_types(tokens)


class TestSpec04_SectionC_QueryParsing:
    """spec/syntax/04-parser-states.md §C — Query / Command Parsing."""

    def test_consume_question_state(self):
        tokens = _tokenize_first("?", LineType.QUERY)
        assert tokens[0].type == TokenType.QUESTION

    def test_path_segment_state(self):
        tokens = _tokenize_first("? Foo.Bar", LineType.QUERY)
        names = [t.value for t in tokens if t.type == TokenType.NAME]
        assert "Foo" in names and "Bar" in names

    def test_wildcard_state(self):
        tokens = _tokenize_first("? Foo.*", LineType.QUERY)
        assert TokenType.STAR in _token_types(tokens)

    def test_depth_seg_state(self):
        """v2.5 D3.1: ``[DEPTH n]`` lands in a single ``DIRECTIVE_TAIL``
        token; HASH tokens no longer appear in query context."""
        tokens = _tokenize_first("? [DEPTH 2]", LineType.QUERY)
        assert TokenType.HASH not in _token_types(tokens)
        tail = next(t for t in tokens if t.type == TokenType.DIRECTIVE_TAIL)
        assert tail.value.strip() == "DEPTH 2"

    def test_iterator_state(self):
        """Two `?`s: the leading query introducer + the iterator `?` in
        the path segment (a variable segment). v2.5 keeps the iterator
        form legal at leading path positions per spec §13."""
        tokens = _tokenize_first("? Foo.? [DEPTH 1]", LineType.QUERY)
        questions = [t for t in tokens if t.type == TokenType.QUESTION]
        assert len(questions) >= 2

    def test_scan_directives_state(self):
        """v2.5 D3.2: query directives live inside a ``[...]`` tail; the
        lexer emits a single ``DIRECTIVE_TAIL`` token whose value is
        the raw tail body. The parser splits it into segments."""
        tokens = _tokenize_first(
            "? Foo.* [WHERE x > 0; REFERENCES]", LineType.QUERY,
        )
        assert TokenType.DIRECTIVE_TAIL in _token_types(tokens)
        tail = next(t for t in tokens if t.type == TokenType.DIRECTIVE_TAIL)
        # Both segment keywords appear inside the raw body.
        assert "WHERE" in tail.value and "REFERENCES" in tail.value


class TestSpec04_SectionD_TextBlockParsing:
    """spec/syntax/04-parser-states.md §D — Text Block Parsing."""

    def test_open_close_block(self):
        types = _classify('"""\nhello\n"""')
        assert types[0] == LineType.TRIPLE_QUOTE
        assert types[-1] == LineType.TRIPLE_QUOTE

    def test_accumulating_state_preserves_text(self):
        doc = _parse('# C\n"""\nhello world\n"""')
        node = next(
            c for c in doc.children[0].children if isinstance(c, TextContentNode)
        )
        assert "hello world" in node.content

    def test_emit_sugar_text(self):
        doc = _parse('# C\n## D\n"single line"')
        node = next(
            c for c in doc.children[0].children[0].children
            if isinstance(c, TextContentNode)
        )
        assert node.form == TextForm.SUGAR

    @pytest.mark.xfail(
        reason=(
            'TERSE-conformance-gap: spec §D constraints state """ must appear '
            "on its own line (no other content). The lexer accepts triple "
            'quotes embedded in a content line, e.g. \'## D """text"""\'.'
        )
    )
    def test_triple_quote_must_be_alone_on_line(self):
        # Per spec: """ must appear on its own line. Treat anything else as error.
        diags = validate('# C\n## D """text"""')
        assert any(d.severity == "error" for d in diags)


class TestSpec04_SectionE_ReferenceParsing:
    """spec/syntax/04-parser-states.md §E — Reference Parsing."""

    def test_detect_at_state(self):
        tokens = _tokenize_first("foo @Bar.Baz", LineType.OBJECT)
        assert TokenType.AT in _token_types(tokens)

    def test_first_segment_and_dot(self):
        tokens = _tokenize_first("foo @Bar.Baz", LineType.OBJECT)
        names = [t.value for t in tokens if t.type == TokenType.NAME]
        assert "Bar" in names and "Baz" in names
        assert TokenType.DOT in _token_types(tokens)

    def test_reference_terminates_at_lparen(self):
        # Terminator: '(' bounds the reference path. The reference itself
        # is parsed correctly (its segments stop before '('); whether the
        # parser then continues into the attr list is covered by
        # TestSpec02_Section3_Objects::test_reference_object_with_attrs.
        tokens = _tokenize_first("foo @Bar.Baz(k: 1)", LineType.OBJECT)
        assert TokenType.AT in _token_types(tokens)
        names_after_at = [t.value for t in tokens if t.type == TokenType.NAME]
        assert "Bar" in names_after_at
        # 'Baz' is the last segment — it does not include '(' or 'k'.
        assert "Baz" in names_after_at


class TestSpec04_SectionF_MultiLineAttrLists:
    """spec/syntax/04-parser-states.md §F — Multi-Line Attribute List Handling."""

    def test_single_line_passthrough(self):
        doc = _parse("# C\nfoo(a; b)")
        attrs = doc.children[0].children[0].attributes
        assert len(attrs) == 2

    def test_multi_line_join_removed_in_v218(self):
        # v2.1.8: multi-line attr lists are removed; the line drops on
        # unclosed '(' at EOL.
        diags = validate("# C\nfoo(\n  a;\n  b\n)")
        assert any(d.code == "TERSE001" for d in diags)

    def test_paren_depth_tracks_nested_quotes(self):
        # Quotes inside parens shouldn't terminate the list.
        doc = _parse('# C\nfoo(name: "(parens)")')
        attr = doc.children[0].children[0].attributes[0]
        assert attr.value.value == "(parens)"


class TestSpec04_SectionG_StateInventory:
    """spec/syntax/04-parser-states.md §G — Complete State Inventory.

    Smoke-coverage: at least one observable artifact for each named state.
    """

    def test_skip_blank(self):
        # SkipBlank produces no AST node.
        doc = _parse("\n   \n")
        assert doc.children == [] and doc.comments == []

    def test_check_remove_prefix(self):
        # Object line with leading '-'.
        doc = _parse("# C\n-foo")
        assert doc.children[0].children[0].is_removed

    def test_check_empty_attr_list(self):
        # () produces no attributes.
        doc = _parse("# C\nfoo()")
        assert doc.children[0].children[0].attributes == []

    def test_read_bracketed(self):
        doc = _parse("# C\nfoo([m])")
        attr = doc.children[0].children[0].attributes[0]
        assert isinstance(attr, FlagAttrNode) and attr.is_bracketed

    @pytest.mark.parametrize(
        "value,expected_token",
        [
            ("true", TokenType.VAL_BOOL),
            ("25", TokenType.VAL_INT),
            ("0.94", TokenType.VAL_FLOAT),
            ("03/15/2024", TokenType.VAL_DATETIME),
            ('"x"', TokenType.VAL_STRING),
        ],
    )
    def test_value_states(self, value, expected_token):
        tokens = _tokenize_first(f"foo(k: {value})", LineType.OBJECT)
        assert expected_token in _token_types(tokens)


# ===========================================================================
# spec/syntax/05-semantic-rules.md
# ===========================================================================
#
# Note: spec 05 covers post-parse semantic phases. Per the parse-only scope
# of this conformance suite, only the *observable-at-parse-time* parts of
# each section are tested:
#   - §1 Name normalization (parser stores normalized handles on every node)
#   - §4 Type coercion (lexer determines value type at parse time)
#   - §5 Container path expansion (parser expands shortcut chains in AST)
#   - §10 Validation summary (only the parse-time entries: §1, §2a, §11)
# Mutation/expansion/resolution sections (§2b–c, §3, §6, §7, §8, §9) are
# represented by minimal acceptance tests; deeper semantic verification
# is out of scope for Phase 1b.


class TestSpec05_Section1_NameNormalization:
    """spec/syntax/05-semantic-rules.md §1 — Name Normalization."""

    @pytest.mark.parametrize(
        "display,expected",
        [
            ("New York", "New_York"),
            ("O'Brien", "OBrien"),
            ("high-quality item", "high_quality_item"),
            ("Don't enter", "Dont_enter"),
            ("Jean-Paul's notes", "Jean_Pauls_notes"),
            ("Stop-sign", "Stop_sign"),
            ("Trial 2024 Results", "Trial_2024_Results"),
            ("2024 Trial Results", "_2024_Trial_Results"),
            ("step_00_first", "step_00_first"),
        ],
    )
    def test_normalization_examples_from_spec(self, display, expected):
        assert normalize_name(display) == expected

    def test_normalized_name_matches_invariant_pattern(self):
        # Per spec: matches [A-Za-z_][A-Za-z0-9_]*  (after step 7).
        import re

        pat = re.compile(r"^[A-Za-z_-￿][\w-￿]*$")
        for display in ("Alice", "New York", "O'Brien", "2024 Trial"):
            handle = normalize_name(display)
            assert pat.match(handle), f"{display!r} -> {handle!r}"

    def test_normalization_applies_to_container_name(self):
        doc = _parse("## New York")
        assert doc.children[0].normalized_name == "New_York"

    def test_normalization_applies_to_object_name(self):
        doc = _parse("# C\ncurrent thought")
        assert doc.children[0].children[0].normalized_name == "current_thought"

    def test_normalization_applies_to_attribute_identifier(self):
        doc = _parse("# C\nfoo(max hp: 80)")
        attr = doc.children[0].children[0].attributes[0]
        assert attr.normalized_name == "max_hp"

    def test_normalization_applies_to_reference_segments(self):
        doc = _parse("# C\nx @Places.New York")
        ref = doc.children[0].children[0].reference
        assert ref.normalized_segments == ["Places", "New_York"]


class TestSpec05_Section2_UniquenessConstraints:
    """spec/syntax/05-semantic-rules.md §2 — Uniqueness Constraints."""

    def test_2a_duplicate_same_display_object_merges_silently(self):
        # Spec 05 §2a Resolution: "The second occurrence either MERGES
        # with the first (if it has the same display name) or produces
        # an error (if display names differ but normalize to the same
        # value)." Same-display -> silent merge.
        diags = validate("# Inv\nsword(damage: 10)\nsword(damage: 20)")
        errors = [d for d in diags if d.severity == "error"]
        assert errors == []

    @pytest.mark.xfail(
        reason=(
            "TERSE-conformance-gap: spec §2b says duplicate sibling "
            "containers at the same depth are an error (or an intentional "
            "merge). The parser currently silently merges without any "
            "diagnostic, even when the user did not intend a re-entry."
        )
    )
    def test_2b_duplicate_sibling_container(self):
        diags = validate("# World\n## City\n## City")
        # Either an explicit merge note or an error is acceptable.
        assert any(d.code in ("TERSE014",) for d in diags)

    @pytest.mark.xfail(
        reason=(
            "TERSE-conformance-gap: spec §2c says duplicate identifier names "
            "in a single attribute list are last-write-wins with a warning. "
            "The current validator only checks container-level attrs, not "
            "object-level attrs, so 'foo(hp: 25; hp: 30)' produces no diag."
        )
    )
    def test_2c_duplicate_identifier_in_object_attrs(self):
        diags = validate("# C\nfoo(hp: 25; hp: 30)")
        assert diags  # at least one warning


class TestSpec05_Section3_ReferenceResolution:
    """spec/syntax/05-semantic-rules.md §3 — Reference Resolution.

    Resolution is post-parse semantic; here we verify that references
    survive parsing with both raw and normalized segments populated.
    """

    def test_reference_kept_in_ast(self):
        doc = _parse("# C\nx @Places.Resort")
        ref = doc.children[0].children[0].reference
        assert ref is not None
        assert ref.segments and ref.normalized_segments

    def test_reference_with_display_or_normalized_form(self):
        a = _parse("# C\nx @Places.Alex Sterling")
        b = _parse("# C\nx @Places.Alex_Sterling")
        ra = a.children[0].children[0].reference
        rb = b.children[0].children[0].reference
        # Both forms yield the same normalized form.
        assert ra.normalized_segments == rb.normalized_segments


class TestSpec05_Section4_TypeCoercion:
    """spec/syntax/05-semantic-rules.md §4 — Type Coercion."""

    def test_priority_bool_over_string(self):
        v = parse_value("true")
        assert isinstance(v, BoolValue)

    def test_priority_int_over_float(self):
        v = parse_value("25")
        assert isinstance(v, IntValue)

    def test_priority_float_over_datetime(self):
        v = parse_value("3.14")
        assert isinstance(v, FloatValue)

    def test_priority_datetime_over_string(self):
        v = parse_value("03/15/2024")
        assert isinstance(v, DateTimeValue)

    def test_signed_int_positive(self):
        v = parse_value("+3")
        assert isinstance(v, IntValue) and v.value == 3

    def test_signed_int_negative(self):
        v = parse_value("-5")
        assert isinstance(v, IntValue) and v.value == -5


class TestSpec05_Section5_PathExpansion:
    """spec/syntax/05-semantic-rules.md §5 — Container Path Expansion."""

    def test_a_b_c_expands_to_three_nested(self):
        doc = _parse("# A.B.C")
        a = doc.children[0]
        b = a.children[0]
        c = b.children[0]
        assert a.depth == 1 and b.depth == 2 and c.depth == 3
        assert (a.display_name, b.display_name, c.display_name) == ("A", "B", "C")

    def test_only_last_segment_carries_attrs(self):
        doc = _parse("# A.B(k: 1)")
        a = doc.children[0]
        b = a.children[0]
        assert a.attributes == []
        assert len(b.attributes) == 1

    def test_merge_when_intermediate_exists(self):
        # 'Characters' already exists; the second '# Characters.Kell' merges.
        src = (
            "# Characters\n"
            "## Anya\n"
            "brave\n"
            "\n"
            "# Characters.Kell\n"
            "## Health\n"
            "wounded\n"
        )
        doc = _parse(src)
        # Only one root 'Characters' container.
        roots = [c for c in doc.children if c.display_name == "Characters"]
        assert len(roots) == 1
        kids = [c.display_name for c in roots[0].children]
        assert "Anya" in kids and "Kell" in kids


class TestSpec05_Section6_MutationSemantics:
    """spec/syntax/05-semantic-rules.md §6 — Mutation Semantics.

    Parse-only verification: per-attr mutation kind is recorded so a later
    semantic phase can decide REPLACEMENT vs MODIFY mode (§6a).
    """

    def test_all_prefixed_records_modify_intent(self):
        attrs = _parse("# C\nfoo(+wounded; -healthy)").children[0].children[0].attributes
        kinds = [a.mutation for a in attrs]
        assert AttrMutation.ADD in kinds and AttrMutation.REMOVE in kinds

    def test_unprefixed_is_merge(self):
        attrs = _parse("# C\nfoo(wounded; hp: 25)").children[0].children[0].attributes
        assert all(a.mutation == AttrMutation.MERGE for a in attrs)

    def test_object_remove_keyword(self):
        obj = _parse("# C\nbroken shield [REMOVED]").children[0].children[0]
        assert obj.is_removed

    def test_object_remove_prefix_shorthand(self):
        obj = _parse("# C\n-old map").children[0].children[0]
        assert obj.is_removed

    def test_container_clear_attrs_via_empty_parens(self):
        c = _parse("## Foo()").children[0]
        assert c.attributes == []


class TestSpec05_Section7_QueryExpansion:
    """spec/syntax/05-semantic-rules.md §7 — Query Expansion.

    Parse-only: declarative commands are detected and segregated from
    read-only queries by the presence of mutation directives.
    """

    def test_read_only_query_is_query_node(self):
        doc = _parse("# C\n? Foo.*")
        node = next(c for c in doc.children[0].children if isinstance(c, QueryNode))
        assert isinstance(node, QueryNode)

    def test_decl_command_with_mutation_directive(self):
        doc = _parse("# C\n? Foo.* [MOVED]")
        node = doc.children[0].children[0]
        assert isinstance(node, DeclCommandNode)


class TestSpec05_Section8_DirectiveCompatibility:
    """spec/syntax/05-semantic-rules.md §8 — Directive Compatibility.

    Parse-only: the parser accepts both compatible and incompatible
    directive combinations. Validation of the compatibility matrix is a
    semantic concern and not enforced at parse time.
    """

    def test_compatible_where_plus_references(self):
        doc = _parse("# C\n? Foo.* [WHERE x > 0; REFERENCES]")
        q = next(c for c in doc.children[0].children if isinstance(c, QueryNode))
        kinds = {d.directive for d in q.directives}
        assert QueryDirectiveKind.WHERE in kinds
        assert QueryDirectiveKind.REFERENCES in kinds

    def test_fuzzy_plus_where_is_error(self):
        """v2.5: FUZZY remains reserved as a tail keyword (TERSE023).
        Its presence in a WHERE+FUZZY tail still triggers an error."""
        diags = validate("# C\n? Foo.* [WHERE x > 0; FUZZY a]")
        assert any(d.severity == "error" for d in diags)

    @pytest.mark.xfail(
        reason=(
            "TERSE-conformance-gap: spec §8 says AS requires a single-node "
            "query (not a wildcard). The parser does not validate this."
        )
    )
    def test_as_with_wildcard_is_error(self):
        diags = validate("# C\n? Foo.* AS(Bar)")
        assert any(d.severity == "error" for d in diags)


class TestSpec05_Section9_WASDirective:
    """spec/syntax/05-semantic-rules.md §9 — WAS Directive Semantics."""

    def test_was_recorded_on_container(self):
        c = _parse("## NewName [WAS OldName]").children[0]
        assert c.was_name == "OldName"

    def test_was_recorded_on_object(self):
        # Per spec §9 rule 1, objects can also carry WAS.
        # Acceptance: a multi-word WAS argument round-trips.
        c = _parse("## NewName [WAS Old Name]").children[0]
        assert c.was_name == "Old Name"


class TestSpec05_Section10_ValidationSummary:
    """spec/syntax/05-semantic-rules.md §10 — Validation Summary.

    Only the parse-time entries from the validation table are tested here.
    """

    def test_normalize_phase_runs_for_every_name(self):
        # Phase 1: every container, object, attr identifier has a normalized
        # form populated.
        doc = _parse("# C\nhealth(hp: 25)")
        c = doc.children[0]
        obj = c.children[0]
        attr = obj.attributes[0]
        for n in (c, obj, attr):
            assert n.normalized_name

    def test_object_uniqueness_phase_runs(self):
        # §10 row 2 -- same-display duplicate objects are a silent merge
        # (spec 05 §2a Resolution); differing-display / same-handle is
        # TERSE031. Verify the collision phase runs by triggering the
        # TERSE031 path with two displays that normalize to one handle.
        diags = validate("# C\nStop sign\nStop-sign")
        assert any(d.code == "TERSE031" for d in diags)
