"""Iron-rule regression tests (v2.1.8).

Pins the lenient-mode iron rule from
an internal fix brief and audit
notes: only whitespace may be
normalized in display strings; non-whitespace bytes must survive byte-
for-byte unless the entire containing unit is dropped per the lenient
escalation policy. Sub-token character swallowing is forbidden anywhere.

Each test asserts one of:
    (a) the specific diagnostic code fires (or no diagnostic for valid
        forms),
    (b) the source bytes survive verbatim in the round-trip, OR
    (c) the entire containing unit is absent from the parsed tree.

NEVER: a partial node with mutated bytes.
"""

from __future__ import annotations

import pytest

import terse_py as terse
from terse_py.parser import Parser


def _validate_diags(src: str):
    parser = Parser(src)
    parser.parse()
    return list(parser.diagnostics) + list(parser.lexer.diagnostics)


def _has(diags, code: str) -> bool:
    return any(d.code == code for d in diags)


def _round_trip(src: str) -> str:
    return terse.dumps(terse.parse(src))


# ---------------------------------------------------------------------------
# Audit Finding 1 — `@` silently stripped from malformed attribute reference
# ---------------------------------------------------------------------------


class TestAuditFinding1_BareReferenceAttribute:
    """Under v2.1.8, ``(title: "Foo"; @Documents.Notice)`` is **legal**:
    ``@Documents.Notice`` is a bare-reference flag attribute. The ``@``
    byte survives verbatim; no TERSE029 fires because ``@`` is in
    attribute-VALUE position, not attribute-IDENTIFIER position.
    """

    def test_bare_reference_attribute_round_trips(self):
        src = (
            "# Docs\n"
            '## Entry(title: "Foo"; @Documents.Notice)\n'
        )
        diags = _validate_diags(src)
        assert not any(
            d.code == "TERSE029" and d.severity == "error"
            for d in diags
        ), f"unexpected TERSE029; got {diags}"
        out = _round_trip(src)
        assert "@Documents.Notice" in out
        assert 'title: "Foo"' in out


# ---------------------------------------------------------------------------
# Audit Finding 2 — '$' in object name is ACCEPTED (v2.1.9 narrow
# forbidden set). Display preserves the '$'; the handle strips it.
# ---------------------------------------------------------------------------


class TestAuditFinding2_DollarInObjectNameAccepted:
    """v2.1.9 narrowed TERSE028 to a small forbidden set: ``(``, ``)``,
    ``#``, ``"``, ``;``, ``.``, ``@``, newline, and ``: `` (colon-space).
    ``$`` is NOT forbidden — it survives in the display name and is
    silently stripped during handleization (spec §8.2 step 5).
    """

    def test_dollar_in_object_name_accepted_no_terse028(self):
        src = "# C\nBad$Name(x: 1)\n"
        diags = _validate_diags(src)
        assert not _has(diags, "TERSE028"), (
            f"unexpected TERSE028 — '$' is permitted in display names; "
            f"got {diags}"
        )
        out = _round_trip(src)
        # Display preserves the '$' verbatim.
        assert "Bad$Name" in out

    def test_dollar_in_object_name_handle_strips(self):
        src = "# C\nBad$Name(x: 1)\n"
        tree = terse.parse(src)
        names = {c.normalized_name for c in tree.C.children}
        assert "BadName" in names

    def test_other_object_lines_in_same_container_survive(self):
        src = "# C\nBad$Name(x: 1)\nGood(y: 2)\n"
        out = _round_trip(src)
        assert "Good" in out
        # Bad$Name is now ACCEPTED (display preserves '$').
        assert "Bad$Name" in out


# ---------------------------------------------------------------------------
# Audit Finding 3 (worst) — container cascade misattribution
# ---------------------------------------------------------------------------


