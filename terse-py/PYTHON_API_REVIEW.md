# TERSE Python API — Shortfalls & Suggested Approaches

**Status:** Review draft
**Date:** 2026-06-28
**Scope:** `terse-py/terse_py/` — the in-language (code-side) state API:
`state.py`, `api.py`, `_inplace.py`, `ast_nodes.py`.
**Method:** Source read + empirical probes (parse → introspect → mutate →
re-serialize) against the installed package on Python 3.14.

**Goal of this document:** make the Python implementation clean enough to be
the *reference* implementation before the project goes public — i.e. avoid
the day-1 reaction *"I'll just write my own simpler, safer implementation to
work on TERSE files."* The capability is largely present; the gaps are
ergonomics, a few silent-corruption footguns, and the fact that the
language's own directive engine cannot be written cleanly on the public API.

---

## 0. Executive summary

What is solid today (verified empirically):

- Dot navigation over an arbitrary parsed graph works and is idiomatic
  (`tree.Places.Resort.Entry_Hall`). `__getattr__` is Python's native
  equivalent of C#'s `DynamicObject`/accessor interception — `node.Inventory`
  "just works" when the child exists.
- Typed-variable read/write works and round-trips
  (`node.size_sqm` → `500`; `node.size_sqm = 532` survives serialize).
- Generic, schema-less traversal works (`tree.walk()`, `node.children`,
  `node.attributes`, `attr.kind`, `is_container`/`is_object`).
- **Semantic round-trip is complete.** An independent emitter written using
  *only* the public traversal API reproduces a file's full semantics:
  `dumps(load(file)) == dumps(parse(independent_emit))` → `True`, and the
  canonical form is idempotent.

What needs work before public release (severity × effort):

| # | Shortfall | Severity | Effort |
|---|-----------|----------|--------|
| 1 | `node.X = <node/list/dict>` silently fabricates a junk variable → emits invalid TERSE | **High** (silent corruption) | Low |
| 2 | `in` / `[]` membership ignores children; the natural guard returns `False` | **High** (silent logic bugs) | Low |
| 3 | No public node-manipulation primitives (move / copy / reparent / clone / parent) | High | Medium |
| 4 | Directive engine (`_inplace.py`) bypasses the public API (duplicated clone, pokes `_attributes`, reads `_parent`) | High (reference-impl credibility) | Medium |
| 5 | References are not a first-class attribute kind (they degrade to marker text) | Medium (model clarity) | Medium–High |
| 6 | Round-trip canonicalizes and drops comments / blank lines / source order | Medium (surprise) | High (separate track) |
| 7 | Mutation surface is sprawling/snake-case-granular; no uniform entry points | Medium (ergonomics) | Medium |
| 8 | `_format_value` falls through to `str()` → bad values serialize to garbage | Medium (defense in depth) | Low |

---

## 1. The attribute model (context for everything below)

The runtime (`state.py`) has **three** attribute kinds, surfaced via
`Attribute.kind` and the `is_*` predicates:

| Kind | Source example | `.kind` | `.value` | Has a name? |
|------|----------------|---------|----------|-------------|
| marker | `cold`, `5.34`, `01/01/2024` | `"marker"` | `None` | yes (display only) |
| variable | `size sqm: 500` | `"variable"` | typed (int/float/bool/date/str) | yes (handle) |
| raw | `"Entry Hall; Great One"` | `"raw"` | str only | **no** (positional) |

Key facts that surprise newcomers:

- **Bare tokens are never type-inferred.** `5.34` parses as a *marker*
  (text, `value=None`), not a float. To get a typed number you must write
  `name: 5.34` (a variable). This is intentional — markers are "short text
  for the AI to read/mutate."
- **Raws are anonymous by design** and string-only. They are reached by
  iterating `.attributes` or by value via `[]`, never by name.
- **References are NOT a fourth attribute kind.** Per spec
  `01-token-catalog.md` §11c (v2.1.8), a reference in attribute position is
  *"a flag whose display name carries the `@<path>` byte sequence verbatim."*
  Example: `room(in @Places.Resort)` parses to a **marker** with display
  `"in @Places.Resort"`. The `@` is not resolved, not navigable, and there is
  no `attr.is_reference`. References are first-class only on **object lines**
  (`Kell @Places.Resort` → `obj.reference`). See Shortfall #5.

