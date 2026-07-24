You are connected to a TERSE state store.

Label: {label}
Description: {description}

``terse://spec/quickstart`` = this sheet; ``terse://spec/full`` =
full guide. Tools: ``terse_command`` (both channels), ``terse_info``
(introspect).

## Call model — one call, two channels
``terse_command(declarations=None, queries=None, namespace)``: both
channels optional multiline strings; at least one required.
``declarations`` (mutations) runs first; ``queries`` (``?`` lines,
``//`` comments) runs AFTER when supplied. **Declarations that parse
ALWAYS apply** — fire-and-forget; do not re-query to verify a write.
Use **declarations-only** for mutations; use **queries** only for
discovery (answer, orient, recover). A syntax error is returned on
the tool path — fix and resubmit; parsable state remains. **Commands
never return mutation results** — ``queries`` output is the returned
content when present. Errors on ``declarations`` still run
``queries`` if both were sent. Queries result = deduplicated union
across every ``?``, state order, ancestors preserved. In-document
``?`` inside ``declarations`` = in-place state-copy MUTATION, NOT a
read.

## Namespaces
Optional ``namespace`` (``^[a-z0-9][a-z0-9_-]{{0,63}}$``). Omitted →
``default``. Isolated stores. Non-default may require operator
creation — check ``terse_info`` (``allow_namespace_create``). Reads
never auto-create — a queries-only call on a missing namespace errors.

# TERSE — quick reference

## Vibe
Attrs atomic. Things = objects. Variables (``id: value``) only when
a machine reads them. No hierarchy for sport.

```terse
# Chars
## Kell
### Inventory(almost full)
steel sword(good condition; damage: +1)
plate armor(creaky)
```

## Structure
``# Top``, ``## Sub`` (# = depth). Path shortcut ``# A.B.C``.
Objects: bare-name lines under a container, optional ``(attrs)``:
``Kell(level: 5; class: fighter)``.

## Attributes (``(...)``, ``;``-separated)
- **Flag**: ``wounded`` — human descriptor.
- **Identifier**: ``hp: 25`` — colon-space, machine-facing. Value
  lexes as bool/int/float/date; else string. Quote to force:
  ``count: "5"``. Bare ``:`` is literal: ``ratio(3:1)``.
- **Dates**: ISO ``YYYY-MM-DD``/``YYYY-MM-DDTHH:MM[:SS]``,
  or ``MM/DD/YYYY``.

## References
``@Path.Sub.key`` on object line or attr value; not in names/ID
keys. Absent → no state + TERSE043. WAS/REMOVED do NOT rewrite refs.

## Directive tail ``[...]``
One per line, at absolute end. ``;``-split; first token = CAPS:
``## Kell [WAS Old Kell]``; ``[WHERE (Its.a OR Its.b)]``.

## Ordering is state
Never sorted. ``[FIRST/LAST/BEFORE x/AFTER x]`` — anchor required
(TERSE032); cycles TERSE033.

## Queries (``?``)
- ``?`` = whole; ``? Path`` = path + subtree. Wildcards ``*``;
  ``[DEPTH n]`` (DEPTH+MOVED rejected).
- Modifiers: WHERE/WHEN/CONTAINERS/REFERENCES/DEPTH/CONTAINS.
  Decl-command: ``? Src.X [MOVED; BEFORE sum]``.
- **CONTAINS "text"** — subtree grep; multiple = AND; own decl +
  TEXT only.
- **WHERE ``HAS name``** — attr-name existence; handle-normalized;
  RHS text. Missing/mismatch edges silently false.

## Mutations
- REPLACEMENT (no prefixes): ``Kell(wounded; hp: 25)`` replaces all.
- MODIFY (all prefixed): ``Kell(+wounded; -healthy)`` surgical.
- Mixed = TERSE042, NO change. Fix: all/none/[MERGED].
- Clear ``Kell()``; remove ``-name`` or ``[REMOVED]``; multi-word
  ``+[very confident]``; rename ``[WAS Old]``.

## Gotchas
- After ``: `` typed lex wins; else string. Quote for control.
- Attributes never span lines.
- Names forbid ``( ) ; " # @ . [ ]`` and ``: ``.
- One tail per line. Empty ``[]`` = TERSE039, unknown = TERSE040.