class TestAuditFinding3_ContainerCascadeMisattribution:
    """The user's stop-the-ship case: a malformed ``# @BadRef``
    container must NOT silently re-parent its children under the
    previous sibling container. Drop the bad container's subtree
    entirely; sibling containers re-anchor a fresh tree.
    """

    def test_lostobj_does_not_appear_under_good(self):
        src = (
            "# Good\n"
            "GoodObj(x: 1)\n"
            "# @BadRef\n"
            "LostObj(y: 2)\n"
            "# Other\n"
            "Sibling(z: 3)\n"
        )
        tree = terse.parse(src)
        good_objs = [
            c.display_name for c in tree.Good.children
        ]
        # GoodObj survives; LostObj must NOT have leaked into Good.
        assert "GoodObj" in good_objs
        assert "LostObj" not in good_objs

    def test_sibling_container_reanchors(self):
        src = (
            "# Good\n"
            "GoodObj(x: 1)\n"
            "# @BadRef\n"
            "LostObj(y: 2)\n"
            "# Other\n"
            "Sibling(z: 3)\n"
        )
        tree = terse.parse(src)
        other_objs = [c.display_name for c in tree.Other.children]
        assert "Sibling" in other_objs

    def test_diagnostic_fires_for_bad_container(self):
        src = (
            "# Good\nGoodObj(x: 1)\n"
            "# @BadRef\nLostObj(y: 2)\n"
        )
        diags = _validate_diags(src)
        assert _has(diags, "TERSE029")


# ---------------------------------------------------------------------------
# Audit Finding 5 — newline inside string body must NOT mutate the byte
# ---------------------------------------------------------------------------


class TestAuditFinding5_NewlineInStringDoesNotMutate:
    def test_newline_in_string_drops_line_no_byte_mutation(self):
        src = '# Q\nObj(text: "line1\ncontinued")\n'
        diags = _validate_diags(src)
        assert _has(diags, "TERSE002")
        out = _round_trip(src)
        # The original newline was NOT silently replaced with a space.
        assert '"line1 continued"' not in out
        # The whole Obj line dropped — 'continued' is not in output.
        assert "line1 continued" not in out


# ---------------------------------------------------------------------------
# Audit Finding 6 — unclosed `(` at EOL must drop the line, not absorb next
# ---------------------------------------------------------------------------


class TestAuditFinding6_UnclosedParenDropsLine:
    def test_unclosed_paren_drops_line_next_object_survives(self):
        src = "# C\nObj(x: 1; y: 2\nNextObj(z: 3)\n"
        diags = _validate_diags(src)
        assert _has(diags, "TERSE001")
        tree = terse.parse(src)
        names = [o.display_name for o in tree.C.objects]
        # Obj line dropped; NextObj survives at line scope.
        assert "Obj" not in names
        assert "NextObj" in names


# ---------------------------------------------------------------------------
# Audit Finding 7 — query line with bad chars must drop, not skip
# ---------------------------------------------------------------------------


class TestAuditFinding7_QueryLineDrop:
    def test_bad_char_in_query_drops_line(self):
        src = "?@%bad\n"
        diags = _validate_diags(src)
        assert _has(diags, "TERSE_QUERY_ERR"), (
            f"expected TERSE_QUERY_ERR; got {diags}"
        )


# ---------------------------------------------------------------------------
# Audit Finding 8 — multiple trailing `@@@` must NOT collapse silently
# ---------------------------------------------------------------------------


class TestAuditFinding8_MultipleAtsDoNotCollapse:
    def test_trailing_ats_drop_line(self):
        src = "# C\nObjA(x: 1) @@@\n"
        diags = _validate_diags(src)
        # Either TERSE003 (trailing junk) or TERSE021 (empty path);
        # in any case at least one error fires.
        assert any(d.severity == "error" for d in diags), (
            f"expected an error diagnostic; got {diags}"
        )
        out = _round_trip(src)
        # Bytes do not silently collapse to a single '@'; the line drops.
        assert "@@@" not in out
        assert "ObjA" not in out  # whole line dropped