So a common four-type mental model (plain / string / reference / variable)
maps to **three** implemented kinds plus an object-level reference concept.

---

## 2. The access surface — the rules

- **Dot read** resolves *children first, then variables*, by **normalized
  handle**. Markers and raws are deliberately NOT dot-accessible (ambiguous
  with a real `name: true` variable).
- **`[]` read** is **attribute-only** and returns the `Attribute` *wrapper*
  (call `.value` for the value). It accepts display name, handle, or raw
  value. It never reaches children.
- **Handles are case-preserving** and replace spaces with underscores:
  `"Entry Hall"` → `Entry_Hall`, `"size sqm"` → `size_sqm`. Lookups are
  therefore **case-sensitive**: `node.Inventory` works, `node.inventory`
  raises.
- **No auto-vivification:** a missing child/variable raises `AttributeError`;
  the graph is never silently extended on read.

These rules are reasonable, but the asymmetries (dot reaches children, `[]`/
`in` do not; dot needs the handle, `[]` accepts display) are exactly where
C#-trained contributors get tripped. See #2.

---

## 3. Shortfalls (with evidence + suggested approach)

### 3.1 Silent corruption: assigning a node (or any non-scalar) via dot — **High**

```python
tree.Root.NewRootParent = tree.Places.Resort
# No error. Creates a VARIABLE whose value is a live Container object.
# Serializes to INVALID TERSE:
#   # Root(NewRootParent: Container('Resort'))
```

Root cause: `Container.__setattr__` / `Object.__setattr__` route any
non-reserved name to `set_identifier(name, value)` with **no type guard**, and
`_format_value` falls through to `str(value)` for non-scalars. Result: silent
state corruption that round-trips to garbage.

This also answers the design question "does `Root.X = Places.Resort` mean copy
or move?" — today it means *neither*; it means "make a broken variable." `=`
is the wrong operator for graph surgery because it cannot disambiguate
copy vs. move vs. rename-on-graft.

**Suggested approach.** Make node-assignment via dot raise, and provide
explicit verbs:

```python
# __setattr__: reject non-scalar values for the variable path
raise TypeError(
    "Cannot assign a node to an attribute. Use add_child(node) to attach, "
    "node.clone() to copy, or node.move_to(parent) to relocate."
)
```

Pair with the explicit verbs in #3 (`move_to`, `copy_to`, `add_child`).

### 3.2 `in` / `[]` ignore children — **High**

```python
"Inventory" in person            # -> False, even though Inventory IS a child
person["Inventory"]              # -> KeyError (attribute-only)
person.get_child("Inventory")    # -> the child  (the only correct guard)
```

Membership and bracket access are attribute-only *by deliberate contract*, but
the contract is invisible at the call site. The C# instinct
`if (node.Contains("Inventory"))` returns `False` for every node, so a
"process only nodes that have an Inventory" loop silently does nothing.

**Suggested approach.** Add discoverable, child-aware helpers so nobody has to
know the `get_child(...) is not None` idiom or discover the `in` trap the hard
way:

```python
node.has_child("Inventory")             # -> bool
node.child("Inventory")                 # -> node or None (no raise)
node.child("Inventory", create=True)    # -> get-or-create, for builders
```

