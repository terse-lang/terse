"""Tests for the TERSE v2.1 lexer."""

import pytest

from terse_py.lexer import ClassifiedLine, Lexer, LineType
from terse_py.tokens import TokenType


class TestLineClassification:
    """Test line type classification."""

    def test_container_line(self):
        lexer = Lexer("# Characters")
        lines = lexer.classify_lines()
        assert len(lines) == 1
        assert lines[0].line_type == LineType.CONTAINER

    def test_double_hash_container(self):
        lexer = Lexer("## Kell")
        lines = lexer.classify_lines()
        assert lines[0].line_type == LineType.CONTAINER

    def test_object_line(self):
        lexer = Lexer("health(hp: 25)")
        lines = lexer.classify_lines()
        assert lines[0].line_type == LineType.OBJECT

    def test_query_line(self):
        lexer = Lexer("? Characters.*")
        lines = lexer.classify_lines()
        assert lines[0].line_type == LineType.QUERY

    def test_text_sugar_line(self):
        lexer = Lexer('"A beautiful resort"')
        lines = lexer.classify_lines()
        assert lines[0].line_type == LineType.TEXT_SUGAR

    def test_triple_quote_lines(self):
        lexer = Lexer('"""\nSome text\n"""')
        lines = lexer.classify_lines()
        assert lines[0].line_type == LineType.TRIPLE_QUOTE
        # Middle line is raw text (BLANK type during accumulation)
        assert lines[2].line_type == LineType.TRIPLE_QUOTE

    def test_blank_line(self):
        lexer = Lexer("   ")
        lines = lexer.classify_lines()
        assert lines[0].line_type == LineType.BLANK

    def test_comment_line(self):
        lexer = Lexer("// This is a comment")
        lines = lexer.classify_lines()
        assert lines[0].line_type == LineType.COMMENT
        assert lines[0].comment == "This is a comment"


class TestCommentStripping:
    """Test comment removal from lines."""

    def test_inline_comment(self):
        lexer = Lexer("# Characters  // Main section")
        lines = lexer.classify_lines()
        assert lines[0].content == "# Characters"
        assert lines[0].comment == "Main section"

    def test_comment_in_quoted_string(self):
        lexer = Lexer('name("hello // world")')
        lines = lexer.classify_lines()
        # The // inside quotes should NOT be treated as a comment
        assert "//" in lines[0].content

    def test_no_comment(self):
        lexer = Lexer("# Characters")
        lines = lexer.classify_lines()
        assert lines[0].comment is None


class TestContainerTokenization:
    """Test tokenization of container lines."""

    def test_simple_container(self):
        lexer = Lexer("# Characters")
        lines = lexer.classify_lines()
        tokens = lexer._tokenize_container(lines[0])
        assert tokens[0].type == TokenType.HASH
        assert tokens[0].value == "#"
        assert tokens[1].type == TokenType.NAME
        assert tokens[1].value == "Characters"

    def test_depth_two_container(self):
        lexer = Lexer("## Kell Strongman")
        lines = lexer.classify_lines()
        tokens = lexer._tokenize_container(lines[0])
        assert tokens[0].value == "##"
        assert tokens[1].value == "Kell Strongman"

    def test_container_with_attrs(self):
        lexer = Lexer("## Kell(level: 5; wounded)")
        lines = lexer.classify_lines()
        tokens = lexer._tokenize_container(lines[0])
        types = [t.type for t in tokens]
        assert TokenType.LPAREN in types
        assert TokenType.RPAREN in types

    def test_container_path_shortcut(self):
        lexer = Lexer("# Characters.Kell")
        lines = lexer.classify_lines()
        tokens = lexer._tokenize_container(lines[0])
        names = [t.value for t in tokens if t.type == TokenType.NAME]
        assert "Characters" in names
        assert "Kell" in names
        assert any(t.type == TokenType.DOT for t in tokens)


class TestObjectTokenization:
    """Test tokenization of object lines."""

    def test_simple_object(self):
        lexer = Lexer("health(hp: 25)")
        lines = lexer.classify_lines()
        tokens = lexer._tokenize_object(lines[0])
        names = [t.value for t in tokens if t.type == TokenType.NAME]
        assert "health" in names
        assert "hp" in names

    def test_object_with_reference(self):
        lexer = Lexer("current location @Places.Resort")
        lines = lexer.classify_lines()
        tokens = lexer._tokenize_object(lines[0])
        assert any(t.type == TokenType.AT for t in tokens)
        ref_names = [t.value for t in tokens if t.type == TokenType.NAME]
        assert "Places" in ref_names
        assert "Resort" in ref_names

    def test_removed_object(self):
        lexer = Lexer("-broken shield")
        lines = lexer.classify_lines()
        tokens = lexer._tokenize_object(lines[0])
        assert tokens[0].type == TokenType.NAME_REMOVE

    def test_object_removed_keyword(self):
        # v2.5: the REMOVED directive now lives in the `[...]` tail.
        # The lexer emits a DIRECTIVE_TAIL token whose body is 'REMOVED';
        # the parser interprets it as a MutationDirectiveKind.REMOVED.
        lexer = Lexer("broken shield [REMOVED]")
        lines = lexer.classify_lines()
        tokens = lexer._tokenize_object(lines[0])
        tail = [t for t in tokens if t.type == TokenType.DIRECTIVE_TAIL]
        assert tail and tail[0].value == "REMOVED"


