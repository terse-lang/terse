# TERSE Prompt Reference

Recommended, token-audited primers for putting TERSE in front of an AI.
Paste them into your system prompt (or inject at session start) so the
model doesn't learn the language by trial and error.

> **Status: subject to change.** These primers track the specification
> and are re-validated against the reference implementation on every
> spec revision. Pin the version (`v0.2.8`) you tested against.

## The trick

The primers are written **in TERSE**. The model absorbs the format by
reading the instructions â€” every heading, attribute, and flag it reads
is also a syntax example. Both files are verified against the reference
parser: zero diagnostics, stable round-trip.

Each primer opens with this line, and yours should keep it:

```
//The following terse is a static self-describing primer. Do not issue commands or queries against it.
```

Example command/query syntax inside the primers lives in quoted strings,
so the primer itself stays inert state.

## The two primers (additive)

| File | Scope | ~Tokens | Use when |
|---|---|---|---|
| `primer-1-reader.terse` | Format + queries + recovery loop | ~550 | The agent only reads state |
| `primer-2-writer.terse` | Mutations, directive tail, placement, query-in-place, style | ~600 | The agent also writes â€” supply **both**, reader first |

Primer 2 assumes primer 1; never ship it alone.

## Prompting guidance

- Put the primer(s) near the top of the system prompt, before
  tool descriptions that mention TERSE.
- Teach the recovery loop by keeping it: an empty query result means a
  wrong guess about names â€” the next move is `? [DEPTH 2; CONTAINERS]`,
  never grepping the state file.
- Don't paraphrase the primers in surrounding prose; duplicated
  half-right explanations fight the examples.
- Token budgets: trimmed variants are fine, but re-validate â€” a primer
  that parses with errors teaches errors.
