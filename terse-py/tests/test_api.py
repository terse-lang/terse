"""End-to-end tests for the TERSE v2.1 API."""

import pytest
import tempfile
from pathlib import Path

import terse_py as terse


class TestParseAPI:
    """Test the high-level parse() function."""

    def test_basic_parse(self):
        tree = terse.parse("""
# Characters
## Kell(level: 5; class: "fighter")
health(hp: 25; max hp: 80; wounded)
current location @Places.Resort
""")
        kell = tree.Characters.Kell
        assert kell.level == 5
        assert kell.health.hp == 25
        assert kell.health.max_hp == 80
        assert "wounded" in kell.health

    def test_parse_empty(self):
        tree = terse.parse("")
        assert len(tree.roots) == 0

    def test_parse_comments_only(self):
        tree = terse.parse("// Just a comment\n// Another one")
        assert len(tree.roots) == 0

    def test_parse_complex(self):
        tree = terse.parse("""
# Characters
## Kell Strongman(level: 5; class: "fighter"; alignment: "good")
health(hp: 25; max hp: 80; wounded; poisoned)
current location @Places.Resort
### Equipment
sword(attack bonus: +3; enchanted; two-handed)
shield(defense: +1)
armor plate
### Mind
current thought(urgency: "high")
#### Memories(confused)
childhood memory
recent events
""")
        kell = tree.Characters.Kell_Strongman
        assert kell.level == 5
        assert kell.Equipment.sword.attack_bonus == 3
        assert "enchanted" in kell.Equipment.sword
        assert kell.Mind.Memories.has_flag("confused")

    def test_parse_study_data(self):
        tree = terse.parse("""
# Experiments
## Subject S042(condition: "control"; session: 3; consented: true)
performance(correct: 47; incorrect: 3; accuracy: 0.94)
""")
        subj = tree.Experiments.Subject_S042
        assert subj.session == 3
        assert subj.consented is True
        perf = subj.performance
        assert perf.correct == 47
        assert perf.accuracy == pytest.approx(0.94)


class TestMutationAPI:
    """Test mutations through the API."""

    def test_modify_identifier(self):
        tree = terse.parse("# C\n## K\nhealth(hp: 25)")
        tree.C.K.health.hp = 50
        assert tree.C.K.health.hp == 50

    def test_add_remove_flags(self):
        tree = terse.parse("# C\n## K\nstatus(wounded; poisoned)")
        status = tree.C.K.status
        assert status.has_flag("wounded")
        status.remove_flag("wounded")
        assert not status.has_flag("wounded")
        status.add_flag("healing")
        assert status.has_flag("healing")

    def test_add_child(self):
        tree = terse.parse("# C\n## K")
        kell = tree.C.K
        new_obj = terse.Object(display_name="potion", normalized_name="potion")
        new_obj.set_identifier("charges", 3)
        kell.add_child(new_obj)
        assert kell.potion.charges == 3


class TestQueryAPI:
    """Test the query() function."""

    def test_query_root(self):
        tree = terse.parse("# A\n# B\n# C")
        results = terse.query(tree, "*")
        assert len(results) == 3

    def test_query_path(self):
        tree = terse.parse("# Characters\n## Kell\nhealth(hp: 25)")
        results = terse.query(tree, "Characters.Kell")
        assert len(results) == 1
        assert results[0].display_name == "Kell"

    def test_query_wildcard(self):
        tree = terse.parse("# Characters\n## Kell\n## Anya\n## Bryn")
        results = terse.query(tree, "Characters.*")
        assert len(results) == 3

    def test_query_deep_path(self):
        tree = terse.parse("# C\n## K\nhealth(hp: 25)")
        results = terse.query(tree, "C.K.health")
        assert len(results) == 1
        assert results[0].display_name == "health"

    def test_query_nonexistent(self):
        tree = terse.parse("# A")
        results = terse.query(tree, "B")
        assert len(results) == 0