class TestAttributeTokenization:
    """Test tokenization of attribute lists."""

    def test_identifier_attr(self):
        lexer = Lexer("obj(hp: 25)")
        lines = lexer.classify_lines()
        tokens = lexer._tokenize_object(lines[0])
        assert any(t.type == TokenType.COLON for t in tokens)
        assert any(t.type == TokenType.VAL_INT and t.value == "25" for t in tokens)

    def test_flag_attr(self):
        lexer = Lexer("obj(wounded; poisoned)")
        lines = lexer.classify_lines()
        tokens = lexer._tokenize_object(lines[0])
        names = [t.value for t in tokens if t.type == TokenType.NAME]
        assert "wounded" in names
        assert "poisoned" in names

    def test_bool_value(self):
        lexer = Lexer("obj(active: true)")
        lines = lexer.classify_lines()
        tokens = lexer._tokenize_object(lines[0])
        assert any(t.type == TokenType.VAL_BOOL and t.value == "true" for t in tokens)

    def test_float_value(self):
        lexer = Lexer("obj(accuracy: 0.94)")
        lines = lexer.classify_lines()
        tokens = lexer._tokenize_object(lines[0])
        assert any(t.type == TokenType.VAL_FLOAT for t in tokens)

    def test_datetime_value(self):
        lexer = Lexer("obj(date: 03/15/2024)")
        lines = lexer.classify_lines()
        tokens = lexer._tokenize_object(lines[0])
        assert any(t.type == TokenType.VAL_DATETIME for t in tokens)

    def test_string_value(self):
        lexer = Lexer('obj(name: "John")')
        lines = lexer.classify_lines()
        tokens = lexer._tokenize_object(lines[0])
        assert any(t.type == TokenType.VAL_STRING for t in tokens)

    def test_remove_modifier(self):
        lexer = Lexer("obj(-wounded)")
        lines = lexer.classify_lines()
        tokens = lexer._tokenize_object(lines[0])
        assert any(t.type == TokenType.ATTR_REMOVE for t in tokens)

    def test_bracketed_flag(self):
        lexer = Lexer("obj([very confident])")
        lines = lexer.classify_lines()
        tokens = lexer._tokenize_object(lines[0])
        assert any(t.type == TokenType.LBRACKET for t in tokens)
        assert any(t.type == TokenType.RBRACKET for t in tokens)

    def test_empty_parens(self):
        lexer = Lexer("obj()")
        lines = lexer.classify_lines()
        tokens = lexer._tokenize_object(lines[0])
        types = [t.type for t in tokens]
        lparen_idx = types.index(TokenType.LPAREN)
        rparen_idx = types.index(TokenType.RPAREN)
        assert rparen_idx == lparen_idx + 1

    def test_signed_int_value(self):
        lexer = Lexer("obj(damage: +3)")
        lines = lexer.classify_lines()
        tokens = lexer._tokenize_object(lines[0])
        assert any(t.type == TokenType.VAL_INT and t.value == "+3" for t in tokens)

    def test_negative_int_value(self):
        lexer = Lexer("obj(penalty: -5)")
        lines = lexer.classify_lines()
        tokens = lexer._tokenize_object(lines[0])
        assert any(t.type == TokenType.VAL_INT and t.value == "-5" for t in tokens)


class TestQueryTokenization:
    """Test tokenization of query lines."""

    def test_bare_query(self):
        lexer = Lexer("?")
        lines = lexer.classify_lines()
        tokens = lexer._tokenize_query(lines[0])
        assert tokens[0].type == TokenType.QUESTION
        assert len(tokens) == 1

    def test_wildcard_query(self):
        lexer = Lexer("? Characters.*")
        lines = lexer.classify_lines()
        tokens = lexer._tokenize_query(lines[0])
        assert any(t.type == TokenType.STAR for t in tokens)

    def test_depth_query(self):
        """v2.5 D3.1: `##` in a query is a hard TERSE037 error. The
        `[DEPTH n]` tail carries depth now — see
        TestQueryDepthTailV25."""
        lexer = Lexer("? ##")
        lines = lexer.classify_lines()
        lexer._tokenize_query(lines[0])
        assert any(d.code == "TERSE037" for d in lexer.diagnostics)

    def test_where_directive(self):
        """v2.5 D3.2: WHERE arrives via the `[...]` tail; the lexer
        packs the whole tail into one DIRECTIVE_TAIL token."""
        lexer = Lexer('? Characters.* [WHERE Its.hp > 10]')
        lines = lexer.classify_lines()
        tokens = lexer._tokenize_query(lines[0])
        assert any(t.type == TokenType.DIRECTIVE_TAIL for t in tokens)


