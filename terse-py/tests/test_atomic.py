"""Tests for :mod:`terse_py._atomic`.

Covers the win32 ``os.replace`` retry loop that shields ``apply -i``
against transient ``PermissionError`` from concurrent readers, and the
existing invariants (content lands, temp cleaned up on failure).

The retry loop is win32-only in the shipping code, but the tests must
pass on every platform — the win32 code path is forced by monkeypatching
``_atomic.sys.platform`` to ``"win32"`` before each test that exercises
retry behavior.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from terse_py import _atomic


def _force_win32(monkeypatch: pytest.MonkeyPatch) -> None:
    """Take the win32 code path in ``_replace_with_retry`` regardless of host OS."""
    monkeypatch.setattr(_atomic.sys, "platform", "win32")


def _no_sleep(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Silence backoff sleeps and record them for assertions."""
    slept: list[float] = []

    def fake_sleep(seconds: float) -> None:
        slept.append(seconds)

    monkeypatch.setattr(_atomic.time, "sleep", fake_sleep)
    return slept


class TestSuccessPath:
    def test_writes_content(self, tmp_path: Path) -> None:
        target = tmp_path / "state.terse"
        _atomic.atomic_write_text(target, "hello world")
        assert target.read_text(encoding="utf-8") == "hello world"

    def test_no_temp_files_left_on_success(self, tmp_path: Path) -> None:
        target = tmp_path / "state.terse"
        _atomic.atomic_write_text(target, "ok")
        leftovers = list(tmp_path.glob(".terse-tmp-*"))
        assert leftovers == []


class TestWin32Retry:
    def test_retries_transient_permission_error_then_succeeds(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """PermissionError raised N<max times → eventual success, content lands."""
        _force_win32(monkeypatch)
        slept = _no_sleep(monkeypatch)

        target = tmp_path / "state.terse"
        target.write_text("original", encoding="utf-8")

        real_replace = _atomic.os.replace
        calls = {"n": 0}

        def flaky_replace(src, dst):
            calls["n"] += 1
            if calls["n"] < 3:
                raise PermissionError(32, "sharing violation", str(dst))
            return real_replace(src, dst)

        monkeypatch.setattr(_atomic.os, "replace", flaky_replace)

        _atomic.atomic_write_text(target, "new content")

        assert target.read_text(encoding="utf-8") == "new content"
        assert calls["n"] == 3
        # Backoff sleeps happened between attempts; final successful
        # attempt does NOT sleep after itself.
        assert len(slept) == 2
        # Exponential — each sleep at least as long as the previous.
        assert slept[1] >= slept[0]

        leftovers = list(tmp_path.glob(".terse-tmp-*"))
        assert leftovers == [], f"temp files leaked: {leftovers}"

    def test_persistent_permission_error_raises_and_cleans_up(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Every attempt raises PermissionError → final raise, temp removed."""
        _force_win32(monkeypatch)
        _no_sleep(monkeypatch)

        target = tmp_path / "state.terse"
        target.write_text("original", encoding="utf-8")

        calls = {"n": 0}

        def always_fails(src, dst):
            calls["n"] += 1
            raise PermissionError(32, "sharing violation", str(dst))

        monkeypatch.setattr(_atomic.os, "replace", always_fails)

        with pytest.raises(PermissionError):
            _atomic.atomic_write_text(target, "new content")

        assert calls["n"] == _atomic._WIN32_REPLACE_MAX_ATTEMPTS
        assert target.read_text(encoding="utf-8") == "original"

        leftovers = list(tmp_path.glob(".terse-tmp-*"))
        assert leftovers == [], f"temp files leaked: {leftovers}"

    def test_non_permission_error_is_not_retried(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A generic OSError bypasses the retry loop entirely — one attempt."""
        _force_win32(monkeypatch)
        _no_sleep(monkeypatch)

        target = tmp_path / "state.terse"
        target.write_text("original", encoding="utf-8")

        calls = {"n": 0}

        def one_shot_boom(src, dst):
            calls["n"] += 1
            raise OSError(28, "disk full", str(dst))

        monkeypatch.setattr(_atomic.os, "replace", one_shot_boom)

        with pytest.raises(OSError):
            _atomic.atomic_write_text(target, "new content")

        assert calls["n"] == 1

        leftovers = list(tmp_path.glob(".terse-tmp-*"))
        assert leftovers == [], f"temp files leaked: {leftovers}"


class TestPosixPath:
    def test_posix_makes_exactly_one_replace_attempt(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """POSIX byte-identical behavior: PermissionError raises on first try."""
        monkeypatch.setattr(_atomic.sys, "platform", "linux")

        target = tmp_path / "state.terse"
        target.write_text("original", encoding="utf-8")

        calls = {"n": 0}

        def perm_err(src, dst):
            calls["n"] += 1
            raise PermissionError(13, "no way", str(dst))

        monkeypatch.setattr(_atomic.os, "replace", perm_err)

        with pytest.raises(PermissionError):
            _atomic.atomic_write_text(target, "new content")

        assert calls["n"] == 1

        leftovers = list(tmp_path.glob(".terse-tmp-*"))
        assert leftovers == [], f"temp files leaked: {leftovers}"
