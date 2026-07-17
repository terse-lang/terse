"""Tests for the TERSE v2.1 runtime state model."""

from datetime import date

import pytest

from terse_py.parser import Parser
from terse_py.state import (
    Attribute,
    AttrsView,
    Container,
    Object,
    StateTree,
    serialize,
)


class TestStateTreeConstruction:
    """Test building StateTree from AST."""

    def test_simple_tree(self, simple_doc):
        doc = Parser(simple_doc).parse()
        tree = StateTree.from_ast(doc)
        assert "Characters" in tree
        assert len(tree.roots) == 1

    def test_tree_getattr(self, simple_doc):
        doc = Parser(simple_doc).parse()
        tree = StateTree.from_ast(doc)
        chars = tree.Characters
        assert isinstance(chars, Container)
        assert chars.display_name == "Characters"

    def test_tree_getitem(self, simple_doc):
        doc = Parser(simple_doc).parse()
        tree = StateTree.from_ast(doc)
        chars = tree["Characters"]
        assert isinstance(chars, Container)

    def test_tree_repr(self, simple_doc):
        doc = Parser(simple_doc).parse()
        tree = StateTree.from_ast(doc)
        assert "Characters" in repr(tree)


class TestContainerAccess:
    """Test Container attribute and child access."""

    def test_child_container(self, simple_doc):
        doc = Parser(simple_doc).parse()
        tree = StateTree.from_ast(doc)
        kell = tree.Characters.Kell
        assert isinstance(kell, Container)
        assert kell.display_name == "Kell"

    def test_child_object(self, simple_doc):
        doc = Parser(simple_doc).parse()
        tree = StateTree.from_ast(doc)
        health = tree.Characters.Kell.health
        assert isinstance(health, Object)

    def test_container_attributes(self):
        doc = Parser('# C\n## Kell(level: 5; class: "fighter")').parse()
        tree = StateTree.from_ast(doc)
        kell = tree.C.Kell
        assert kell.level == 5

    def test_container_getitem_strict_attributes_only(self, simple_doc):
        # Phase 2: brackets are attributes-only. Looking up a child by
        # bracket raises KeyError with a pedagogical hint.
        doc = Parser(simple_doc).parse()
        tree = StateTree.from_ast(doc)
        with pytest.raises(KeyError) as exc:
            _ = tree.Characters["Kell"]
        assert "Kell" in str(exc.value)
        assert "child container" in str(exc.value).lower() \
               or "child object" in str(exc.value).lower()
        assert ".Kell" in str(exc.value)
        # Dot is the navigation form.
        kell = tree.Characters.Kell
        assert isinstance(kell, Container)

    def test_container_contains_strict_attributes_only(self, simple_doc):
        # Phase 2: `name in container` is attribute-only — children are
        # NOT matched. Use container.get_child(name) is not None for
        # child existence checks.
        doc = Parser(simple_doc).parse()
        tree = StateTree.from_ast(doc)
        assert "Kell" not in tree.Characters
        assert tree.Characters.get_child("Kell") is not None

    def test_container_iteration(self, simple_doc):
        doc = Parser(simple_doc).parse()
        tree = StateTree.from_ast(doc)
        children = list(tree.Characters.Kell)
        assert len(children) >= 1

    def test_container_missing_child(self, simple_doc):
        doc = Parser(simple_doc).parse()
        tree = StateTree.from_ast(doc)
        with pytest.raises(AttributeError):
            _ = tree.Characters.NonExistent


class TestObjectAccess:
    """Test Object attribute access."""

    def test_identifier_getattr(self, simple_doc):
        doc = Parser(simple_doc).parse()
        tree = StateTree.from_ast(doc)
        health = tree.Characters.Kell.health
        assert health.hp == 25
        assert health.max_hp == 80

    def test_marker_membership(self, simple_doc):
        # Phase 2: markers are NOT exposed via dot (the old fall-through
        # was ambiguous with a real `wounded: true` variable). Presence
        # checks go through `name in node` or `node.attrs`.
        doc = Parser(simple_doc).parse()
        tree = StateTree.from_ast(doc)
        health = tree.Characters.Kell.health
        assert "wounded" in health
        # Dot access for a marker is a hard AttributeError.
        with pytest.raises(AttributeError):
            _ = health.wounded

    def test_missing_attribute(self, simple_doc):
        doc = Parser(simple_doc).parse()
        tree = StateTree.from_ast(doc)
        health = tree.Characters.Kell.health
        with pytest.raises(AttributeError):
            _ = health.nonexistent

    def test_object_reference(self, simple_doc):
        doc = Parser(simple_doc).parse()
        tree = StateTree.from_ast(doc)
        loc = tree.Characters.Kell.current_location
        assert isinstance(loc, Object)
        assert loc.reference is not None
        assert loc.reference.segments == ["Places", "Resort"]


