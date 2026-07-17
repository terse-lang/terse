"""Tests for the TERSE v2.1 parser."""

import pytest

from terse_py.ast_nodes import (
    AttrMutation,
    ContainerNode,
    DeclCommandNode,
    FlagAttrNode,
    IdentifierAttrNode,
    IntValue,
    ObjectNode,
    QueryNode,
    ReferenceNode,
    StringValue,
    TextContentNode,
    TextForm,
)
from terse_py.parser import Parser


class TestContainerParsing:
    """Test parsing of container lines."""

    def test_simple_container(self):
        doc = Parser("# Characters").parse()
        assert len(doc.children) == 1
        c = doc.children[0]
        assert c.display_name == "Characters"
        assert c.normalized_name == "Characters"
        assert c.depth == 1

    def test_nested_containers(self):
        doc = Parser("# Characters\n## Kell").parse()
        assert len(doc.children) == 1
        parent = doc.children[0]
        assert len(parent.children) == 1
        child = parent.children[0]
        assert isinstance(child, ContainerNode)
        assert child.display_name == "Kell"
        assert child.depth == 2

    def test_container_with_attributes(self):
        doc = Parser('## Kell(level: 5; class: "fighter")').parse()
        # Depth 2 container at root level (unusual but parseable)
        c = doc.children[0]
        assert len(c.attributes) == 2
        level_attr = c.attributes[0]
        assert isinstance(level_attr, IdentifierAttrNode)
        assert level_attr.display_name == "level"
        assert isinstance(level_attr.value, IntValue)
        assert level_attr.value.value == 5

    def test_path_shortcut(self):
        doc = Parser("# Characters.Kell\n## Health\nwounded").parse()
        # Should expand to Characters > Kell > Health
        chars = doc.children[0]
        assert chars.display_name == "Characters"
        assert len(chars.children) == 1
        kell = chars.children[0]
        assert isinstance(kell, ContainerNode)
        assert kell.display_name == "Kell"

    def test_container_removed(self):
        doc = Parser("# Places\n## Old Camp [REMOVED]").parse()
        places = doc.children[0]
        camp = places.children[0]
        assert isinstance(camp, ContainerNode)
        assert camp.is_removed

    def test_container_was(self):
        doc = Parser("## New Name [WAS Old Name]").parse()
        c = doc.children[0]
        assert c.was_name == "Old Name"

    def test_container_merge(self):
        source = "# Characters\n## Kell\nbrave\n\n# Characters\n## Anya\nwise"
        doc = Parser(source).parse()
        assert len(doc.children) == 1  # merged
        chars = doc.children[0]
        assert len(chars.children) == 2


class TestObjectParsing:
    """Test parsing of object lines."""

    def test_simple_object(self):
        doc = Parser("# C\nhealth").parse()
        obj = doc.children[0].children[0]
        assert isinstance(obj, ObjectNode)
        assert obj.display_name == "health"

    def test_object_with_attrs(self):
        doc = Parser("# C\nhealth(hp: 25; max hp: 80; wounded)").parse()
        obj = doc.children[0].children[0]
        assert isinstance(obj, ObjectNode)
        assert len(obj.attributes) == 3

        hp = obj.attributes[0]
        assert isinstance(hp, IdentifierAttrNode)
        assert hp.display_name == "hp"
        assert isinstance(hp.value, IntValue)
        assert hp.value.value == 25

        max_hp = obj.attributes[1]
        assert max_hp.display_name == "max hp"
        assert isinstance(max_hp.value, IntValue)
        assert max_hp.value.value == 80

        wounded = obj.attributes[2]
        assert isinstance(wounded, FlagAttrNode)
        assert wounded.display_name == "wounded"

    def test_object_with_reference(self):
        doc = Parser("# C\ncurrent location @Places.Resort").parse()
        obj = doc.children[0].children[0]
        assert obj.reference is not None
        assert obj.reference.segments == ["Places", "Resort"]

    def test_object_removed_prefix(self):
        doc = Parser("# C\n-broken shield").parse()
        obj = doc.children[0].children[0]
        assert obj.is_removed

    def test_object_removed_keyword(self):
        doc = Parser("# C\nbroken shield [REMOVED]").parse()
        obj = doc.children[0].children[0]
        assert obj.is_removed

    def test_object_spaced_name(self):
        doc = Parser("# C\ncurrent thought").parse()
        obj = doc.children[0].children[0]
        assert obj.display_name == "current thought"
        assert obj.normalized_name == "current_thought"


