"""Runtime state model for TERSE v2.1.

This is the in-language API. Users work with StateTree, Container, Object,
and Attribute instances — not raw AST nodes.

Usage:
    tree = StateTree.from_ast(document_node)
    kell = tree.Characters.Kell
    print(kell.health.hp)          # 25
    kell.health.hp = 30
    kell.health.remove_flag("wounded")
"""

from __future__ import annotations

from collections import OrderedDict
from datetime import date
from typing import Any, Iterator

from .ast_nodes import (
    AttributeNode,
    AttrMutation,
    BoolValue,
    ContainerNode,
    DateTimeValue,
    DocumentNode,
    FlagAttrNode,
    FloatValue,
    IdentifierAttrNode,
    IntValue,
    MutationDirectiveKind,
    MutationDirectiveNode,
    ObjectNode,
    RawValueAttrNode,
    ReferenceNode,
    StringValue,
    TextContentNode,
    TypedValue,
    is_mixed_prefix_attr_list,
)
from .semantic import normalize_name


# ---------------------------------------------------------------------------
# Scalar guard (v2.5 D6 Phase A)
# ---------------------------------------------------------------------------
#
# The variable-value slot in a TERSE attribute stores a Python scalar —
# ``bool``, ``int``, ``float``, ``datetime.date``, or ``str``. Assigning a
# node (Container/Object) or an unrelated Python object here used to
# silently corrupt the tree: ``_format_value`` fell through to ``str()``
# and the emitted TERSE was invalid. The fix per SPEC_2_5_DELTA.md §D6.A
# is to validate at the choke points (``set_identifier`` / ``add_var``)
# and to raise on non-scalar fall-through inside ``_format_value``.
#
# The unwrap-on-Attribute rule handles the natural copy idiom
# ``tree.A["hp"] = tree.B["hp"]`` — the bracket-read returns the wrapper,
# and the intent is to copy the underlying scalar.

_SCALAR_TYPES: tuple[type, ...] = (bool, int, float, str, date, type(None))


def _require_scalar(value: Any, hint: str = "") -> Any:
    """Validate that ``value`` is a legal TERSE variable-attribute value.

    - ``Attribute`` wrappers are unwrapped to their ``.value`` (the natural
      ``a["x"] = b["x"]`` copy idiom).
    - Scalars (bool/int/float/str/date/None) pass through unchanged.
    - ``Container`` / ``Object`` nodes and every other non-scalar raise
      ``TypeError`` with a move/clone/add_child hint so the caller gets
      the correct verb for their intent.
    """
    if isinstance(value, Attribute):
        return value.value
    if isinstance(value, _SCALAR_TYPES):
        return value
    # Late imports so we can name the node classes in messages without
    # a forward-reference dance.
    if isinstance(value, StateNode):
        kind = "Container" if isinstance(value, Container) else "Object"
        raise TypeError(
            f"Cannot assign a {kind} to a TERSE attribute{hint}. "
            "Use node.add_child(child) to attach an existing node, "
            "node.clone() to copy, or node.move_to(parent) to relocate."
        )
    raise TypeError(
        f"Cannot assign {type(value).__name__} to a TERSE attribute — "
        "attribute values must be bool, int, float, str, or "
        f"datetime.date{hint}."
    )


# ---------------------------------------------------------------------------
# Attribute wrapper
# ---------------------------------------------------------------------------

class Attribute:
    """Represents a single attribute (identifier, flag, or raw value)."""

    __slots__ = ('display_name', 'normalized_name', 'value', 'is_flag',
                 'is_raw', 'is_bracketed', 'raw_typed_value')

    def __init__(
        self,
        display_name: str = "",
        normalized_name: str = "",
        value: Any = None,
        is_flag: bool = False,
        is_raw: bool = False,
        is_bracketed: bool = False,
        raw_typed_value: TypedValue | None = None,
    ) -> None:
        self.display_name = display_name
        self.normalized_name = normalized_name
        self.value = value
        self.is_flag = is_flag
        self.is_raw = is_raw
        self.is_bracketed = is_bracketed
        self.raw_typed_value = raw_typed_value

    @classmethod
    def from_ast(cls, node: AttributeNode) -> Attribute:
        """Build an Attribute from an AST node."""
        if isinstance(node, IdentifierAttrNode):
            val = _extract_value(node.value) if node.value else None
            return cls(
                display_name=node.display_name,
                normalized_name=node.normalized_name,
                value=val,
                raw_typed_value=node.value,
            )
        elif isinstance(node, FlagAttrNode):
            return cls(
                display_name=node.display_name,
                normalized_name=node.normalized_name,
                value=None,
                is_flag=True,
                is_bracketed=node.is_bracketed,
            )
        elif isinstance(node, RawValueAttrNode):
            val = _extract_value(node.value) if node.value else None
            return cls(
                display_name="",
                normalized_name="",
                value=val,
                is_raw=True,
                raw_typed_value=node.value,
            )
        return cls()

    # ------------------------------------------------------------------
    # Discriminator predicates (user-facing kind/type introspection)
    # ------------------------------------------------------------------
    # The model has three attribute kinds (see spec / state docs):
    #   variable: name + value   (e.g. `hp: 25`)
    #   marker:   name only      (e.g. `wounded`) — internal class is
    #             still FlagAttrNode; user-facing word is "marker"
    #   raw:      value only     (e.g. `"hello"` or `34`)
    # `is_flag` is the stored slot kept for back-compat; `is_marker`
    # is the user-facing alias.

    @property
    def is_marker(self) -> bool:
        return self.is_flag

    @property
    def is_variable(self) -> bool:
        return not self.is_flag and not self.is_raw

    @property
    def kind(self) -> str:
        if self.is_flag:
            return "marker"
        if self.is_raw:
            return "raw"
        return "variable"

    # Type predicates over .value. Markers have value=None so all of
    # these return False for markers; variables and raws delegate
    # directly to isinstance. Note `bool` is an `int` subclass in
    # Python — is_int explicitly excludes booleans so the predicates
    # are mutually exclusive in the obvious way.

    @property
    def is_string(self) -> bool:
        return isinstance(self.value, str)

    @property
    def is_int(self) -> bool:
        return isinstance(self.value, int) and not isinstance(self.value, bool)

    @property
    def is_float(self) -> bool:
        return isinstance(self.value, float)

    @property
    def is_bool(self) -> bool:
        return isinstance(self.value, bool)

    @property
    def is_date(self) -> bool:
        return isinstance(self.value, date)

    def __repr__(self) -> str:
        if self.is_flag:
            return f"Marker({self.display_name!r})"
        if self.is_raw:
            return f"RawValue({self.value!r})"
        return f"Attr({self.display_name!r}: {self.value!r})"


# ---------------------------------------------------------------------------
# AttrsView — mutable view of a StateNode's attribute list
# ---------------------------------------------------------------------------