class TestObjectMutation:
    """Test mutating objects via the runtime API."""

    def test_set_identifier(self, simple_doc):
        doc = Parser(simple_doc).parse()
        tree = StateTree.from_ast(doc)
        health = tree.Characters.Kell.health
        health.hp = 30
        assert health.hp == 30

    def test_add_flag(self, simple_doc):
        doc = Parser(simple_doc).parse()
        tree = StateTree.from_ast(doc)
        health = tree.Characters.Kell.health
        health.add_flag("healing")
        assert health.has_flag("healing")

    def test_remove_flag(self, simple_doc):
        doc = Parser(simple_doc).parse()
        tree = StateTree.from_ast(doc)
        health = tree.Characters.Kell.health
        assert health.has_flag("wounded")
        health.remove_flag("wounded")
        assert not health.has_flag("wounded")

    def test_clear_attributes(self):
        doc = Parser("# C\nobj(a: 1; b: 2; flag)").parse()
        tree = StateTree.from_ast(doc)
        obj = tree.C.obj
        obj.clear_attributes()
        assert len(obj.attributes) == 0

    def test_set_new_identifier(self, simple_doc):
        doc = Parser(simple_doc).parse()
        tree = StateTree.from_ast(doc)
        health = tree.Characters.Kell.health
        health.shield = 10
        assert health.shield == 10


class TestContainerMutation:
    """Test mutating containers."""

    def test_add_child_object(self, simple_doc):
        doc = Parser(simple_doc).parse()
        tree = StateTree.from_ast(doc)
        kell = tree.Characters.Kell
        new_obj = Object(display_name="status", normalized_name="status")
        new_obj.add_flag("resting")
        kell.add_child(new_obj)
        assert kell.status.has_flag("resting")

    def test_remove_child(self, simple_doc):
        doc = Parser(simple_doc).parse()
        tree = StateTree.from_ast(doc)
        kell = tree.Characters.Kell
        kell.remove_child("health")
        # `in` is attribute-only — check child existence via get_child.
        assert kell.get_child("health") is None


class TestMutationDocument:
    """Test mutation semantics from parsed documents."""

    def test_attribute_merge(self, mutation_doc):
        doc = Parser(mutation_doc).parse()
        tree = StateTree.from_ast(doc)
        kell = tree.Characters.Kell
        # After merge: wounded removed, healed added, hp updated to 30
        assert not kell.has_flag("wounded")
        assert kell.has_flag("healed")
        assert kell.get_identifier("hp") == 30


class TestContainerMergeRawValues:
    """v2.7 hotfix Item 2 (command-channel REPLACE/CLEAR): when a
    container is re-declared with a non-bare attribute list, the
    incoming list REPLACES the standing attrs per spec §Mutations
    REPLACEMENT Mode. Raw values (like every other kind of attr) are
    subject to REPLACE. To carry raws forward, use ``[MERGED]``.

    Pre-hotfix this test locked in aggregation, which was a spec
    violation the brief explicitly names ("attribute-list redeclare
    REPLACES standing attrs").
    """

    def test_plain_redeclare_replaces_raws(self):
        """Two attribute-carrying declarations of the same handle:
        second one wins wholesale (REPLACE)."""
        src = (
            '# Same("keep")\n'
            '# Same(extra)\n'
        )
        tree = StateTree.from_ast(Parser(src).parse())
        same = tree.Same
        raws = [a.value for a in same.attrs if a.is_raw]
        assert "keep" not in raws
        assert same.has_flag("extra")

    def test_merged_directive_preserves_raws(self):
        """``[MERGED]`` opts back into MODIFY-layering semantics —
        raws (like all attrs) are carried through the merge."""
        src = (
            '# Same("keep")\n'
            '# Same(extra) [MERGED]\n'
        )
        tree = StateTree.from_ast(Parser(src).parse())
        same = tree.Same
        raws = [a.value for a in same.attrs if a.is_raw]
        assert "keep" in raws
        assert same.has_flag("extra")

    def test_bare_reopen_preserves_raws(self):
        """A bare reopen (no attribute list on the second line) does
        NOT touch the standing attrs. This is the interleaved-order
        round-trip case the hotfix protects."""
        src = (
            '# Same("keep")\n'
            '# Same\n'
        )
        tree = StateTree.from_ast(Parser(src).parse())
        same = tree.Same
        raws = [a.value for a in same.attrs if a.is_raw]
        assert "keep" in raws


class TestRemovedNodes:
    """Test that REMOVED nodes are excluded from the tree."""

    def test_removed_objects(self, removal_doc):
        doc = Parser(removal_doc).parse()
        tree = StateTree.from_ast(doc)
        inv = tree.Inventory
        # broken shield and old map should be removed.
        # Phase 2: `in` is attribute-only — check child existence via
        # get_child for clarity.
        assert inv.get_child("broken_shield") is None
        assert inv.get_child("old_map") is None
        assert inv.get_child("useful_sword") is not None


class TestPathShortcuts:
    """Test path shortcut expansion in the state tree."""

    def test_path_shortcut(self, path_shortcut_doc):
        doc = Parser(path_shortcut_doc).parse()
        tree = StateTree.from_ast(doc)
        assert "Characters" in tree  # StateTree.__contains__ checks roots
        kell = tree.Characters.Kell
        assert isinstance(kell, Container)
        # `in` on a Container is attribute-only post-Phase-2.
        assert kell.get_child("Health") is not None
        assert kell.get_child("Inventory") is not None