class TestAttributeParsing:
    """Test parsing of various attribute types."""

    def test_bool_true(self):
        doc = Parser("# C\nobj(active: true)").parse()
        attr = doc.children[0].children[0].attributes[0]
        assert isinstance(attr, IdentifierAttrNode)
        assert attr.value.value is True

    def test_bool_false(self):
        doc = Parser("# C\nobj(active: false)").parse()
        attr = doc.children[0].children[0].attributes[0]
        assert attr.value.value is False

    def test_positive_int(self):
        doc = Parser("# C\nobj(damage: +3)").parse()
        attr = doc.children[0].children[0].attributes[0]
        assert isinstance(attr.value, IntValue)
        assert attr.value.value == 3

    def test_negative_int(self):
        doc = Parser("# C\nobj(penalty: -5)").parse()
        attr = doc.children[0].children[0].attributes[0]
        assert attr.value.value == -5

    def test_float(self):
        doc = Parser("# C\nobj(accuracy: 0.94)").parse()
        attr = doc.children[0].children[0].attributes[0]
        assert attr.value.value == pytest.approx(0.94)

    def test_datetime(self):
        doc = Parser("# C\nobj(date: 03/15/2024)").parse()
        attr = doc.children[0].children[0].attributes[0]
        assert attr.value.raw == "03/15/2024"
        assert attr.value.value.year == 2024
        assert attr.value.value.month == 3
        assert attr.value.value.day == 15

    def test_string(self):
        doc = Parser('# C\nobj(name: "John")').parse()
        attr = doc.children[0].children[0].attributes[0]
        assert isinstance(attr.value, StringValue)
        assert attr.value.value == "John"

    def test_remove_flag(self):
        doc = Parser("# C\nobj(-wounded)").parse()
        attr = doc.children[0].children[0].attributes[0]
        assert isinstance(attr, FlagAttrNode)
        assert attr.mutation == AttrMutation.REMOVE

    def test_bracketed_flag(self):
        doc = Parser("# C\nobj([very confident])").parse()
        attr = doc.children[0].children[0].attributes[0]
        assert isinstance(attr, FlagAttrNode)
        assert attr.display_name == "very confident"
        assert attr.is_bracketed

    def test_empty_parens_clear(self):
        doc = Parser("# C\nobj()").parse()
        obj = doc.children[0].children[0]
        assert len(obj.attributes) == 0

    def test_escaped_string(self):
        doc = Parser(r'# C' + '\n' + r'obj(msg: "She said \"hello\"")').parse()
        attr = doc.children[0].children[0].attributes[0]
        assert attr.value.value == 'She said "hello"'


class TestTextParsing:
    """Test parsing of text content."""

    def test_text_sugar(self):
        doc = Parser('# C\n## D\n"A beautiful resort"').parse()
        container = doc.children[0].children[0]
        text_node = [c for c in container.children if isinstance(c, TextContentNode)]
        assert len(text_node) == 1
        assert text_node[0].form == TextForm.SUGAR
        assert text_node[0].content == "A beautiful resort"

    def test_text_block(self):
        source = '# C\n## D\n"""\nLine one\nLine two\n"""'
        doc = Parser(source).parse()
        container = doc.children[0].children[0]
        text_node = [c for c in container.children if isinstance(c, TextContentNode)]
        assert len(text_node) == 1
        assert text_node[0].form == TextForm.BLOCK
        assert "Line one" in text_node[0].content
        assert "Line two" in text_node[0].content

    def test_text_attr(self):
        doc = Parser('## Resort(TEXT: "A beautiful resort")').parse()
        c = doc.children[0]
        text_attrs = [a for a in c.attributes if isinstance(a, IdentifierAttrNode) and a.display_name == "TEXT"]
        assert len(text_attrs) == 1
        assert text_attrs[0].value.value == "A beautiful resort"


class TestQueryParsing:
    """Test parsing of query lines."""

    def test_bare_query(self):
        doc = Parser("?").parse()
        # Bare query is unusual at document root but should parse

    def test_path_query(self):
        doc = Parser("# C\n? Characters.Kell").parse()
        queries = [c for c in doc.children[0].children if isinstance(c, QueryNode)]
        assert len(queries) == 1
        assert queries[0].path.segments[0].value == "Characters"

    def test_wildcard_query(self):
        doc = Parser("# C\n? Characters.*").parse()
        queries = [c for c in doc.children[0].children if isinstance(c, QueryNode)]
        assert len(queries) == 1

    def test_where_directive(self):
        """v2.5 D3.2: WHERE now arrives via the ``[...]`` tail."""
        doc = Parser("# C\n? Characters.* [WHERE Its.hp > 10]").parse()
        queries = [c for c in doc.children[0].children if isinstance(c, QueryNode)]
        assert len(queries) == 1
        assert len(queries[0].directives) == 1
        assert queries[0].directives[0].directive.value == "WHERE"


class TestReferenceParsing:
    """Test parsing of references."""

    def test_simple_reference(self):
        doc = Parser("# C\ncurrent location @Places.Resort").parse()
        obj = doc.children[0].children[0]
        assert obj.reference is not None
        ref = obj.reference
        assert ref.segments == ["Places", "Resort"]
        assert ref.normalized_segments == ["Places", "Resort"]

    def test_spaced_name_reference(self):
        doc = Parser("# C\nlocation @Places.New York").parse()
        obj = doc.children[0].children[0]
        assert obj.reference is not None
        assert "New York" in obj.reference.segments


class TestCommentParsing:
    """Test comment handling."""

    def test_top_level_comment(self):
        doc = Parser("// A comment\n# Characters").parse()
        assert len(doc.comments) == 1

    def test_inline_comment_stripped(self):
        doc = Parser("# Characters  // Main section").parse()
        assert doc.children[0].display_name == "Characters"


class TestComplexDocuments:
    """Test parsing of complete documents."""

    def test_character_example(self, complex_doc):
        doc = Parser(complex_doc).parse()
        chars = doc.children[0]
        assert chars.display_name == "Characters"
        kell = chars.children[0]
        assert isinstance(kell, ContainerNode)
        assert kell.display_name == "Kell Strongman"

    def test_multiline_attrs_dropped_in_v218(self, multiline_attrs_doc):
        # v2.1.8: multi-line attr continuation is removed. The Kell
        # container line ends with an open ``(`` and so is dropped
        # entirely (its subtree drops too per the lenient escalation).
        parser = Parser(multiline_attrs_doc)
        doc = parser.parse()
        diags = list(parser.diagnostics) + list(parser.lexer.diagnostics)
        assert any(d.code == "TERSE001" for d in diags)
        # Characters container is still admitted (its header is fine);
        # the bad ``## Kell(`` line drops with its subtree.
        chars = doc.children[0]
        assert isinstance(chars, ContainerNode)
        assert chars.display_name == "Characters"
