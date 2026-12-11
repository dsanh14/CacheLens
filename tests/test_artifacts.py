import json
import os

import pytest

from cachelens import artifacts


def test_publication_exposes_only_complete_bytes(tmp_path, monkeypatch):
    # Readers cannot observe a partially written result at the final destination.
    target = tmp_path / "verified.json"
    link = os.link

    def inspect(source, destination, **kwargs):
        assert not target.exists()
        assert source.read_bytes() == b"complete result"
        return link(source, destination, **kwargs)

    monkeypatch.setattr(artifacts.os, "link", inspect)
    artifacts.publish_new(target, b"complete result")
    assert target.read_bytes() == b"complete result"
    assert list(tmp_path.iterdir()) == [target]


def test_a_concurrent_destination_is_never_overwritten(tmp_path, monkeypatch):
    # A file created after preflight wins the race and remains untouched.
    target = tmp_path / "verified.json"
    link = os.link

    def race(source, destination, **kwargs):
        target.write_bytes(b"other process")
        return link(source, destination, **kwargs)

    monkeypatch.setattr(artifacts.os, "link", race)
    with pytest.raises(FileExistsError):
        artifacts.publish_new(target, b"new result")
    assert target.read_bytes() == b"other process"
    assert list(tmp_path.iterdir()) == [target]


def test_failed_publication_cleans_only_its_private_staging_file(tmp_path, monkeypatch):
    # A failed publish leaves no final or partial artifact and preserves other files.
    unrelated = tmp_path / "keep.txt"
    unrelated.write_text("keep")

    def fail(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(artifacts.os, "link", fail)
    with pytest.raises(OSError, match="disk full"):
        artifacts.publish_new(tmp_path / "out.json", b"data")
    assert list(tmp_path.iterdir()) == [unrelated]


@pytest.mark.parametrize("alias", ["existing", "symlink", "broken_symlink", "hardlink"])
def test_existing_destinations_are_refused_without_modification(tmp_path, alias):
    # Every existing directory entry is protected, including a dangling symlink.
    source, target = tmp_path / "source", tmp_path / "output"
    source.write_bytes(b"original")
    if alias == "symlink":
        target.symlink_to(source)
    elif alias == "broken_symlink":
        target.symlink_to(tmp_path / "missing")
    elif alias == "hardlink":
        os.link(source, target)
    else:
        target.write_bytes(b"old")
    with pytest.raises(FileExistsError):
        artifacts.publish_new(target, b"new")
    assert source.read_bytes() == b"original"
    if alias == "broken_symlink":
        assert target.is_symlink() and not target.exists()


def test_diagnostics_get_new_paths_and_cannot_be_mistaken_for_verified_results(tmp_path):
    # Repeated failures retain separate diagnostics instead of replacing old evidence.
    paths = [artifacts.write_diagnostics(tmp_path / "v.json", {"state": "error"}) for _ in range(2)]
    assert paths[0] != paths[1]
    assert all(p.read_text().find('"error"') >= 0 for p in paths)
    assert not (tmp_path / "v.json").exists()


def test_invalid_nonfinite_usage_is_retained_as_diagnostic_text(tmp_path):
    # Invalid server numbers cannot prevent partial failure evidence from being saved.
    path = artifacts.write_diagnostics(
        tmp_path / "v.json",
        {
            "state": "error",
            "evidence": [{"completion_tokens": float("nan")}],
        },
    )
    data = json.loads(path.read_text())
    assert data["evidence"][0]["completion_tokens"] == "nan"
    assert "NaN" not in path.read_text()


def test_cleanup_failure_does_not_undo_successful_publication(tmp_path, monkeypatch):
    # Once the final inode is linked, cleanup trouble must not report publication failure.
    target = tmp_path / "out.json"

    def deny_unlink(path, *args, **kwargs):
        raise PermissionError("directory became read-only")

    monkeypatch.setattr(artifacts.Path, "unlink", deny_unlink)
    leftover = artifacts.publish_new(target, b"complete result")
    assert target.read_bytes() == b"complete result"
    assert leftover is not None and leftover.read_bytes() == b"complete result"