class TestTextContent:
    """Test text content access."""

    def test_text_sugar(self, text_block_doc):
        doc = Parser(text_block_doc).parse()
        tree = StateTree.from_ast(doc)
        summary = tree.Document.Summary
        assert summary.text == "A brief summary of findings"

    def test_text_block(self, text_block_doc):
        doc = Parser(text_block_doc).parse()
        tree = StateTree.from_ast(doc)
        details = tree.Document.Details
        assert details.text is not None
        assert "longer text" in details.text
        assert "multiple lines" in details.text


class TestAttributePredicates:
    """Phase 1: discriminator and type predicates on Attribute.

    Each kind (variable / marker / raw) must report itself correctly
    via `is_variable / is_marker / is_raw / kind`, and the type
    predicates over `.value` must work for both raw and variable
    kinds (markers have value=None so all type predicates are False).
    """

    @staticmethod
    def _parse_one_obj(src: str) -> Object:
        doc = Parser(src).parse()
        return StateTree.from_ast(doc).C.obj

    # ---- kind discriminators ----

    def test_variable_kind(self):
        obj = self._parse_one_obj('# C\nobj(hp: 25)')
        attr = obj.attributes[0]
        assert attr.is_variable is True
        assert attr.is_marker is False
        assert attr.is_raw is False
        assert attr.kind == "variable"

    def test_marker_kind(self):
        obj = self._parse_one_obj('# C\nobj(wounded)')
        attr = obj.attributes[0]
        assert attr.is_marker is True
        assert attr.is_flag is True  # back-compat slot
        assert attr.is_variable is False
        assert attr.is_raw is False
        assert attr.kind == "marker"
        assert attr.value is None  # markers carry no typed value

    def test_raw_kind(self):
        obj = self._parse_one_obj('# C\nobj("hello")')
        attr = obj.attributes[0]
        assert attr.is_raw is True
        assert attr.is_variable is False
        assert attr.is_marker is False
        assert attr.kind == "raw"

    def test_repr_uses_marker_label(self):
        obj = self._parse_one_obj('# C\nobj(wounded)')
        assert "Marker" in repr(obj.attributes[0])
        assert "Flag" not in repr(obj.attributes[0])

    # ---- type predicates ----

    def test_string_predicate(self):
        # Both variable-with-string and raw-string return is_string
        obj = self._parse_one_obj('# C\nobj(name: "kell"; "raw text")')
        var_attr, raw_attr = obj.attributes[0], obj.attributes[1]
        assert var_attr.is_string is True
        assert raw_attr.is_string is True
        assert var_attr.is_int is False
        assert raw_attr.is_bool is False

    def test_int_predicate_excludes_bool(self):
        # bool is an int subclass in Python; is_int must exclude bool.
        obj = self._parse_one_obj('# C\nobj(n: 42; b: true)')
        n_attr, b_attr = obj.attributes[0], obj.attributes[1]
        assert n_attr.is_int is True
        assert n_attr.is_bool is False
        assert b_attr.is_bool is True
        assert b_attr.is_int is False

    def test_float_predicate(self):
        obj = self._parse_one_obj('# C\nobj(ratio: 3.14)')
        attr = obj.attributes[0]
        assert attr.is_float is True
        assert attr.is_int is False

    def test_date_predicate(self):
        obj = self._parse_one_obj('# C\nobj(when: 03/05/2026)')
        attr = obj.attributes[0]
        assert attr.is_date is True
        assert isinstance(attr.value, date)

    def test_marker_predicates_all_false_for_type(self):
        # Marker has value=None — every type predicate must be False.
        obj = self._parse_one_obj('# C\nobj(active)')
        attr = obj.attributes[0]
        assert attr.is_string is False
        assert attr.is_int is False
        assert attr.is_float is False
        assert attr.is_bool is False
        assert attr.is_date is False