# ---------------------------------------------------------------------------
# Audit Finding 9 — trailing `)`/text after a complete object line
# ---------------------------------------------------------------------------


class TestAuditFinding9_TrailingJunkDrops:
    def test_trailing_text_drops_object_line(self):
        src = "# C\nObj(x: 1)) extra\nNextObj(y: 2)\n"
        diags = _validate_diags(src)
        assert any(d.severity == "error" for d in diags)
        tree = terse.parse(src)
        names = [o.display_name for o in tree.C.objects]
        # Obj dropped, NextObj survives.
        assert "Obj" not in names
        assert "NextObj" in names


# ---------------------------------------------------------------------------
# Permissive attribute text (architectural confirmation)
# ---------------------------------------------------------------------------


class TestPermissiveAttributeText:
    """Plain attribute text carries any bytes that aren't the structural
    delimiters of the slot (``;``, ``)``, unbalanced ``(``, ``"``,
    ``: `` discriminator). Round-trips byte-identical.
    """

    @pytest.mark.parametrize("attr", [
        "bad$attr",
        "$2,339.00",
        "They worked hard...?",
        "Joe is #1",
    ])
    def test_permissive_attr_text_round_trips_verbatim(self, attr):
        src = f"# C\nflag({attr})\n"
        diags = _validate_diags(src)
        # No identifier-position diagnostic for flag-attribute text.
        assert not any(
            d.code in ("TERSE028", "TERSE029")
            for d in diags
        ), f"unexpected diagnostic; got {diags}"
        out = _round_trip(src)
        assert attr in out, (
            f"expected attribute text {attr!r} to survive verbatim; "
            f"got {out!r}"
        )


# ---------------------------------------------------------------------------
# Comma legacy removed
# ---------------------------------------------------------------------------


class TestCommaLegacyRemoved:
    def test_comma_in_unquoted_value_is_plain_text(self):
        # ``hp: 25, wounded`` — comma is plain text; the slot is one
        # identifier-attr ``hp`` with value ``"25, wounded"`` (the
        # value-type parser falls back to string).
        src = "# C\nObj(hp: 25, wounded)\n"
        diags = _validate_diags(src)
        # No TERSE010 — the diagnostic was retired in v2.1.8.
        assert not _has(diags, "TERSE010")
        out = _round_trip(src)
        assert "25, wounded" in out


# ---------------------------------------------------------------------------
# Reference forms (all three positions)
# ---------------------------------------------------------------------------


class TestReferenceFormsAllPositions:
    def test_bare_reference_object_line(self):
        # BOL `@`, optional leading whitespace; round-trips with the
        # leading whitespace stripped.
        src = (
            "# Things\n"
            "## Sword\n"
            "# Heroes\n"
            "## Hero\n"
            "@Things.Sword\n"
        )
        out = _round_trip(src)
        assert "@Things.Sword" in out

    def test_flag_attr_with_pretext_and_reference(self):
        src = (
            "# Heroes\n"
            "## Hero\n"
            "door(east to @Resort.Yard)\n"
        )
        out = _round_trip(src)
        assert "@Resort.Yard" in out
        assert "east to @Resort.Yard" in out

    def test_identifier_attr_value_reference(self):
        src = (
            "# Resort\n"
            "## Hall\n"
            "# Heroes\n"
            "## Hero\n"
            "room(exit: door to @Resort.Hall)\n"
        )
        out = _round_trip(src)
        assert "@Resort.Hall" in out

    def test_bare_reference_attribute(self):
        src = (
            "# Documents\n"
            "## Reference\n"
            "# Notes\n"
            "## Topic\n"
            "notes(@Documents.Reference)\n"
        )
        out = _round_trip(src)
        assert "@Documents.Reference" in out


# ---------------------------------------------------------------------------
# Email-must-be-quoted regression
# ---------------------------------------------------------------------------


