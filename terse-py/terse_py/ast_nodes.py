"""AST node types for TERSE v2.1 — matches syntax/03-ast-nodes.md contracts."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from enum import Enum, auto
from typing import Union

from .errors import Diagnostic, SourceSpan


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------

class NodeKind(Enum):
    DOCUMENT = auto()
    CONTAINER = auto()
    OBJECT = auto()
    IDENTIFIER_ATTR = auto()
    FLAG_ATTR = auto()
    RAW_VALUE_ATTR = auto()
    REFERENCE = auto()
    TEXT_CONTENT = auto()
    QUERY = auto()
    DECL_COMMAND = auto()
    DIRECTIVE = auto()
    COMMENT = auto()


class AttrMutation(Enum):
    MERGE = "merge"    # Unprefixed attribute (add/update in modify mode, part of replacement set)
    ADD = "add"        # Explicitly + prefixed attribute (signals modify mode intent)
    REMOVE = "remove"  # Explicitly - prefixed attribute (removal)
    CLEAR = "clear"    # Clear all attributes


class TextForm(Enum):
    ATTRIBUTE = "attribute"
    SUGAR = "sugar"
    BLOCK = "block"


class QueryDirectiveKind(Enum):
    WHERE = "WHERE"
    REFERENCES = "REFERENCES"
    CONTAINERS = "CONTAINERS"
    WHEN = "WHEN"
    FUZZY = "FUZZY"
    LINQ = "LINQ"
    # v2.5 D3.1: DEPTH is a query-side directive; its argument is the
    # int level count. Root form (`? [DEPTH n]`) counts total levels
    # from root; path form (`? Path [DEPTH n]`) counts levels under the
    # base. Replaces the legacy trailing `.#`/`.##` sugar.
    DEPTH = "DEPTH"
    # v2.6 D1: CONTAINS is a raw-text substring filter over the match
    # scope. Argument is one quoted string; malformed arg fires
    # TERSE044 at parse time.
    CONTAINS = "CONTAINS"


class MutationDirectiveKind(Enum):
    MOVED = "MOVED"
    NEW = "NEW"
    AS = "AS"
    WAS = "WAS"
    REMOVED = "REMOVED"
    SOURCE = "SOURCE"
    APPEND = "APPEND"
    ALL_OBJECTS = "ALL_OBJECTS"
    ALL_CONTAINERS = "ALL_CONTAINERS"
    AUTONUMBER = "AUTONUMBER"
    FILL = "FILL"
    MERGED = "MERGED"
    # v2.5 placement directives (ordering, D2). Introduced here so the
    # tail parser can accept them even though the placement engine is
    # a later phase.
    BEFORE = "BEFORE"
    AFTER = "AFTER"
    FIRST = "FIRST"
    LAST = "LAST"
    DEPTH = "DEPTH"


# ---------------------------------------------------------------------------
# Typed Values
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class BoolValue:
    value: bool
    type: str = field(default="bool", init=False)


@dataclass(frozen=True)
class IntValue:
    value: int
    type: str = field(default="int", init=False)


@dataclass(frozen=True)
class FloatValue:
    value: float
    type: str = field(default="float", init=False)


@dataclass(frozen=True)
class DateTimeValue:
    value: date
    raw: str
    type: str = field(default="datetime", init=False)


@dataclass(frozen=True)
class StringValue:
    value: str
    type: str = field(default="string", init=False)


TypedValue = Union[BoolValue, IntValue, FloatValue, DateTimeValue, StringValue]


# ---------------------------------------------------------------------------
# Base
# ---------------------------------------------------------------------------

_DEFAULT_SPAN = SourceSpan(line=0, col=0, length=0)


@dataclass
class BaseNode:
    span: SourceSpan = field(default_factory=lambda: _DEFAULT_SPAN)
    diagnostics: list[Diagnostic] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Attribute Nodes
# ---------------------------------------------------------------------------

@dataclass
class IdentifierAttrNode(BaseNode):
    kind: NodeKind = field(default=NodeKind.IDENTIFIER_ATTR, init=False)
    display_name: str = ""
    normalized_name: str = ""
    value: TypedValue | None = None
    mutation: AttrMutation = AttrMutation.MERGE


@dataclass
class FlagAttrNode(BaseNode):
    kind: NodeKind = field(default=NodeKind.FLAG_ATTR, init=False)
    display_name: str = ""
    normalized_name: str = ""
    is_bracketed: bool = False
    mutation: AttrMutation = AttrMutation.MERGE


@dataclass
class RawValueAttrNode(BaseNode):
    kind: NodeKind = field(default=NodeKind.RAW_VALUE_ATTR, init=False)
    value: TypedValue | None = None
    mutation: AttrMutation = AttrMutation.MERGE


AttributeNode = Union[IdentifierAttrNode, FlagAttrNode, RawValueAttrNode]


def is_mixed_prefix_attr_list(nodes: list[AttributeNode]) -> bool:
    """Return True if ``nodes`` mixes prefixed (`+`/`-`) and unprefixed
    attributes in the same list.

    v2.6 D2 replaces the v2.5 "mixed = REPLACEMENT" rule: a mixed list
    now emits TERSE042 (non-fatal error) and applies no change. Both the
    parse-time attribute loader (``StateNode._load_attributes``) and the
    decl-command attribute applier (``_apply_attrs_to_node``) consult
    this helper to detect the shape; the parser emits the TERSE042
    diagnostic when it builds the list. Raw (anonymous) attributes are
    ignored for the mixed-shape decision — they have no prefix kind.
    """
    if not nodes:
        return False
    has_prefixed = False
    has_unprefixed = False
    for n in nodes:
        # Raws have no prefix meaning — skip.
        if isinstance(n, RawValueAttrNode):
            continue
        mut = getattr(n, "mutation", AttrMutation.MERGE)
        if mut in (AttrMutation.ADD, AttrMutation.REMOVE):
            has_prefixed = True
        else:
            has_unprefixed = True
        if has_prefixed and has_unprefixed:
            return True
    return False


# ---------------------------------------------------------------------------
# Reference Node
# ---------------------------------------------------------------------------

@dataclass
class ReferenceNode(BaseNode):
    kind: NodeKind = field(default=NodeKind.REFERENCE, init=False)
    raw_path: str = ""
    segments: list[str] = field(default_factory=list)
    normalized_segments: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Text Content Node
# ---------------------------------------------------------------------------

@dataclass
class TextContentNode(BaseNode):
    kind: NodeKind = field(default=NodeKind.TEXT_CONTENT, init=False)
    content: str = ""
    form: TextForm = TextForm.SUGAR
    # v2.5 APPEND semantics: when True, this text payload is joined to
    # the container's existing TEXT with a single newline separator
    # instead of replacing it. Set by the parser for:
    #   - single-line `[APPEND "text"]`   → synthesized text child
    #   - pre-block `[APPEND]` on header  → next block under this container
    #   - post-block `""" [APPEND]` close → this block only
    # From-ast text placement honors this flag; a non-append second
    # payload triggers TERSE045 (last-wins with a warning).
    is_append: bool = False


# ---------------------------------------------------------------------------
# Directive Nodes
# ---------------------------------------------------------------------------

@dataclass
class QueryDirectiveNode(BaseNode):
    kind: NodeKind = field(default=NodeKind.DIRECTIVE, init=False)
    directive: QueryDirectiveKind = QueryDirectiveKind.WHERE
    argument: str | None = None


@dataclass
class MutationDirectiveNode(BaseNode):
    kind: NodeKind = field(default=NodeKind.DIRECTIVE, init=False)
    directive: MutationDirectiveKind = MutationDirectiveKind.MOVED
    argument: str | list[AttributeNode] | None = None


DirectiveNode = Union[QueryDirectiveNode, MutationDirectiveNode]


# ---------------------------------------------------------------------------
# Query Path
# ---------------------------------------------------------------------------

@dataclass
class NameSegment:
    type: str = field(default="name", init=False)
    value: str = ""


@dataclass
class WildcardSegment:
    type: str = field(default="wildcard", init=False)


@dataclass
class DepthSegment:
    type: str = field(default="depth", init=False)
    levels: int = 1


@dataclass
class VariableSegment:
    type: str = field(default="variable", init=False)
    name: str | None = None


QueryPathSegment = Union[NameSegment, WildcardSegment, DepthSegment, VariableSegment]


@dataclass
class QueryPath:
    segments: list[QueryPathSegment] = field(default_factory=list)
    is_root_query: bool = False


# ---------------------------------------------------------------------------
# Query Node (read-only)
# ---------------------------------------------------------------------------

@dataclass
class QueryNode(BaseNode):
    kind: NodeKind = field(default=NodeKind.QUERY, init=False)
    path: QueryPath = field(default_factory=QueryPath)
    directives: list[QueryDirectiveNode] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Declarative Command Node
# ---------------------------------------------------------------------------

@dataclass
class DeclCommandNode(BaseNode):
    kind: NodeKind = field(default=NodeKind.DECL_COMMAND, init=False)
    path: QueryPath = field(default_factory=QueryPath)
    target_depth: int | None = None
    attributes: list[AttributeNode] = field(default_factory=list)
    query_directives: list[QueryDirectiveNode] = field(default_factory=list)
    mutation_directives: list[MutationDirectiveNode] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Comment Node
# ---------------------------------------------------------------------------

@dataclass
class CommentNode(BaseNode):
    kind: NodeKind = field(default=NodeKind.COMMENT, init=False)
    text: str = ""


# ---------------------------------------------------------------------------
# Object Node
# ---------------------------------------------------------------------------

@dataclass
class ObjectNode(BaseNode):
    kind: NodeKind = field(default=NodeKind.OBJECT, init=False)
    display_name: str = ""
    normalized_name: str = ""
    attributes: list[AttributeNode] = field(default_factory=list)
    reference: ReferenceNode | None = None
    prefix_text: str | None = None
    directives: list[DirectiveNode] = field(default_factory=list)
    is_removed: bool = False
    was_name: str | None = None
    # v2.5 D2 (Ordering): the normalized name of the sibling declared
    # on the source line directly above this node's declaration line
    # (same parent). ``None`` if this node is the first declaration
    # at its level. Set by the parser during the merge-aware pass and
    # consumed by state.py's ``Container.from_ast`` for the
    # anchor-above insertion default. Survives reopen collapse.
    prev_sibling_norm: str | None = None
    # v2.7 hotfix Item 2: True iff the SOURCE LINE that produced this
    # AST node included ``(`` — i.e. the author wrote an attribute
    # list (empty or not). Distinguishes ``probe`` (bare, silence
    # defers on attrs) from ``probe()`` (empty list, CLEAR standing)
    # and both from ``probe(x)`` (non-empty list, REPLACE standing).
    # Set once at parser build time and consulted by
    # ``_merge_into_existing_object`` to decide REPLACE vs MODIFY vs
    # aggregate.
    has_attr_list_syntax: bool = False
    # v2.7 hotfix Item 2: True iff ``_finalize_mixed_attrs`` emptied
    # a non-empty attribute list because of TERSE042 (mixed shape).
    # The line still exists (structural effects survive) but the
    # attr-mutation is a no-op — the reopen merge must NOT treat the
    # emptied list as an author-empty ``()`` clear.
    attrs_dropped_by_diagnostic: bool = False


# ---------------------------------------------------------------------------
# Container Node
# ---------------------------------------------------------------------------

ChildNode = Union[
    "ContainerNode", ObjectNode, TextContentNode,
    QueryNode, DeclCommandNode, CommentNode,
]


@dataclass
class ContainerNode(BaseNode):
    kind: NodeKind = field(default=NodeKind.CONTAINER, init=False)
    depth: int = 1
    display_name: str = ""
    normalized_name: str = ""
    path_segments: list[str] = field(default_factory=list)
    attributes: list[AttributeNode] = field(default_factory=list)
    children: list[ChildNode] = field(default_factory=list)
    directives: list[DirectiveNode] = field(default_factory=list)
    is_removed: bool = False
    was_name: str | None = None
    # v2.5 D2 (Ordering): see ``ObjectNode.prev_sibling_norm``.
    prev_sibling_norm: str | None = None
    # v2.7 hotfix Item 2: see ``ObjectNode.has_attr_list_syntax`` /
    # ``ObjectNode.attrs_dropped_by_diagnostic``. Same semantics —
    # ``# Kell`` is bare (has_attr_list_syntax=False);
    # ``# Kell()`` is empty-clear; ``# Kell(x)`` is non-empty replace.
    has_attr_list_syntax: bool = False
    attrs_dropped_by_diagnostic: bool = False


# ---------------------------------------------------------------------------
# Document Node
# ---------------------------------------------------------------------------

@dataclass
class DocumentNode(BaseNode):
    kind: NodeKind = field(default=NodeKind.DOCUMENT, init=False)
    children: list[ContainerNode] = field(default_factory=list)
    comments: list[CommentNode] = field(default_factory=list)