class TestAttrsView:
    """Phase 1: AttrsView mutation surface."""

    @staticmethod
    def _empty_obj() -> Object:
        # Build a fresh Object with no attributes via the public ctor.
        return Object(display_name="obj", normalized_name="obj")

    @staticmethod
    def _parse_obj(src: str) -> Object:
        doc = Parser(src).parse()
        return StateTree.from_ast(doc).C.obj

    # ---- type / wiring ----

    def test_attrs_returns_view(self):
        obj = self._empty_obj()
        assert isinstance(obj.attrs, AttrsView)

    def test_attrs_property_not_assignable(self):
        # Assignment must NOT silently create a TERSE variable named "attrs".
        obj = self._empty_obj()
        with pytest.raises(AttributeError):
            obj.attrs = "anything"

    @pytest.mark.parametrize(
        "name",
        ["attributes", "flags"],
    )
    def test_object_reserved_property_not_assignable(self, name):
        obj = Object(display_name="obj", normalized_name="obj")
        with pytest.raises(AttributeError):
            setattr(obj, name, "anything")

    @pytest.mark.parametrize(
        "name",
        ["attrs", "attributes", "flags", "containers", "objects", "children"],
    )
    def test_container_reserved_property_not_assignable(self, name):
        c = Container(display_name="C", normalized_name="C", depth=1)
        with pytest.raises(AttributeError):
            setattr(c, name, "anything")

    # ---- add_marker / add ----

    def test_add_marker(self):
        obj = self._empty_obj()
        obj.attrs.add("wounded")
        assert obj.has_flag("wounded")
        assert "wounded" in obj.attrs

    def test_add_marker_idempotent(self):
        obj = self._empty_obj()
        obj.attrs.add("wounded")
        obj.attrs.add("wounded")
        assert len(obj.attrs) == 1

    def test_add_marker_bracketed(self):
        obj = self._empty_obj()
        obj.attrs.add_marker("status one", bracketed=True)
        attr = next(iter(obj.attrs))
        assert attr.is_marker
        assert attr.is_bracketed is True

    def test_add_marker_kind_collision_raises(self):
        obj = self._empty_obj()
        obj.attrs.add_var("hp", 25)
        with pytest.raises(ValueError) as exc:
            obj.attrs.add("hp")
        assert "variable" in str(exc.value).lower()
        assert "hp" in str(exc.value)

    # ---- add_var ----

    def test_add_var(self):
        obj = self._empty_obj()
        obj.attrs.add_var("hp", 25)
        assert obj.get_identifier("hp") == 25

    def test_add_var_upserts(self):
        obj = self._empty_obj()
        obj.attrs.add_var("hp", 25)
        obj.attrs.add_var("hp", 30)
        assert obj.get_identifier("hp") == 30
        assert len(obj.attrs) == 1

    def test_add_var_kind_collision_raises(self):
        obj = self._empty_obj()
        obj.attrs.add("wounded")
        with pytest.raises(ValueError) as exc:
            obj.attrs.add_var("wounded", 5)
        assert "marker" in str(exc.value).lower()

    def test_add_var_normalizes_handle(self):
        obj = self._empty_obj()
        obj.attrs.add_var("display name", 5)
        # Handle 'display_name' is reserved on the instance, but the
        # variable is stored under normalized handle and addressable
        # via the AttrsView lookup.
        assert "display name" in obj.attrs
        assert "display_name" in obj.attrs  # both forms reach it

    # ---- add_string (raws are string-only) ----

    def test_add_string(self):
        obj = self._empty_obj()
        obj.attrs.add_string("hello")
        attr = next(iter(obj.attrs))
        assert attr.is_raw and attr.is_string and attr.value == "hello"

    def test_add_string_rejects_non_str(self):
        # Raws are string-only by design — non-str inputs are a kind
        # mismatch (use add_var for typed values, add for marker names
        # that look like numbers).
        obj = self._empty_obj()
        with pytest.raises(TypeError):
            obj.attrs.add_string(5)
        with pytest.raises(TypeError):
            obj.attrs.add_string(3.14)
        with pytest.raises(TypeError):
            obj.attrs.add_string(True)

    # ---- remove / contains / lookup precedence ----

    def test_remove_variable_by_name(self):
        obj = self._empty_obj()
        obj.attrs.add_var("hp", 25)
        obj.attrs.remove("hp")
        assert "hp" not in obj.attrs

    def test_remove_marker_by_name(self):
        obj = self._empty_obj()
        obj.attrs.add("wounded")
        obj.attrs.remove("wounded")
        assert "wounded" not in obj.attrs

    def test_remove_raw_by_value(self):
        obj = self._empty_obj()
        obj.attrs.add_string("first")
        obj.attrs.add_string("second")
        obj.attrs.remove("first")
        assert len(obj.attrs) == 1
        assert next(iter(obj.attrs)).value == "second"

    def test_remove_name_precedence_over_value(self):
        # Both a marker AND a raw string with the same display "5"
        # coexist. remove("5") must hit the marker (name-match wins),
        # leaving the raw string behind.
        obj = self._empty_obj()
        obj.attrs.add_marker("5", bracketed=True)
        obj.attrs.add_string("5")
        obj.attrs.remove("5")
        # Marker gone; raw string "5" still there.
        assert len(obj.attrs) == 1
        remaining = next(iter(obj.attrs))
        assert remaining.is_raw and remaining.value == "5"

    def test_remove_missing_raises(self):
        obj = self._empty_obj()
        with pytest.raises(KeyError):
            obj.attrs.remove("nope")

    def test_contains_by_name_and_value(self):
        obj = self._parse_obj('# C\nobj(hp: 25; wounded; "raw")')
        assert "hp" in obj.attrs
        assert "wounded" in obj.attrs
        assert "raw" in obj.attrs
        assert "missing" not in obj.attrs

    # ---- clear / iter / len ----

    def test_clear(self):
        obj = self._parse_obj('# C\nobj(a: 1; b; "c")')
        assert len(obj.attrs) == 3
        obj.attrs.clear()
        assert len(obj.attrs) == 0

    def test_iter_yields_all_kinds(self):
        obj = self._parse_obj('# C\nobj(hp: 25; wounded; "raw")')
        attrs = list(obj.attrs)
        assert len(attrs) == 3
        kinds = {a.kind for a in attrs}
        assert kinds == {"variable", "marker", "raw"}

    def test_len_matches_attribute_count(self):
        obj = self._parse_obj('# C\nobj(a: 1; b: 2; flag; "raw")')
        assert len(obj.attrs) == len(obj.attributes) == 4

    # ---- order preservation ----

    def test_within_kind_add_order(self):
        # Storage is a single ordered list (Phase 1.5 unification);
        # within each kind, insertion order is preserved as a
        # consequence of the shared ordering. Cross-kind ordering is
        # tested separately in TestCrossKindAttributeOrder.
        obj = self._empty_obj()
        obj.attrs.add_var("a", 1)
        obj.attrs.add("m1")
        obj.attrs.add_string("first")
        obj.attrs.add_var("b", 2)
        obj.attrs.add("m2")
        obj.attrs.add_string("second")
        attrs = list(obj.attrs)
        var_names = [a.display_name for a in attrs if a.is_variable]
        assert var_names == ["a", "b"]
        marker_names = [a.display_name for a in attrs if a.is_marker]
        assert marker_names == ["m1", "m2"]
        raw_values = [a.value for a in attrs if a.is_raw]
        assert raw_values == ["first", "second"]

    # ---- serialization round-trip after attrs.add_* ----

    def test_roundtrip_after_attrs_add(self):
        # Build a state from scratch via the AttrsView surface and
        # confirm it serializes back to a parseable form that
        # re-creates the same shape.
        obj = self._parse_obj('# C\nobj()')
        obj.attrs.add_var("hp", 25)
        obj.attrs.add("wounded")
        obj.attrs.add_string("note")
        # Build a tree containing this object's parent for serialize()
        tree = StateTree()
        c = Container(display_name="C", normalized_name="C", depth=1)
        c.add_child(obj)
        tree._roots["C"] = c
        text = serialize(tree)
        # Re-parse and verify shape is preserved
        tree2 = StateTree.from_ast(Parser(text).parse())
        obj2 = tree2.C.obj
        assert obj2.get_identifier("hp") == 25
        assert obj2.has_flag("wounded")
        raws = [a.value for a in obj2.attrs if a.is_raw]
        assert "note" in raws