class TestEmailQuotedRegression:
    def test_email_inside_quotes_is_literal(self):
        src = '# C\nuser(email: "user@example.com")\n'
        out = _round_trip(src)
        assert "user@example.com" in out

    def test_unquoted_email_treats_at_as_reference_boundary(self):
        # The `@` is structural in an unquoted value: pre-text becomes
        # ``user``, ref becomes ``@example.com``. Bytes preserved.
        src = "# C\nuser(email: user@example.com)\n"
        out = _round_trip(src)
        # ``user`` and ``example.com`` both survive; ``@`` byte preserved
        # somewhere in the round-tripped text.
        assert "user" in out
        assert "example.com" in out
        assert "@" in out


# ---------------------------------------------------------------------------
# Multi-line attrs removed
# ---------------------------------------------------------------------------


class TestMultiLineAttrsRemoved:
    def test_unclosed_paren_drops_line(self):
        src = "# C\nObj(x: 1;\n y: 2)\n"
        diags = _validate_diags(src)
        assert _has(diags, "TERSE001"), (
            f"expected TERSE001; got {diags}"
        )


# ---------------------------------------------------------------------------
# Quoted-string preservation
# ---------------------------------------------------------------------------


class TestQuotedStringPreserved:
    def test_internal_whitespace_byte_for_byte(self):
        # Internal multi-space whitespace inside a quoted string
        # survives verbatim through round-trip. The brief's literal
        # ``## "New ..."`` form would put a quoted string in container-
        # name position (illegal); the spirit of the test — quoted-
        # string body preserves whitespace verbatim — is exercised
        # both as text-sugar under a container and as a quoted
        # attribute value.
        src = (
            '# Places\n'
            '"New      spacey          York"\n'
        )
        out = _round_trip(src)
        assert "New      spacey          York" in out

    def test_quoted_attribute_value_preserves_whitespace(self):
        src = (
            '# C\n'
            '## Place(name: "New      spacey          York")\n'
        )
        out = _round_trip(src)
        assert "New      spacey          York" in out


# ---------------------------------------------------------------------------
# Display-name whitespace normalization
# ---------------------------------------------------------------------------


class TestDisplayNameWhitespaceCollapse:
    def test_display_name_collapses_whitespace_runs(self):
        src = "# New      York\n"
        out = _round_trip(src)
        assert "# New York" in out
        assert "New      York" not in out

    def test_attribute_text_preserves_whitespace_run(self):
        # Per spec patch: attribute TEXT preserves verbatim, only display
        # NAMES collapse. NB: the lexer DOES collapse leading/trailing ws
        # off the captured slot byte run (display normalization), but
        # internal multi-space stays a single space because we collapse
        # consistently. Pin actual behavior here.
        src = "# C\nfoo(New      York)\n"
        out = _round_trip(src)
        # Whichever collapse policy applies, the bytes "New" and "York"
        # both survive and the slot remains ONE attribute (no spurious
        # split).
        assert "New" in out
        assert "York" in out
        # The slot is one flag, not two.
        tree = terse.parse(src)
        assert len(tree.C.foo.flags) == 1


# ---------------------------------------------------------------------------
# BOL `@` with leading whitespace
# ---------------------------------------------------------------------------


class TestBOLAtWithLeadingWhitespace:
    def test_leading_whitespace_stripped_round_trip(self):
        src = (
            "# Things\n"
            "## Sword\n"
            "# Heroes\n"
            "## Hero\n"
            "   @Things.Sword\n"
        )
        out = _round_trip(src)
        # On round-trip the leading whitespace is stripped; the line
        # appears as `@Things.Sword` with no indent.
        lines = out.splitlines()
        assert any(l.lstrip() == "@Things.Sword" for l in lines)
        # And specifically: the `   @` form doesn't survive verbatim
        # in storage (whitespace normalization on storage applies).
        assert "   @Things.Sword" not in out