class AttrsView:
    """Mutable view of a StateNode's attributes.

    Three attribute kinds, three explicit add methods:

      * `add(name)` / `add_marker(name)` — a presence-only marker
        (the kind that bare tokens like `wounded`, `42`, or
        `01/01/2024` parse as — TERSE does not type-infer bare
        tokens; the display name is whatever literal text appears
        in source).
      * `add_var(name, value)` — a typed variable (the only kind
        that carries a typed Python value: int, float, bool, date,
        or string).
      * `add_string(s)` — a raw string. **Raws are string-only by
        design.** They exist solely to carry strings whose contents
        would otherwise break the parser (`;`, `(`, `)`, `:`, …).
        Quoted-string source like `"hello"` is the only thing that
        parses to a raw. Use a variable if you need a typed value.

    Iteration yields `Attribute` objects in source order. Mutations
    propagate to the underlying node immediately. Construct via
    `node.attrs` — never directly.
    """

    __slots__ = ('_node',)

    def __init__(self, node: 'StateNode') -> None:
        self._node = node

    # ------------------------------------------------------------------
    # Iteration / membership
    # ------------------------------------------------------------------

    def __iter__(self) -> Iterator[Attribute]:
        return iter(self._node.attributes)

    def __len__(self) -> int:
        return len(self._node.attributes)

    def __contains__(self, key: Any) -> bool:
        return self._lookup(key) is not None

    def __repr__(self) -> str:
        return f"AttrsView({list(self)!r})"

    # ------------------------------------------------------------------
    # Mutation
    # ------------------------------------------------------------------

    def add(self, name: str) -> None:
        """Add a marker by name. Idempotent on existing markers.

        Raises `ValueError` if a variable with the same handle already
        exists — kind changes must be explicit (remove the variable
        first). The error message names the existing kind.
        """
        self.add_marker(name)

    def add_marker(self, name: str, bracketed: bool = False) -> None:
        """Add a marker (presence-only attribute), optionally bracketed.

        Raises `ValueError` if a variable shares the handle.
        Idempotent on existing markers (existing position preserved).
        """
        norm = normalize_name(name)
        for a in self._node._attributes:
            if a.normalized_name != norm:
                continue
            if a.is_variable:
                raise ValueError(
                    f"Cannot add marker {name!r}: a variable with handle "
                    f"{norm!r} already exists. Call attrs.remove({name!r}) "
                    f"first to change kinds."
                )
            if a.is_marker:
                return  # idempotent
        self._node._attributes.append(Attribute(
            display_name=name,
            normalized_name=norm,
            value=None,
            is_flag=True,
            is_bracketed=bracketed,
        ))

    def add_var(self, name: str, value: Any) -> None:
        """Upsert a variable: name + value.

        Raises `ValueError` if a marker shares the handle. Updating an
        existing variable preserves its source-order position.

        Non-scalar values raise `TypeError` per SPEC_2_5_DELTA §D6.A —
        the scalar guard also unwraps ``Attribute`` wrappers so the
        natural copy idiom ``a["x"] = b["x"]`` works.
        """
        value = _require_scalar(value, hint=f" (add_var {name!r})")
        norm = normalize_name(name)
        for a in self._node._attributes:
            if a.normalized_name != norm:
                continue
            if a.is_marker:
                raise ValueError(
                    f"Cannot add variable {name!r}: a marker with handle "
                    f"{norm!r} already exists. Call attrs.remove({name!r}) "
                    f"first to change kinds."
                )
            if a.is_variable:
                a.value = value
                return
        self._node._attributes.append(Attribute(
            display_name=name,
            normalized_name=norm,
            value=value,
        ))

    def add_string(self, value: str) -> None:
        """Append a raw string.

        Raw values are string-only by design — the only kind of
        attribute source that parses to a raw is a quoted string
        literal (`"hello"`). Use `add_var(name, value)` for typed
        attribute values; use `add(name)` for a marker even when the
        name happens to look like a number or date (`add("42")`,
        `add("01/01/2024")`) — bare tokens parse as markers without
        type inference.
        """
        if not isinstance(value, str):
            raise TypeError(
                f"add_string expects a str, got {type(value).__name__}. "
                f"Raws are string-only — use add_var(name, value) for "
                f"typed values, or add(name) for a marker."
            )
        self._node._attributes.append(Attribute(
            display_name="",
            normalized_name="",
            value=value,
            is_raw=True,
        ))

    def add_raw(
        self, value: Any, *, raw_typed_value: TypedValue | None = None,
    ) -> None:
        """Append a raw-kind attribute preserving its typed value.

        Parser-side entrance used when a ``RawValueAttrNode`` carries a
        typed value (e.g. a datetime literal) and the value should
        round-trip verbatim through serialization. Callers that build a
        raw from a Python literal should still prefer ``add_string`` —
        this method is aimed at code that already holds a parsed
        ``TypedValue`` and needs to hand it off to the runtime without
        losing the type tag.
        """
        _require_scalar(value, hint=" (add_raw)")
        self._node._attributes.append(Attribute(
            display_name="",
            normalized_name="",
            value=value,
            is_raw=True,
            raw_typed_value=raw_typed_value,
        ))

    def remove(self, key: Any) -> None:
        """Remove an attribute by name (variable or marker) or by raw
        value (first match). Name match wins: if a string key matches
        a variable or marker handle, that attribute is removed even
        when a raw value also compares equal. Same precedence applies
        in `__contains__` and (in Phase 2) `__delitem__`.

        Raises `KeyError` if no match is found.
        """
        idx = self._lookup(key)
        if idx is None:
            raise KeyError(key)
        del self._node._attributes[idx]

    def clear(self) -> None:
        """Remove all attributes (variables, markers, and raw values)."""
        self._node.clear_attributes()

    def get(self, name: str) -> Attribute | None:
        """Return the Attribute wrapper for handle ``name`` (variable
        or marker), or ``None`` if no attribute matches.

        The soft counterpart to ``node[name]`` — bracket-read raises
        KeyError, this returns None. Provided per SPEC_2_5_DELTA
        §D6.B / REVIEW §1.5: WHERE-like tooling wants a
        no-raise probe.
        """
        norm = normalize_name(name)
        for a in self._node._attributes:
            if (a.is_variable or a.is_marker) and a.normalized_name == norm:
                return a
        return None

    # ------------------------------------------------------------------
    # Internal lookup — used by remove(), __contains__, and (in Phase 2)
    # by StateNode.__getitem__/__delitem__.
    # ------------------------------------------------------------------

    def _lookup(self, key: Any) -> int | None:
        """Locate an attribute by name (str) or value, returning its
        index in `_attributes`. Name match takes precedence over value
        match: a string key first scans variables and markers by
        normalized handle, only falling through to raw-value equality
        when no name match is found. Non-string keys go straight to
        raw-value equality. Returns None when no match.
        """
        attrs = self._node._attributes
        if isinstance(key, str):
            norm = normalize_name(key)
            for i, a in enumerate(attrs):
                if (a.is_variable or a.is_marker) and a.normalized_name == norm:
                    return i
        for i, a in enumerate(attrs):
            if a.is_raw and a.value == key:
                return i
        return None


# ---------------------------------------------------------------------------
# StateNode base (shared by Container and Object)
# ---------------------------------------------------------------------------

