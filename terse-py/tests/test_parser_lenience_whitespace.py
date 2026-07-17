"""Whitespace-lenience regression tests around ``name(attrs)`` and ``)[tail]``.

Locks in two lenience rules the parser already honors as an extension of
the Iron rule's whitespace-normalization sanction:

- **Rule A** — Whitespace between the name and a following ``(attrs)`` is
  silently trimmed from the name. ``# Places (all cool)`` is a container
  named ``Places`` with a flag attribute ``all cool``, NOT a container
  whose name absorbed ``(all cool)``. Applies uniformly on container
  headers, object lines, and query lines. Multiple spaces and tabs are
  treated the same.
- **Rule B** — Whitespace between the closing ``)`` of an attribute list
  and a following directive tail ``[...]`` is optional. Canonical form
  keeps the single space; the parser also accepts the no-space form.

Emission stays canonical: ``Name(attrs)`` (no space) and, when a tail
survives serialization, ``Name(attrs) [TAIL]`` (single space).

Scope guard: the bare-name no-space form ``Places[TAIL]`` (no attrs) is
NOT covered by these rules — see ``TestScopeGuard`` below for the pinned
current behavior.
"""

from __future__ import annotations

import terse_py as terse
from terse_py.parser import Parser


def _parse(src: str):
    parser = Parser(src)
    doc = parser.parse()
    return doc, parser.diagnostics


def _diag_codes(diags) -> list[str]:
    return [d.code for d in diags]


def _roundtrip(src: str) -> str:
    return terse.dumps(terse.parse(src))


# ---------------------------------------------------------------------------
# Rule A — whitespace between name and `(attrs)`
# ---------------------------------------------------------------------------


class TestRuleA_ContainerHeader:
    def test_single_space_before_attrs(self):
        doc, diags = _parse("# Places (all cool)")
        assert _diag_codes(diags) == []
        c = doc.children[0]
        assert c.display_name == "Places"
        assert len(c.attributes) == 1
        assert c.attributes[0].display_name == "all cool"

    def test_tab_before_attrs(self):
        doc, diags = _parse("# Places\t(all cool)")
        assert _diag_codes(diags) == []
        c = doc.children[0]
        assert c.display_name == "Places"
        assert c.attributes[0].display_name == "all cool"

    def test_multi_space_before_attrs(self):
        doc, diags = _parse("# Places   (all cool)")
        assert _diag_codes(diags) == []
        c = doc.children[0]
        assert c.display_name == "Places"
        assert c.attributes[0].display_name == "all cool"

    def test_mixed_ws_before_attrs(self):
        doc, diags = _parse("# Places \t (all cool)")
        assert _diag_codes(diags) == []
        c = doc.children[0]
        assert c.display_name == "Places"
        assert c.attributes[0].display_name == "all cool"

    def test_canonical_emission(self):
        # ``Places(all cool)`` — no space between name and ``(``.
        assert _roundtrip("# Places (all cool)") == "# Places(all cool)"
        assert _roundtrip("# Places\t(all cool)") == "# Places(all cool)"
        assert _roundtrip("# Places   (all cool)") == "# Places(all cool)"


class TestRuleA_ObjectLine:
    def test_space_before_attrs(self):
        doc, diags = _parse(
            "# Chars\nKell (level: 5; class: fighter)"
        )
        assert _diag_codes(diags) == []
        obj = doc.children[0].children[0]
        assert obj.display_name == "Kell"
        # Two attributes captured — the leading whitespace before ``(``
        # did NOT eat the ``(`` into the name run.
        assert len(obj.attributes) == 2

    def test_tab_before_attrs(self):
        doc, diags = _parse(
            "# Chars\nsteel sword\t(good condition; damage: +1)"
        )
        assert _diag_codes(diags) == []
        obj = doc.children[0].children[0]
        assert obj.display_name == "steel sword"
        assert len(obj.attributes) == 2

    def test_canonical_emission(self):
        text = "# Chars\nKell (level: 5; class: fighter)"
        assert _roundtrip(text) == (
            '# Chars\nKell(level: 5; class: "fighter")'
        )


class TestRuleA_QueryLine:
    def test_query_space_before_attrs(self):
        # Query lines do not produce ContainerNode / ObjectNode entries,
        # so verify via the absence of diagnostics — no TERSE_QUERY_ERR,
        # no swallow of the `(` into the path segment.
        _, diags = _parse("? Foo * (open)")
        assert _diag_codes(diags) == []

    def test_query_tab_before_attrs(self):
        _, diags = _parse("? Foo *\t(open)")
        assert _diag_codes(diags) == []


class TestRuleA_NameInternalSpacesPreserved:
    """Internal whitespace inside a name run stays intact; only the run
    *between the name and the following ``(`` * is what Rule A trims."""

    def test_internal_space_before_attrs(self):
        doc, diags = _parse("# Cases\n## 4412 outage (open)")
        assert _diag_codes(diags) == []
        inner = doc.children[0].children[0]
        assert inner.display_name == "4412 outage"
        assert inner.attributes[0].display_name == "open"

    def test_internal_space_no_attrs(self):
        doc, diags = _parse("# 4412 outage")
        assert _diag_codes(diags) == []
        assert doc.children[0].display_name == "4412 outage"