class TestSerializationAPI:
    """Test dumps() serialization."""

    def test_simple_roundtrip_structure(self):
        source = "# Characters\n## Kell(level: 5)\nhealth(hp: 25; wounded)"
        tree = terse.parse(source)
        output = terse.dumps(tree)
        assert "# Characters" in output
        assert "Kell" in output
        assert "level: 5" in output
        assert "health" in output
        assert "hp: 25" in output

    def test_dump_to_file(self):
        tree = terse.parse("# Test\n## Item(value: 42)")
        with tempfile.NamedTemporaryFile(mode='w', suffix='.terse', delete=False) as f:
            path = f.name
        terse.dump(tree, path)
        loaded = terse.load(path)
        assert loaded.Test.Item.value == 42
        Path(path).unlink()

    def test_load_strips_utf8_bom(self, tmp_path):
        """Files saved with a UTF-8 BOM (Notepad, some VS Code configs)
        must load cleanly without the BOM bytes leaking into the first
        container's display name. Without ``utf-8-sig`` decoding the
        BOM ``\\ufeff`` would prefix the first byte of the file, which
        for ``# Scores`` produces a corrupt container name.
        """
        path = tmp_path / "bom.terse"
        # Raw BOM bytes (EF BB BF) followed by valid TERSE source.
        path.write_bytes(b"\xef\xbb\xbf# Scores\nJoe(x: 1)\n")
        tree = terse.load(str(path))
        roots = [r.display_name for r in tree.roots]
        assert "Scores" in roots, (
            f"BOM leaked into container name; got roots {roots}"
        )
        # And the inner state survived intact.
        assert tree.Scores.Joe.x == 1

    def test_dump_uses_atomic_write(self, tmp_path, monkeypatch):
        """``api.dump`` must go through os.replace for crash safety."""
        import os as _os
        from terse_py import _atomic as _atomic_mod

        target = tmp_path / "out.terse"
        tree = terse.parse("# Test\n## Item(value: 42)")

        replace_calls: list[tuple[str, str]] = []
        real_replace = _os.replace

        def spy_replace(src, dst):
            replace_calls.append((str(src), str(dst)))
            return real_replace(src, dst)

        monkeypatch.setattr(_atomic_mod.os, "replace", spy_replace)
        terse.dump(tree, target)
        assert replace_calls, "expected os.replace to be called for atomic write"
        assert replace_calls[-1][1] == str(target)


class TestValidateAPI:
    """Test the validate() function."""

    def test_valid_document(self):
        diagnostics = terse.validate("# Characters\n## Kell(level: 5)")
        errors = [d for d in diagnostics if d.severity == "error"]
        assert len(errors) == 0

    def test_duplicate_same_display_object_is_silent_merge(self):
        # Spec 05 §2a Resolution: same-display object duplicates merge
        # (attrs last-write-wins). No error is raised.
        diagnostics = terse.validate("# Inventory\nsword(damage: 10)\nsword(damage: 20)")
        errors = [d for d in diagnostics if d.severity == "error"]
        assert errors == []


class TestNormalizeName:
    """Test normalize_name utility."""

    def test_basic(self):
        assert terse.normalize_name("max hp") == "max_hp"
        assert terse.normalize_name("O'Brien") == "OBrien"
        assert terse.normalize_name("2024 test") == "_2024_test"


class TestPhase1V21Smoke:
    """Smoke checks for the seven Phase 1 required changes (v2.1 drift fixes).

    Phase 3 will replace these with the comprehensive conformance suite;
    these locks just guard against regression of the seven items called
    out in the Phase 1 brief.
    """

    def test_state_with_dollar_brace_now_parses(self):
        """v2.1.2: ${...} reservation withdrawn — state files containing the
        literal text now parse without raising. This guards against
        accidental re-introduction of the rejection."""
        diags = terse.validate('# C\n## Foo(name: "${var}")')
        assert not any(d.code == "TERSE022" for d in diags)

    def test_mid_path_depth_bound_rejected(self):
        """v2.5 D3.1: `#`/`##` in a query path is now a hard TERSE037
        error at any position — the sugar retired in favor of the
        `[DEPTH n]` tail directive. The legacy 'trailing-only' rule
        (TERSE007) folded into TERSE037's scope.
        """
        diags = terse.validate("# C\n? Places.##.Bucket")
        assert any(d.code == "TERSE037" and d.severity == "error" for d in diags)

    def test_decl_level_marker_rejected_terse012(self):
        """v2.1: '## ?' (DepthMarker WS '?') placement form is removed."""
        diags = terse.validate("# C\n## ? Foo.*")
        assert any(d.code == "TERSE012" and d.severity == "error" for d in diags)

    def test_in_place_literal_prefix_stripped(self):
        """v2.1 §7a *In-Place Context Stripping*: literal-named prefix
        of the query path is stripped at placement; the matched node and
        its subtree land directly under the enclosing container.
        """
        src = (
            "# Places\n"
            "## Resort\n"
            "beautiful\n"
            "\n"
            "# My Resort\n"
            "? Places.Resort\n"
        )
        tree = terse.parse(src)
        # `Places` is the literal prefix and is stripped; `Resort` is the
        # tail and lands as a child of `My Resort`.
        my_resort = tree.My_Resort
        assert my_resort.get_child("Resort") is not None
        # The original `Places.Resort` is unaffected.
        assert tree.Places.get_child("Resort") is not None