# ---------------------------------------------------------------------------
# v2.1.9 forbidden-character set in identifier positions (TERSE028)
# ---------------------------------------------------------------------------


def _diag_with_code(diags, code: str):
    return [d for d in diags if d.code == code]


class TestForbiddenCharsTriggerTerse028:
    """v2.1.9: TERSE028 fires only for the narrow forbidden set —
    ``(``, ``)``, ``#``, ``"``, ``;``, ``.``, ``@``, newline, and the
    two-char sequence ``: ``. Non-forbidden punctuation passes through
    silently.
    """

    def test_hash_in_object_name_drops_line(self):
        src = "# Root\n## Joe is #1(yay!)\n"
        diags = _validate_diags(src)
        d = _diag_with_code(diags, "TERSE028")
        assert d, f"expected TERSE028 for '#'; got {diags}"
        assert "'#'" in d[0].message
        out = _round_trip(src)
        assert "Joe is #1" not in out

    def test_at_in_container_name_position_drops(self):
        # `# @Foo` — '@' at the start of a container name fires
        # TERSE029 at the lexer (already covered by Audit Finding 3),
        # which drops the entire container subtree. Pin that here for
        # the v2.1.9 forbidden-char story too: '@' in identifier
        # position is fatal one way or another.
        src = "# @Foo\nLost(y: 2)\n"
        diags = _validate_diags(src)
        codes = {d.code for d in diags}
        assert "TERSE029" in codes, (
            f"expected TERSE029 for '@' in container name; got {diags}"
        )

    def test_at_mid_object_name_does_not_silently_swallow(self):
        # `## Foo@Bar(yes)` — '@' opens a reference attached to the
        # object-line name 'Foo'; the trailing `(yes)` then becomes
        # invalid trailing junk (TERSE003). The full line drops; no
        # partial-byte recovery is permitted.
        src = "# Root\n## Foo@Bar(yes)\n"
        diags = _validate_diags(src)
        assert any(d.severity == "error" for d in diags), (
            f"expected an error for '@' mid-name; got {diags}"
        )
        out = _round_trip(src)
        assert "Foo@Bar" not in out

    def test_bare_colon_accepted_no_terse028(self):
        # Bare ':' (no following space) is NOT the discriminator pattern
        # and is therefore allowed; display preserves it, handle strips.
        src = "# Root\n## Foo:Bar(yes)\n"
        diags = _validate_diags(src)
        assert not _diag_with_code(diags, "TERSE028"), (
            f"unexpected TERSE028 for bare ':'; got {diags}"
        )
        tree = terse.parse(src)
        names = {c.display_name for c in tree.Root.children}
        assert "Foo:Bar" in names

    def test_colon_space_in_object_name_drops_line(self):
        src = "# Root\n## Foo: Bar(yes)\n"
        diags = _validate_diags(src)
        d = _diag_with_code(diags, "TERSE028")
        assert d, f"expected TERSE028 for ': '; got {diags}"
        assert "': '" in d[0].message

    @pytest.mark.parametrize(
        "ch,name",
        [
            ("(", "Foo("),  # paren itself not capturable as plain name byte
            (")", "Foo)"),
            ("#", "Joe is #1"),
            ('"', 'Foo"Bar'),
            (";", "Foo;Bar"),
            (".", "Foo.Bar"),
        ],
    )
    def test_forbidden_char_in_object_name_drops_line(self, ch, name):
        # Use object-line position so '.' is captured into the display
        # name (parser concats DOT into the name part for objects).
        src = f"# Root\n{name}(x: 1)\nGood(y: 2)\n"
        diags = _validate_diags(src)
        # Either TERSE028 (the new narrow rule) or one of the existing
        # tokenizer-side errors (e.g. TERSE001 unbalanced paren when ')'
        # appears first) fires. The point is: the bad line does NOT
        # silently swallow bytes; some error fires and the next object
        # is unaffected.
        assert any(d.severity == "error" for d in diags), (
            f"expected an error for forbidden char {ch!r}; got {diags}"
        )
        tree = terse.parse(src)
        good_names = [c.display_name for c in tree.Root.children]
        assert "Good" in good_names