class StateNode:
    """Base for Container and Object — provides attribute access.

    Attributes are stored as a single ordered list `_attributes`.
    Source order across the three kinds (variable, marker, raw) is
    preserved through parse → mutate → serialize. The kind-grouped
    accessors (`_identifiers`, `_flags`, `_raw_values`) remain
    available as read-only filter views over `_attributes` for
    back-compat with callers that scan one kind at a time.
    """

    def __init__(
        self, display_name: str = "", normalized_name: str | None = None,
    ) -> None:
        self.display_name = display_name
        # Ergonomics: when a builder passes a display name only, derive
        # the handle here instead of forcing every call site to import
        # ``normalize_name``. Explicit empty string ("") is honored — it
        # signals a synthetic node with no handle. Only ``None`` triggers
        # derivation.
        if normalized_name is None:
            normalized_name = normalize_name(display_name) if display_name else ""
        self.normalized_name = normalized_name
        self._attributes: list[Attribute] = []
        self._parent: Container | None = None

    # ------------------------------------------------------------------
    # Public attribute surface
    # ------------------------------------------------------------------

    @property
    def attributes(self) -> list[Attribute]:
        """All attributes in source order (a fresh copy)."""
        return list(self._attributes)

    @property
    def attrs(self) -> AttrsView:
        """Mutable view of this node's attributes (kind-explicit add/
        remove, name-or-value lookup). See `AttrsView`.
        """
        return AttrsView(self)

    @property
    def flags(self) -> list[str]:
        """List of marker display names, in source order."""
        return [a.display_name for a in self._attributes if a.is_marker]

    # ------------------------------------------------------------------
    # Subtype discriminators — let callers branch without isinstance()
    # ------------------------------------------------------------------

    @property
    def is_container(self) -> bool:
        """True iff this node is a `Container`."""
        return isinstance(self, Container)

    @property
    def is_object(self) -> bool:
        """True iff this node is an `Object`."""
        return isinstance(self, Object)

    # ------------------------------------------------------------------
    # Graph-surgery surface (v2.5 D6 Phase B)
    # ------------------------------------------------------------------

    @property
    def parent(self) -> Container | None:
        """The containing parent, or ``None`` for root containers and
        detached nodes.

        Read-only — mutate via `add_child` / `remove_child` / `move_to`.
        Under the pre-2.5 surface the parent pointer was reachable only
        through the private `_parent` slot; ``.parent`` promotes that to
        public API without exposing the writer.
        """
        return self._parent

    def clone(self, *, max_depth: int | None = None) -> Container | Object:
        """Return a deep copy of this node.

        The copy's ``_parent`` is ``None`` (i.e. detached), and its
        ``_attributes`` list is a fresh list of fresh ``Attribute``
        instances so mutating the clone never bleeds into the source.
        For containers, the entire descendant subtree is deep-copied
        including text content.

        ``max_depth`` optionally caps the copied subtree — a cap of 0
        clones the node identity (name/attributes/text) with no
        descendants; N > 0 keeps descendants down to N levels deep.
        The ``[DEPTH n]`` query directive routes through this
        overload; general callers can leave the arg unset for a full
        deep copy.

        Use ``move_to`` / ``copy_to`` for the common "detach and
        attach" / "clone and attach" combinations.
        """
        return _deep_clone(self, max_depth=max_depth)

    def move_to(
        self,
        parent: 'Container',
        name: str | None = None,
        *,
        before: str | Container | Object | None = None,
        after: str | Container | Object | None = None,
        first: bool = False,
        last: bool = False,
    ) -> Container | Object:
        """Detach ``self`` from its current parent and attach under
        ``parent``.

        - ``name`` renames the node on graft (display + handle).
        - Position keywords are the same as ``add_child``.
        - Detects cycles: moving a node under one of its own
          descendants raises ``ValueError``.
        - Cross-tree move is legal (the current parent may be any
          ``Container`` or ``None`` for a freshly-cloned detached node).

        Returns the moved node — same object identity, new parent.
        """
        if parent is None:
            raise ValueError("move_to: parent must not be None.")
        if self is parent or _is_descendant(parent, self):
            raise ValueError(
                "move_to: cannot move a node under itself or one of "
                "its descendants (cycle rejected)."
            )
        if self._parent is not None:
            # ``discard_child`` avoids the KeyError since we know we're
            # in the parent's map already.
            self._parent.discard_child(self.normalized_name)
        if name is not None:
            self.display_name = name
            self.normalized_name = normalize_name(name)
        parent.add_child(
            self, before=before, after=after, first=first, last=last,
        )
        return self

    def copy_to(
        self,
        parent: 'Container',
        name: str | None = None,
        *,
        before: str | Container | Object | None = None,
        after: str | Container | Object | None = None,
        first: bool = False,
        last: bool = False,
    ) -> Container | Object:
        """Clone ``self`` and attach the clone under ``parent``.

        Same signature as ``move_to`` — the ``name`` argument renames
        the clone before graft. Returns the newly-attached clone.
        """
        cloned = self.clone()
        if name is not None:
            cloned.display_name = name
            cloned.normalized_name = normalize_name(name)
        parent.add_child(
            cloned, before=before, after=after, first=first, last=last,
        )
        return cloned

    # ------------------------------------------------------------------
    # Back-compat read-only filter views (do NOT mutate via these — the
    # views are computed lazily and writes do not propagate back). All
    # in-tree write call sites have been migrated; external callers
    # should use the public methods or AttrsView.
    # ------------------------------------------------------------------

    @property
    def _identifiers(self) -> OrderedDict[str, Attribute]:
        return OrderedDict(
            (a.normalized_name, a) for a in self._attributes if a.is_variable
        )

    @property
    def _flags(self) -> OrderedDict[str, Attribute]:
        return OrderedDict(
            (a.normalized_name, a) for a in self._attributes if a.is_marker
        )

    @property
    def _raw_values(self) -> list[Attribute]:
        return [a for a in self._attributes if a.is_raw]

    # ------------------------------------------------------------------
    # Marker / variable mutators (preserve insertion position on update)
    # ------------------------------------------------------------------

    def has_flag(self, name: str) -> bool:
        norm = normalize_name(name)
        return any(a.is_marker and a.normalized_name == norm
                   for a in self._attributes)

    def add_flag(self, name: str, bracketed: bool = False) -> None:
        """Idempotent: existing marker with the same handle is left in
        place (its display/bracketed state is unchanged).

        v2.5 D6 Phase B: delegates to ``AttrsView.add_marker`` so the
        cross-kind duplicate handle guard (`(hp; hp: 25)` from an API
        caller) is enforced in exactly one place. Callers that need
        the soft "add a marker but tolerate a variable with the same
        handle" behavior should use ``attrs.add_marker`` directly.
        """
        self.attrs.add_marker(name, bracketed=bracketed)

    def remove_flag(self, name: str) -> None:
        norm = normalize_name(name)
        self._attributes = [
            a for a in self._attributes
            if not (a.is_marker and a.normalized_name == norm)
        ]

    def get_identifier(self, name: str) -> Any:
        norm = normalize_name(name)
        for a in self._attributes:
            if a.is_variable and a.normalized_name == norm:
                return a.value
        return None

    def set_identifier(self, name: str, value: Any) -> None:
        """Upsert a variable. Updates in place if the handle exists
        (preserving position) — otherwise appends.

        v2.5 D6 Phase B: delegates to ``AttrsView.add_var`` so the
        cross-kind duplicate handle guard runs uniformly across every
        public entrance (dot, bracket, add_var, add_flag). Also
        inherits the Phase A scalar guard and Attribute-unwrap paths
        from ``AttrsView.add_var``.
        """
        self.attrs.add_var(name, value)

    def remove_identifier(self, name: str) -> None:
        norm = normalize_name(name)
        self._attributes = [
            a for a in self._attributes
            if not (a.is_variable and a.normalized_name == norm)
        ]

    def clear_attributes(self) -> None:
        self._attributes.clear()

    # ------------------------------------------------------------------
    # AST loader — preserves source order across kinds
    # ------------------------------------------------------------------

    def _load_attributes(
        self,
        attr_nodes: list[AttributeNode],
        *,
        force_modify: bool = False,
    ) -> None:
        """Load attributes from AST nodes, applying mutation semantics.

        Two modes determined by prefix usage (or forced by MERGED):
          MODIFY mode: ALL non-raw attributes carry +/- prefix (ADD or
                       REMOVE), OR ``force_modify`` is set (a
                       ``[MERGED]`` directive on the same declaration
                       line) — surgical add/remove on top of existing
                       attrs; unmentioned attrs are preserved.
          REPLACEMENT mode: NO attribute carries a +/- prefix — new
                       attrs replace all existing.

        v2.6 D2: a mixed list (some prefixed AND some unprefixed) is
        detected and discarded at the *parser* level (TERSE042 fires,
        the attribute list is emptied), so we never see a mixed list
        here. Note that the parser may merge multiple duplicate
        declarations of the same container into one AST node with an
        aggregated attribute list — the aggregated list may span a
        REPLACEMENT source line followed by a MODIFY source line and
        so include unprefixed AND prefixed entries. That is legitimate
        reopen-style layering, not a mixed single-line list.

        v2.7 (Bug 1): objects now aggregate across re-declarations the
        same way containers do (see parser
        ``_merge_into_existing_object``). The mixed-shape flow above
        applies uniformly.

        ``force_modify`` (v2.7 Bug 1 case b): when a declaration line
        carries a ``[MERGED]`` directive, mixed-shape prevention is
        disabled at parse time (``_finalize_mixed_attrs``) AND the
        state loader treats even an unprefixed list as MODIFY —
        upserts new/updated attrs in place, preserves any not
        mentioned. This is the normative "merge without prefixes" form
        (spec §Command Directives, MERGED).

        Source order is preserved across kinds. In REPLACEMENT mode the
        node's `_attributes` is rebuilt in input order. In MODIFY mode,
        adds either upsert in place (preserving the attribute's
        original position) or append at the tail; removes drop the
        matched attribute and close the gap.
        """
        if not attr_nodes:
            return

        all_prefixed = all(
            (hasattr(node, 'mutation') and node.mutation in (AttrMutation.ADD, AttrMutation.REMOVE))
            for node in attr_nodes
            if not isinstance(node, RawValueAttrNode)
        )

        if not all_prefixed and not force_modify:
            self._attributes.clear()

        for node in attr_nodes:
            attr = Attribute.from_ast(node)
            mutation = node.mutation if hasattr(node, 'mutation') else AttrMutation.MERGE

            if mutation == AttrMutation.REMOVE:
                # `-name` may target either kind. Parser emits a
                # FlagAttrNode for the bare `-name` form even when the
                # existing attribute is an identifier — so for FlagAttrNode
                # we drop both kinds; for IdentifierAttrNode we drop only
                # variables. Mirrors prior semantics.
                norm = attr.normalized_name
                if isinstance(node, IdentifierAttrNode):
                    self._attributes = [
                        a for a in self._attributes
                        if not (a.is_variable and a.normalized_name == norm)
                    ]
                else:
                    self._attributes = [
                        a for a in self._attributes
                        if not ((a.is_variable or a.is_marker)
                                and a.normalized_name == norm)
                    ]
                continue

            if isinstance(node, IdentifierAttrNode):
                self._upsert_attr_in_place(attr, kind='variable')
            elif isinstance(node, FlagAttrNode):
                self._upsert_attr_in_place(attr, kind='marker')
            elif isinstance(node, RawValueAttrNode):
                # Raw values never dedup — always append.
                self._attributes.append(attr)

    def _upsert_attr_in_place(self, new_attr: Attribute, kind: str) -> None:
        """Replace an existing same-handle attribute of the same kind
        in place (preserving position), or append. Used by
        `_load_attributes` for MODIFY-mode adds and REPLACEMENT-mode
        re-adds (the latter starts from an empty list, so it's a
        no-op-on-collision append in practice).
        """
        norm = new_attr.normalized_name
        for i, existing in enumerate(self._attributes):
            if existing.normalized_name != norm:
                continue
            if kind == 'variable' and existing.is_variable:
                self._attributes[i] = new_attr
                return
            if kind == 'marker' and existing.is_marker:
                self._attributes[i] = new_attr
                return
        self._attributes.append(new_attr)

    # ------------------------------------------------------------------
    # Bracket / membership wiring (strict: attribute-only)
    # ------------------------------------------------------------------
    # These four dunders all route through `self.attrs._lookup(key)` so
    # the name-vs-value precedence rule lives in exactly one place.
    # Brackets do NOT reach children — even on a Container with a child
    # by that name. The KeyError on miss is augmented with a pedagogical
    # hint by the Container subclass.

    def __getitem__(self, key: Any) -> Attribute:
        """Look up an attribute by name (variable/marker) or by raw
        value. Returns the `Attribute` wrapper (use `.value` to extract
        the value). Raises `KeyError` if no attribute matches.

        Brackets are attribute-only — to navigate to a child container
        or object, use dot access (`node.ChildName`).
        """
        idx = self.attrs._lookup(key)
        if idx is None:
            raise KeyError(self._format_attr_keyerror(key))
        return self._attributes[idx]

    def __setitem__(self, key: str, value: Any) -> None:
        """Upsert a variable. `node["x"] = 5` is the bracket form of
        `node.x = 5`. Display name is preserved verbatim; the handle
        is the normalized form. To add a marker or raw string, use
        the explicit `node.attrs.add(...)` / `add_string(...)` —
        kind cannot be inferred from a Python value alone.
        """
        self.attrs.add_var(key, value)

    def __delitem__(self, key: Any) -> None:
        """Remove an attribute by lookup (any kind). Raises `KeyError`
        if no match.
        """
        self.attrs.remove(key)

    def __contains__(self, key: Any) -> bool:
        """True iff an attribute matches `key` by name (variable or
        marker handle) or by raw-value equality. Does NOT check
        children — use `container.get_child(name) is not None` for
        that. Same lookup rule as `__getitem__` / `__delitem__`.
        """
        return self.attrs._lookup(key) is not None

    def _format_attr_keyerror(self, key: Any) -> str:
        """Format the KeyError message for a missing attribute. The
        Container subclass overrides this to add a pedagogical hint
        when the key happens to match a child handle.
        """
        return (
            f"no attribute named {key!r} on "
            f"{self.__class__.__name__} {self.display_name!r}"
        )

    def _copy_attributes_from(self, src: 'StateNode') -> None:
        """Replace this node's attributes with deep copies of `src`'s,
        preserving source order. Used by clone helpers.
        """
        self._attributes = [
            Attribute(
                display_name=a.display_name,
                normalized_name=a.normalized_name,
                value=a.value,
                is_flag=a.is_flag,
                is_raw=a.is_raw,
                is_bracketed=a.is_bracketed,
                raw_typed_value=a.raw_typed_value,
            )
            for a in src._attributes
        ]

    def __repr__(self) -> str:
        return f"{self.__class__.__name__}({self.display_name!r})"


def _has_merged_directive(directives) -> bool:
    """v2.7 Bug 1 (case b): true when a container/object declaration
    line's directive tail carries ``[MERGED]``.

    Detected by scanning the mutation-directive list for a
    ``MutationDirectiveKind.MERGED`` marker. When true, the state
    loader (``_load_attributes``) treats an unprefixed attribute list
    as MODIFY (upsert-in-place) instead of REPLACEMENT — the normative
    "merge without prefixes" form (spec §Command Directives, MERGED).
    Cross-checked against the parser's TERSE042-rescue detection so
    ``[MERGED]`` at parse-time and state-time agree on the intent.
    """
    if not directives:
        return False
    for d in directives:
        kind = getattr(d, "directive", None)
        if kind is MutationDirectiveKind.MERGED:
            return True
    return False


