"""Token types and Token dataclass for the TERSE v2.1 lexer."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum, auto

from .errors import SourceSpan


class TokenType(Enum):
    # Structural
    HASH = auto()
    LPAREN = auto()
    RPAREN = auto()
    SEMICOLON = auto()
    COLON = auto()
    DOT = auto()
    AT = auto()
    QUESTION = auto()
    STAR = auto()
    QUOTE = auto()
    TRIPLE_QUOTE = auto()
    COMMENT = auto()
    COMMA_LEGACY = auto()

    # Brackets for multi-word mutations
    LBRACKET = auto()
    RBRACKET = auto()

    # Attribute modifiers
    ATTR_REMOVE = auto()
    ATTR_ADD = auto()

    # Object/container removal prefix
    NAME_REMOVE = auto()

    # Value literals
    VAL_BOOL = auto()
    VAL_INT = auto()
    VAL_FLOAT = auto()
    VAL_DATETIME = auto()
    VAL_STRING = auto()

    # Identifier / name
    NAME = auto()
    WHITESPACE = auto()

    # Directive keywords
    DIR_WHERE = auto()
    DIR_REFERENCES = auto()
    DIR_CONTAINERS = auto()
    DIR_WHEN = auto()
    DIR_FUZZY = auto()
    DIR_LINQ = auto()
    DIR_MOVED = auto()
    DIR_NEW = auto()
    DIR_AS = auto()
    DIR_WAS = auto()
    DIR_REMOVED = auto()
    DIR_SOURCE = auto()
    DIR_APPEND = auto()
    DIR_ALL_OBJECTS = auto()
    DIR_ALL_CONTAINERS = auto()
    DIR_AUTONUMBER = auto()
    DIR_MORE = auto()
    DIR_FILL = auto()
    DIR_MERGED = auto()

    # Logical / literal keywords
    KW_AND = auto()
    KW_OR = auto()
    KW_NOT = auto()
    KW_TRUE = auto()
    KW_FALSE = auto()
    KW_NULL = auto()
    KW_TEXT = auto()

    # Special
    EOL = auto()
    EOF = auto()

    # Raw text (for unclassified runs of characters)
    TEXT_CONTENT = auto()

    # v2.5: raw directive-tail content (the bytes between the outer
    # ``[`` and matching ``]`` of a directive tail on a decl / query
    # line). The parser splits this into segments and dispatches to
    # directive-specific handlers.
    DIRECTIVE_TAIL = auto()


# Map directive keyword strings to token types
DIRECTIVE_KEYWORDS: dict[str, TokenType] = {
    "WHERE": TokenType.DIR_WHERE,
    "REFERENCES": TokenType.DIR_REFERENCES,
    "CONTAINERS": TokenType.DIR_CONTAINERS,
    "WHEN": TokenType.DIR_WHEN,
    "FUZZY": TokenType.DIR_FUZZY,
    "LINQ": TokenType.DIR_LINQ,
    "MOVED": TokenType.DIR_MOVED,
    "NEW": TokenType.DIR_NEW,
    "AS": TokenType.DIR_AS,
    "WAS": TokenType.DIR_WAS,
    "REMOVED": TokenType.DIR_REMOVED,
    "SOURCE": TokenType.DIR_SOURCE,
    "APPEND": TokenType.DIR_APPEND,
    "ALL_OBJECTS": TokenType.DIR_ALL_OBJECTS,
    "ALL_CONTAINERS": TokenType.DIR_ALL_CONTAINERS,
    "AUTONUMBER": TokenType.DIR_AUTONUMBER,
    "MORE": TokenType.DIR_MORE,
    "FILL": TokenType.DIR_FILL,
    "MERGED": TokenType.DIR_MERGED,
}

# Characters valid in names/identifiers (ASCII fast-path; retained for
# back-compat — prefer ``is_name_char`` for new call sites because it
# also accepts non-ASCII identifier characters per UAX #31).
NAME_CHARS = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 -_'")


def is_name_char(c: str) -> bool:
    """Return True iff ``c`` is a valid name continuation character.

    Per ``spec/syntax/01-token-catalog.md`` §8.1 and §8.2 step 5,
    name characters are XID_Continue ∪ {'_'}, plus the spec's
    explicit display-name sugar: space, hyphen, apostrophe.
    """
    if c in {" ", "-", "'", "_"}:
        return True
    # ``str.isidentifier`` implements XID_Start (for the leading
    # position) and XID_Continue (for non-leading positions). Testing
    # ``"_" + c`` lets us check XID_Continue uniformly regardless of
    # whether ``c`` would be a leading-position character on its own.
    return ("_" + c).isidentifier()


@dataclass(frozen=True)
class Token:
    """A single lexical token from TERSE source text."""

    type: TokenType
    value: str
    span: SourceSpan

    def __repr__(self) -> str:
        return f"Token({self.type.name}, {self.value!r}, L{self.span.line}:{self.span.col})"