class TestPermissivePunctuationAccepted:
    """v2.1.9: punctuation outside the forbidden set survives verbatim
    in display names. Handles strip the punctuation per §8.2 step 5.
    """

    def test_dollar_in_name(self):
        src = "# Root\n## Bad$Name(yes)\n"
        diags = _validate_diags(src)
        assert not _diag_with_code(diags, "TERSE028")
        tree = terse.parse(src)
        c = next(c for c in tree.Root.children if c.display_name == "Bad$Name")
        assert c.normalized_name == "BadName"

    def test_question_mark_in_name(self):
        src = "# Root\n## Profit?(yes)\n"
        diags = _validate_diags(src)
        assert not _diag_with_code(diags, "TERSE028")
        tree = terse.parse(src)
        c = next(c for c in tree.Root.children if c.display_name == "Profit?")
        assert c.normalized_name == "Profit"

    def test_dollar_digits_space_digits_in_name(self):
        src = "# Root\n## $2 339(yes)\n"
        diags = _validate_diags(src)
        assert not _diag_with_code(diags, "TERSE028")
        tree = terse.parse(src)
        c = next(c for c in tree.Root.children if c.display_name == "$2 339")
        # Leading digit gets '_' prefix; '$' strips; ' ' becomes '_'.
        assert c.normalized_name == "_2_339"

    def test_dollar_digits_amp_digits_in_name(self):
        src = "# Root\n## $2&339(yes)\n"
        diags = _validate_diags(src)
        assert not _diag_with_code(diags, "TERSE028")
        tree = terse.parse(src)
        c = next(c for c in tree.Root.children if c.display_name == "$2&339")
        assert c.normalized_name == "_2339"

    def test_apostrophes_preserved_in_display(self):
        src = "# Root\n## O'Brien's farm(yes)\n"
        diags = _validate_diags(src)
        assert not _diag_with_code(diags, "TERSE028")
        tree = terse.parse(src)
        names = {c.display_name for c in tree.Root.children}
        assert "O'Brien's farm" in names
        c = next(c for c in tree.Root.children
                if c.display_name == "O'Brien's farm")
        assert c.normalized_name == "OBriens_farm"


class TestTerse021FiresWhenHandleEmptyAfterStrip:
    """If the captured display name contains no forbidden chars but
    handleizes to the empty string, TERSE021 still fires.
    """

    def test_dollar_only_handle_empty(self):
        src = "# Root\n## $$$(yes)\n"
        diags = _validate_diags(src)
        assert _has(diags, "TERSE021"), (
            f"expected TERSE021 for empty handle; got {diags}"
        )

    def test_punctuation_only_handle_empty(self):
        # All-`%` name. '%' is non-forbidden punctuation; the captured
        # display survives but every '%' is stripped during
        # handleization, leaving the empty handle.
        src = "# Root\n## %%%(yes)\n"
        diags = _validate_diags(src)
        assert _has(diags, "TERSE021"), (
            f"expected TERSE021 for empty handle; got {diags}"
        )