# ---------------------------------------------------------------------------
# Object
# ---------------------------------------------------------------------------

class Object(StateNode):
    """A TERSE object — leaf entity with attributes and optional reference."""

    def __init__(
        self,
        display_name: str = "",
        normalized_name: str | None = None,
        reference: ReferenceNode | None = None,
        prefix_text: str | None = None,
    ) -> None:
        super().__init__(display_name, normalized_name)
        self.reference = reference
        self.prefix_text = prefix_text

    @classmethod
    def from_ast(cls, node: ObjectNode) -> Object:
        obj = cls(
            display_name=node.display_name,
            normalized_name=node.normalized_name,
            reference=node.reference,
            prefix_text=node.prefix_text,
        )
        obj._load_attributes(
            node.attributes,
            force_modify=_has_merged_directive(node.directives),
        )
        return obj

    def walk(self) -> Iterator['Object']:
        """Yield this object. Objects have no children, so the walk
        is a single-element generator — provided for symmetry with
        `Container.walk()` so callers can `for n in node.walk()`
        without first checking the subtype.
        """
        yield self

    def __getattr__(self, name: str) -> Any:
        if name.startswith('_') or name in ('display_name', 'normalized_name',
                                             'reference', 'prefix_text'):
            raise AttributeError(name)
        # Dot resolves to variables only — markers have no handle and
        # are queryable via `name in obj` or `obj.attrs`. The previous
        # marker fall-through (returning True for `obj.wounded`) was
        # ambiguous with a real `wounded: true` variable and is gone.
        for attr in self._attributes:
            if attr.is_variable and attr.normalized_name == name:
                return attr.value
        raise AttributeError(f"Object '{self.display_name}' has no attribute '{name}'")

    def __setattr__(self, name: str, value: Any) -> None:
        # Reserved names route to super() so any read-only @property
        # raises AttributeError instead of silently being shadowed by
        # a TERSE variable. Includes the persistent slots, the
        # @property views (attrs, attributes, flags), and — though
        # only meaningful on Container — the sibling property names
        # (containers, objects, children) for symmetric protection.
        if name.startswith('_') or name in ('display_name', 'normalized_name',
                                             'reference', 'prefix_text',
                                             'attrs', 'attributes', 'flags',
                                             'containers', 'objects',
                                             'children', 'parent'):
            super().__setattr__(name, value)
            return
        if hasattr(self, '_attributes'):
            self.set_identifier(name, value)
            return
        super().__setattr__(name, value)


# ---------------------------------------------------------------------------
# Container
# ---------------------------------------------------------------------------