Keep `in`/`[]` attribute-only (don't overload them), but document the split
prominently and point to `has_child` in the `KeyError`/`AttributeError`
messages (the `Container._format_attr_keyerror` hint already does half of
this).

### 3.3 No node-manipulation primitives — **High**

There is **no** public `move`, `move_to`, `reparent`, `copy`, `clone`,
`graft`, or `.parent`. Relocating a node requires a manual three-step dance
(`get_child` → `remove_child` → `add_child`) that:

- isn't discoverable,
- requires knowing the normalized handle,
- has no guard against attaching a node that is still parented elsewhere
  (it would then live in two trees with a stale `_parent`).

Copy has *no* public entry point at all — cloning exists only as private
`_clone_*` helpers (see #4).

**Suggested approach.** Add a small, uniform graph-surgery surface:

```python
node.clone(deep=True, max_depth=None) -> Node      # the one public copy
node.parent -> Container | None                    # read-only
node.move_to(parent, name=None) -> None            # detach + attach (+ rename)
node.copy_to(parent, name=None) -> Node            # clone + attach
```

`move_to` should detach from the current parent first and reject cycles
(moving a node under its own descendant).

### 3.4 The directive engine bypasses its own public API — **High (credibility)**

This is the strongest signal for the "reference implementation" question.
`_inplace.py` implements MOVED / WAS / AS / NEW / REMOVED, and it routes around
the public API exactly where that API is thin:

- **Cloning is copy-pasted.** `_inplace.py` carries its own
  `_clone_node` / `_clone_container` / `_clone_object` / `_clone_node_shallow`
  / `_clone_with_max_depth`, duplicated almost verbatim from `api.py`, with a
  comment admitting it's a "local copy [to avoid] circular-import fragility."
  The copy primitive every directive needs is private and duplicated across
  **three** places (`api.py`, `_inplace.py`, plus depth-capped variants).
- **Attribute surgery pokes internals.** `_apply_attrs_to_node` does
  `node._attributes[:] = [...]` and `node._attributes.append(Attribute(...))`
  directly, because `AttrsView` cannot express "remove by kind" or "append a
  raw carrying a typed value."
- **Parent traversal reads a private field.** `_build_preserved_chain` uses
  `getattr(n, "_parent", None)` because there is no public `.parent`.

Verdict: the API is **not useless** — the structural spine (`get_child`,
`add_child`, `remove_child`, `set_identifier`, `add_flag`) is clean — but the
language's own semantics cannot be expressed without private internals and
duplicated code. An outside contributor writing tooling will hit the same
walls.

**Suggested approach.** Resolve #3.3 (public `clone`, `parent`, `move_to`) and
#3.7 (expressive `AttrsView`), then **rewrite `_inplace.py` on top of the
public API**. Adopt this as the acceptance test (see §5): if MOVED/WAS/AS read
cleanly against only public methods, the API is reference-quality.

### 3.5 References are not a first-class attribute kind — **Medium**

A reference in attribute position degrades to marker text (see §1). If the
intended model is that references are a distinct, *resolvable* attribute type
(`attr.is_reference`, `attr.reference` → the target node), the current
design does not provide it: `IdentifierAttrNode.value` is `TypedValue` only
(no reference slot), so there is nowhere to store a resolved reference.

This is a **spec decision, not just an API tweak.** Two options:

1. **Keep current design** (reference-in-attribute = verbatim marker text the
   AI reads). Simplest; already shipped and spec'd in §11c. Document it
   clearly so the three-kinds model is unambiguous.
2. **Promote references to a first-class attribute kind** — add
   `AttrKind.REFERENCE`, a value/AST slot, parser support, and resolution to a
   target node. Larger change across spec + lexer + parser + AST + state.

Recommend deciding this explicitly before release, since the public mental
model ("an attribute may be a value, a reference, or a string") currently does
not match the implementation.

### 3.6 Round-trip is canonical, not format/comment preserving — **Medium**

```python
dumps(load(file)) == original_bytes   # -> False
```

`serialize()` sorts (roots alphabetically; within a container,
objects-before-containers alphabetically) and normalizes whitespace. The
*semantics* and the exact bytes of names/values/references are preserved (the
spec "iron rule" §11d), but **ordering, blank lines, and comments are not.**
Comments never even reach the graph: `StateTree.from_ast` consumes
`doc.children` only and ignores `doc.comments`.

So "round-trip safe" holds in the **semantic** sense (proven complete) but not
the **byte/format** sense. The dangerous surprise is a user round-tripping a
hand-authored, commented file and watching the comments vanish.

**Suggested approach.**

- v1: ship canonical output and **document loudly** that `load`→`dump`
  normalizes order and drops comments/blank lines.
- Near-term cheap win: carry **comments** into the graph as attached trivia
  and re-emit them, so commented files survive.
- Longer term (separate track): a format-preserving / lossless mode requires
  retaining source trivia (order, blank lines, indentation) on nodes and a
  serializer that honors it — comparable to ruamel.yaml's round-trip loader.
  Treat as its own project, not a blocker.

### 3.7 Mutation surface ergonomics — **Medium**

Mutation is capable but sprawling and snake-case-granular
(`add_child`, `remove_child`, `set_identifier`, `remove_identifier`,
`add_flag`, `remove_flag`, `attrs.add` / `add_var` / `add_string` / `remove`).
There is no single uniform "add" entry point, and nothing resembling the C#
`node.Inventory.Add(...)` shape (`hasattr(inv, "Add")` is `False`).

**Suggested approach.** Keep the granular methods, but add a small, uniform,
discoverable facade and settle naming conventions before public docs freeze.
Consider whether the public API should expose PascalCase aliases for
C#-parity, or commit fully to Pythonic snake_case and say so.

### 3.8 Minor / by-design notes

- **Markers are not dot-accessible** (only `in` / `[]` / `.attrs`). Intentional
  (avoids ambiguity with a `name: true` variable) — document, don't change.
- **No auto-vivification on read** — intentional and safe; provide
  `child(name, create=True)` (see #3.2) for builder code that wants it.
- **`_format_value` fallthrough (#8):** `_format_value` ends with
  `return str(value)`, so any non-scalar that reaches it emits unquoted
  garbage. Harden it to raise on non-TERSE-scalar values so a bad value can
  never round-trip to invalid text even if it slips past `__setattr__`.

---

## 4. Suggested roadmap (phased)

**Phase A — stop the bleeding (≈ an afternoon, all Low effort).**
1. `__setattr__` type guard → `TypeError` on node/non-scalar assignment (#3.1).
2. `_format_value` raises on non-scalars (#3.8).
3. `has_child` / `child(name, create=False)` helpers (#3.2).

These remove the two silent-corruption / silent-logic-bug classes and the
worst newcomer trap.

**Phase B — graph surgery as first-class API (Medium).**
4. One public `clone()`; delete the three private copies; have `api.py` and
   `_inplace.py` call it (#3.3, #3.4).
5. Public `.parent`, `move_to`, `copy_to` (#3.3).
6. Expand `AttrsView` so `_inplace.py` never pokes `_attributes` (#3.4, #3.7).

**Phase C — prove it's reference-quality.**
7. Rewrite `_inplace.py` (MOVED/WAS/AS/NEW/REMOVED) on the public API only.
   This is the acceptance test for "good enough to be the reference impl."

**Phase D — decisions + polish (own tracks).**
8. Decide references-as-attribute-kind (#3.5) — spec-level.
9. Comment preservation, then (optionally) full format-preserving mode (#3.6).
10. Finalize mutation-surface naming + C#-parity stance (#3.7).

---

## 5. Invariants / acceptance tests to add

- **No silent corruption:** assigning a node via dot raises `TypeError`;
  `_format_value` raises on non-scalars. (Covers #3.1, #3.8.)
- **Child membership:** `has_child` / `child()` behave; document that `in`/`[]`
  are attribute-only with a test asserting the surprising `False`. (#3.2)
- **Round-trip stability:** `dumps(load(x)) == dumps(load(dumps(load(x))))`
  as a tested invariant so canonical form cannot drift. (#3.6)
- **Semantic completeness:** the independent-emitter check used in this review
  (`dumps(load(f)) == dumps(parse(public_only_emit(load(f))))`) as a
  regression guard that the public graph stays complete. (Already passes.)
- **Reference-impl proof:** MOVED/WAS/AS implemented using only public methods,
  with `_attributes` / `_parent` / private `_clone_*` access banned from
  `_inplace.py` by a lint/import check. (#3.4)

---

## Appendix — what was verified empirically

All findings above were reproduced by parsing real TERSE through the installed
package and introspecting the result, including:

- Lou's exact `Entry Hall(cold; "…"; size sqm: 500; 5.34; in @Places.Resort)`
  line → kinds: marker, raw, variable, marker, marker (the `@` ref is marker
  text).
- `Entry_Hall.TEXT = "…"` → works, round-trips to a quoted text line.
- `Root.NewRootParent = Places.Resort` → junk variable, invalid output.
- A clean manual move via `get_child`/`remove_child`/`add_child` → works,
  `_parent` updates.
- An independent, public-API-only emitter reproducing a feature-complete file's
  semantics (`== dumps(load(file))`), with canonical reordering visible vs. the
  original bytes.
- `node.Inventory` dynamic access, case-sensitivity, no auto-vivification,
  `"Inventory" in node == False`, and absence of a `.Add` method.
