"""``terse-memory init`` — true FILL upsert semantics.

The load-bearing behaviors:

- A 0-byte / missing store gets the whole scaffold.
- A store with a partial scaffold (some roots present, others
  missing) self-heals — the missing roots are appended verbatim.
- A store with every scaffold root present is a no-op — every byte
  survives.
- An operator's own content anywhere in the store survives verbatim
  (byte-for-byte in the unchanged region).
- A store that fails to parse errors cleanly and is NEVER
  overwritten.
"""

from __future__ import annotations

import pytest
import terse_py

from terse_memory.config import MemoryPaths, resolve_paths
from terse_memory.init import ensure_memory
from terse_memory.seed import scaffold_root_names, scaffold_text


ALL_ROOTS = [
    "Hot buttons", "Policy", "Protocol", "Schema",
    "Profile", "Projects", "Sessions",
]


def _paths(tmp_path) -> MemoryPaths:
    return MemoryPaths(store=tmp_path / "memory.terse")


def _roots(text: str) -> list[str]:
    return [r.display_name for r in terse_py.parse(text).roots]


# ---------------------------------------------------------------------------
# Case A: no store yet
# ---------------------------------------------------------------------------

class TestFirstRunCreates:
    def test_first_run_writes_all_seven_roots(self, tmp_path):
        paths = _paths(tmp_path)
        assert not paths.store.exists()
        result = ensure_memory(paths)
        assert result.created is True
        assert result.added_roots == ALL_ROOTS
        assert paths.store.exists()
        assert _roots(paths.store.read_text(encoding="utf-8")) == ALL_ROOTS

    def test_first_run_produces_parseable_state(self, tmp_path):
        paths = _paths(tmp_path)
        ensure_memory(paths)
        # parse must succeed AND Protocol TEXT survives.
        tree = terse_py.parse(paths.store.read_text(encoding="utf-8"))
        proto = tree.get_root("Protocol")
        assert proto is not None
        assert "RUN THIS FIRST" in (proto.text or "")


# ---------------------------------------------------------------------------
# Case B: 0-byte store (the real-world bug from the transcript)
# ---------------------------------------------------------------------------

class TestZeroByteStoreGetsSeeded:
    """`terse-mcp init --namespace memory` materializes an EMPTY file.
    The old skip-if-exists logic reported `ensured` and wrote NOTHING;
    real FILL semantics must seed it.
    """

    def test_zero_byte_store_seeds_all_seven(self, tmp_path):
        paths = _paths(tmp_path)
        paths.store.parent.mkdir(parents=True, exist_ok=True)
        paths.store.write_bytes(b"")
        assert paths.store.stat().st_size == 0

        result = ensure_memory(paths)
        assert result.created is True
        assert result.added_roots == ALL_ROOTS
        assert _roots(paths.store.read_text(encoding="utf-8")) == ALL_ROOTS

    def test_whitespace_only_store_seeds_all_seven(self, tmp_path):
        paths = _paths(tmp_path)
        paths.store.parent.mkdir(parents=True, exist_ok=True)
        paths.store.write_text("\n\n   \n", encoding="utf-8")

        result = ensure_memory(paths)
        assert result.created is True
        assert result.added_roots == ALL_ROOTS


# ---------------------------------------------------------------------------
# Case C: partial scaffold self-heals
# ---------------------------------------------------------------------------

class TestPartialScaffoldHeals:
    def test_store_with_three_roots_gains_the_other_four(self, tmp_path):
        paths = _paths(tmp_path)
        paths.store.parent.mkdir(parents=True, exist_ok=True)
        paths.store.write_text(
            "# Profile\n## Preferences\n## Facts\n## People\n"
            "\n# Projects\n"
            "\n# Sessions\n",
            encoding="utf-8",
        )
        assert set(_roots(paths.store.read_text(encoding="utf-8"))) == {
            "Profile", "Projects", "Sessions",
        }

        result = ensure_memory(paths)
        assert result.created is False   # store had content
        assert set(result.added_roots) == {
            "Hot buttons", "Policy", "Protocol", "Schema",
        }
        assert set(_roots(paths.store.read_text(encoding="utf-8"))) == set(
            ALL_ROOTS
        )

    def test_missing_hot_buttons_alone_gets_added(self, tmp_path):
        paths = _paths(tmp_path)
        paths.store.parent.mkdir(parents=True, exist_ok=True)
        # Seed everything but Hot buttons.
        from terse_memory.seed import scaffold_section
        body = "".join(
            scaffold_section(n) for n in scaffold_root_names()
            if n != "Hot buttons"
        )
        paths.store.write_text(body, encoding="utf-8")

        result = ensure_memory(paths)
        assert result.added_roots == ["Hot buttons"]
        after_roots = _roots(paths.store.read_text(encoding="utf-8"))
        assert "Hot buttons" in after_roots