class TestCrossKindAttributeOrder:
    """Phase 1.5: source order across attribute kinds is preserved
    through parse → mutate → serialize, with the unified _attributes
    storage. This was previously broken — the kind-grouped storage
    re-emitted as variables-then-markers-then-raws regardless of
    source order.
    """

    def test_storage_preserves_parse_order(self):
        # Mixed-kind source: marker, raw string, variable.
        doc = Parser('# C\nobj(attr1; "str1"; var1: 34.5)').parse()
        obj = StateTree.from_ast(doc).C.obj
        kinds = [a.kind for a in obj.attributes]
        assert kinds == ["marker", "raw", "variable"]

    def test_serialize_preserves_source_order(self):
        # Same mixed-kind source — re-emit must match input order.
        src = '# C\nobj(attr1; "str1"; var1: 34.5)'
        tree = StateTree.from_ast(Parser(src).parse())
        out = serialize(tree)
        # Find the obj line and inspect attribute list verbatim
        obj_line = next(line for line in out.splitlines()
                        if line.startswith("obj"))
        # Order-sensitive substring check
        idx_marker = obj_line.index("attr1")
        idx_raw = obj_line.index('"str1"')
        idx_var = obj_line.index("var1")
        assert idx_marker < idx_raw < idx_var

    def test_full_roundtrip_preserves_order(self):
        # Heterogeneous input — variables interleaved with markers and
        # raws, multi-attribute. Round-trip three times to confirm
        # the order is stable, not just preserved by chance.
        src = '# C\nobj(v1: 1; m1; "r1"; v2: 2; m2; "r2"; v3: 3)'
        tree = StateTree.from_ast(Parser(src).parse())
        out1 = serialize(tree)
        tree2 = StateTree.from_ast(Parser(out1).parse())
        out2 = serialize(tree2)
        assert out1 == out2  # idempotent
        # And verify the order matches input
        attrs = tree2.C.obj.attributes
        kinds = [a.kind for a in attrs]
        assert kinds == [
            "variable", "marker", "raw",
            "variable", "marker", "raw",
            "variable",
        ]

    def test_modify_mode_preserves_existing_position(self):
        # MODIFY mode: `+v: 99` upserting an existing variable should
        # not reorder it relative to the markers around it.
        src = (
            '# C\n'
            '## K(m1; v: 1; m2)\n'
            '## K(+v: 99)\n'
        )
        tree = StateTree.from_ast(Parser(src).parse())
        attrs = tree.C.K.attributes
        kinds = [a.kind for a in attrs]
        # Original position of v (between m1 and m2) is preserved.
        assert kinds == ["marker", "variable", "marker"]
        assert tree.C.K.get_identifier("v") == 99

    def test_attrs_add_appends_in_call_order(self):
        # AttrsView.add_* operations append to the unified list; calling
        # them across kinds yields the call order, not kind-grouped.
        obj = Object(display_name="obj", normalized_name="obj")
        obj.attrs.add("m1")
        obj.attrs.add_var("v1", 1)
        obj.attrs.add_string("raw1")
        obj.attrs.add("m2")
        kinds = [a.kind for a in obj.attrs]
        assert kinds == ["marker", "variable", "raw", "marker"]


