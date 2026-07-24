"""Init verb: fresh seed, idempotent re-init, Schema queries resolve."""

from __future__ import annotations

import terse_py

from terse_brain import BrainPaths, resolve_paths, seed_document
from terse_brain.init import ensure_brain


class TestInit:
    def test_fresh_init_creates_store_and_raw_dir(self, fresh_paths: BrainPaths) -> None:
        assert not fresh_paths.store.exists()
        assert not fresh_paths.raw_dir.exists()
        result = ensure_brain(fresh_paths)
        assert result.created is True
        assert result.raw_dir_created is True
        assert fresh_paths.store.exists()
        assert fresh_paths.raw_dir.is_dir()

    def test_seeded_store_parses_cleanly(self, initialized_paths: BrainPaths) -> None:
        # Round-trip through terse-py — the store is legal TERSE.
        text = initialized_paths.store.read_text(encoding="utf-8-sig")
        tree = terse_py.parse(text)
        assert {r.display_name for r in tree.roots} == {
            "Schema", "Raw", "Wiki", "Log",
        }
        diags = terse_py.validate(text)
        errors = [d for d in diags if d.severity == "error"]
        assert errors == [], f"unexpected errors: {errors}"

    def test_re_init_is_noop(self, initialized_paths: BrainPaths) -> None:
        # First init was in the fixture. Grab a byte-level snapshot.
        before = initialized_paths.store.read_bytes()
        result = ensure_brain(initialized_paths)
        assert result.created is False
        after = initialized_paths.store.read_bytes()
        assert before == after, "re-init must not touch the file"

    def test_schema_container_present_and_queryable(
        self, initialized_paths: BrainPaths,
    ) -> None:
        tree = terse_py.load(initialized_paths.store)
        schema = tree.get_root("Schema")
        assert schema is not None
        kinds = schema.get_child("Kinds")
        assert kinds is not None
        expected_kinds = {"Raw", "Entity", "Concept", "Claim", "Synthesis", "LogEntry"}
        found = {c.display_name for c in kinds.children}
        assert expected_kinds <= found

    def test_wiki_scaffolding_present(self, initialized_paths: BrainPaths) -> None:
        tree = terse_py.load(initialized_paths.store)
        wiki = tree.get_root("Wiki")
        assert wiki is not None
        expected = {"Entities", "Concepts", "Claims", "Synthesis"}
        found = {c.display_name for c in wiki.children}
        assert expected <= found

    def test_seed_document_is_valid_terse(self) -> None:
        # The packaged seed must parse in isolation — a broken seed
        # would poison every fresh init.
        text = seed_document()
        tree = terse_py.parse(text)
        assert tree.get_root("Schema") is not None
        assert tree.get_root("Raw") is not None
        assert tree.get_root("Wiki") is not None
        assert tree.get_root("Log") is not None

    def test_resolve_paths_defaults(self, tmp_path) -> None:
        # Explicit store → sibling raw dir alongside it.
        paths = resolve_paths(tmp_path / "brain.terse")
        assert paths.store == (tmp_path / "brain.terse").resolve()
        assert paths.raw_dir == (tmp_path / "raw").resolve()

    def test_resolve_paths_override_raw(self, tmp_path) -> None:
        paths = resolve_paths(tmp_path / "brain.terse", tmp_path / "elsewhere")
        assert paths.raw_dir == (tmp_path / "elsewhere").resolve()