# ---------------------------------------------------------------------------
# Case D: operator content survives verbatim
# ---------------------------------------------------------------------------

class TestOperatorContentSurvives:
    def test_operator_bytes_are_a_prefix_of_the_new_file(self, tmp_path):
        """The unchanged region must be byte-for-byte identical —
        text splicing, not parse+dump round-trip.
        """
        paths = _paths(tmp_path)
        paths.store.parent.mkdir(parents=True, exist_ok=True)
        operator_text = (
            "# Profile\n"
            "## Preferences\n"
            "## Facts\n"
            "## People\n"
            "### Alice(as_of: 2026-07-19; MY_CUSTOM_MARKER)\n"
            "\n# Sessions\n"
            "## 2026-07-19\n"
            "some telegraphic sessions note the operator wrote\n"
        )
        paths.store.write_text(operator_text, encoding="utf-8")

        ensure_memory(paths)
        after = paths.store.read_text(encoding="utf-8")

        # Every byte of operator_text survives verbatim as a prefix.
        assert after.startswith(operator_text.rstrip("\n"))
        # The marker is still there and untouched.
        assert "MY_CUSTOM_MARKER" in after
        # And Alice still lives under People with her attr intact.
        tree = terse_py.parse(after)
        people = tree.get_root("Profile").get_child("People")
        alice = people.get_child("Alice")
        assert alice is not None
        assert alice.attrs.get("as_of") is not None

    def test_populated_store_second_run_is_pure_noop(self, tmp_path):
        paths = _paths(tmp_path)
        ensure_memory(paths)  # seed
        first = paths.store.read_bytes()
        result = ensure_memory(paths)  # second run
        assert result.added_roots == []
        assert result.created is False
        assert paths.store.read_bytes() == first

    def test_added_content_never_overwrites_operator_content_on_reroll(
        self, tmp_path,
    ):
        """After a partial-heal, running ensure again is a no-op —
        the added roots aren't re-appended.
        """
        paths = _paths(tmp_path)
        paths.store.parent.mkdir(parents=True, exist_ok=True)
        paths.store.write_text("# Profile\n", encoding="utf-8")
        ensure_memory(paths)              # adds 6 roots
        first = paths.store.read_bytes()
        ensure_memory(paths)              # no-op
        assert paths.store.read_bytes() == first


# ---------------------------------------------------------------------------
# Case E: unparseable store — no overwrite, clean error
# ---------------------------------------------------------------------------

class TestUnparseableStoreLeavesDiskUntouched:
    def test_raising_parser_raises_and_leaves_disk(
        self, tmp_path, monkeypatch,
    ):
        paths = _paths(tmp_path)
        paths.store.parent.mkdir(parents=True, exist_ok=True)
        original = "# Whatever original bytes the user had\n"
        paths.store.write_text(original, encoding="utf-8")

        import terse_memory.init as init_mod
        real_parse = init_mod.terse_py.parse

        def selective_raise(text, *a, **k):
            if text == original:
                raise terse_py.TerseError("simulated parse failure")
            return real_parse(text, *a, **k)

        monkeypatch.setattr(init_mod.terse_py, "parse", selective_raise)
        with pytest.raises(terse_py.TerseError):
            ensure_memory(paths)
        # Store bytes untouched.
        assert paths.store.read_text(encoding="utf-8") == original


# ---------------------------------------------------------------------------
# Case F: resolve_paths still works as before
# ---------------------------------------------------------------------------

class TestResolvePaths:
    def test_default_lives_under_home_root_stores(
        self, monkeypatch, tmp_path,
    ):
        monkeypatch.setenv("TERSE_HOME", str(tmp_path / "home"))
        paths = resolve_paths(None)
        assert paths.store == (
            tmp_path / "home" / "stores" / "memory.terse"
        ).resolve()

    def test_explicit_store_wins(self, tmp_path):
        explicit = tmp_path / "custom" / "elsewhere.terse"
        paths = resolve_paths(str(explicit))
        assert paths.store == explicit.resolve()