class Container(StateNode):
    """A TERSE container — can hold child containers, objects, and text."""

    def __init__(
        self,
        display_name: str = "",
        normalized_name: str | None = None,
        depth: int = 1,
    ) -> None:
        super().__init__(display_name, normalized_name)
        self.depth = depth
        self._children: OrderedDict[str, Container | Object] = OrderedDict()
        self.text: str | None = None
        self._parent: Container | None = None

    @property
    def containers(self) -> list[Container]:
        """Child containers."""
        return [c for c in self._children.values() if isinstance(c, Container)]

    @property
    def objects(self) -> list[Object]:
        """Child objects."""
        return [c for c in self._children.values() if isinstance(c, Object)]

    @property
    def children(self) -> list[Container | Object]:
        """All children (containers and objects)."""
        return list(self._children.values())

    def add_child(
        self,
        child: Container | Object,
        *,
        before: str | Container | Object | None = None,
        after: str | Container | Object | None = None,
        first: bool = False,
        last: bool = False,
    ) -> Container | Object:
        """Attach ``child`` to this container.

        Same-handle conflict merges into the existing child, mirroring
        the parser's reopen semantics (see also v2.5 D2 §"Reopen-merge"
        in `SPEC_SECTION_ordering.md`). When two different displays
        normalize to the same handle, the parser-equivalent TERSE031
        collision fires (via `_check_handle_collision`) so a shadowed
        sibling doesn't silently disappear.

        The optional keyword position parameters — ``before``,
        ``after``, ``first``, ``last`` — select where the child lands
        in the child-order for freshly-added handles. At most one
        position keyword may be set; passing multiple raises
        ``ValueError``. ``before``/``after`` accept either a sibling
        handle (`str`) or a live sibling node reference.

        v2.7 (kind-scoped ordering, spec design correction): a
        container's children maintain TWO kind-scoped runs — objects
        first, then sub-containers — with order within each run being
        state. Free-appended items land at the END of their OWN
        kind-run: a new Object at the end of the object-run (before
        any containers); a new Container at the end of the container-
        run (after all objects). ``[FIRST]`` / ``[LAST]`` mean
        first/last within the item's own kind-run. ``[BEFORE x]`` /
        ``[AFTER x]`` anchors MUST be same-kind siblings — cross-kind
        anchors raise ``KeyError`` here (parser-side TERSE032 fires
        on the same condition in source). Missing anchor →
        ``KeyError``.

        On merge (same handle exists), position keywords are ignored
        and the existing child keeps its position — matches parser
        reopen semantics.

        Returns the effective child in the tree: ``child`` on fresh
        add, or the merged-into existing child on same-handle collision.
        """
        norm = child.normalized_name
        existing = self._children.get(norm)
        if existing is not None:
            # Same-handle merge path. Mirrors _merge_container /
            # _merge_object in StateTree.from_ast so reopen-via-API
            # matches reopen-via-parser byte-for-byte.
            if isinstance(existing, Container) and isinstance(child, Container):
                _merge_container(existing, child)
                return existing
            # v2.7 (Bug 1): same-handle Object×Object aggregates
            # instead of replacing. The child's attributes are merged
            # into ``existing`` (MODIFY-style upserts for variables and
            # markers, append for raws) so `probe(alpha)` followed by
            # a programmatic ``add_child(Object("probe", attrs=[beta]))``
            # produces `probe(alpha; beta)` — matching the container
            # path and matching the parser's re-declaration handling.
            if isinstance(existing, Object) and isinstance(child, Object):
                _check_handle_collision(existing, child)
                _merge_object(existing, child)
                return existing
            # Type mismatch (one Container, one Object). Parser reports
            # TERSE031 when displays differ; same rule here.
            _check_handle_collision(existing, child)
            # Same display, same handle, but a kind mismatch. Falls
            # through to overwrite, which matches the parser's pre-2.5
            # behavior. Post-2.5 this remains under review.
            existing._parent = None
            self._children[norm] = child
            child._parent = self
            return child

        # Fresh add — validate that at most one position keyword is set.
        pos_kws = sum(
            1 for k in (before, after) if k is not None
        ) + int(bool(first)) + int(bool(last))
        if pos_kws > 1:
            raise ValueError(
                "add_child: at most one of before=/after=/first=/last= "
                "may be set."
            )

        # v2.7 kind-scoped ordering: default free-append lands at the
        # END of the incoming child's own kind-run. Objects come
        # before containers; a new Object is inserted just before the
        # first container (or at the end if there are no containers);
        # a new Container appends to the end of _children.
        child._parent = self
        self._children[norm] = child
        if pos_kws == 0:
            self._normalize_kind_partition_for(norm)
            return child

        self._reorder_child(norm, before=before, after=after,
                            first=first, last=last)
        return child

    def _normalize_kind_partition_for(self, handle: str) -> None:
        """Move ``handle`` to the end of its own kind-run.

        Objects come before containers; ``_children`` insertion order
        is normalized so a fresh add of an Object slots at the end of
        the object-run (before the first container) and a fresh add
        of a Container slots at the end of the container-run.
        """
        node = self._children.get(handle)
        if node is None:
            return
        is_container = isinstance(node, Container)
        items = [(k, v) for k, v in self._children.items() if k != handle]
        if is_container:
            # A new container goes to the very end.
            items.append((handle, node))
        else:
            # A new object goes to end-of-object-run — right before
            # the first Container (or at the end if there are none).
            first_container_idx = next(
                (i for i, (_, v) in enumerate(items) if isinstance(v, Container)),
                len(items),
            )
            items.insert(first_container_idx, (handle, node))
        self._children = OrderedDict(items)

    def _reorder_child(
        self,
        handle: str,
        *,
        before: str | Container | Object | None = None,
        after: str | Container | Object | None = None,
        first: bool = False,
        last: bool = False,
    ) -> None:
        """Move an existing child (by ``handle``) to a specific position
        WITHIN ITS OWN KIND-RUN. The child MUST already be present.

        v2.7 kind-scoped ordering: FIRST / LAST scope to the target's
        own kind-run (object among objects, container among
        containers). BEFORE / AFTER anchors MUST be same-kind
        siblings; a cross-kind anchor raises ``KeyError`` (parser-side
        this surfaces as TERSE032). Missing anchor also raises
        ``KeyError``.
        """
        try:
            target = self._children[handle]
        except KeyError:
            raise KeyError(
                f"reorder: no child with handle {handle!r}"
            )
        target_is_container = isinstance(target, Container)

        # Detach and split items into same-kind and other-kind runs so
        # placement operates strictly within the target's own kind.
        items = [(k, v) for k, v in self._children.items() if k != handle]
        same_kind_run = [
            (k, v) for (k, v) in items
            if isinstance(v, Container) is target_is_container
        ]
        other_kind_run = [
            (k, v) for (k, v) in items
            if isinstance(v, Container) is not target_is_container
        ]

        if first:
            same_kind_run.insert(0, (handle, target))
        elif last:
            same_kind_run.append((handle, target))
        elif before is not None:
            anchor = self._resolve_sibling_handle(before)
            idx = next(
                (i for i, (k, _) in enumerate(same_kind_run) if k == anchor),
                -1,
            )
            if idx < 0:
                # Cross-kind anchor lookups appear as "no such sibling"
                # too — the caller (parser-side TERSE032, API-side
                # KeyError) can't otherwise distinguish "wrong kind"
                # from "no such name" and both are rejected uniformly.
                raise KeyError(
                    f"add_child before={before!r}: anchor is not a "
                    "same-kind sibling (objects anchor to objects; "
                    "containers to containers)"
                )
            same_kind_run.insert(idx, (handle, target))
        elif after is not None:
            anchor = self._resolve_sibling_handle(after)
            idx = next(
                (i for i, (k, _) in enumerate(same_kind_run) if k == anchor),
                -1,
            )
            if idx < 0:
                raise KeyError(
                    f"add_child after={after!r}: anchor is not a "
                    "same-kind sibling (objects anchor to objects; "
                    "containers to containers)"
                )
            same_kind_run.insert(idx + 1, (handle, target))

        # Rejoin: objects always precede containers.
        if target_is_container:
            new_items = other_kind_run + same_kind_run
        else:
            new_items = same_kind_run + other_kind_run
        self._children = OrderedDict(new_items)

    @staticmethod
    def _resolve_sibling_handle(
        anchor: str | Container | Object,
    ) -> str:
        """Normalize a sibling reference to its handle key.

        Accepts either a display/handle string or a live sibling node
        instance. Live-node passing exists for the ``move_to`` /
        ``copy_to`` paths that already carry a reference to the
        anchor.
        """
        if isinstance(anchor, StateNode):
            return anchor.normalized_name
        return normalize_name(anchor)

    def remove_child(self, name: str) -> Container | Object:
        """Detach the named child from this container.

        Raises ``KeyError`` if no such child. On success the child's
        ``_parent`` pointer is nulled so a stale link can't corrupt
        subsequent ``move_to`` / ``_node_path`` walks — matches the
        v2.5 D6 Phase B contract (see PYTHON_API_REVIEW §1.3).

        The soft (no-raise) form is `discard_child(name)`.
        """
        norm = normalize_name(name)
        if norm not in self._children:
            raise KeyError(
                f"no child with handle {name!r} on Container "
                f"{self.display_name!r}"
            )
        child = self._children.pop(norm)
        child._parent = None
        return child

    def discard_child(self, name: str) -> Container | Object | None:
        """Detach the named child if present; return the detached node
        or ``None`` on miss (no exception).

        The soft counterpart to ``remove_child``.
        """
        norm = normalize_name(name)
        child = self._children.pop(norm, None)
        if child is not None:
            child._parent = None
        return child

    def get_child(self, name: str) -> Container | Object | None:
        norm = normalize_name(name)
        return self._children.get(norm)

    # ------------------------------------------------------------------
    # Child helpers (v2.5 D6 Phase A) — the C#-idiom-friendly access
    # surface that ``in``/``[]`` deliberately do NOT provide. These make
    # child membership discoverable without exposing bracket ambiguity.
    # ------------------------------------------------------------------

    def has_child(self, name: str) -> bool:
        """True iff a child container/object with handle ``name`` exists.

        The child-aware analog of ``name in container`` — the ``in``
        operator is attribute-only (spec §Access surface), so this
        method exists so callers don't have to know the
        ``get_child(...) is not None`` idiom.
        """
        return self.get_child(name) is not None

    def child(self, name: str) -> Container | Object | None:
        """Return the child by handle, or ``None`` on miss.

        Symmetric with ``get_child``; provided under the shorter name
        that the review calls out as "the discoverable one".
        """
        return self.get_child(name)

    def ensure_container(self, name: str) -> Container:
        """Get-or-create a child Container by name.

        If an existing child with the handle is already a Container it
        is returned unchanged. If the handle names an Object, raises
        ``TypeError`` — kind changes must be explicit, matching the
        AttrsView rule for markers-vs-variables.
        """
        existing = self.get_child(name)
        if existing is not None:
            if isinstance(existing, Container):
                return existing
            raise TypeError(
                f"ensure_container({name!r}): a child Object with that "
                "handle already exists — kind changes must be explicit. "
                "Call remove_child() first or pick a different name."
            )
        new = Container(
            display_name=name,
            normalized_name=normalize_name(name),
            depth=self.depth + 1,
        )
        self.add_child(new)
        return new

    def ensure_object(self, name: str) -> Object:
        """Get-or-create a child Object by name.

        Mirrors ``ensure_container``: existing Object → returned;
        existing Container → ``TypeError``.
        """
        existing = self.get_child(name)
        if existing is not None:
            if isinstance(existing, Object):
                return existing
            raise TypeError(
                f"ensure_object({name!r}): a child Container with that "
                "handle already exists — kind changes must be explicit. "
                "Call remove_child() first or pick a different name."
            )
        new = Object(
            display_name=name,
            normalized_name=normalize_name(name),
        )
        self.add_child(new)
        return new

    def walk(self) -> Iterator['Container | Object']:
        """Depth-first generator yielding self first, then every
        descendant Container and Object in source-insertion order.
        Attributes are NOT yielded — they're not nodes. Use
        `for node in container.walk(): ...` to visit a subtree
        without recursion at the call site.
        """
        yield self
        for child in self._children.values():
            yield from child.walk()

    # ------------------------------------------------------------------
    # Container.text — spec also names this 'TEXT' as a path segment;
    # see the TEXT alias below.
    # ------------------------------------------------------------------

    @property
    def TEXT(self) -> str | None:
        """Alias for `self.text`. Exists so that callers that mirror
        the spec's path-resolution token (`Container.TEXT` reaches
        the container's text content) can use the same name in code.
        Reads, sets, and deletes all delegate to `self.text`.
        """
        return self.text

    @TEXT.setter
    def TEXT(self, value: str | None) -> None:
        self.text = value

    @TEXT.deleter
    def TEXT(self) -> None:
        # Reset to None rather than `del self.text`, mirroring the
        # initial state at construction. `del container.text` itself
        # is handled the same way by Container.__delattr__ below.
        self.text = None

    def __iter__(self) -> Iterator[Container | Object]:
        return iter(self._children.values())

    # __getitem__ / __setitem__ / __delitem__ / __contains__ are
    # inherited from StateNode — strict attribute-only. The
    # `_format_attr_keyerror` override below adds a pedagogical hint
    # when the bracket key happens to match a child handle, so
    # callers transitioning from the old `container["Child"]` form
    # get a clear pointer to dot navigation.

    def _format_attr_keyerror(self, key: Any) -> str:
        base = (
            f"no attribute named {key!r} on Container {self.display_name!r}"
        )
        if isinstance(key, str):
            child = self.get_child(key)
            if child is not None:
                kind = "container" if isinstance(child, Container) else "object"
                return (
                    f"{base} ({key!r} is a child {kind} — "
                    f"use .{child.normalized_name} to navigate to children)"
                )
        return base

    def __getattr__(self, name: str) -> Any:
        if name.startswith('_') or name in ('display_name', 'normalized_name',
                                             'depth', 'text'):
            raise AttributeError(name)
        # Children first (handle-bearing things), then variables.
        # Markers are NOT exposed via dot — the previous fall-through
        # was ambiguous with a real variable holding True and is gone.
        # Use `name in container` or `container.attrs` for markers.
        if hasattr(self, '_children') and name in self._children:
            return self._children[name]
        if hasattr(self, '_attributes'):
            for attr in self._attributes:
                if attr.is_variable and attr.normalized_name == name:
                    return attr.value
        raise AttributeError(f"Container '{self.display_name}' has no child or attribute '{name}'")

    def __setattr__(self, name: str, value: Any) -> None:
        # Reserved names route to super() — see Object.__setattr__ for
        # rationale. The list covers persistent slots plus every
        # read-only @property on the class so none can be silently
        # shadowed by a TERSE variable assignment. `TEXT` is in the
        # list so `container.TEXT = "..."` invokes the @property
        # setter (which delegates to self.text) instead of creating
        # a TERSE variable named "TEXT".
        if name.startswith('_') or name in ('display_name', 'normalized_name',
                                             'depth', 'text', 'TEXT',
                                             'attrs', 'attributes', 'flags',
                                             'containers', 'objects',
                                             'children', 'parent'):
            super().__setattr__(name, value)
            return
        if hasattr(self, '_attributes'):
            self.set_identifier(name, value)
            return
        super().__setattr__(name, value)

    def __delattr__(self, name: str) -> None:
        # `del container.text` and `del container.TEXT` semantically
        # mean "remove the container's text content" — i.e. reset to
        # None rather than removing the instance attribute (which
        # would break subsequent reads).
        if name in ('text', 'TEXT'):
            super().__setattr__('text', None)
            return
        super().__delattr__(name)

    @classmethod
    def from_ast(cls, node: ContainerNode) -> Container:
        """Build a Container tree from a ContainerNode AST.

        v2.5 D2 (Insertion Defaults): fresh children graft with the
        anchor-above default. Each AST child carries a
        ``prev_sibling_norm`` field (set by the parser during merge-
        aware sibling tracking) that records the normalized name of
        the sibling declared on the source line directly above it.
        Anchor-above uses that value: if the named sibling now stands
        under this container, insert immediately after it; otherwise
        append.
        """
        container = cls(
            display_name=node.display_name,
            normalized_name=node.normalized_name,
            depth=node.depth,
        )
        container._load_attributes(
            node.attributes,
            force_modify=_has_merged_directive(node.directives),
        )

        for child in node.children:
            if isinstance(child, ContainerNode):
                if child.is_removed:
                    continue
                child_container = Container.from_ast(child)
                _add_with_anchor_above(
                    container, child_container, child.prev_sibling_norm,
                )
            elif isinstance(child, ObjectNode):
                if child.is_removed:
                    continue
                obj = Object.from_ast(child)
                _add_with_anchor_above(
                    container, obj, child.prev_sibling_norm,
                )
            elif isinstance(child, TextContentNode):
                # v2.5 APPEND: ``is_append=True`` joins to the standing
                # TEXT with a single newline; otherwise the payload
                # replaces (last-wins). Duplicate-TEXT warning
                # (TERSE045) is emitted from the semantic validator so
                # the state builder stays diagnostic-free.
                if child.is_append:
                    if container.text is None:
                        container.text = child.content
                    else:
                        container.text = container.text + "\n" + child.content
                else:
                    container.text = child.content

        return container