# ---------------------------------------------------------------------------
# Rule B — no whitespace between `)` and `[tail]`
# ---------------------------------------------------------------------------


class TestRuleB_ContainerHeader:
    def test_no_space_before_tail(self):
        doc, diags = _parse("# Places(all cool)[WAS OldPlaces]")
        assert _diag_codes(diags) == []
        c = doc.children[0]
        assert c.display_name == "Places"
        assert c.attributes[0].display_name == "all cool"
        assert c.was_name == "OldPlaces"

    def test_canonical_tail_still_accepted(self):
        doc, diags = _parse("# Places(all cool) [WAS OldPlaces]")
        assert _diag_codes(diags) == []
        c = doc.children[0]
        assert c.was_name == "OldPlaces"

    def test_multi_segment_tail_no_space(self):
        doc, diags = _parse(
            "# Foo\n## Bar(x)[WAS Old; BEFORE Sibling]"
        )
        assert _diag_codes(diags) == []
        inner = doc.children[0].children[0]
        assert inner.was_name == "Old"


class TestRuleB_ObjectLine:
    def test_no_space_before_tail(self):
        doc, diags = _parse(
            "# Chars\nold map(torn; faded)[REMOVED]"
        )
        assert _diag_codes(diags) == []
        obj = doc.children[0].children[0]
        assert obj.display_name == "old map"
        assert obj.is_removed


class TestRuleB_QueryLine:
    def test_query_no_space_before_tail(self):
        _, diags = _parse("? Foo *(open)[MERGED]")
        assert _diag_codes(diags) == []

    def test_query_canonical_space_before_tail(self):
        _, diags = _parse("? Foo *(open) [MERGED]")
        assert _diag_codes(diags) == []


# ---------------------------------------------------------------------------
# Rules A + B combined
# ---------------------------------------------------------------------------


class TestCombinedAB:
    def test_container_header(self):
        doc, diags = _parse("# Places (all cool)[WAS OldPlaces]")
        assert _diag_codes(diags) == []
        c = doc.children[0]
        assert c.display_name == "Places"
        assert c.attributes[0].display_name == "all cool"
        assert c.was_name == "OldPlaces"

    def test_object_line(self):
        doc, diags = _parse(
            "# Chars\nold map (torn; faded)[REMOVED]"
        )
        assert _diag_codes(diags) == []
        obj = doc.children[0].children[0]
        assert obj.display_name == "old map"
        assert obj.is_removed


# ---------------------------------------------------------------------------
# Guardrails — cases the lenience must NOT disturb
# ---------------------------------------------------------------------------


class TestGuardrails_QuotedValueUnchanged:
    def test_quoted_string_value(self):
        # ``count: "5"`` — the trailing space before ``(`` on the header
        # line must not perturb value-quote handling on the attribute
        # line.
        doc, diags = _parse('# Notes (open)\nbag(count: "5")')
        assert _diag_codes(diags) == []
        c = doc.children[0]
        assert c.display_name == "Notes"
        obj = c.children[0]
        val = obj.attributes[0].value
        # ``count: "5"`` is a string, not the int 5 — quoting is
        # respected even after the header uses Rule-A whitespace.
        assert getattr(val, "value") == "5"
        assert type(val).__name__ == "StringValue"


class TestGuardrails_BareColonUnchanged:
    def test_ratio_bare_colon(self):
        # Bare ``:`` (no space) stays literal — Rule A/B trimming
        # doesn't reach inside the attribute list.
        doc, diags = _parse("# Notes\nratio (3:1)")
        assert _diag_codes(diags) == []
        obj = doc.children[0].children[0]
        assert obj.display_name == "ratio"
        assert obj.attributes[0].display_name == "3:1"


class TestGuardrails_ReferenceValueUnchanged:
    def test_ref_value_intact(self):
        doc, diags = _parse(
            "# Places\n## Resort\n"
            "# Chars\n## Kell (level: 5)\ncurrent location @Places.Resort"
        )
        assert _diag_codes(diags) == []
        obj = doc.children[1].children[0].children[0]
        assert obj.display_name == "current location"
        assert obj.reference is not None
        assert obj.reference.raw_path == "Places.Resort"


# ---------------------------------------------------------------------------
# Scope guard — the bare-name-no-space form is INTENTIONALLY unchanged.
# ---------------------------------------------------------------------------


class TestScopeGuard:
    """``# Places[WAS OldPlaces]`` (bare name, no attr list, no space) is
    excluded from the lenience rules — it is ambiguous with any future
    name-with-brackets syntax.

    Current behavior: the parser already accepts it (``[`` is a
    structural break character in the name run, so the tail attaches
    normally). This test pins the *current* behavior; the docs still
    call out that authors must not rely on it.
    """

    def test_current_behavior_pinned(self):
        doc, diags = _parse("# Places[WAS OldPlaces]")
        assert _diag_codes(diags) == []
        c = doc.children[0]
        assert c.display_name == "Places"
        assert c.was_name == "OldPlaces"