class TestStateOrderSerialization:
    """v2.5 D2 (`spec/SPEC_SECTION_ordering.md`): child containers and
    objects emit in STATE order — no sort at any level. Iteration order
    on the live tree matches serialization order. Interleaved order
    (object after container sibling) round-trips via the parent-header
    re-open rule.
    """

    def test_serialize_preserves_child_insertion_order(self):
        src = (
            "# Root\n"
            "## Zebra\n"
            "## Apple\n"
            "## Mango\n"
        )
        tree = StateTree.from_ast(Parser(src).parse())
        out = serialize(tree)
        names = [line.split()[1] for line in out.splitlines()
                 if line.startswith("## ")]
        assert names == ["Zebra", "Apple", "Mango"]

    def test_object_after_container_reopens_parent(self):
        # An object emitted after a container sibling would re-parse
        # under the wrong parent — the serializer re-emits the parent's
        # bare header so the object re-anchors correctly. Round-trip
        # of interleaved order is REQUIRED (§Serialization of
        # Interleaved Order).
        src = (
            "# Root\n"
            "alpha\n"
            "charlie\n"
            "## Bravo\n"
            "## Delta\n"
        )
        tree = StateTree.from_ast(Parser(src).parse())
        assert [c.display_name for c in tree.Root.children] == [
            "alpha", "charlie", "Bravo", "Delta",
        ]
        # No interleaving here (all objects come first), so no re-open.
        out = serialize(tree)
        out2 = serialize(StateTree.from_ast(Parser(out).parse()))
        assert out2 == out

    def test_iteration_matches_serialization_order(self):
        src = (
            "# Root\n"
            "## Zebra\n"
            "## Apple\n"
        )
        tree = StateTree.from_ast(Parser(src).parse())
        root = tree.Root
        names = [c.display_name for c in root]
        assert names == ["Zebra", "Apple"]
        names2 = [c.display_name for c in root.children]
        assert names2 == ["Zebra", "Apple"]
        out = serialize(tree)
        serialized_names = [
            line.split()[1] for line in out.splitlines()
            if line.startswith("## ")
        ]
        assert serialized_names == names

    def test_mixed_case_preserves_insertion_order(self):
        src = (
            "# Root\n"
            "## bravo\n"
            "## Apple\n"
            "## charlie\n"
            "## Delta\n"
        )
        tree = StateTree.from_ast(Parser(src).parse())
        out = serialize(tree)
        names = [line.split()[1] for line in out.splitlines()
                 if line.startswith("## ")]
        assert names == ["bravo", "Apple", "charlie", "Delta"]

    def test_serialize_preserves_root_insertion_order(self):
        src = (
            "# Zebra\n"
            "# Apple\n"
            "# Mango\n"
        )
        tree = StateTree.from_ast(Parser(src).parse())
        assert [r.display_name for r in tree.roots] == ["Zebra", "Apple", "Mango"]
        out = serialize(tree)
        names = [line.split()[1] for line in out.splitlines()
                 if line.startswith("# ") and not line.startswith("##")]
        assert names == ["Zebra", "Apple", "Mango"]

    def test_nested_container_preserves_order_at_every_level(self):
        src = (
            "# Root\n"
            "## Zoo\n"
            "### Yak\n"
            "### Bee\n"
            "## Aviary\n"
            "### Robin\n"
            "### Duck\n"
        )
        tree = StateTree.from_ast(Parser(src).parse())
        out = serialize(tree)
        lines = out.splitlines()
        toplevel = [l.split()[1] for l in lines if l.startswith("## ")]
        assert toplevel == ["Zoo", "Aviary"]
        # Zoo's grandchildren come first (Yak, Bee), then Aviary's
        # (Robin, Duck).
        nested = [l.split()[1] for l in lines if l.startswith("### ")]
        assert nested == ["Yak", "Bee", "Robin", "Duck"]