# ---------------------------------------------------------------------------
# Phase 1.5 — query-expression rejection guards
# ---------------------------------------------------------------------------

_PHASE15_TREE_SRC = (
    "# Characters\n"
    "## Hero(level: 5)\n"
    "partner @Characters.Sidekick\n"
    "## Sidekick(level: 3)\n"
    "\n"
    "# Items\n"
    "## sword(damage: 40)\n"
    "## shield(damage: 5)\n"
    "\n"
    "# Places\n"
    "## Resort\n"
    "beautiful\n"
    "\n"
    "# Reports\n"
    "## R001(status: \"open\")\n"
    "\n"
    "# World\n"
    "## Region(name: \"north\")\n"
    "\n"
    "# Events\n"
    "## E001(year: 2023; when: 04/01/2023)\n"
    "\n"
    "# C\n"
    "## Foo(name: \"var\"; status: \"active\")\n"
    "## Bar(name: \"other\"; status: \"inactive\")\n"
    "### Inner\n"
)


@pytest.fixture
def phase15_tree():
    return terse.parse(_PHASE15_TREE_SRC)


class TestPhase15QueryPositive:
    """Positive-path regression guards: legitimate v2.1 query forms must continue to parse and execute.

    These tests lock the legitimate forms BEFORE adding rejection logic so
    over-restriction surfaces as a regression. Each test calls
    ``api.query`` and asserts (a) it does not raise and (b) where the
    behavior is well-defined, returns the expected number of matches.
    """

    def test_query_bare_question_returns_state(self, phase15_tree):
        # Bare '?' = entire state (all roots).
        results = terse.query(phase15_tree, "?")
        assert isinstance(results, list)
        # All eight root containers from the fixture.
        names = {r.display_name for r in results}
        assert {"Characters", "Items", "Places", "Reports", "World",
                "Events", "C"}.issubset(names)

    def test_query_wildcard_at_root(self, phase15_tree):
        # '? *' = all roots (same as bare '?').
        results = terse.query(phase15_tree, "? *")
        assert isinstance(results, list)
        assert len(results) >= 7

    def test_query_named_path(self, phase15_tree):
        results = terse.query(phase15_tree, "? C.Foo")
        assert len(results) == 1
        assert results[0].display_name == "Foo"

    def test_query_path_wildcard_then_name(self, phase15_tree):
        # Mid-path wildcard: each child of C, then named segment.
        # No descendant named "Inner" under Foo, but Inner exists under Bar.
        results = terse.query(phase15_tree, "? C.*.Inner")
        assert isinstance(results, list)
        assert len(results) == 1
        assert results[0].display_name == "Inner"

    def test_query_trailing_depth_one(self, phase15_tree):
        # Phase 1.7: '? C.#' = C plus its 1-level descendants.
        # Fixture: C contains Foo, Bar; Bar contains Inner.
        # Depth 1 from C → C, Foo, Bar (Inner is at depth 2 → excluded).
        results = terse.query(phase15_tree, "? C [DEPTH 1]")
        names = [r.display_name for r in results]
        assert "C" in names
        assert "Foo" in names
        assert "Bar" in names
        assert "Inner" not in names

    def test_query_trailing_depth_two(self, phase15_tree):
        # v2.5: '? C [DEPTH 2]' = C plus 2-level descendants.
        # Fixture: C → Foo, Bar → Inner. Depth 2 includes Inner.
        results = terse.query(phase15_tree, "? C [DEPTH 2]")
        names = [r.display_name for r in results]
        assert "C" in names
        assert "Foo" in names
        assert "Bar" in names
        assert "Inner" in names

    def test_query_where_named_value_string(self, phase15_tree):
        # v2.5: WHERE lives in the [...] tail. Foo.name == "var", Bar.name == "other".
        results = terse.query(phase15_tree, '? C.* [WHERE name == "var"]')
        names = [r.display_name for r in results]
        assert names == ["Foo"]

    def test_query_where_its_indexer(self, phase15_tree):
        # v2.5: Its["..."] indexer form filters by attribute.
        results = terse.query(phase15_tree, '? C.* [WHERE Its["status"] == "active"]')
        names = [r.display_name for r in results]
        assert names == ["Foo"]

    def test_query_references_directive(self, phase15_tree):
        # v2.5: REFERENCES expands @-targets. Hero has child object
        # 'partner @Characters.Sidekick' so Sidekick is appended.
        results = terse.query(phase15_tree, "? Characters.Hero [REFERENCES]")
        names = [r.display_name for r in results]
        assert "Hero" in names
        assert "Sidekick" in names

    def test_query_containers_directive(self, phase15_tree):
        # v2.5: CONTAINERS keeps only Container nodes.
        # World.Region is a Container; no Object children in fixture.
        results = terse.query(phase15_tree, "? World.* [CONTAINERS]")
        names = [r.display_name for r in results]
        assert "Region" in names
        # All results must be Containers.
        from terse_py.state import Container
        assert all(isinstance(r, Container) for r in results)

    def test_query_when_temporal(self, phase15_tree):
        # v2.5: WHEN(2023) matches any datetime attribute in 2023.
        # E001 has when: 04/01/2023.
        results = terse.query(phase15_tree, "? Events.* [WHEN 2023]")
        names = [r.display_name for r in results]
        assert "E001" in names