# ---------------------------------------------------------------------------
# StateTree
# ---------------------------------------------------------------------------

class StateTree:
    """The root of the TERSE runtime state model.

    Provides Pythonic access to the entire state hierarchy:

        tree.Characters.Kell.health.hp        # dot navigates handles
        tree["Characters"].Kell.health        # tree[name] is a root lookup
        tree.Characters.Kell.health["hp"]     # node[name] returns Attribute

    Bracket access on a `Container` or `Object` is strictly
    attribute-only — to navigate to a child use dot. Bracket access
    on the `StateTree` itself selects a root container.
    """

    def __init__(self) -> None:
        self._roots: OrderedDict[str, Container] = OrderedDict()

    @classmethod
    def from_ast(cls, doc: DocumentNode) -> StateTree:
        """Build a StateTree from a parsed DocumentNode."""
        tree = cls()
        for container_node in doc.children:
            if container_node.is_removed:
                continue
            container = Container.from_ast(container_node)
            existing = tree._roots.get(container.normalized_name)
            if existing:
                _merge_container(existing, container)
            else:
                tree._roots[container.normalized_name] = container
        return tree

    @property
    def roots(self) -> list[Container]:
        return list(self._roots.values())

    def get_root(self, name: str) -> Container | None:
        """Return the root container with handle ``name``, or ``None``.

        The no-raise symmetric counterpart of ``tree[name]``. Provided
        (v2.5 D6 Phase C) so callers don't need to poke ``tree._roots``
        for a soft lookup.
        """
        norm = normalize_name(name)
        return self._roots.get(norm)

    def has_root(self, name: str) -> bool:
        """True iff a root container with handle ``name`` exists."""
        norm = normalize_name(name)
        return norm in self._roots

    def add_root(self, container: Container) -> None:
        """Append a top-level container to the tree.

        If a root with the same handle already exists, the incoming
        container is merged into it (mirrors the parser's re-open
        semantics for repeated `# Same` declarations).
        """
        existing = self._roots.get(container.normalized_name)
        if existing is not None:
            _merge_container(existing, container)
        else:
            self._roots[container.normalized_name] = container

    def __getattr__(self, name: str) -> Container:
        if name.startswith('_'):
            raise AttributeError(name)
        if name in self._roots:
            return self._roots[name]
        raise AttributeError(f"StateTree has no root container '{name}'")

    def __getitem__(self, name: str) -> Container:
        norm = normalize_name(name)
        if norm in self._roots:
            return self._roots[norm]
        raise KeyError(f"No root container '{name}'")

    def __contains__(self, name: str) -> bool:
        norm = normalize_name(name)
        return norm in self._roots

    def __iter__(self) -> Iterator[Container]:
        return iter(self._roots.values())

    def walk(self) -> Iterator[Container | Object]:
        """Iterate every node in the tree, depth-first. Yields each
        root container, then walks each root's subtree (which yields
        the root again first, then descendants). Use this to apply a
        transformation across an entire document without manual
        recursion at the call site.
        """
        for root in self._roots.values():
            yield from root.walk()

    def __repr__(self) -> str:
        names = list(self._roots.keys())
        return f"StateTree({names})"


# ---------------------------------------------------------------------------
# Serialization (StateTree -> TERSE text)
# ---------------------------------------------------------------------------

def serialize(tree: StateTree) -> str:
    """Serialize a StateTree back to TERSE text.

    v2.7 (kind-scoped ordering, spec design correction): each
    container emits as header + optional TEXT + object-run +
    sub-container-run. No interleaving; no bare-header reopens.
    Objects always precede sub-containers because the grammar cannot
    express object-after-container without a bare-reopen hack, and
    the state model now agrees with the grammar rather than fighting
    it.

    Root containers emit in ``tree.roots`` order (state). Within each
    container, order within the object-run and container-run is state
    (never sorted).
    """
    lines: list[str] = []
    for container in tree.roots:
        _serialize_container(container, lines)
    return "\n".join(lines)


def _serialize_container(
    container: Container,
    lines: list[str],
    depth: int = 0,
    matched_ids: set[int] | None = None,
    suppress_text: bool = False,
) -> None:
    """Serialize a single container using canonical layout.

    Emission order:

        header line
        TEXT (single-line sugar or triple-quoted block)
        objects (state order within the object-run)
        sub-containers (state order within the container-run; each
                        recursively serialized)

    ``matched_ids``: when provided, child nodes whose ``id()`` is not
    in the set are skipped. The query CLI uses this hook to honor
    filter directives (DEPTH / CONTAINERS): the library returns the
    closure of every node that should appear in output and the
    serializer prunes the live tree to that closure.

    ``suppress_text``: when True the container's text block is
    omitted. The CONTAINERS directive sets this — its spec contract
    is "return only containers, excluding objects and text", and the
    flag propagates to descendant container recursions.
    """
    actual_depth = depth + 1 if depth >= 0 else container.depth
    prefix = "#" * actual_depth

    attr_str = _serialize_attrs(container)
    line = f"{prefix} {container.display_name}"
    if attr_str:
        line += f"({attr_str})"
    lines.append(line)

    # TEXT emits immediately after the header, before any objects —
    # normative per the v2.7 kind-scoped ordering design correction.
    if container.text and not suppress_text:
        if "\n" in container.text:
            lines.append('"""')
            lines.append(_escape_text_block(container.text))
            lines.append('"""')
        else:
            lines.append(f'"{_escape_single_line_string(container.text)}"')

    # v2.7 kind-scoped ordering: iterate the object-run first, then
    # the container-run. ``container.children`` already emits objects-
    # then-containers (kind-partition enforced by ``add_child`` /
    # ``_reorder_child``), but iterating each kind explicitly makes
    # the emission contract self-documenting.
    for child in container.children:
        if matched_ids is not None and id(child) not in matched_ids:
            continue
        if isinstance(child, Object):
            _serialize_object(child, lines)
        elif isinstance(child, Container):
            _serialize_container(
                child, lines, actual_depth, matched_ids, suppress_text,
            )


def _serialize_object(obj: Object, lines: list[str]) -> None:
    """Serialize a single object."""
    attr_str = _serialize_attrs(obj)
    line = obj.display_name
    if attr_str:
        line += f"({attr_str})"
    if obj.reference:
        line += f" @{obj.reference.raw_path}"
    lines.append(line)


def _serialize_attrs(node: StateNode) -> str:
    """Serialize attributes to inline string."""
    parts: list[str] = []
    for attr in node.attributes:
        if attr.is_flag:
            if attr.is_bracketed:
                parts.append(f"[{attr.display_name}]")
            else:
                parts.append(attr.display_name)
        elif attr.is_raw:
            parts.append(_format_value(attr.value, attr.raw_typed_value))
        else:
            parts.append(
                f"{attr.display_name}: "
                f"{_format_value(attr.value, attr.raw_typed_value)}"
            )
    return "; ".join(parts)


def _format_value(value: Any, raw_typed_value: Any = None) -> str:
    """Format a Python value as TERSE value text.

    Raises ``TypeError`` on non-scalars per SPEC_2_5_DELTA §D6.A. The
    choke-point guard in ``set_identifier``/``add_var`` should catch
    non-scalar values first; this raise is the belt-and-suspenders that
    prevents a bad value from ever round-tripping to invalid TERSE text
    if it slips past ``__setattr__`` via some other path (e.g. direct
    ``attr.value = ...`` writes).

    v2.6 D6 resolution #6: when a ``raw_typed_value`` carrying the
    authored date form is supplied and its raw text still parses to the
    current value, the raw form is preserved (loose ``MM/DD/YYYY`` and
    strict ISO forms round-trip identically). If the value has been
    mutated or has no authored raw, the ISO 8601 canonical form is
    emitted.
    """
    from datetime import date, datetime
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (date, datetime)):
        # Prefer authored raw form when it still describes this value.
        if raw_typed_value is not None:
            raw = getattr(raw_typed_value, "raw", None)
            if isinstance(raw, str) and raw:
                from .semantic import parse_date_literal
                parsed = parse_date_literal(raw)
                if parsed is not None and parsed == value:
                    return raw
        # Fresh / mutated value — canonical ISO output.
        from .semantic import format_date_iso
        return format_date_iso(value)
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return str(value)
    if isinstance(value, str):
        return f'"{_escape_single_line_string(value)}"'
    raise TypeError(
        f"Cannot serialize non-scalar value {value!r} "
        f"(type {type(value).__name__}) as a TERSE attribute value — "
        "attribute values must be bool, int, float, str, or "
        "datetime.date."
    )


def _escape_single_line_string(value: str) -> str:
    """Escape a string for emission inside a regular quoted literal.

    Spec v2.1.4 §9: backslash, quote and newline are the only escapes.
    Embedded newlines must be escaped because regular quoted strings
    don't span lines (see TERSE002). The order of replacements matters
    — backslash must go first so the doubled backslash produced by the
    other replacements isn't re-escaped.
    """
    return (
        value.replace("\\", "\\\\")
             .replace('"', '\\"')
             .replace("\n", "\\n")
    )


def _escape_text_block(value: str) -> str:
    r'''Escape a string for emission inside a triple-quote text block.

    Spec v2.1.11 §9b narrows the block escape table to one rule: the
    only sequence the lexer recognizes is backslash followed by three
    quotes, written as ``\"""``, which collapses to a literal three-
    quote sequence. Backslashes, lone double-quotes, and ``\n`` (two
    chars) are literal bytes inside a block. The renderer therefore
    only needs to ensure no literal three-quote substring survives
    unescaped — a substring that would otherwise create a close-marker
    line on re-parse. Replace every three-quote substring with
    backslash + three quotes; everything else passes through verbatim,
    including backslashes.
    '''
    return value.replace('"""', '\\"""')


