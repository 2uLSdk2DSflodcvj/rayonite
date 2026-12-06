"""Tests for the output naming helpers in rayonite/naming.py."""

from __future__ import annotations

from rayonite import naming


def test_safe_filename_replaces_bad_characters():
    assert naming.safe_filename("my:file*.png") == "my_file_.png"
    assert naming.safe_filename("a/b\\c?.png") == "a_b_c_.png"


def test_safe_filename_trims_spaces_and_dots():
    assert naming.safe_filename("  photo.jpg  ") == "photo.jpg"
    assert naming.safe_filename("...") == "file"


def test_safe_filename_uses_default_when_empty():
    assert naming.safe_filename("") == "file"
    assert naming.safe_filename("   ", default="untitled") == "untitled"


def test_unique_path_does_not_overwrite(tmp_path):
    first = tmp_path / "photo.png"
    first.write_bytes(b"x")
    # Nothing exists yet, so the path is returned as is.
    assert naming.unique_path(tmp_path / "missing.png") == tmp_path / "missing.png"
    assert naming.unique_path(first).name == "photo 2.png"
    (tmp_path / "photo 2.png").write_bytes(b"x")
    assert naming.unique_path(first).name == "photo 3.png"