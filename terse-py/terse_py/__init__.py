"""TERSE v2.1 — Python implementation of the TERSE state language.

Usage:
    import terse_py as terse

    tree = terse.parse('''
    # Characters
    ## Kell(level: 5; class: "fighter")
    health(hp: 25; max hp: 80; wounded)
    current location @Places.Resort
    ''')

    kell = tree.Characters.Kell
    print(kell.health.hp)          # 25
    print(kell.health.wounded)     # True
    kell.health.hp = 30
"""

from .api import dump, dumps, load, parse, parse_ast, query, validate
from .ast_nodes import (
    AttributeNode,
    BoolValue,
    CommentNode,
    ContainerNode,
    DateTimeValue,
    DeclCommandNode,
    DocumentNode,
    FlagAttrNode,
    FloatValue,
    IdentifierAttrNode,
    IntValue,
    ObjectNode,
    QueryNode,
    RawValueAttrNode,
    ReferenceNode,
    StringValue,
    TextContentNode,
)
from .errors import (
    Diagnostic,
    SourceSpan,
    TerseError,
    TerseLexError,
    TerseParseError,
    TerseReferenceError,
    TerseSemanticError,
)
from .semantic import CROSS_LANGUAGE_RESERVED, check_identifier, normalize_name
from .state import Attribute, AttrsView, Container, Object, StateTree

__version__ = "0.1.1"
__all__ = [
    # API
    "parse",
    "parse_ast",
    "load",
    "dump",
    "dumps",
    "query",
    "validate",
    # State model
    "StateTree",
    "Container",
    "Object",
    "Attribute",
    "AttrsView",
    # AST nodes
    "DocumentNode",
    "ContainerNode",
    "ObjectNode",
    "IdentifierAttrNode",
    "FlagAttrNode",
    "RawValueAttrNode",
    "ReferenceNode",
    "TextContentNode",
    "CommentNode",
    "QueryNode",
    "DeclCommandNode",
    "AttributeNode",
    # Values
    "BoolValue",
    "IntValue",
    "FloatValue",
    "DateTimeValue",
    "StringValue",
    # Errors
    "TerseError",
    "TerseLexError",
    "TerseParseError",
    "TerseSemanticError",
    "TerseReferenceError",
    "Diagnostic",
    "SourceSpan",
    # Utility
    "normalize_name",
    "check_identifier",
    "CROSS_LANGUAGE_RESERVED",
]