class TestPhase15QueryRejection:
    """Negative-path rejection guards: v2.1-reserved forms must error with the right code."""

    def test_query_iterator_named_terse022(self, phase15_tree):
        # '?Name' iterator path segment is reserved for projection.
        with pytest.raises(terse.TerseError) as ei:
            terse.query(phase15_tree, "? Reports.?Id.*")
        assert ei.value.code == "TERSE022"

    def test_query_iterator_bare_terse022(self, phase15_tree):
        """v2.5 D3.1: ``.#`` retired; use ``[DEPTH n]`` alongside the
        reserved iterator segment."""
        with pytest.raises(terse.TerseError) as ei:
            terse.query(phase15_tree, "? Reports.? [DEPTH 1]")
        assert ei.value.code == "TERSE022"

    def test_query_mid_path_depth_one_terse037(self, phase15_tree):
        """v2.5 D3.1: legacy ``.#`` in a query path fires TERSE037 (was
        TERSE007 pre-2.5). Migration message points at ``[DEPTH n]``."""
        with pytest.raises(terse.TerseError) as ei:
            terse.query(phase15_tree, "? Places.#.Foo")
        assert ei.value.code == "TERSE037"

    def test_query_mid_path_depth_two_terse037(self, phase15_tree):
        with pytest.raises(terse.TerseError) as ei:
            terse.query(phase15_tree, "? Places.##.Bucket")
        assert ei.value.code == "TERSE037"

    def test_query_fuzzy_directive_terse023(self, phase15_tree):
        """v2.5 D1.3 + D3.2: FUZZY inside the tail is TERSE023."""
        with pytest.raises(terse.TerseError) as ei:
            terse.query(phase15_tree, "? Items.* [FUZZY term1]")
        assert ei.value.code == "TERSE023"

    def test_query_linq_directive_terse023(self, phase15_tree):
        with pytest.raises(terse.TerseError) as ei:
            terse.query(phase15_tree, "? Items.* [LINQ expr]")
        assert ei.value.code == "TERSE023"

    def test_query_autonumber_directive_terse023(self, phase15_tree):
        with pytest.raises(terse.TerseError) as ei:
            terse.query(phase15_tree, "? Items.* [AUTONUMBER]")
        assert ei.value.code == "TERSE023"

    def test_query_more_directive_terse023(self, phase15_tree):
        with pytest.raises(terse.TerseError) as ei:
            terse.query(phase15_tree, "? Items.* [MORE]")
        assert ei.value.code == "TERSE023"