# ---------------------------------------------------------------------------
# Merge helper
# ---------------------------------------------------------------------------

def _check_handle_collision(
    existing: Container | Object, incoming: Container | Object,
) -> None:
    """Raise TERSE031 when two siblings share a normalized handle but
    have different display names (`Stop sign` and `Stop-sign` both map
    to `Stop_sign`). Same-display re-declarations are intentional —
    that's how containers re-open for additional children — and
    silently merge as before.
    """
    if existing.display_name != incoming.display_name:
        from .errors import TerseSemanticError
        raise TerseSemanticError(
            f"Cannot add '{incoming.display_name}': mapped identifier "
            f"'{incoming.normalized_name}' already exists in this scope "
            f"(existing display: '{existing.display_name}').",
            None,
            "TERSE031",
        )


def _deep_clone(
    src: 'StateNode', *, max_depth: int | None = None,
) -> 'Container | Object':
    """Deep-copy a StateNode subtree.

    The single public clone entrance (v2.5 D6 Phase B/C) — replaces the
    triplicated private `_clone_*` helpers that once lived in `api.py`,
    `_inplace.py`, and this module. `_parent` on the clone is `None`,
    so a fresh clone is detached until an `add_child` / `move_to` call
    grafts it in.

    When ``max_depth`` is None, the full subtree is cloned. When it is
    an integer N ≥ 0, the clone contains ``src`` plus descendants down
    to N levels deep (``src`` is depth 0; N = 0 means "identity only,
    no children"). Objects have no children so the cap is moot for
    them. This overload replaces the `_clone_with_max_depth` helper
    that used to live in `api.py` and mirrored in `_inplace.py`.
    """
    if isinstance(src, Object):
        clone = Object(
            display_name=src.display_name,
            normalized_name=src.normalized_name,
            reference=src.reference,
            prefix_text=src.prefix_text,
        )
        clone._copy_attributes_from(src)
        return clone
    if isinstance(src, Container):
        clone = Container(
            display_name=src.display_name,
            normalized_name=src.normalized_name,
            depth=src.depth,
        )
        clone._copy_attributes_from(src)
        if src.text is not None:
            clone.text = src.text
        if max_depth is None or max_depth > 0:
            next_depth = None if max_depth is None else max_depth - 1
            for child in src.children:
                clone.add_child(_deep_clone(child, max_depth=next_depth))
        return clone
    raise TypeError(
        f"_deep_clone: unexpected node type {type(src).__name__}"
    )


def _shallow_clone(src: 'StateNode') -> 'Container | Object':
    """Clone a node's identity (name + attributes + text) without
    children. The v2.5 canonical replacement for `_clone_node_shallow`
    that used to live in both `api.py` and `_inplace.py`.
    """
    return _deep_clone(src, max_depth=0)


def _is_descendant(candidate: 'StateNode', ancestor: 'StateNode') -> bool:
    """Return True iff ``candidate`` is ``ancestor`` itself or a
    descendant of it. Used by ``move_to`` to reject the "move X under
    one of its own children" cycle."""
    n: StateNode | None = candidate
    while n is not None:
        if n is ancestor:
            return True
        n = n._parent
    return False


def _add_with_anchor_above(
    parent: Container,
    child: 'Container | Object',
    prev_incoming_name: str | None,
) -> None:
    """Attach ``child`` under ``parent`` using the anchor-above default.

    v2.7 (kind-scoped ordering): the anchor-above signal is now
    kind-partitioned. If ``prev_incoming_name`` names a same-kind
    sibling under ``parent``, insert ``child`` right after that
    sibling within its own kind-run. Otherwise ``child`` free-appends
    to the end of its own kind-run (objects before containers).
    Same-handle re-declarations merge via ``Container.add_child``
    (no-op for positioning — the standing sibling keeps its first-
    appearance position).
    """
    if parent.get_child(child.normalized_name) is not None:
        parent.add_child(child)
        return
    if prev_incoming_name:
        anchor = parent.get_child(prev_incoming_name)
        # Cross-kind anchor demotes to a plain free-append. The
        # placement engine surfaces TERSE032 for the explicit-directive
        # case; anchor-above is an implicit default and just falls
        # back silently, matching the "silence defers" spirit.
        if anchor is not None and (
            isinstance(anchor, Container) is isinstance(child, Container)
        ):
            parent.add_child(child, after=prev_incoming_name)
            return
    parent.add_child(child)


def _merge_object(existing: Object, incoming: Object) -> None:
    """Merge an incoming Object into an existing one (v2.7 Bug 1).

    Parallel to ``_merge_container``: same-handle Object×Object
    re-declaration aggregates attributes (variables and markers upsert
    in place; raws always append) instead of replacing wholesale. The
    Object×Object branch of ``Container.add_child`` calls this so
    programmatic reopen matches the parser's re-declaration flow —
    which is itself now aggregating via
    ``Parser._merge_into_existing_object``.

    Reference and prefix_text are propagated forward: a later
    declaration's non-None value takes precedence over an earlier one's
    value; a later None does not clear.
    """
    _check_handle_collision(existing, incoming)
    for attr in incoming.attributes:
        if attr.is_marker:
            existing.add_flag(attr.display_name, attr.is_bracketed)
        elif attr.is_variable:
            existing.set_identifier(attr.display_name, attr.value)
        elif attr.is_raw:
            existing.attrs.add_string(attr.value)
    if incoming.reference is not None:
        existing.reference = incoming.reference
    if incoming.prefix_text is not None:
        existing.prefix_text = incoming.prefix_text


def _merge_container(existing: Container, incoming: Container) -> None:
    """Merge an incoming container into an existing one.

    v2.5 D2: reopen-merge preserves the standing container's
    first-appearance position (caller decides that — this function only
    touches ``existing`` and its children). Merged-in NEW children
    follow the anchor-above insertion default: a new child is inserted
    immediately after the previous incoming sibling when that sibling
    exists on ``existing``, otherwise appended.
    """
    _check_handle_collision(existing, incoming)

    # Merge attributes (variables and markers upsert in place; raws
    # always append; see AttrsView / _upsert_attr_in_place)
    for attr in incoming.attributes:
        if attr.is_marker:
            existing.add_flag(attr.display_name, attr.is_bracketed)
        elif attr.is_variable:
            existing.set_identifier(attr.display_name, attr.value)
        elif attr.is_raw:
            existing.attrs.add_string(attr.value)

    # Merge children with anchor-above insertion default.
    prev_incoming_name: str | None = None
    for child in incoming.children:
        existing_child = existing.get_child(child.normalized_name)
        if existing_child and isinstance(existing_child, Container) and isinstance(child, Container):
            _merge_container(existing_child, child)
        elif existing_child is not None:
            # Same handle but type mismatch or both Objects — TERSE031
            # fires when displays differ; otherwise the second silently
            # overwrites (existing semantics).
            _check_handle_collision(existing_child, child)
            existing.add_child(child)
        else:
            _add_with_anchor_above(existing, child, prev_incoming_name)
        prev_incoming_name = child.normalized_name

    if incoming.text is not None:
        existing.text = incoming.text


# ---------------------------------------------------------------------------
# Placement engine (v2.5 D2)
# ---------------------------------------------------------------------------
#
# Placement directives ([FIRST]/[LAST]/[BEFORE x]/[AFTER x]) travel on the
# AST as MutationDirectiveNode entries on ContainerNode/ObjectNode.directives
# lists. After the state tree is built, ``apply_placements_from_ast`` walks
# the AST alongside the tree and applies placement resolution per container
# with batch semantics: same-target lines form a run (declaration order),
# anchors resolve to siblings only, cycles are rejected, and the
# resolution is idempotent (reapplying a declaration yields the same
# state). See ``spec/SPEC_SECTION_ordering.md`` for the normative rules.


def _collect_placements(
    ast_children: list,
) -> list[tuple[str, str, str | None, SourceSpan | None]]:
    """Scan a list of AST children for placement directives.

    Returns ``[(child_normalized_name, kind, anchor_display, span), ...]``
    in AST declaration order. ``kind`` is one of ``FIRST``/``LAST``/
    ``BEFORE``/``AFTER``. Anchor is ``None`` for FIRST/LAST. Only the
    first placement directive on a line is honored (the parser already
    fires TERSE034 for multiple).
    """
    from .ast_nodes import (
        ContainerNode,
        MutationDirectiveKind,
        MutationDirectiveNode,
        ObjectNode,
    )
    from .errors import SourceSpan  # noqa: F401 — for typing at import time
    result: list[tuple[str, str, str | None, object]] = []
    _placement_kinds = {
        MutationDirectiveKind.FIRST: 'FIRST',
        MutationDirectiveKind.LAST: 'LAST',
        MutationDirectiveKind.BEFORE: 'BEFORE',
        MutationDirectiveKind.AFTER: 'AFTER',
    }
    for child_ast in ast_children:
        if not isinstance(child_ast, (ContainerNode, ObjectNode)):
            continue
        if child_ast.is_removed:
            continue
        for d in getattr(child_ast, 'directives', []):
            if not isinstance(d, MutationDirectiveNode):
                continue
            kind = _placement_kinds.get(d.directive)
            if kind is None:
                continue
            anchor = d.argument if kind in ('BEFORE', 'AFTER') else None
            anchor_str = anchor if isinstance(anchor, str) else None
            result.append((
                child_ast.normalized_name, kind, anchor_str, d.span,
            ))
            break
    return result


