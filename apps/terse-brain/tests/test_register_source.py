"""Register-source verb: hashing, provenance, --copy, --dry-run, log."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
import terse_py

from terse_brain import BrainPaths, register_source


def _sha256(path: Path) -> str:
    """Reference hash for the fixture files."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


class TestRegisterSource:
    def test_hash_and_provenance_captured(
        self, initialized_paths: BrainPaths, sample_source: Path,
    ) -> None:
        result = register_source(initialized_paths, sample_source)
        assert result.sha256 == _sha256(sample_source)
        assert result.size_bytes == sample_source.stat().st_size
        assert result.handle == "sample-notes"
        assert not result.already_present
        assert not result.hash_changed

    def test_raw_entry_and_log_land_in_store(
        self, initialized_paths: BrainPaths, sample_source: Path,
    ) -> None:
        register_source(initialized_paths, sample_source)
        tree = terse_py.load(initialized_paths.store)
        raw = tree.get_root("Raw")
        entry = raw.get_child("sample-notes")
        assert entry is not None
        # All required Raw attributes present.
        for name in ("sha256", "size bytes", "registered", "kind", "origin"):
            assert entry.attrs.get(name) is not None, name

        log = tree.get_root("Log")
        assert len(log.children) == 1
        assert log.children[0].attrs.get("op").value == "ingest"

    def test_copy_flag_mirrors_file_into_raw_dir(
        self, initialized_paths: BrainPaths, sample_source: Path,
    ) -> None:
        result = register_source(initialized_paths, sample_source, copy=True)
        assert result.copied_to is not None
        assert result.copied_to.exists()
        assert result.copied_to.parent == initialized_paths.raw_dir
        # Content is byte-identical.
        assert result.copied_to.read_bytes() == sample_source.read_bytes()

    def test_no_copy_flag_leaves_raw_dir_empty(
        self, initialized_paths: BrainPaths, sample_source: Path,
    ) -> None:
        result = register_source(initialized_paths, sample_source, copy=False)
        assert result.copied_to is None
        assert list(initialized_paths.raw_dir.iterdir()) == []

    def test_dry_run_touches_nothing_on_disk(
        self, initialized_paths: BrainPaths, sample_source: Path,
    ) -> None:
        before_bytes = initialized_paths.store.read_bytes()
        before_raw = sorted(p.name for p in initialized_paths.raw_dir.iterdir())
        result = register_source(initialized_paths, sample_source, dry_run_only=True)
        assert before_bytes == initialized_paths.store.read_bytes()
        assert before_raw == sorted(
            p.name for p in initialized_paths.raw_dir.iterdir()
        )
        # The declaration is still returned so tests can inspect it.
        assert "# Raw" in result.declaration
        assert "# Log" in result.declaration

    def test_re_register_unchanged_is_noop(
        self, initialized_paths: BrainPaths, sample_source: Path,
    ) -> None:
        first = register_source(initialized_paths, sample_source)
        # First registration cements sha in the store. Second should
        # detect no change and not touch the hash-changed flag.
        second = register_source(initialized_paths, sample_source)
        assert second.already_present is True
        assert second.hash_changed is False
        assert first.sha256 == second.sha256
        # Log did grow by one — every ingest is an event.
        tree = terse_py.load(initialized_paths.store)
        assert len(tree.get_root("Log").children) == 2

    def test_mutated_file_flags_hash_changed(
        self, initialized_paths: BrainPaths, sample_source: Path,
    ) -> None:
        register_source(initialized_paths, sample_source)
        sample_source.write_text("MUTATED CONTENT\n", encoding="utf-8")
        result = register_source(initialized_paths, sample_source)
        assert result.hash_changed is True
        # The Raw entry now carries the hash-changed marker.
        tree = terse_py.load(initialized_paths.store)
        entry = tree.get_root("Raw").get_child("sample-notes")
        assert "hash-changed" in {a.display_name for a in entry.attributes}

    def test_missing_file_raises(
        self, initialized_paths: BrainPaths, tmp_path: Path,
    ) -> None:
        with pytest.raises(FileNotFoundError):
            register_source(initialized_paths, tmp_path / "nope.md")

    def test_custom_title_overrides_stem(
        self, initialized_paths: BrainPaths, sample_source: Path,
    ) -> None:
        register_source(initialized_paths, sample_source, title="My Handbook")
        tree = terse_py.load(initialized_paths.store)
        raw = tree.get_root("Raw")
        assert raw.get_child("My Handbook") is not None
        assert raw.get_child("sample-notes") is None
