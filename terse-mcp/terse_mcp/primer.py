"""Primer text used at FastMCP startup and as ``terse://spec/quickstart``.

The primer is delivered to the AI client through two channels:

1. ``FastMCP(instructions=...)`` at server construction - the host's
   ``initialize`` handshake passes this to the model at session start.
2. ``terse://spec/quickstart`` resource - pulled on demand when the model
   wants to refresh the cheat sheet without paying for it on every turn.

Both surfaces share one source of truth: ``spec/quickstart.md``, loaded
at import time via ``importlib.resources``. Keeping the prose in markdown
makes diffs cleaner and lets editors do the right thing with formatting;
the Python module is a thin loader + identity-block interpolator.

Optional per-namespace addenda from ``config.toml``'s ``[primer]``
table are appended after the base primer, one block per namespace whose
store actually exists on disk. This is the mechanism by which a
product (terse-brain, terse-memory, ...) tells every host "namespace X
exists here - go read it" without shipping a per-host adapter.

Governing rule: the primer identity block is label + description only.
No workspace path, no state file, no drive letter - the AI surface never
sees disk vocabulary. Operators get paths via ``terse-mcp where`` and
the operator log.
"""

from __future__ import annotations

from importlib.resources import files


_TEMPLATE = (files("terse_mcp.spec") / "quickstart.md").read_text(
    encoding="utf-8"
)


def build_primer(
    label: str | None,
    description: str | None,
    addenda: list[tuple[str, str]] | None = None,
) -> str:
    """Render the primer with the connected store's identity interpolated.

    Empty ``label`` / ``description`` are surfaced as a placeholder so the
    model still knows the store has no operator-set identity.

    ``addenda`` is an ordered list of ``(namespace, text)`` pairs to
    append after the base primer. Each addendum is emitted on its own
    block with a short banner naming the namespace so the AI can see
    which store the text is about. Callers filter absent-store keys
    before passing them in - the primer never touches disk.

    The signature stays path-free: exposing the workspace to the AI
    surface would break the namespace-vocabulary rule (see the module
    docstring). Any future identity fields must be operator-controlled
    labels, not disk paths.
    """
    base = _TEMPLATE.format(
        label=label or "(unlabeled TERSE store)",
        description=description or "(no description provided)",
    )
    if not addenda:
        return base
    parts = [base.rstrip()]
    for namespace, text in addenda:
        parts.append("")
        parts.append(f"## Namespace `{namespace}`")
        parts.append(text.strip())
    return "\n".join(parts) + "\n"