class TestDirectiveKeywordBoundary:
    """v2.5 D3.2: query path segments may contain former directive words
    (CAPS bytes are no longer name-terminators in query context). The
    tail directive lives inside ``[...]``.

    Pre-v2.5, ``? Characters.Hero REFERENCES`` split at ``REFERENCES``
    and emitted a DIR_REFERENCES token. In v2.5 the whole run
    ``Hero REFERENCES`` is one name (paths may legitimately contain
    that word), and REFERENCES must live inside a ``[...]`` tail to
    act as a directive.
    """

    def test_references_after_bare_name(self):
        lexer = Lexer("? Characters.Hero [REFERENCES]")
        lines = lexer.classify_lines()
        tokens = lexer._tokenize_query(lines[0])
        names = [t.value for t in tokens if t.type == TokenType.NAME]
        assert "Hero" in names
        tail = next(t for t in tokens if t.type == TokenType.DIRECTIVE_TAIL)
        assert tail.value.strip() == "REFERENCES"

    def test_references_in_path_is_name_only(self):
        """v2.5 D3.2: without the tail, ``Hero REFERENCES`` is a plain
        name — no directive parses. This proves un-reservation."""
        lexer = Lexer("? Characters.Hero REFERENCES")
        lines = lexer.classify_lines()
        tokens = lexer._tokenize_query(lines[0])
        names = [t.value for t in tokens if t.type == TokenType.NAME]
        assert "Hero REFERENCES" in names
        assert not any(t.type == TokenType.DIRECTIVE_TAIL for t in tokens)

    def test_containers_after_bare_name(self):
        lexer = Lexer("? World.Region [CONTAINERS]")
        lines = lexer.classify_lines()
        tokens = lexer._tokenize_query(lines[0])
        names = [t.value for t in tokens if t.type == TokenType.NAME]
        assert "Region" in names
        tail = next(t for t in tokens if t.type == TokenType.DIRECTIVE_TAIL)
        assert tail.value.strip() == "CONTAINERS"

    def test_when_after_bare_name(self):
        lexer = Lexer("? Events.E001 [WHEN 2023]")
        lines = lexer.classify_lines()
        tokens = lexer._tokenize_query(lines[0])
        names = [t.value for t in tokens if t.type == TokenType.NAME]
        assert "E001" in names
        tail = next(t for t in tokens if t.type == TokenType.DIRECTIVE_TAIL)
        assert tail.value.startswith("WHEN")

    def test_where_after_bare_name(self):
        lexer = Lexer("? Items.sword [WHERE Its.damage > 10]")
        lines = lexer.classify_lines()
        tokens = lexer._tokenize_query(lines[0])
        names = [t.value for t in tokens if t.type == TokenType.NAME]
        assert "sword" in names
        tail = next(t for t in tokens if t.type == TokenType.DIRECTIVE_TAIL)
        assert tail.value.startswith("WHERE")

    def test_internal_space_in_name_preserved(self):
        # A name like "Kell Strongman" must remain one NAME token —
        # the boundary fix must only fire on directive keywords.
        lexer = Lexer("## Kell Strongman(level: 5)")
        lines = lexer.classify_lines()
        tokens = lexer._tokenize_container(lines[0])
        assert any(
            t.type == TokenType.NAME and t.value == "Kell Strongman"
            for t in tokens
        )


class TestMultilineHandling:
    """Test multi-line parentheses and triple-quote blocks."""

    def test_unclosed_paren_at_eol_drops_line(self):
        """v2.1.8: multi-line attr continuation removed. The first line
        with the unclosed ``(`` is marked dropped + TERSE001 fires."""
        source = "obj(\n  hp: 25;\n  wounded\n)"
        lexer = Lexer(source)
        lines = lexer.classify_lines()
        lexer._check_line_shapes(lines)
        obj_line = next(l for l in lines if l.line_type == LineType.OBJECT)
        assert obj_line.dropped is True
        assert any(d.code == "TERSE001" for d in lexer.diagnostics)

    def test_triple_quote_block(self):
        source = '"""\nHello world\nLine two\n"""'
        lexer = Lexer(source)
        line_groups = lexer.tokenize_lines()
        # Should produce one triple-quote token group
        assert len(line_groups) == 1
        assert line_groups[0][0].type == TokenType.TRIPLE_QUOTE
        assert "Hello world" in line_groups[0][0].value