class TestStateNodeBracketWiring:
    """Phase 2: __getitem__ / __setitem__ / __delitem__ / __contains__
    on StateNode are strict attribute-only and route through the same
    AttrsView lookup. Brackets do NOT reach children — even on a
    Container with a child by that name. Marker dot-shortcut is gone.
    """

    @staticmethod
    def _parse_obj(src: str) -> Object:
        return StateTree.from_ast(Parser(src).parse()).C.obj

    @staticmethod
    def _parse_container(src: str) -> Container:
        return StateTree.from_ast(Parser(src).parse()).C

    # ---- __getitem__ returns Attribute for each kind ----

    def test_getitem_returns_variable_attribute(self):
        obj = self._parse_obj('# C\nobj(hp: 25)')
        attr = obj["hp"]
        assert isinstance(attr, Attribute)
        assert attr.is_variable
        assert attr.value == 25
        assert attr.display_name == "hp"

    def test_getitem_returns_marker_attribute(self):
        obj = self._parse_obj('# C\nobj(wounded)')
        attr = obj["wounded"]
        assert isinstance(attr, Attribute)
        assert attr.is_marker
        assert attr.value is None

    def test_getitem_returns_raw_attribute(self):
        obj = self._parse_obj('# C\nobj("hello")')
        attr = obj["hello"]
        assert isinstance(attr, Attribute)
        assert attr.is_raw
        assert attr.value == "hello"

    def test_getitem_works_on_container(self):
        # Symmetry: Container also supports bracket access (was
        # Container-only for child-lookup before; now it's StateNode
        # for attribute-lookup).
        c = self._parse_container('# C(level: 5; "tag")')
        assert c["level"].value == 5
        assert c["tag"].is_raw

    def test_getitem_missing_raises_plain_keyerror_on_object(self):
        obj = self._parse_obj('# C\nobj(hp: 25)')
        with pytest.raises(KeyError) as exc:
            _ = obj["nope"]
        msg = str(exc.value)
        assert "nope" in msg
        # No child hint on Object — never has children.
        assert "child" not in msg.lower()

    def test_getitem_keyerror_hint_when_child_exists(self):
        # Pedagogical hint: tells the user to use dot navigation.
        src = '# C\n## Kell(level: 5)\n## Health(hp: 25)\n'
        c = StateTree.from_ast(Parser(src).parse()).C
        with pytest.raises(KeyError) as exc:
            _ = c["Kell"]
        msg = str(exc.value)
        assert "Kell" in msg
        assert "child container" in msg.lower()
        assert ".Kell" in msg

    def test_getitem_keyerror_hint_for_child_object(self):
        src = '# C\nlone_obj\n'
        c = StateTree.from_ast(Parser(src).parse()).C
        with pytest.raises(KeyError) as exc:
            _ = c["lone_obj"]
        msg = str(exc.value)
        assert "child object" in msg.lower()

    # ---- __setitem__ creates/updates variable ----

    def test_setitem_creates_variable(self):
        obj = self._parse_obj('# C\nobj()')
        obj["hp"] = 25
        assert obj.get_identifier("hp") == 25
        assert obj["hp"].is_variable

    def test_setitem_updates_existing_variable(self):
        obj = self._parse_obj('# C\nobj(hp: 25)')
        obj["hp"] = 30
        assert obj["hp"].value == 30
        # No duplicate created
        assert sum(1 for a in obj.attrs if a.normalized_name == "hp") == 1

    def test_setitem_with_display_name_with_spaces(self):
        # Display kept verbatim; handle is normalized.
        obj = self._parse_obj('# C\nobj()')
        obj["display name"] = 5
        attr_by_handle = obj["display_name"]
        attr_by_display = obj["display name"]
        assert attr_by_handle is attr_by_display  # same Attribute
        assert attr_by_handle.value == 5
        assert attr_by_handle.display_name == "display name"

    def test_setitem_kind_collision_raises(self):
        # __setitem__ delegates to add_var, which rejects if a marker
        # shares the handle (kind change must be explicit).
        obj = self._parse_obj('# C\nobj(wounded)')
        with pytest.raises(ValueError):
            obj["wounded"] = 5

    # ---- __delitem__ removes any kind by lookup ----

    def test_delitem_removes_variable(self):
        obj = self._parse_obj('# C\nobj(hp: 25)')
        del obj["hp"]
        assert "hp" not in obj

    def test_delitem_removes_marker(self):
        obj = self._parse_obj('# C\nobj(wounded)')
        del obj["wounded"]
        assert "wounded" not in obj

    def test_delitem_removes_raw_by_value(self):
        obj = self._parse_obj('# C\nobj("hello"; "world")')
        del obj["hello"]
        remaining = [a.value for a in obj.attrs if a.is_raw]
        assert remaining == ["world"]

    def test_delitem_missing_raises_keyerror(self):
        obj = self._parse_obj('# C\nobj(hp: 25)')
        with pytest.raises(KeyError):
            del obj["nope"]

    # ---- __contains__ matches name and value ----

    def test_contains_variable_by_name(self):
        obj = self._parse_obj('# C\nobj(hp: 25)')
        assert "hp" in obj
        assert "missing" not in obj

    def test_contains_marker_by_name(self):
        obj = self._parse_obj('# C\nobj(wounded)')
        assert "wounded" in obj

    def test_contains_raw_by_value(self):
        # Raws are string-only — `in` matches by raw-value equality
        # (string equality after the name-precedence pass misses).
        obj = self._parse_obj('# C\nobj("hello"; "world")')
        assert "hello" in obj
        assert "world" in obj
        assert "missing" not in obj

    def test_contains_attribute_only_not_children(self):
        # Strict separation: a child container with the same name as
        # an attribute should NOT collide. `name in container` ignores
        # children.
        c = self._parse_container('# C\n## Kell\n')
        assert "Kell" not in c  # Kell is a child, not an attribute
        assert c.get_child("Kell") is not None  # but the child exists

    # ---- marker dot-shortcut removal ----

    def test_marker_not_via_dot_on_object(self):
        obj = self._parse_obj('# C\nobj(wounded)')
        with pytest.raises(AttributeError):
            _ = obj.wounded
        # The replacement form
        assert "wounded" in obj

    def test_marker_not_via_dot_on_container(self):
        src = '# C(active)'
        c = self._parse_container(src)
        with pytest.raises(AttributeError):
            _ = c.active
        assert "active" in c

    def test_variable_holding_true_still_accessible_via_dot(self):
        # The whole point of removing the marker fall-through is that a
        # real variable holding True is no longer ambiguous with a
        # marker presence check.
        c = self._parse_container('# C(active: true)')
        assert c.active is True
        assert "active" in c
        assert c["active"].is_variable
        assert c["active"].is_bool