def _apply_placement_batch(
    children_map: 'OrderedDict[str, Container | Object]',
    placements: list[tuple[str, str, str | None, object]],
    diagnostics: list,
) -> None:
    """Apply placement declarations to an ordered child map in one batch.

    v2.7 (kind-scoped ordering, spec design correction): placement
    resolution partitions by kind. FIRST / LAST scope to the subject's
    own kind-run; BEFORE / AFTER anchors MUST be same-kind siblings —
    a cross-kind anchor emits TERSE032 with the extended "not the
    same kind" message and the placement is non-fatally skipped.

    The ``children_map`` is mutated in place — its key order becomes
    ``object-run + container-run`` where each run has been
    independently placement-resolved. ``diagnostics`` collects
    TERSE032 (bad anchor) and TERSE033 (cycle) errors; individual
    placements that error out are skipped. Same-target placements
    form a run kept in declaration order (§Run Rule).
    """
    from collections import OrderedDict

    from .errors import Diagnostic, SourceSpan

    if not placements:
        # Even with no placements, we still need to enforce the
        # canonical kind-partition on emit: objects before containers.
        _reorder_children_by_kind(children_map)
        return

    default_span = SourceSpan(line=0, col=0, length=0)

    # Drop placements whose subject isn't in the map (removed/skipped
    # child) — they have nothing to move.
    scoped = [
        (n, k, a, s) for (n, k, a, s) in placements if n in children_map
    ]
    if not scoped:
        _reorder_children_by_kind(children_map)
        return

    # Anchor validation first — TERSE032 (unknown / self / missing /
    # cross-kind anchor) is diagnosed before cycle detection so a
    # self-anchor (`X [BEFORE X]`) doesn't get labelled as a cycle.
    anchor_errors: set[str] = set()
    validated_first_pass: list[tuple[str, str, str | None, object]] = []
    for n, k, a, s in scoped:
        if k in ('BEFORE', 'AFTER'):
            anchor_norm = normalize_name(a) if a else ""
            if not anchor_norm:
                diagnostics.append(Diagnostic(
                    code="TERSE032", severity="error",
                    message=(
                        f"{k} directive on {n!r} is missing its anchor "
                        f"name (TERSE032); use `[{k} sibling name]`"
                    ),
                    span=s or default_span,
                ))
                anchor_errors.add(n)
                continue
            if anchor_norm == n:
                diagnostics.append(Diagnostic(
                    code="TERSE032", severity="error",
                    message=(
                        f"{k} anchor {a!r} cannot be the placed item "
                        f"itself (TERSE032)"
                    ),
                    span=s or default_span,
                ))
                anchor_errors.add(n)
                continue
            if anchor_norm not in children_map:
                diagnostics.append(Diagnostic(
                    code="TERSE032", severity="error",
                    message=(
                        f"placement anchor {a!r} for {n!r} does not "
                        "resolve to a sibling (TERSE032); the anchor "
                        "must name another child of the same parent"
                    ),
                    span=s or default_span,
                ))
                anchor_errors.add(n)
                continue
            # v2.7 kind-scope: the anchor must be a same-kind sibling.
            subject = children_map[n]
            anchor_node = children_map[anchor_norm]
            if (
                isinstance(subject, Container)
                is not isinstance(anchor_node, Container)
            ):
                diagnostics.append(Diagnostic(
                    code="TERSE032", severity="error",
                    message=(
                        f"placement anchor {a!r} for {n!r} is not the "
                        "same kind (TERSE032); objects anchor to "
                        "objects; containers to containers"
                    ),
                    span=s or default_span,
                ))
                anchor_errors.add(n)
                continue
            validated_first_pass.append((n, k, anchor_norm, s))
        else:
            validated_first_pass.append((n, k, None, s))

    # Cycle detection: build a child → anchor edge map (only for
    # entries that survived TERSE032 validation) and walk each chain.
    # A revisit is a cycle.
    graph: dict[str, str] = {}
    for n, k, a, s in validated_first_pass:
        if k in ('BEFORE', 'AFTER') and a:
            graph[n] = a

    def _in_cycle(start: str) -> bool:
        visited = {start}
        cur = graph.get(start)
        while cur is not None:
            if cur in visited:
                return True
            visited.add(cur)
            cur = graph.get(cur)
        return False

    cycle_names: set[str] = set()
    for n, k, a, s in validated_first_pass:
        if k in ('BEFORE', 'AFTER') and _in_cycle(n):
            if n not in cycle_names:
                cycle_names.add(n)
                diagnostics.append(Diagnostic(
                    code="TERSE033", severity="error",
                    message=(
                        f"placement cycle detected involving {n!r} "
                        "(TERSE033); BEFORE/AFTER anchor chain forms a "
                        "loop that cannot be resolved"
                    ),
                    span=s or default_span,
                ))

    validated = [
        (n, k, a, s) for (n, k, a, s) in validated_first_pass
        if n not in cycle_names
    ]

    if not validated:
        return

    # v2.7 kind-scoped placement: partition validated placements by
    # the subject's kind. Each kind-run is placement-resolved in
    # isolation so FIRST / LAST scope to that run and anchors never
    # cross into the other kind's slice of ``children_map``.
    object_keys = [
        k for k, v in children_map.items() if not isinstance(v, Container)
    ]
    container_keys = [
        k for k, v in children_map.items() if isinstance(v, Container)
    ]

    validated_by_kind: dict[str, list[tuple[str, str, str | None, object]]] = {
        "object": [],
        "container": [],
    }
    for n, k, a, s in validated:
        subj_is_container = isinstance(children_map[n], Container)
        validated_by_kind[
            "container" if subj_is_container else "object"
        ].append((n, k, a, s))

    resolved_object_order = _resolve_kind_run(
        object_keys, validated_by_kind["object"],
    )
    resolved_container_order = _resolve_kind_run(
        container_keys, validated_by_kind["container"],
    )

    # Rebuild children_map: objects first, then containers, both in
    # their placement-resolved order.
    new_map: 'OrderedDict[str, Container | Object]' = OrderedDict()
    for name in resolved_object_order + resolved_container_order:
        new_map[name] = children_map[name]
    children_map.clear()
    children_map.update(new_map)


def _resolve_kind_run(
    ordered_keys: list[str],
    placements: list[tuple[str, str, str | None, object]],
) -> list[str]:
    """Apply a validated placement batch to a single kind-run.

    ``ordered_keys`` is the current order of one kind's keys.
    ``placements`` are all pre-validated placements whose subject is
    in this run. Returns the reordered key list.
    """
    from collections import OrderedDict

    first_run = [n for (n, k, a, s) in placements if k == 'FIRST']
    last_run = [n for (n, k, a, s) in placements if k == 'LAST']
    before_runs: 'OrderedDict[str, list[str]]' = OrderedDict()
    after_runs: 'OrderedDict[str, list[str]]' = OrderedDict()
    for n, k, a, s in placements:
        if k == 'BEFORE':
            before_runs.setdefault(a, []).append(n)
        elif k == 'AFTER':
            after_runs.setdefault(a, []).append(n)

    placed = {n for (n, k, a, s) in placements}
    remaining = [k for k in ordered_keys if k not in placed]
    order: list[str] = list(remaining)
    for name in reversed(first_run):
        order.insert(0, name)
    for name in last_run:
        order.append(name)
    for anchor, names in before_runs.items():
        try:
            idx = order.index(anchor)
        except ValueError:
            continue
        for name in reversed(names):
            order.insert(idx, name)
    for anchor, names in after_runs.items():
        try:
            idx = order.index(anchor)
        except ValueError:
            continue
        for j, name in enumerate(names):
            order.insert(idx + 1 + j, name)
    return order


def _reorder_children_by_kind(
    children_map: 'OrderedDict[str, Container | Object]',
) -> None:
    """v2.7 kind-scoped ordering: rearrange ``children_map`` so all
    Objects come before all Containers, preserving each kind's
    internal order. In-place mutation.
    """
    from collections import OrderedDict

    items = list(children_map.items())
    objects = [(k, v) for (k, v) in items if not isinstance(v, Container)]
    containers = [(k, v) for (k, v) in items if isinstance(v, Container)]
    if not objects or not containers:
        # Nothing to interleave; leave as-is.
        return
    new_items = objects + containers
    if new_items == items:
        return
    children_map.clear()
    for k, v in new_items:
        children_map[k] = v


def apply_placements_from_ast(
    tree: StateTree, doc, diagnostics: list,
) -> None:
    """Walk the AST + built tree and apply placement directives.

    Called after ``StateTree.from_ast`` completes so that all children
    exist under their parents in insertion order; the placement pass
    then reorders per §Resolution Algorithm. Diagnostics (TERSE032,
    TERSE033) accumulate into ``diagnostics``.
    """
    from .ast_nodes import ContainerNode
    # Root-level placements (`# Foo [FIRST]` reorders roots).
    root_placements = _collect_placements(doc.children)
    _apply_placement_batch(tree._roots, root_placements, diagnostics)

    # Recurse each root container; each ast_node visited once.
    visited: set[int] = set()
    for root_ast in doc.children:
        if not isinstance(root_ast, ContainerNode):
            continue
        root = tree._roots.get(root_ast.normalized_name)
        if not isinstance(root, Container):
            continue
        _recurse_placements(root, root_ast, diagnostics, visited)


def _recurse_placements(
    container: Container, ast_node, diagnostics: list, visited: set,
) -> None:
    """Apply placements at ``container`` from ``ast_node.children``,
    then recurse into each container child once (visited-guard).
    """
    from .ast_nodes import ContainerNode
    placements = _collect_placements(ast_node.children)
    _apply_placement_batch(container._children, placements, diagnostics)
    for child_ast in ast_node.children:
        if not isinstance(child_ast, ContainerNode):
            continue
        child_key = id(child_ast)
        if child_key in visited:
            continue
        visited.add(child_key)
        child = container.get_child(child_ast.normalized_name)
        if isinstance(child, Container):
            _recurse_placements(child, child_ast, diagnostics, visited)


# ---------------------------------------------------------------------------
# Value extraction helper
# ---------------------------------------------------------------------------

def _extract_value(typed_value: TypedValue | None) -> Any:
    """Extract the Python value from a TypedValue."""
    if typed_value is None:
        return None
    return typed_value.value