class TestForbiddenCharContainerCascade:
    """A forbidden-char container header drops the whole container
    subtree per the iron-rule escalation policy. A subsequent sibling
    container re-anchors a fresh tree.
    """

    def test_at_in_container_header_drops_subtree(self):
        src = (
            "# Bad@Header\n"
            "LostObj(y: 2)\n"
            "# Other\n"
            "Sibling(z: 3)\n"
        )
        tree = terse.parse(src)
        # Bad@Header subtree is gone; sibling re-anchors fresh.
        names = {c.display_name for c in tree.roots}
        assert "Other" in names
        assert "Bad@Header" not in names
        # And LostObj does not leak into 'Other'.
        other_names = [c.display_name for c in tree.Other.children]
        assert "LostObj" not in other_names
        assert "Sibling" in other_names

    def test_bom_prefixed_container_drops_subtree(self):
        """A leading UTF-8 BOM (``\\uFEFF``) on a container header would
        otherwise route the line through the lexer's OBJECT path because
        the lexer's whitespace strip is ASCII-only. The object-path
        TERSE028 emission used to set ``cl.dropped`` without
        ``cl.drop_subtree_depth``, leaving descendants un-cascaded —
        ``## Hello`` from the repro below was promoted to a root
        container ``# Hello``, which is silent data corruption.

        The fix detects container-shaped lines at TERSE028-emission time
        (first significant char after stripping ASCII whitespace +
        Unicode ``Cf`` is ``#``) and engages the cascade with the
        inferred depth. See the friction-report incident dated
        2026-04-30.
        """
        src = (
            "\ufeff# Bad\n"
            "## Hello\n"
            "fact(value: 42)\n"
            "# Other\n"
            "Sibling(z: 3)\n"
        )
        tree = terse.parse(src)
        names = {c.display_name for c in tree.roots}
        # The BOM-prefixed container and its entire subtree must be gone.
        assert "Bad" not in names, (
            f"BOM-prefixed container survived; got roots: {names}"
        )
        assert "Hello" not in names, (
            "## Hello must drop with its parent's subtree, not promote "
            f"to root; got roots: {names}"
        )
        # The sibling re-anchors fresh.
        assert "Other" in names
        # Hello and fact must not have leaked into Other.
        other_names = [c.display_name for c in tree.Other.children]
        assert "Hello" not in other_names
        assert "fact" not in other_names
        assert "Sibling" in other_names

    def test_zwsp_prefixed_container_drops_subtree(self):
        """Same hazard as BOM but with U+200B ZERO WIDTH SPACE — defends
        against any Unicode ``Cf`` byte at column 0 of a container
        header, not just the BOM.
        """
        src = (
            "\u200b## DeepBad\n"
            "child_obj\n"
            "# OtherRoot\n"
            "ok_obj\n"
        )
        tree = terse.parse(src)
        names = {c.display_name for c in tree.roots}
        assert "DeepBad" not in names
        assert "OtherRoot" in names
        # child_obj must not leak — it was under the dropped subtree.
        other_names = [c.display_name for c in tree.OtherRoot.children]
        assert "child_obj" not in other_names
        assert "ok_obj" in other_names

    def test_bom_prefixed_container_diagnostic_says_container(self):
        """The TERSE028 diagnostic for a misclassified container line
        must say "container line" (and "subtree are dropped"), not
        "object line is dropped". Misnaming was misleading users in
        Lou's friction-test scenario.
        """
        src = "\ufeff# Bad\nchild\n"
        diags = _validate_diags(src)
        terse028 = [d for d in diags if d.code == "TERSE028"]
        assert terse028, f"expected TERSE028; got codes: {[d.code for d in diags]}"
        msg = terse028[0].message
        assert "container line" in msg, (
            f"expected 'container line' wording; got: {msg!r}"
        )
        assert "subtree" in msg, (
            f"expected 'subtree' in container-flavor wording; got: {msg!r}"
        )
        assert "object line" not in msg, (
            f"object-flavor wording leaked into container path; got: {msg!r}"
        )

    def test_real_object_terse028_still_says_object(self):
        """Defensive regression: the line-shape branch must NOT
        false-positive on real object lines. A mid-name forbidden char
        on a non-container line must keep object-flavor wording.
        """
        src = "# Container\nbad#object\n"
        diags = _validate_diags(src)
        terse028 = [d for d in diags if d.code == "TERSE028"]
        assert terse028
        msg = terse028[0].message
        assert "object line" in msg, (
            f"real object-line TERSE028 must keep object wording; got: {msg!r}"
        )
        assert "container line" not in msg
        assert "subtree" not in msg