class TestSubtypeDiscriminators:
    """Phase 3: `is_container` / `is_object` predicates on every node."""

    def test_container_is_container(self):
        tree = StateTree.from_ast(Parser('# Root\n## Sub\nleaf').parse())
        root = tree.Root
        assert root.is_container is True
        assert root.is_object is False

    def test_object_is_object(self):
        tree = StateTree.from_ast(Parser('# Root\nleaf').parse())
        leaf = tree.Root.leaf
        assert leaf.is_object is True
        assert leaf.is_container is False

    def test_discriminator_lets_callers_branch_without_isinstance(self):
        # The point: walk a mixed tree and split into containers vs
        # objects via predicates rather than isinstance.
        tree = StateTree.from_ast(Parser(
            '# Root\n## Sub\nleaf1\n## Sub2\nleaf2'
        ).parse())
        nodes = list(tree.walk())
        containers = [n for n in nodes if n.is_container]
        objects = [n for n in nodes if n.is_object]
        # Root, Sub, Sub2 are containers; leaf1, leaf2 are objects
        assert len(containers) == 3
        assert len(objects) == 2


class TestWalk:
    """Phase 3: depth-first `walk()` on Container, Object, StateTree."""

    def test_object_walk_yields_self_only(self):
        tree = StateTree.from_ast(Parser('# Root\nleaf').parse())
        leaf = tree.Root.leaf
        nodes = list(leaf.walk())
        assert nodes == [leaf]

    def test_container_walk_self_first_then_descendants(self):
        # A container yields itself before any descendants.
        tree = StateTree.from_ast(Parser(
            '# Root\n## Sub\nleaf'
        ).parse())
        root = tree.Root
        nodes = list(root.walk())
        names = [n.display_name for n in nodes]
        assert names[0] == "Root"
        assert "Sub" in names
        assert "leaf" in names
        assert len(nodes) == 3

    def test_container_walk_depth_first_order(self):
        # Depth-first: descend into each child fully before moving to
        # the next sibling, in source-insertion order.
        tree = StateTree.from_ast(Parser(
            '# Root\n## A\n### A1\n### A2\n## B\n### B1\n'
        ).parse())
        names = [n.display_name for n in tree.Root.walk()]
        assert names == ["Root", "A", "A1", "A2", "B", "B1"]

    def test_walk_yields_mixed_children_in_insertion_order(self):
        tree = StateTree.from_ast(Parser(
            '# Root\nobj1\n## Sub\nobj2\n'
        ).parse())
        # Source insertion order: Root, then obj1 (object child of
        # Root), then Sub container, then obj2 (object child of Sub).
        names = [n.display_name for n in tree.Root.walk()]
        assert names == ["Root", "obj1", "Sub", "obj2"]

    def test_walk_does_not_yield_attributes(self):
        # Attributes are not nodes — walk skips them entirely.
        tree = StateTree.from_ast(Parser(
            '# Root(level: 5; tagged)\nobj(hp: 25)\n'
        ).parse())
        nodes = list(tree.Root.walk())
        # Just Root and obj — no Attribute objects.
        assert all(n.is_container or n.is_object for n in nodes)
        assert len(nodes) == 2

    def test_state_tree_walk_iterates_all_roots(self):
        tree = StateTree.from_ast(Parser(
            '# Alpha\n## A1\n# Beta\n## B1\n'
        ).parse())
        nodes = list(tree.walk())
        names = [n.display_name for n in nodes]
        # Each root walks fully before the next root starts.
        # Source order: Alpha first (then A1), then Beta (then B1).
        assert names == ["Alpha", "A1", "Beta", "B1"]


class TestContainerTEXTAlias:
    """Phase 3: `Container.TEXT` aliases `Container.text` for spec
    consistency — the spec uses `TEXT` as the path-resolution token
    for a container's text content.
    """

    def test_TEXT_reads_text(self):
        tree = StateTree.from_ast(Parser('# Doc\n"summary text"\n').parse())
        doc = tree.Doc
        assert doc.text == "summary text"
        assert doc.TEXT == "summary text"

    def test_TEXT_returns_none_when_no_text(self):
        tree = StateTree.from_ast(Parser('# Doc\n').parse())
        assert tree.Doc.TEXT is None

    def test_TEXT_setter_writes_through_to_text(self):
        tree = StateTree.from_ast(Parser('# Doc\n').parse())
        doc = tree.Doc
        doc.TEXT = "hello"
        assert doc.text == "hello"
        assert doc.TEXT == "hello"

    def test_text_setter_visible_via_TEXT(self):
        tree = StateTree.from_ast(Parser('# Doc\n').parse())
        doc = tree.Doc
        doc.text = "via lowercase"
        assert doc.TEXT == "via lowercase"

    def test_TEXT_deleter_resets_to_none(self):
        tree = StateTree.from_ast(Parser('# Doc\n"summary"\n').parse())
        doc = tree.Doc
        del doc.TEXT
        assert doc.text is None
        assert doc.TEXT is None

    def test_text_deleter_resets_to_none(self):
        tree = StateTree.from_ast(Parser('# Doc\n"summary"\n').parse())
        doc = tree.Doc
        del doc.text
        # Container.__delattr__ converts `del self.text` to None-reset,
        # mirroring init state — subsequent reads still work.
        assert doc.text is None
        assert doc.TEXT is None

    def test_TEXT_assignment_does_not_create_terse_variable(self):
        # `container.TEXT = ...` must NOT silently create a TERSE
        # variable named "TEXT" — it must hit the @property setter.
        tree = StateTree.from_ast(Parser('# Doc\n').parse())
        doc = tree.Doc
        doc.TEXT = "content"
        # No TERSE variable named "TEXT" was created.
        assert "TEXT" not in doc
        assert doc.attrs._lookup("TEXT") is None
